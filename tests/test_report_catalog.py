"""Focused tests for the owner ReportCatalog; all artifacts live in tmp_path."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from rf_forecast.catalog.report_catalog import CatalogError, ReportCatalog, import_w09  # noqa: E402
from rf_forecast.catalog.report_catalog_journal import (  # noqa: E402
    INDEX_SCHEMA_VERSION,
    CatalogJournal,
    natural_key_of,
    resolve_run_natural_keys,
)
from rf_forecast.common.owner_file_lock import OwnerFileLock  # noqa: E402
from rf_forecast.contracts.evidence import canonical_sha256  # noqa: E402
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from test_recognition_bridge import forecast_document, add_parameter  # noqa: E402
from test_data_contract import apply_parameter_contract, finalize_contract  # noqa: E402


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False),
                    encoding="utf-8")


def _fixture(tmp_path: Path, data: dict | None = None):
    catalog = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    data = forecast_document() if data is None else data
    data["forecast_version"] = "catalog-test-v1"
    result = run_forecast(data)
    _write(tmp_path / "input.json", data)
    _write(tmp_path / "report.json", result)
    company = {"entity_id": "ENT-test", "listing_id": None,
               "analysis_subject_id": "subject-test", "resolution_status": "resolved",
               "display_name": result["company_name"]}
    run = {"run_id": "run-1", "parent_run_id": None, "company": company,
           "source_as_of": result["as_of_date"], "created_at": "2026-10-24T12:00:00Z",
           "status": "partial", "scenario_set": ["low", "base", "high"],
           "reporting_currency": result["currency"], "model_metadata": {},
           "artifact_revision": "synthetic-v1", "source_snapshot_refs": []}
    _write(tmp_path / "receipt-success.json",
           {"attempt_id": "attempt-ok", "status": "succeeded"})
    attempt = {"run_id": "run-1", "attempt_id": "attempt-ok", "status": "succeeded",
               "started_at": "2026-10-24T12:00:00Z", "ended_at": "2026-10-24T12:01:00Z",
               "report_ids": ["rf-one"], "error_code": None,
               "source_evidence": {"kind": "attempt_receipt_json",
                                   "artifact": catalog.artifact_ref(tmp_path / "receipt-success.json")}}
    report = {"report_id": "rf-one", "run_id": "run-1", "attempt_id": "attempt-ok",
              "company": company, "artifact_kind": "revenue_forecast",
              "artifact_revision": "catalog-test-v1", "input_sha256": result["input_sha256"],
              "result_sha256": result["result_sha256"], "created_at": "2026-10-24T12:01:00Z",
              "status": "validated", "schema_version": result["schema_version"],
              "engine_version": result["engine_version"], "information_as_of": result["as_of_date"],
              "forecast_horizon": "2026-2027", "supersedes_report_id": None,
              "missing_reason": None, "reporting_currency": result["currency"],
              "reporting_scale": 6, "forecast_artifact": catalog.artifact_ref(tmp_path / "report.json"),
              "input_artifact": catalog.artifact_ref(tmp_path / "input.json")}
    return catalog, data, result, run, attempt, report


def test_run_attempt_report_separate_and_failed_attempt_without_report(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    _write(tmp_path / "receipt-failed.json",
           {"attempt_id": "attempt-failed", "status": "failed"})
    failed = {"run_id": "run-1", "attempt_id": "attempt-failed", "status": "failed",
              "started_at": "2026-10-25T12:00:00Z", "ended_at": "2026-10-25T12:01:00Z",
              "report_ids": [], "error_code": "synthetic_failure",
              "source_evidence": {"kind": "attempt_receipt_json",
                                  "artifact": catalog.artifact_ref(tmp_path / "receipt-failed.json")}}
    catalog.add_records(runs=[run], attempts=[attempt, failed], reports=[report])
    page = catalog.list_runs("ENT-test", analysis_subject_id="subject-test")
    assert len(page["items"]) == 1
    assert {a["attempt_id"] for a in page["items"][0]["attempts"]} == {"attempt-ok", "attempt-failed"}
    assert catalog.get_attempt("run-1", "attempt-failed")["attempt"]["report_ids"] == []
    assert [item["report_id"] for item in catalog.list_reports("ENT-test")["items"]] == ["rf-one"]
    with pytest.raises(CatalogError, match="attempt ID already registered"):
        catalog.add_records(attempts=[failed])


def test_same_run_multiple_reports_and_history_cannot_be_replaced(tmp_path):
    catalog, data, _, run, attempt, report = _fixture(tmp_path)
    data2 = copy.deepcopy(data)
    data2["forecast_version"] = "catalog-test-v2"
    result2 = run_forecast(data2)
    _write(tmp_path / "input2.json", data2)
    _write(tmp_path / "report2.json", result2)
    attempt["report_ids"] = ["rf-one", "rf-two"]
    report2 = {**report, "report_id": "rf-two", "artifact_revision": "catalog-test-v2",
               "input_sha256": result2["input_sha256"], "result_sha256": result2["result_sha256"],
               "created_at": "2026-10-24T12:02:00Z", "forecast_artifact":
               catalog.artifact_ref(tmp_path / "report2.json"), "input_artifact":
               catalog.artifact_ref(tmp_path / "input2.json")}
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report, report2])
    rows = catalog.list_reports("ENT-test")["items"]
    assert [row["report_id"] for row in rows] == ["rf-two", "rf-one"]
    assert catalog.list_reports("ENT-test")["resolved_latest_success_report_id"] == "rf-two"
    assert catalog.get_run("run-1")["run"]["attempts"][0]["report_ids"] == ["rf-one", "rf-two"]
    with pytest.raises(CatalogError, match="report ID already registered"):
        catalog.add_records(reports=[report])


def test_exact_read_model_calculation_sha_and_pathless_output(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    view = catalog.get_report("rf-one")
    assert view["view"]["report"]["report_id"] == "rf-one"
    assert view["view"]["calculation_node_ids"]
    assert catalog.get_model("rf-one")["state"] == "available"
    node = view["view"]["calculation_node_ids"][0]
    calculation = catalog.get_calculation("rf-one", node)["calculation"]
    assert calculation["report_id"] == "rf-one"
    assert calculation["output"]["provenance"]["artifact_id"] == "rf-one"
    direct = catalog.get_calculation("rf-one", "segment:0:base:2026")["calculation"]
    revenue_input = next(row for row in direct["inputs"] if row["name"] == "revenue")
    assert revenue_input["number"]["unit"] == "currency"
    assert revenue_input["number"]["currency"] == report["reporting_currency"]
    public = json.dumps([view, catalog.get_model("rf-one"), calculation], ensure_ascii=False)
    assert str(tmp_path) not in public
    assert "relative_path" not in public and "original_path" not in public
    (tmp_path / "report.json").write_text("{}", encoding="utf-8")
    with pytest.raises(CatalogError) as error:
        catalog.get_report("rf-one")
    assert error.value.code == "artifact_sha_mismatch"


def test_old_schema_and_missing_model_metadata_have_named_reasons(tmp_path):
    catalog, _, result, run, attempt, report = _fixture(tmp_path)
    legacy = copy.deepcopy(result)
    legacy["schema_version"] = "3.0"
    legacy["engine_version"] = None
    _write(tmp_path / "old.json", legacy)
    report.update({"status": "legacy", "schema_version": "3.0", "engine_version": None,
                   "missing_reason": "legacy_emitting_engine_unknown",
                   "forecast_artifact": catalog.artifact_ref(tmp_path / "old.json"),
                   "input_artifact": None})
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    view = catalog.get_report("rf-one")["view"]
    assert "legacy_emitting_engine_unknown" in view["quality_gaps"]
    assert view["calculation_node_ids"] == []
    assert catalog.get_model("rf-one")["missing_reason"] == "legacy_emitting_engine_unknown"
    node = catalog.get_calculation("rf-one", "consolidated:base:2027")["calculation"]
    assert node["trace_state"] == "unavailable"
    assert node["missing_reason"] == "legacy_emitting_engine_unknown"


def test_missing_field_and_incompatible_emitter_refused(tmp_path):
    catalog, _, result, run, attempt, report = _fixture(tmp_path)
    missing = copy.deepcopy(result)
    missing.pop("schema_version")
    _write(tmp_path / "missing.json", missing)
    report["forecast_artifact"] = catalog.artifact_ref(tmp_path / "missing.json")
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == "artifact_schema_mismatch"
    incompatible = copy.deepcopy(result)
    incompatible["engine_version"] = "9.9.9"
    _write(tmp_path / "wrong-engine.json", incompatible)
    report["engine_version"] = "9.9.9"
    report["forecast_artifact"] = catalog.artifact_ref(tmp_path / "wrong-engine.json")
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == "schema_incompatible"


def test_cursor_binds_catalog_revision(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    second = {**run, "run_id": "run-2", "created_at": "2026-10-26T12:00:00Z"}
    catalog.add_records(runs=[second])
    page = catalog.list_runs("ENT-test", limit=1)
    assert page["page"]["next_cursor"]
    third = {**run, "run_id": "run-3", "created_at": "2026-10-27T12:00:00Z"}
    catalog.add_records(runs=[third])
    with pytest.raises(CatalogError) as error:
        catalog.list_runs("ENT-test", cursor=page["page"]["next_cursor"], limit=1)
    assert error.value.code == "stale_cursor"


def test_attempt_links_must_be_complete_before_append(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    attempt["report_ids"] = []
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == "attempt_report_mismatch"
    assert not catalog.file.exists()
    attempt["report_ids"] = ["rf-one", "rf-missing"]
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == "attempt_report_mismatch"
    assert not catalog.file.exists()


def test_reject_unmanaged_catalog_env_path(tmp_path, monkeypatch):
    monkeypatch.setenv("REVENUE_REPORT_CATALOG", str(tmp_path / "delivery" / "catalog.jsonl"))
    with pytest.raises(CatalogError) as error:
        ReportCatalog(root=tmp_path)
    assert error.value.code == "catalog_path_forbidden"
    allowed = tmp_path / "artifacts" / "report_catalog" / "test.jsonl"
    monkeypatch.setenv("REVENUE_REPORT_CATALOG", str(allowed))
    assert ReportCatalog(root=tmp_path).file == allowed.resolve()


def test_large_artifact_is_refused_before_reading(tmp_path, monkeypatch):
    huge = tmp_path / "large.json"
    with huge.open("wb") as handle:
        handle.seek(64 * 1024 * 1024)
        handle.write(b"x")
    original = Path.open

    def guarded(self, *args, **kwargs):
        if self == huge:
            raise AssertionError("oversized artifact was opened before size check")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    catalog = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    with pytest.raises(CatalogError) as error:
        catalog.artifact_ref(huge)
    assert error.value.code == "artifact_too_large"


def test_real_w09_import_requires_trusted_stockwiki_resolver(tmp_path):
    catalog = ReportCatalog(root=Path(__file__).resolve().parents[1],
                            catalog_file=tmp_path / "w09-not-written.jsonl")
    with pytest.raises(CatalogError) as error:
        import_w09(catalog, entity_id="ENT-unverified", analysis_subject_id=None,
                   identity_evidence={"authority": "stockwiki", "entity_id": "ENT-unverified",
                                      "resolution_status": "resolved", "source_revision": "fake",
                                      "lookup_receipt_sha256": "0" * 64})
    assert error.value.code == "identity_resolver_unavailable"
    assert not catalog.file.exists()


def test_growth_calculation_includes_actual_base_and_prior_modeled_revenue(tmp_path):
    data = forecast_document()
    segment = data["segments"][0]
    parameter_index = {row["parameter_id"]: row for row in data["parameters"]}
    for scenario, detail in segment["scenarios"].items():
        ids = detail["driver_parameter_ids"]["revenue"]
        for parameter_id in ids:
            parameter = parameter_index[parameter_id]
            parameter.update(value=0.1, unit="ratio")
            apply_parameter_contract(data, parameter, "ratio")
        detail.update(model="direct_growth", driver_parameter_ids={"growth_rate": ids})
    finalize_contract(data)
    catalog, _, result, run, attempt, report = _fixture(tmp_path, data)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    first = catalog.get_calculation("rf-one", "segment:0:base:2026")["calculation"]
    later = catalog.get_calculation("rf-one", "segment:0:base:2027")["calculation"]
    initial = next(row["number"] for row in first["inputs"] if row["name"] == "previous_revenue")
    prior = next(row["number"] for row in later["inputs"] if row["name"] == "previous_revenue")
    assert initial["value"] == str(float(result["segments"][0]["base_revenue"]))
    assert initial["fiscal_year"] == result["base_year"]
    assert initial["actual_or_forecast"] == "actual"
    assert initial["unit"] == "currency"
    assert prior["value"] == first["output"]["number"]["value"]
    assert prior["fiscal_year"] == 2026
    assert prior["actual_or_forecast"] == "forecast"
    growth = next(row["number"] for row in first["inputs"] if row["name"] == "growth_rate")
    assert growth["unit"] == "ratio" and growth["currency"] is None and growth["scale"] == 0


def test_unit_sales_drivers_keep_quantity_and_monetary_denominator(tmp_path):
    data = forecast_document()
    segment = data["segments"][0]
    parameter_index = {row["parameter_id"]: row for row in data["parameters"]}
    for scenario, detail in segment["scenarios"].items():
        price_ids = detail["driver_parameter_ids"]["revenue"]
        quantity_ids = []
        for year, parameter_id in zip(data["forecast_years"], price_ids):
            parameter = parameter_index[parameter_id]
            parameter.update(value=5, unit="USD million / item")
            apply_parameter_contract(data, parameter, "revenue_per_unit")
            quantity_ids.append(add_parameter(data, f"units_{scenario}_{year}", 10,
                                              year, scenario, dimension="quantity"))
        detail.update(model="unit_sales",
                      driver_parameter_ids={"units": quantity_ids, "unit_revenue": price_ids})
    finalize_contract(data)
    catalog, _, _, run, attempt, report = _fixture(tmp_path, data)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    node = catalog.get_calculation("rf-one", "segment:0:base:2026")["calculation"]
    numbers = {row["name"]: row["number"] for row in node["inputs"]}
    assert numbers["units"]["unit"] == "quantity"
    assert numbers["units"]["currency"] is None and numbers["units"]["scale"] is None
    assert numbers["unit_revenue"]["unit"] == "revenue_per_unit"
    assert numbers["unit_revenue"]["currency"] == "USD"
    assert numbers["unit_revenue"]["scale"] == 6
    assert numbers["timing_factor"]["unit"] == "ratio"
    assert "driver_physical_unit_not_projected" in node["missing_reason"]


def test_model_formula_does_not_claim_unprojected_recognition_output(tmp_path):
    data = forecast_document()
    segment = data["segments"][0]
    progress = {}
    for scenario in ("low", "base", "high"):
        progress[scenario] = [
            add_parameter(data, f"progress_{scenario}_{year}", 0.5, year, scenario,
                          dimension="ratio") for year in data["forecast_years"]]
    segment["recognition"].update(timing="over_time", progress_measure="verified output",
                                  progress_parameter_ids=progress)
    finalize_contract(data)
    catalog, _, _, run, attempt, report = _fixture(tmp_path, data)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    node = catalog.get_calculation("rf-one", "segment:0:base:2026")["calculation"]
    assert node["trace_state"] == "unavailable" and node["output"] is None
    assert node["missing_reason"] == "recognition_or_constraint_transform_not_projected"


def test_caller_receipt_must_match_owner_resolver_response(tmp_path):
    catalog = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "not-written.jsonl")
    forged = {"authority": "stockwiki", "entity_id": "ENT-fabricated",
              "resolution_status": "resolved", "source_revision": "fake",
              "lookup_receipt_sha256": "0" * 64}
    calls = []
    def resolver(entity_id):
        calls.append(entity_id)
        return {**forged, "entity_id": "ENT-real"}
    with pytest.raises(CatalogError) as error:
        import_w09(catalog, entity_id="ENT-fabricated", analysis_subject_id=None,
                   identity_evidence=forged, identity_resolver=resolver)
    assert error.value.code == "identity_unverified"
    assert calls == ["ENT-fabricated"] and not catalog.file.exists()


def test_cli_rejects_unmanaged_env_path_with_pathless_error(tmp_path, monkeypatch, capsys):
    from rf_forecast.cli.report_catalog_cli import main

    forbidden = tmp_path / "private" / "catalog.jsonl"
    monkeypatch.setenv("REVENUE_REPORT_CATALOG", str(forbidden))
    assert main(["list-runs", "--entity-id", "ENT-test"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    response = json.loads(captured.err)
    assert response["error"]["code"] == "catalog_path_forbidden"
    assert str(forbidden) not in captured.err

@pytest.mark.parametrize(
    ("changes", "expected_code"),
    [
        ({"reporting_currency": "CNY"}, "artifact_currency_mismatch"),
        ({"reporting_scale": 8}, "artifact_scale_mismatch"),
        ({"reporting_currency": "CNY", "reporting_scale": 8}, "artifact_currency_mismatch"),
        ({"reporting_scale": True}, "artifact_scale_mismatch"),
    ],
)
def test_registration_refuses_relabelled_frozen_money(tmp_path, changes, expected_code):
    catalog, _, result, run, attempt, report = _fixture(tmp_path)
    assert result["currency"] == "USD" and result["unit"] == "million"
    report.update(changes)
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == expected_code
    assert not catalog.file.exists()
    assert not OwnerFileLock(catalog.file.with_name(catalog.file.name + ".lock")).is_locked()


@pytest.mark.parametrize(
    ("unit", "scale"),
    [("unit", 0), ("thousand", 3), ("million", 6), ("billion", 9), ("100m", 8)],
)
def test_supported_frozen_money_units_bind_exact_scale(tmp_path, unit, scale):
    data = forecast_document()
    data["unit"] = unit
    for parameter in data["parameters"]:
        if parameter.get("currency"):
            parameter["scale"] = unit
    finalize_contract(data)
    catalog, _, _, run, attempt, report = _fixture(tmp_path, data)
    report["reporting_scale"] = scale
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    number = catalog.get_report("rf-one")["view"]["metrics"][0]["number"]
    assert number["currency"] == "USD" and number["scale"] == scale
    assert number["value"] == "165.00000000000003"


def test_unknown_frozen_money_unit_fails_closed_before_registration(tmp_path):
    catalog, _, result, run, attempt, report = _fixture(tmp_path)
    result["unit"] = "unmapped_money_unit"
    result["result_sha256"] = canonical_sha256(
        {key: value for key, value in result.items() if key != "result_sha256"})
    _write(tmp_path / "report.json", result)
    report["result_sha256"] = result["result_sha256"]
    report["forecast_artifact"] = catalog.artifact_ref(tmp_path / "report.json")
    with pytest.raises(CatalogError) as error:
        catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert error.value.code == "artifact_unit_incompatible"
    assert not catalog.file.exists()


@pytest.mark.parametrize(
    ("changes", "expected_code"),
    [
        ({"reporting_currency": "CNY"}, "artifact_currency_mismatch"),
        ({"reporting_scale": 8}, "artifact_scale_mismatch"),
        ({"reporting_currency": "CNY", "reporting_scale": 8}, "artifact_currency_mismatch"),
    ],
)
def test_preexisting_catalog_wrong_money_metadata_is_refused_on_exact_reads(
        tmp_path, changes, expected_code):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    # Simulate an old, internally hashed index created by the defective version.
    # This does not tamper with or regenerate the frozen forecast artifact.
    entry = json.loads(catalog.file.read_text(encoding="utf-8"))
    entry["reports"][0].update(changes)
    entry["line_sha256"] = canonical_sha256(
        {key: value for key, value in entry.items() if key != "line_sha256"})
    _write(catalog.file, entry)
    old_bytes = catalog.file.read_bytes()
    for reader in (
        lambda: catalog.get_report("rf-one"),
        lambda: catalog.get_model("rf-one"),
        lambda: catalog.get_calculation("rf-one", "segment:0:base:2026"),
    ):
        with pytest.raises(CatalogError) as error:
            reader()
        assert error.value.code == expected_code
        assert catalog.file.read_bytes() == old_bytes



def test_public_report_catalog_cli_uses_only_the_selected_owner(tmp_path):
    owner = tmp_path / "active"
    _, _, _, run, attempt, report = _fixture(owner)
    catalog = ReportCatalog(root=owner)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    empty = tmp_path / "empty"
    ReportCatalog(root=empty).file.parent.mkdir(parents=True)
    cli = Path(__file__).resolve().parents[1] / "scripts/report_catalog_cli.py"

    def call(root, *args):
        return subprocess.run([sys.executable, "-B", str(cli), "--owner-root", str(root), *args],
                              capture_output=True, encoding="utf-8", timeout=30, check=False)

    listed = call(owner, "list-reports", "--entity-id", run["company"]["entity_id"])
    assert listed.returncode == 0, listed.stderr
    row, = json.loads(listed.stdout)["items"]
    assert row["result_sha256"] == report["result_sha256"]
    report_id = row["report_id"]
    exact = call(owner, "get-report", "--report-id", report_id)
    assert exact.returncode == 0, exact.stderr
    assert json.loads(exact.stdout)["view"]["report"]["result_sha256"] == row["result_sha256"]
    assert str(owner) not in exact.stdout and str(owner) not in listed.stdout
    assert json.loads(call(empty, "list-reports", "--entity-id", run["company"]["entity_id"]).stdout)["items"] == []
    refused = call(empty, "get-report", "--report-id", report_id)
    assert refused.returncode == 2 and refused.stdout == ""
    assert str(empty) not in refused.stderr



def test_default_catalog_refuses_links_to_another_owner(tmp_path, directory_link):
    other = tmp_path / "other"
    _, _, _, run, attempt, report = _fixture(other)
    other_catalog = ReportCatalog(root=other)
    other_catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    owner = tmp_path / "owner"
    (owner / "artifacts").mkdir(parents=True)
    directory_link(owner / "artifacts/report_catalog", other_catalog.file.parent)
    with pytest.raises(CatalogError) as refused:
        ReportCatalog(root=owner)
    assert refused.value.code == "catalog_path_forbidden"



def test_catalog_can_append_after_writer_process_exits_under_lock(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    script = (
        "import os,sys;"
        "from pathlib import Path;"
        "sys.path.insert(0,sys.argv[1]);"
        "from rf_forecast.catalog.report_catalog import ReportCatalog;"
        "c=ReportCatalog(root=Path(sys.argv[2]),catalog_file=Path(sys.argv[3]));"
        "c._add_records_locked=lambda **_: os._exit(9);"
        "c.add_records(runs=[])"
    )
    exited = subprocess.run(
        [sys.executable, "-B", "-c", script, str(Path(__file__).resolve().parents[1] / "scripts"),
         str(tmp_path), str(catalog.file)],
        capture_output=True, encoding="utf-8", timeout=30, check=False,
    )
    assert exited.returncode == 9, exited.stderr
    assert not catalog.file.exists()
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert catalog.get_report(report["report_id"])["view"]["report"]["result_sha256"] == report["result_sha256"]



def test_catalog_write_failure_preserves_previous_publication_and_retries_once(tmp_path, monkeypatch):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    previous = catalog.file.read_bytes()
    new_run = dict(run, run_id="run-second")
    new_report = dict(report, run_id="run-second", report_id="rf-second")
    new_attempt = dict(attempt, run_id="run-second", report_ids=["rf-second"])
    original_open = Path.open
    staged_writes = []

    class PartialWrite:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def write(self, data):
            self.handle.write(data[:13])
            self.handle.flush()
            raise OSError("injected write interruption")

    def fail_after_bytes(path, mode="r", *args, **kwargs):
        handle = original_open(path, mode, *args, **kwargs)
        if mode == "xb" and path.parent.samefile(catalog.file.parent):
            staged_writes.append(path)
            return PartialWrite(handle)
        return handle

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", fail_after_bytes)
        with pytest.raises(CatalogError) as failed:
            catalog.add_records(runs=[new_run], attempts=[new_attempt], reports=[new_report])
    assert failed.value.code == "catalog_unavailable"
    temporary, = staged_writes
    assert not temporary.exists()
    assert catalog.file.read_bytes() == previous
    assert catalog.get_report(report["report_id"])["view"]["report"]["result_sha256"] == report["result_sha256"]
    catalog.add_records(runs=[new_run], attempts=[new_attempt], reports=[new_report])
    assert catalog.file.read_bytes().startswith(previous)
    assert [row["report_id"] for row in catalog.list_reports(run["company"]["entity_id"])["items"]].count("rf-second") == 1



def test_managed_catalog_history_is_not_an_individual_import_artifact(tmp_path, monkeypatch):
    import rf_forecast.catalog.report_catalog_artifacts as catalog_module

    catalog, _, _, run, _, _ = _fixture(tmp_path)
    catalog.add_records(runs=[run])
    previous = catalog.file.read_bytes()
    monkeypatch.setattr(catalog_module, "MAX_ARTIFACT_BYTES", len(previous) + 1)

    catalog.add_records(runs=[{**run, "run_id": "second-managed-run"}])
    assert catalog.file.read_bytes().startswith(previous)
    assert len(catalog.file.read_bytes()) > catalog_module.MAX_ARTIFACT_BYTES
    assert [entry["runs"][0]["run_id"] for entry in catalog.registered_entries()] == [
        run["run_id"], "second-managed-run",
    ]



def test_lineage_uses_public_read_port_without_catalog_or_filesystem_access(tmp_path):
    from rf_forecast.catalog.report_catalog_lineage import get_calculation_trace

    catalog, original, result, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    node_id = "consolidated:base:2026"
    expected = catalog.get_calculation_trace(report["report_id"], node_id)

    class FrozenInputs:
        def __init__(self, inputs):
            self.__inputs = inputs
            self.read_reports = []

        def read_report_input(self, registered):
            self.read_reports.append(registered["report_id"])
            return self.__inputs

        def read_retained_source(self, registered, source):
            raise AssertionError(f"fixture has no retained company release: {source['source_id']}")

    frozen = FrozenInputs(original)
    verified_without_inline_input = dict(result)
    verified_without_inline_input.pop("input_document")
    actual = get_calculation_trace(
        frozen, report, verified_without_inline_input, expected["catalog_revision"], node_id
    )
    assert actual == expected["trace"]
    assert frozen.read_reports == [report["report_id"]]

    changed = FrozenInputs(dict(original, as_of_date="2023-01-01"))
    with pytest.raises(CatalogError, match="source input anchor differs"):
        get_calculation_trace(changed, report, verified_without_inline_input, expected["catalog_revision"], node_id)


def test_lineage_read_port_runs_without_publication_and_storage_owners(tmp_path):
    catalog, original, result, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    node = "consolidated:base:2026"
    expected = catalog.get_calculation_trace(report["report_id"], node)
    verified = dict(result)
    verified.pop("input_document")
    reader_dir = tmp_path / "reader"
    reader_dir.mkdir()

    command = """
    import json
    import sys

    class Blocker:
        def find_spec(self, name, path=None, target=None):
            forbidden = {
                "rf_forecast.catalog.report_catalog",
                "rf_forecast.catalog.report_catalog_artifacts",
                "rf_forecast.catalog.report_catalog_filesystem",
                "rf_forecast.catalog.report_catalog_journal",
                "httpx", "requests", "socket", "sqlite3", "subprocess", "urllib.request",
            }
            if name in forbidden or name.startswith(
                ("rf_forecast.reporting.", "rf_forecast.observability.", "rf_forecast.cli.")
            ):
                raise ImportError("read-only lineage reached " + name)
            return None

    sys.path.insert(0, sys.argv[1])
    sys.meta_path.insert(0, Blocker())
    from rf_forecast.catalog.report_catalog_common import CatalogError
    from rf_forecast.catalog.report_catalog_lineage import get_calculation_trace

    class FrozenInputs:
        def __init__(self, inputs):
            self.inputs = inputs
            self.read_reports = []

        def read_report_input(self, registered):
            self.read_reports.append(registered["report_id"])
            return self.inputs

        def read_retained_source(self, registered, source):
            raise AssertionError(f"fixture has no retained company release: {source['source_id']}")

    original, report, verified, revision, node, expected = json.load(sys.stdin)
    port = FrozenInputs(original)
    assert get_calculation_trace(port, report, verified, revision, node) == expected
    assert port.read_reports == [report["report_id"]]
    changed = FrozenInputs(dict(original, as_of_date="2023-01-01"))
    try:
        get_calculation_trace(changed, report, verified, revision, node)
    except CatalogError as error:
        assert error.code == "lineage_evidence_mismatch"
        assert "source input anchor differs" in str(error)
    else:
        raise AssertionError("a changed input matched the registered original")
    """
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    process = subprocess.run(
        [sys.executable, "-S", "-B", "-X", "utf8", "-c", textwrap.dedent(command), str(scripts)],
        cwd=reader_dir,
        input=json.dumps([original, report, verified, expected["catalog_revision"], node, expected["trace"]]),
        capture_output=True, encoding="utf-8", check=False, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert process.returncode == 0, process.stderr
    assert not list(reader_dir.iterdir())


# ---------------------------------------------------------------------------
# Card 3A: natural-key (market, security_id / normalized ticker) retrieval on
# the rebuilt catalog_index v2.  The bound identity evidence of a run carries
# source_market + source_security_id, mirroring the live composite proofs.
# ---------------------------------------------------------------------------


def _natural_run_fixture(tmp_path: Path, *, market: str, security_code: str):
    catalog, data, result, run, attempt, report = _fixture(tmp_path)
    run["source_bound_identity_evidence"] = {
        "schema_version": "rf-source-bound-identity/1",
        "entity_id": run["company"]["entity_id"],
        "source_market": market,
        "source_security_id": security_code,
    }
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    return catalog, run, report


def test_natural_key_cn_603259_directly_resolves_wuxi_reports(tmp_path):
    """(CN, 603259) 检索药明康德报告，无需调用方先翻译 StockWiki UUID。"""
    catalog, run, _ = _natural_run_fixture(tmp_path, market="CN", security_code="603259")
    page = catalog.list_reports(market="CN", security_id="603259")
    assert [row["report_id"] for row in page["items"]] == ["rf-one"]
    assert page["resolved_latest_success_report_id"] == "rf-one"
    assert page["items"][0]["company"]["display_name"] == run["company"]["display_name"]
    # Normalized ticker path hits the same row (CN digit codes pad to 6).
    assert [row["report_id"] for row in catalog.list_reports(market="CN", ticker="603259")["items"]] == ["rf-one"]
    runs = catalog.list_runs(market="CN", security_id="603259")
    assert [item["run_id"] for item in runs["items"]] == ["run-1"]
    # entity_id retrieval keeps working unchanged.
    assert [row["report_id"] for row in catalog.list_reports("ENT-test")["items"]] == ["rf-one"]


def test_natural_key_hk_zero_padding_and_market_scoping(tmp_path):
    catalog, _, _ = _natural_run_fixture(tmp_path, market="HK", security_code="700")
    assert [row["report_id"] for row in catalog.list_reports(market="HK", ticker="00700")["items"]] == ["rf-one"]
    assert [row["report_id"] for row in catalog.list_reports(market="HK", ticker="700")["items"]] == ["rf-one"]
    # The same digits under another market never match.
    assert catalog.list_reports(market="CN", ticker="00700")["items"] == []
    # --security-id matches the raw bound code, the padded form only via --ticker.
    assert catalog.list_runs(market="HK", security_id="700")["page"]["total"] == 1
    assert catalog.list_runs(market="HK", security_id="00700")["page"]["total"] == 0


def test_natural_key_query_served_from_rebuilt_sqlite_index(tmp_path, monkeypatch):
    catalog, _, _ = _natural_run_fixture(tmp_path, market="CN", security_code="603259")
    assert catalog.index_file.is_file()
    assert not catalog.index_file.with_name(catalog.index_file.name + "-wal").exists()
    reader = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")

    def forbid_jsonl_replay(*_args, **_kwargs):
        raise AssertionError("natural-key read unexpectedly replayed catalog.jsonl")

    monkeypatch.setattr(CatalogJournal, "registered_entries", forbid_jsonl_replay)
    assert [row["report_id"] for row in reader.list_reports(market="CN", security_id="603259")["items"]] == ["rf-one"]
    assert reader.list_runs(market="CN", ticker="603259")["page"]["total"] == 1


def test_natural_key_selector_validation(tmp_path):
    catalog, _, _, _, _, _ = _fixture(tmp_path)
    with pytest.raises(CatalogError, match="not both"):
        catalog.list_reports("ENT-test", market="CN")
    with pytest.raises(CatalogError, match="requires market"):
        catalog.list_reports(None, security_id="603259")
    with pytest.raises(CatalogError, match="requires market"):
        catalog.list_reports()
    with pytest.raises(CatalogError, match="natural-key token"):
        catalog.list_reports(None, market="CN", ticker="not a ticker!")
    with pytest.raises(CatalogError, match="opaque ID"):
        catalog.list_runs("bad id!")


def test_cli_natural_key_list_reports_and_runs(tmp_path):
    owner = tmp_path / "active"
    _, _, _, run, attempt, report = _fixture(owner)
    run["source_bound_identity_evidence"] = {
        "schema_version": "rf-source-bound-identity/1",
        "entity_id": run["company"]["entity_id"],
        "source_market": "CN",
        "source_security_id": "603259",
    }
    catalog = ReportCatalog(root=owner)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    cli = Path(__file__).resolve().parents[1] / "scripts/report_catalog_cli.py"

    def call(*args):
        return subprocess.run([sys.executable, "-B", str(cli), "--owner-root", str(owner), *args],
                              capture_output=True, encoding="utf-8", timeout=30, check=False)

    listed = call("list-reports", "--market", "CN", "--security-id", "603259")
    assert listed.returncode == 0, listed.stderr
    row, = json.loads(listed.stdout)["items"]
    assert row["report_id"] == "rf-one"
    runs = call("list-runs", "--market", "CN", "--ticker", "603259")
    assert runs.returncode == 0, runs.stderr
    assert json.loads(runs.stdout)["page"]["total"] == 1
    bad = call("list-reports", "--entity-id", "ENT-test", "--market", "CN")
    assert bad.returncode == 2
    assert json.loads(bad.stderr)["error"]["code"] == "invalid_request"


# ---------------------------------------------------------------------------
# RF-B1 regressions: all 3 live natural-key record shapes, verified confined
# source_evidence, unambiguous (entity_id, listing_id) propagation, v2 -> v3
# SQLite auto-rebuild, SQLite/in-memory parity, and live Wuxi 5/5 check.
# ---------------------------------------------------------------------------


def _clone_run_batch(
    catalog: ReportCatalog,
    base_run: dict,
    base_attempt: dict,
    base_report: dict,
    *,
    run_id: str,
    attempt_id: str,
    report_id: str,
    created_at: str,
    entity_id: str,
    listing_id: str | None,
    receipt_path: Path,
) -> tuple[dict, dict, dict]:
    _write(receipt_path, {"attempt_id": attempt_id, "status": "succeeded"})
    company = {
        **base_run["company"],
        "entity_id": entity_id,
        "listing_id": listing_id,
    }
    run = {
        **copy.deepcopy(base_run),
        "run_id": run_id,
        "company": company,
        "created_at": created_at,
    }
    run.pop("source_bound_identity_evidence", None)
    run.pop("source_evidence", None)
    attempt = {
        **copy.deepcopy(base_attempt),
        "run_id": run_id,
        "attempt_id": attempt_id,
        "report_ids": [report_id],
        "started_at": created_at,
        "ended_at": created_at,
        "source_evidence": {
            "kind": "attempt_receipt_json",
            "artifact": catalog.artifact_ref(receipt_path),
        },
    }
    report = {
        **copy.deepcopy(base_report),
        "report_id": report_id,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "company": company,
        "created_at": created_at,
    }
    return run, attempt, report


def test_natural_key_resolves_all_three_shapes_and_in_memory_fallback(tmp_path, monkeypatch):
    """Shapes 1, 2, verified confined Shape 3, and (entity_id, listing_id) propagation."""
    catalog, _, _, base_run, base_attempt, base_report = _fixture(tmp_path)
    ent = "ENT_wuxi_test"
    lst_cn = "LST_wuxi_cn"
    lst_hk = "LST_wuxi_hk"

    # Shape 3 ALONE first: verified confined source_evidence without any sibling runs.
    solo_root = tmp_path / "solo"
    solo_cat, _, _, s_run, s_attempt, s_report = _fixture(solo_root)
    solo_ev = solo_root / "artifacts" / "report_catalog" / "evidence" / "research-publication-solo.json"
    _write(
        solo_ev,
        {
            "run_id": "run-shape3-solo",
            "company": {"entity_id": ent, "listing_id": lst_cn},
            "source_identity_binding": {
                "schema_version": "rf-source-bound-identity/1",
                "entity_id": ent,
                "listing_id": lst_cn,
                "security_id": "SEC_internal_uuid",
                "source_binding": {
                    "market": "CN",
                    "ticker": "603259",
                    "security_id": "SEC_internal_uuid",
                },
            },
        },
    )
    r3s, a3s, rep3s = _clone_run_batch(
        solo_cat, s_run, s_attempt, s_report,
        run_id="run-shape3-solo", attempt_id="att-3s", report_id="rf-shape3-solo",
        created_at="2026-11-01T10:00:00Z", entity_id=ent, listing_id=lst_cn,
        receipt_path=solo_root / "rcpt-3s.json",
    )
    r3s["source_evidence"] = solo_cat.artifact_ref(solo_ev)
    solo_cat.add_records(runs=[r3s], attempts=[a3s], reports=[rep3s])
    assert [r["report_id"] for r in solo_cat.list_reports(market="CN", security_id="603259")["items"]] == ["rf-shape3-solo"]
    assert [r["report_id"] for r in solo_cat.list_reports(market="CN", ticker="603259")["items"]] == ["rf-shape3-solo"]

    # Combined catalog with all 3 shapes + unambiguous propagation + non-leaking negative controls.
    # 1. Shape 1: composite top-level source_market / source_security_id
    r1, a1, rep1 = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-shape1", attempt_id="att-1", report_id="rf-shape1",
        created_at="2026-11-20T10:00:00Z", entity_id=ent, listing_id=lst_cn,
        receipt_path=tmp_path / "rcpt-1.json",
    )
    r1["source_bound_identity_evidence"] = {
        "schema_version": "rf-composite-source-identity-proof/1",
        "entity_id": ent,
        "listing_id": lst_cn,
        "source_market": "CN",
        "source_security_id": "603259",
    }

    # 2. Shape 2: nested source_binding with ticker + internal SEC_ UUID security_id
    r2, a2, rep2 = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-shape2", attempt_id="att-2", report_id="rf-shape2",
        created_at="2026-10-23T10:00:00Z", entity_id=ent, listing_id=lst_cn,
        receipt_path=tmp_path / "rcpt-2.json",
    )
    r2["source_bound_identity_evidence"] = {
        "schema_version": "rf-source-bound-identity/1",
        "entity_id": ent,
        "listing_id": lst_cn,
        "security_id": "SEC_internal_uuid",
        "source_binding": {
            "market": "CN",
            "ticker": "603259",
            "security_id": "SEC_internal_uuid",
        },
    }

    # 3. Shape 3: verified confined source_evidence JSON
    ev_path = tmp_path / "artifacts" / "report_catalog" / "evidence" / "research-publication-b37.json"
    _write(
        ev_path,
        {
            "run_id": "run-shape3",
            "company": {"entity_id": ent, "listing_id": lst_cn},
            "source_identity_binding": {
                "schema_version": "rf-source-bound-identity/1",
                "entity_id": ent,
                "listing_id": lst_cn,
                "source_binding": {"market": "CN", "ticker": "603259"},
            },
        },
    )
    r3, a3, rep3 = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-shape3", attempt_id="att-3", report_id="rf-shape3",
        created_at="2026-11-02T10:00:00Z", entity_id=ent, listing_id=lst_cn,
        receipt_path=tmp_path / "rcpt-3.json",
    )
    r3["source_evidence"] = catalog.artifact_ref(ev_path)

    # 4. Propagation: same (entity_id, listing_id), no direct identity evidence
    r4, a4, rep4 = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-propagated", attempt_id="att-4", report_id="rf-propagated",
        created_at="2026-11-03T10:00:00Z", entity_id=ent, listing_id=lst_cn,
        receipt_path=tmp_path / "rcpt-4.json",
    )

    # 5. Negative controls: different listing_id & listing_id=None must NOT inherit CN/603259
    r_hk, a_hk, rep_hk = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-other-listing", attempt_id="att-hk", report_id="rf-other-listing",
        created_at="2026-11-04T10:00:00Z", entity_id=ent, listing_id=lst_hk,
        receipt_path=tmp_path / "rcpt-hk.json",
    )
    r_none, a_none, rep_none = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-null-listing", attempt_id="att-none", report_id="rf-null-listing",
        created_at="2026-11-05T10:00:00Z", entity_id=ent, listing_id=None,
        receipt_path=tmp_path / "rcpt-none.json",
    )

    # 6. Shape 2 fallback when source_binding carries market + security_id (no ticker)
    r_us, a_us, rep_us = _clone_run_batch(
        catalog, base_run, base_attempt, base_report,
        run_id="run-shape2-secid", attempt_id="att-us", report_id="rf-shape2-secid",
        created_at="2026-11-06T10:00:00Z", entity_id="ENT_mdb", listing_id="LST_mdb",
        receipt_path=tmp_path / "rcpt-us.json",
    )
    r_us["source_bound_identity_evidence"] = {
        "schema_version": "rf-source-bound-identity/1",
        "source_binding": {"market": "US", "security_id": "MDB"},
    }

    catalog.add_records(
        runs=[r1, r2, r3, r4, r_hk, r_none, r_us],
        attempts=[a1, a2, a3, a4, a_hk, a_none, a_us],
        reports=[rep1, rep2, rep3, rep4, rep_hk, rep_none, rep_us],
    )

    expected_reports = ["rf-shape1", "rf-propagated", "rf-shape3", "rf-shape2"]
    expected_runs = ["run-shape1", "run-propagated", "run-shape3", "run-shape2"]

    # SQLite v3 index query (fresh catalog reader).
    sqlite_reader = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    assert [r["report_id"] for r in sqlite_reader.list_reports(market="CN", security_id="603259")["items"]] == expected_reports
    assert [r["report_id"] for r in sqlite_reader.list_reports(market="CN", ticker="603259")["items"]] == expected_reports
    assert [r["run_id"] for r in sqlite_reader.list_runs(market="CN", security_id="603259")["items"]] == expected_runs
    assert [r["report_id"] for r in sqlite_reader.list_reports(market="US", security_id="MDB")["items"]] == ["rf-shape2-secid"]

    # In-memory fallback (SQLite unavailable / read-only dir) returns 100% identical results.
    catalog.index_file.unlink()
    monkeypatch.setattr(CatalogJournal, "_write_sqlite_index", lambda self, *a, **kw: False)
    mem_reader = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    assert not mem_reader.index_file.exists()
    assert [r["report_id"] for r in mem_reader.list_reports(market="CN", security_id="603259")["items"]] == expected_reports
    assert [r["report_id"] for r in mem_reader.list_reports(market="CN", ticker="603259")["items"]] == expected_reports
    assert [r["run_id"] for r in mem_reader.list_runs(market="CN", security_id="603259")["items"]] == expected_runs
    # Second call hits __mem_cache and still matches SQLite 100%.
    assert [r["report_id"] for r in mem_reader.list_reports(market="CN", security_id="603259")["items"]] == expected_reports


def test_natural_key_security_and_ambiguity_guards(tmp_path):
    """Confined SHA-checked source_evidence and unambiguous propagation fail closed."""
    outside = tmp_path / "outside.json"
    _write(outside, {"source_identity_binding": {"source_binding": {"market": "CN", "ticker": "603259"}}})
    root = tmp_path / "owner"
    ev = root / "artifacts" / "report_catalog" / "evidence" / "good.json"
    _write(ev, {"run_id": "run-x", "source_identity_binding": {"source_binding": {"market": "CN", "ticker": "603259"}}})
    # Path escape rejected
    escaped = {"run_id": "run-x", "source_evidence": {"relative_path": "../outside.json", "bytes_sha256": "0" * 64}}
    assert natural_key_of(escaped, root=root) == ("", "", None)
    # Tampered SHA rejected
    tampered = {
        "run_id": "run-x",
        "source_evidence": {"relative_path": "artifacts/report_catalog/evidence/good.json", "bytes_sha256": "f" * 64},
    }
    assert natural_key_of(tampered, root=root) == ("", "", None)
    # Ambiguous (entity_id, listing_id) refuses propagation
    ambiguous_runs = {
        "a": {
            "run_id": "a",
            "company": {"entity_id": "ENT_1", "listing_id": "LST_1", "resolution_status": "resolved"},
            "source_bound_identity_evidence": {"source_market": "CN", "source_security_id": "603259"},
        },
        "b": {
            "run_id": "b",
            "company": {"entity_id": "ENT_1", "listing_id": "LST_1", "resolution_status": "resolved"},
            "source_bound_identity_evidence": {"source_market": "HK", "source_security_id": "02359"},
        },
        "c": {
            "run_id": "c",
            "company": {"entity_id": "ENT_1", "listing_id": "LST_1", "resolution_status": "resolved"},
        },
    }
    resolved = resolve_run_natural_keys(ambiguous_runs)
    assert resolved["a"] == ("CN", "603259", "603259")
    assert resolved["b"] == ("HK", "02359", "02359")
    assert resolved["c"] == ("", "", None)


def test_natural_key_v2_sqlite_index_auto_rebuilds_to_v3(tmp_path):
    """Any existing v2 catalog_index.sqlite rebuilds automatically to v3 on next read."""
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    run["source_bound_identity_evidence"] = {
        "schema_version": "rf-source-bound-identity/1",
        "source_binding": {"market": "CN", "ticker": "603259", "security_id": "SEC_uuid"},
    }
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert INDEX_SCHEMA_VERSION == "3"
    # Simulate an existing stale v2 SQLite index that missed Shape 2 coordinates.
    conn = sqlite3.connect(str(catalog.index_file))
    try:
        conn.execute("UPDATE meta SET value = '2' WHERE key = 'index_schema_version'")
        conn.execute("UPDATE runs SET market = '', security_id = '', normalized_ticker = NULL")
        conn.execute("UPDATE reports SET market = '', security_id = '', normalized_ticker = NULL")
        conn.commit()
    finally:
        conn.close()

    fresh = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    page = fresh.list_reports(market="CN", security_id="603259")
    assert [row["report_id"] for row in page["items"]] == ["rf-one"]
    conn = sqlite3.connect(str(fresh.index_file))
    try:
        version = conn.execute("SELECT value FROM meta WHERE key = 'index_schema_version'").fetchone()[0]
    finally:
        conn.close()
    assert version == "3"


def test_live_catalog_copy_verifies_and_returns_all_five_wuxi_reports(tmp_path, monkeypatch):
    """Read-only temp copy of live catalog.jsonl verifies 6/8/7 and finds 5/5 Wuxi reports."""
    live_catalog = REPO_ROOT / "artifacts" / "report_catalog" / "catalog.jsonl"
    if not live_catalog.is_file():
        pytest.skip("live artifacts/report_catalog/catalog.jsonl absent in sparse checkout")

    # 1. Temp copy of live catalog.jsonl against REPO_ROOT (live catalog untouched)
    tmp_copy = tmp_path / "catalog.jsonl"
    shutil.copy2(live_catalog, tmp_copy)
    cat = ReportCatalog(root=REPO_ROOT, catalog_file=tmp_copy)
    if (REPO_ROOT / "delivery" / "w09").is_dir():
        verified = cat.verify()
        assert verified["status"] == "verified"
        assert verified["verified_runs"] == 6
        assert verified["verified_attempts"] == 8
        assert verified["verified_reports"] == 7

    by_sec = cat.list_reports(market="CN", security_id="603259")
    by_tkr = cat.list_reports(market="CN", ticker="603259")
    runs = cat.list_runs(market="CN", security_id="603259")
    assert len(by_sec["items"]) == 5
    assert [r["report_id"] for r in by_tkr["items"]] == [r["report_id"] for r in by_sec["items"]]
    assert len(runs["items"]) == 4

    # 2. Fresh SQLite v3 reader & in-memory fallback agree 100%
    sqlite_reader = ReportCatalog(root=REPO_ROOT, catalog_file=tmp_copy)
    assert [r["report_id"] for r in sqlite_reader.list_reports(market="CN", security_id="603259")["items"]] == [
        r["report_id"] for r in by_sec["items"]
    ]
    tmp_copy_mem = tmp_path / "mem" / "catalog.jsonl"
    tmp_copy_mem.parent.mkdir()
    shutil.copy2(live_catalog, tmp_copy_mem)
    monkeypatch.setattr(CatalogJournal, "_write_sqlite_index", lambda self, *a, **kw: False)
    mem_reader = ReportCatalog(root=REPO_ROOT, catalog_file=tmp_copy_mem)
    assert [r["report_id"] for r in mem_reader.list_reports(market="CN", security_id="603259")["items"]] == [
        r["report_id"] for r in by_sec["items"]
    ]

    # 3. Isolated copy with catalog.jsonl + evidence/ copied into tmp_path
    isolated = tmp_path / "isolated_copy"
    isolated_catalog_dir = isolated / "artifacts" / "report_catalog"
    isolated_catalog_dir.mkdir(parents=True)
    shutil.copy2(live_catalog, isolated_catalog_dir / "catalog.jsonl")
    live_evidence = REPO_ROOT / "artifacts" / "report_catalog" / "evidence"
    if live_evidence.is_dir():
        shutil.copytree(live_evidence, isolated_catalog_dir / "evidence")
    iso_cat = ReportCatalog(root=isolated)
    assert len(iso_cat.list_reports(market="CN", security_id="603259")["items"]) == 5
    assert len(iso_cat.list_reports(market="CN", ticker="603259")["items"]) == 5
