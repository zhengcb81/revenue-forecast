"""Dedicated unit tests for the read-only in-process ReportCatalogClient facade."""

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import rf_forecast  # noqa: E402
import rf_forecast.public_read as public_read  # noqa: E402
from rf_forecast import ReportCatalogClient as TopLevelReportCatalogClient  # noqa: E402
from rf_forecast.catalog.report_catalog import CatalogError, ReportCatalog  # noqa: E402
from rf_forecast.catalog.report_catalog_compare import (  # noqa: E402
    SCHEMA_VERSION as COMPARISON_SCHEMA_VERSION,
    CompareError,
)
from rf_forecast.catalog.report_catalog_deployment import DeploymentError  # noqa: E402
from rf_forecast.public_read import ReportCatalogClient as DirectReportCatalogClient  # noqa: E402
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from test_data_contract import finalize_contract  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402

EXPECTED_PUBLIC_METHODS = frozenset({
    "list_runs",
    "list_reports",
    "get_report",
    "get_calculation",
    "get_calculation_trace",
    "compare_reports",
    "list_library",
    "get_library_report",
})

FORBIDDEN_NON_READ_MEMBERS = frozenset({
    "add_records",
    "import_w09",
    "register",
    "register_report",
    "write",
    "delete",
    "remove",
    "update",
    "publish",
    "run_forecast",
    "artifact_ref",
    "verify",
    "catalog",
    "root",
    "file",
})


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False),
        encoding="utf-8",
    )


def _file_inventory(root: Path) -> dict[str, tuple[str, int]]:
    inventory: dict[str, tuple[str, int]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            raw = path.read_bytes()
            inventory[path.relative_to(root).as_posix()] = (
                hashlib.sha256(raw).hexdigest(),
                len(raw),
            )
    return inventory


def _build_owner_fixture(root: Path) -> dict[str, Any]:
    """Create a managed owner workspace with two CN reports and one HK report."""
    catalog = ReportCatalog(root=root)

    base_doc = forecast_document()
    base_doc["forecast_version"] = "facade-test-v1"
    base_params = {row["parameter_id"]: row for row in base_doc["parameters"]}
    base_params["0_base_2026"]["value"] = 110.0
    base_params["0_base_2027"]["value"] = 121.0
    base_params["1_base_2026"]["value"] = 55.0
    base_params["1_base_2027"]["value"] = 60.5
    base_doc = finalize_contract(base_doc)
    result_cn_1 = run_forecast(base_doc)

    bumped_doc = copy.deepcopy(base_doc)
    bumped_doc["forecast_version"] = "facade-test-v2"
    params = {row["parameter_id"]: row for row in bumped_doc["parameters"]}
    params["0_base_2026"]["value"] = 115.0
    params["0_base_2027"]["value"] = 131.0
    bumped_doc = finalize_contract(bumped_doc)
    result_cn_2 = run_forecast(bumped_doc)

    hk_doc = copy.deepcopy(base_doc)
    hk_doc["forecast_version"] = "facade-hk-v1"
    result_hk_1 = run_forecast(hk_doc)

    _write_json(root / "cn_input_1.json", base_doc)
    _write_json(root / "cn_report_1.json", result_cn_1)
    _write_json(root / "cn_receipt_1.json", {"attempt_id": "att-cn-1", "status": "succeeded"})

    _write_json(root / "cn_input_2.json", bumped_doc)
    _write_json(root / "cn_report_2.json", result_cn_2)
    _write_json(root / "cn_receipt_2.json", {"attempt_id": "att-cn-2", "status": "succeeded"})

    _write_json(root / "hk_input_1.json", hk_doc)
    _write_json(root / "hk_report_1.json", result_hk_1)
    _write_json(root / "hk_receipt_1.json", {"attempt_id": "att-hk-1", "status": "succeeded"})

    cn_company = {
        "entity_id": "ENT-facade-cn",
        "listing_id": "LST-facade-cn",
        "analysis_subject_id": "SUBJ-facade-cn",
        "resolution_status": "resolved",
        "display_name": result_cn_1["company_name"],
    }
    hk_company = {
        "entity_id": "ENT-facade-hk",
        "listing_id": "LST-facade-hk",
        "analysis_subject_id": "SUBJ-facade-hk",
        "resolution_status": "resolved",
        "display_name": result_hk_1["company_name"],
    }

    run_cn_1 = {
        "run_id": "run-cn-1",
        "parent_run_id": None,
        "company": cn_company,
        "source_as_of": result_cn_1["as_of_date"],
        "created_at": "2026-10-24T12:00:00Z",
        "status": "partial",
        "scenario_set": ["low", "base", "high"],
        "reporting_currency": result_cn_1["currency"],
        "model_metadata": {},
        "artifact_revision": "facade-test-v1",
        "source_snapshot_refs": [],
        "source_bound_identity_evidence": {
            "schema_version": "rf-source-bound-identity/1",
            "entity_id": "ENT-facade-cn",
            "source_market": "CN",
            "source_security_id": "603259",
        },
    }
    attempt_cn_1 = {
        "run_id": "run-cn-1",
        "attempt_id": "att-cn-1",
        "status": "succeeded",
        "started_at": "2026-10-24T12:00:00Z",
        "ended_at": "2026-10-24T12:01:00Z",
        "report_ids": ["rf-cn-1"],
        "error_code": None,
        "source_evidence": {
            "kind": "attempt_receipt_json",
            "artifact": catalog.artifact_ref(root / "cn_receipt_1.json"),
        },
    }
    report_cn_1 = {
        "report_id": "rf-cn-1",
        "run_id": "run-cn-1",
        "attempt_id": "att-cn-1",
        "company": cn_company,
        "artifact_kind": "revenue_forecast",
        "artifact_revision": "facade-test-v1",
        "input_sha256": result_cn_1["input_sha256"],
        "result_sha256": result_cn_1["result_sha256"],
        "created_at": "2026-10-24T12:01:00Z",
        "status": "validated",
        "schema_version": result_cn_1["schema_version"],
        "engine_version": result_cn_1["engine_version"],
        "information_as_of": result_cn_1["as_of_date"],
        "forecast_horizon": "2026-2027",
        "supersedes_report_id": None,
        "missing_reason": None,
        "reporting_currency": result_cn_1["currency"],
        "reporting_scale": 6,
        "forecast_artifact": catalog.artifact_ref(root / "cn_report_1.json"),
        "input_artifact": catalog.artifact_ref(root / "cn_input_1.json"),
    }

    run_cn_2 = {
        **run_cn_1,
        "run_id": "run-cn-2",
        "created_at": "2026-10-25T12:00:00Z",
        "artifact_revision": "facade-test-v2",
    }
    attempt_cn_2 = {
        "run_id": "run-cn-2",
        "attempt_id": "att-cn-2",
        "status": "succeeded",
        "started_at": "2026-10-25T12:00:00Z",
        "ended_at": "2026-10-25T12:01:00Z",
        "report_ids": ["rf-cn-2"],
        "error_code": None,
        "source_evidence": {
            "kind": "attempt_receipt_json",
            "artifact": catalog.artifact_ref(root / "cn_receipt_2.json"),
        },
    }
    report_cn_2 = {
        **report_cn_1,
        "report_id": "rf-cn-2",
        "run_id": "run-cn-2",
        "attempt_id": "att-cn-2",
        "artifact_revision": "facade-test-v2",
        "input_sha256": result_cn_2["input_sha256"],
        "result_sha256": result_cn_2["result_sha256"],
        "created_at": "2026-10-25T12:01:00Z",
        "forecast_artifact": catalog.artifact_ref(root / "cn_report_2.json"),
        "input_artifact": catalog.artifact_ref(root / "cn_input_2.json"),
    }

    run_hk_1 = {
        "run_id": "run-hk-1",
        "parent_run_id": None,
        "company": hk_company,
        "source_as_of": result_hk_1["as_of_date"],
        "created_at": "2026-10-26T12:00:00Z",
        "status": "partial",
        "scenario_set": ["low", "base", "high"],
        "reporting_currency": result_hk_1["currency"],
        "model_metadata": {},
        "artifact_revision": "facade-hk-v1",
        "source_snapshot_refs": [],
        "source_bound_identity_evidence": {
            "schema_version": "rf-source-bound-identity/1",
            "entity_id": "ENT-facade-hk",
            "source_market": "HK",
            "source_security_id": "700",
        },
    }
    attempt_hk_1 = {
        "run_id": "run-hk-1",
        "attempt_id": "att-hk-1",
        "status": "succeeded",
        "started_at": "2026-10-26T12:00:00Z",
        "ended_at": "2026-10-26T12:01:00Z",
        "report_ids": ["rf-hk-1"],
        "error_code": None,
        "source_evidence": {
            "kind": "attempt_receipt_json",
            "artifact": catalog.artifact_ref(root / "hk_receipt_1.json"),
        },
    }
    report_hk_1 = {
        "report_id": "rf-hk-1",
        "run_id": "run-hk-1",
        "attempt_id": "att-hk-1",
        "company": hk_company,
        "artifact_kind": "revenue_forecast",
        "artifact_revision": "facade-hk-v1",
        "input_sha256": result_hk_1["input_sha256"],
        "result_sha256": result_hk_1["result_sha256"],
        "created_at": "2026-10-26T12:01:00Z",
        "status": "validated",
        "schema_version": result_hk_1["schema_version"],
        "engine_version": result_hk_1["engine_version"],
        "information_as_of": result_hk_1["as_of_date"],
        "forecast_horizon": "2026-2027",
        "supersedes_report_id": None,
        "missing_reason": None,
        "reporting_currency": result_hk_1["currency"],
        "reporting_scale": 6,
        "forecast_artifact": catalog.artifact_ref(root / "hk_report_1.json"),
        "input_artifact": catalog.artifact_ref(root / "hk_input_1.json"),
    }

    catalog.add_records(
        runs=[run_cn_1, run_cn_2, run_hk_1],
        attempts=[attempt_cn_1, attempt_cn_2, attempt_hk_1],
        reports=[report_cn_1, report_cn_2, report_hk_1],
    )
    return {
        "result_cn_1": result_cn_1,
        "result_cn_2": result_cn_2,
        "result_hk_1": result_hk_1,
        "report_cn_1": report_cn_1,
        "report_cn_2": report_cn_2,
    }


def test_top_level_and_public_read_reexport_same_client_class() -> None:
    assert TopLevelReportCatalogClient is DirectReportCatalogClient
    assert rf_forecast.__all__ == ["ReportCatalogClient"]
    assert public_read.__all__ == ["ReportCatalogClient"]
    with pytest.raises(AttributeError):
        getattr(rf_forecast, "nonexistent_public_symbol")


@pytest.mark.parametrize(
    "client_cls",
    [TopLevelReportCatalogClient, DirectReportCatalogClient],
    ids=["top_level", "public_read"],
)
def test_public_surface_is_strictly_read_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client_cls: type[DirectReportCatalogClient],
) -> None:
    monkeypatch.delenv("REVENUE_REPORT_CATALOG", raising=False)
    owner_root = tmp_path / "owner"
    (owner_root / "artifacts" / "report_catalog").mkdir(parents=True)

    class_public = {name for name in dir(client_cls) if not name.startswith("_")}
    assert class_public == EXPECTED_PUBLIC_METHODS
    assert class_public.isdisjoint(FORBIDDEN_NON_READ_MEMBERS)

    client = client_cls(owner_root)
    instance_public = {name for name in dir(client) if not name.startswith("_")}
    assert instance_public == EXPECTED_PUBLIC_METHODS
    assert instance_public.isdisjoint(FORBIDDEN_NON_READ_MEMBERS)
    assert all(callable(getattr(client, name)) for name in EXPECTED_PUBLIC_METHODS)

    with pytest.raises(AttributeError):
        setattr(client, "unexpected_attr", True)


@pytest.mark.parametrize(
    "client_cls",
    [TopLevelReportCatalogClient, DirectReportCatalogClient],
    ids=["top_level", "public_read"],
)
def test_missing_or_unmanaged_owner_root_fails_closed_with_deployment_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client_cls: type[DirectReportCatalogClient],
) -> None:
    monkeypatch.delenv("REVENUE_REPORT_CATALOG", raising=False)

    absent_dir = tmp_path / "absent-owner-workspace"
    plain_file = tmp_path / "plain-owner-file.txt"
    plain_file.write_text("not a directory", encoding="utf-8")

    unmanaged_dir = tmp_path / "unmanaged-workspace"
    unmanaged_dir.mkdir()

    managed_is_file = tmp_path / "managed-is-file-workspace"
    (managed_is_file / "artifacts").mkdir(parents=True)
    (managed_is_file / "artifacts" / "report_catalog").write_text("x", encoding="utf-8")

    cases: list[tuple[Any, str, str | None]] = [
        (None, "owner_root_invalid", None),
        (12345, "owner_root_invalid", None),
        ("", "owner_root_invalid", None),
        ("   ", "owner_root_invalid", None),
        ("relative/owner/root", "owner_root_invalid", "relative/owner/root"),
        (Path("relative/owner/root"), "owner_root_invalid", "relative"),
        (f"{tmp_path}\x00secret-root", "owner_root_invalid", "secret-root"),
        (absent_dir, "owner_root_absent", "absent-owner-workspace"),
        (str(absent_dir), "owner_root_absent", "absent-owner-workspace"),
        (plain_file, "owner_root_invalid", "plain-owner-file.txt"),
        (str(plain_file), "owner_root_invalid", "plain-owner-file.txt"),
        (unmanaged_dir, "owner_root_missing", "unmanaged-workspace"),
        (str(unmanaged_dir), "owner_root_missing", "unmanaged-workspace"),
        (managed_is_file, "owner_root_missing", "managed-is-file-workspace"),
    ]

    for candidate, expected_code, secret_fragment in cases:
        with pytest.raises(DeploymentError) as exc_info:
            client_cls(candidate)
        assert exc_info.value.code == expected_code
        assert str(tmp_path) not in exc_info.value.message
        if secret_fragment is not None:
            assert secret_fragment not in exc_info.value.message
            assert secret_fragment not in str(exc_info.value)


def test_unmanaged_catalog_env_path_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_root = tmp_path / "owner"
    (owner_root / "artifacts" / "report_catalog").mkdir(parents=True)
    outside = tmp_path / "outside" / "catalog.jsonl"
    monkeypatch.setenv("REVENUE_REPORT_CATALOG", str(outside))

    with pytest.raises(CatalogError) as exc_info:
        TopLevelReportCatalogClient(owner_root)
    assert exc_info.value.code == "catalog_path_forbidden"
    assert not outside.exists()


@pytest.mark.parametrize(
    ("client_cls", "pass_as_str"),
    [
        (TopLevelReportCatalogClient, False),
        (DirectReportCatalogClient, True),
    ],
    ids=["top_level_path", "public_read_str"],
)
def test_roundtrip_all_public_read_methods_on_tmp_catalog(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client_cls: type[DirectReportCatalogClient],
    pass_as_str: bool,
) -> None:
    monkeypatch.delenv("REVENUE_REPORT_CATALOG", raising=False)
    owner_root = tmp_path / "owner workspace"
    built = _build_owner_fixture(owner_root)
    before_files = _file_inventory(owner_root)

    client = client_cls(str(owner_root) if pass_as_str else owner_root)

    # 1. list_runs by entity_id (including pagination & filters) and by natural key (market, security_id / ticker)
    as_of_date = built["result_cn_1"]["as_of_date"]
    runs_by_entity = client.list_runs(
        "ENT-facade-cn",
        analysis_subject_id="SUBJ-facade-cn",
        information_as_of=as_of_date,
    )
    assert runs_by_entity["schema_version"] == "rf-report-catalog/1"
    revision = runs_by_entity["catalog_revision"]
    assert len(revision) == 64
    assert [row["run_id"] for row in runs_by_entity["items"]] == ["run-cn-2", "run-cn-1"]
    assert runs_by_entity["page"]["total"] == 2
    assert client.list_runs("ENT-facade-cn", information_as_of="1999-01-01")["items"] == []

    first_page = client.list_runs("ENT-facade-cn", limit=1)
    assert [row["run_id"] for row in first_page["items"]] == ["run-cn-2"]
    assert first_page["page"]["next_cursor"]
    second_page = client.list_runs(
        "ENT-facade-cn",
        cursor=first_page["page"]["next_cursor"],
        limit=1,
    )
    assert [row["run_id"] for row in second_page["items"]] == ["run-cn-1"]
    assert second_page["page"]["next_cursor"] is None

    runs_by_cn_key = client.list_runs(market="CN", security_id="603259")
    assert [row["run_id"] for row in runs_by_cn_key["items"]] == ["run-cn-2", "run-cn-1"]
    assert runs_by_cn_key["catalog_revision"] == revision

    runs_by_cn_ticker = client.list_runs(market="CN", ticker="603259")
    assert [row["run_id"] for row in runs_by_cn_ticker["items"]] == ["run-cn-2", "run-cn-1"]

    runs_by_hk_key = client.list_runs(market="HK", security_id="700")
    assert [row["run_id"] for row in runs_by_hk_key["items"]] == ["run-hk-1"]
    runs_by_hk_ticker = client.list_runs(market="HK", ticker="00700")
    assert [row["run_id"] for row in runs_by_hk_ticker["items"]] == ["run-hk-1"]
    assert client.list_runs(market="CN", ticker="00700")["items"] == []

    # 2. list_reports by entity_id and natural key (including pagination & filters)
    reports_by_entity = client.list_reports(
        "ENT-facade-cn",
        analysis_subject_id="SUBJ-facade-cn",
        information_as_of=as_of_date,
    )
    assert reports_by_entity["schema_version"] == "rf-report-catalog/1"
    assert reports_by_entity["catalog_revision"] == revision
    assert [row["report_id"] for row in reports_by_entity["items"]] == ["rf-cn-2", "rf-cn-1"]
    assert reports_by_entity["resolved_latest_success_report_id"] == "rf-cn-2"
    assert client.list_reports("ENT-facade-cn", information_as_of="1999-01-01")["items"] == []

    reports_by_key = client.list_reports(market="CN", security_id="603259")
    assert [row["report_id"] for row in reports_by_key["items"]] == ["rf-cn-2", "rf-cn-1"]
    assert reports_by_key["resolved_latest_success_report_id"] == "rf-cn-2"

    reports_by_ticker = client.list_reports(market="CN", ticker="603259", limit=1)
    assert [row["report_id"] for row in reports_by_ticker["items"]] == ["rf-cn-2"]
    assert reports_by_ticker["page"]["next_cursor"]
    next_reports = client.list_reports(
        market="CN",
        ticker="603259",
        cursor=reports_by_ticker["page"]["next_cursor"],
        limit=1,
    )
    assert [row["report_id"] for row in next_reports["items"]] == ["rf-cn-1"]
    assert next_reports["page"]["next_cursor"] is None

    # 3. get_report
    report_view = client.get_report("rf-cn-1")
    assert report_view["schema_version"] == "rf-report-catalog/1"
    assert report_view["catalog_revision"] == revision
    assert report_view["view"]["report"]["report_id"] == "rf-cn-1"
    assert report_view["view"]["report"]["result_sha256"] == built["result_cn_1"]["result_sha256"]
    assert "segment:0:base:2026" in report_view["view"]["calculation_node_ids"]
    assert "consolidated:base:2026" in report_view["view"]["calculation_node_ids"]

    # 4. get_calculation
    calculation = client.get_calculation("rf-cn-1", "segment:0:base:2026")
    assert calculation["schema_version"] == "rf-report-catalog/1"
    assert calculation["catalog_revision"] == revision
    calc_body = calculation["calculation"]
    assert calc_body["report_id"] == "rf-cn-1"
    assert calc_body["node_id"] == "segment:0:base:2026"
    assert calc_body["output"]["provenance"]["artifact_id"] == "rf-cn-1"
    revenue_input = next(row for row in calc_body["inputs"] if row["name"] == "revenue")
    assert revenue_input["number"]["unit"] == "currency"
    assert revenue_input["number"]["currency"] == built["result_cn_1"]["currency"]

    # 5. get_calculation_trace
    trace_response = client.get_calculation_trace("rf-cn-1", "consolidated:base:2026")
    assert trace_response["schema_version"] == "rf-report-catalog/1"
    assert trace_response["catalog_revision"] == revision
    trace = trace_response["trace"]
    assert trace["report_id"] == "rf-cn-1"
    assert trace["node_id"] == "consolidated:base:2026"
    assert trace["result_sha256"] == built["result_cn_1"]["result_sha256"]
    assert trace["input_sha256"] == built["result_cn_1"]["input_sha256"]
    assert trace["nodes"]
    assert trace["parameters"]

    # 6. compare_reports
    comparison = client.compare_reports({
        "left_report_id": "rf-cn-1",
        "right_report_id": "rf-cn-2",
        "scenario": "base",
        "metric_ids": ["revenue"],
    })
    assert comparison["schema_version"] == COMPARISON_SCHEMA_VERSION
    assert comparison["catalog_revisions"] == {"left": revision, "right": revision}
    body = comparison["comparison"]
    assert body["left_report_id"] == "rf-cn-1"
    assert body["right_report_id"] == "rf-cn-2"
    rows = body["metrics"]
    assert len(rows) == 2
    assert all(row["comparable"] for row in rows)
    assert [
        (row["left"]["number"]["fiscal_year"], Decimal(row["delta"]["value"]))
        for row in rows
    ] == [(2026, Decimal("5")), (2027, Decimal("10"))]
    assert {row["left"]["provenance"]["artifact_id"] for row in rows} == {"rf-cn-1"}
    assert {row["right"]["provenance"]["artifact_id"] for row in rows} == {"rf-cn-2"}
    assert {row["left"]["provenance"]["run_id"] for row in rows} == {"run-cn-1"}
    assert {row["right"]["provenance"]["run_id"] for row in rows} == {"run-cn-2"}

    # Public outputs stay pathless and leave the owner workspace byte-identical.
    serialized = json.dumps(
        [
            runs_by_entity,
            runs_by_cn_key,
            reports_by_entity,
            report_view,
            calculation,
            trace_response,
            comparison,
        ],
        ensure_ascii=False,
    )
    assert str(owner_root) not in serialized
    assert "relative_path" not in serialized
    assert "original_path" not in serialized
    assert _file_inventory(owner_root) == before_files


def test_empty_managed_workspace_reads_cleanly_without_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REVENUE_REPORT_CATALOG", raising=False)
    owner_root = tmp_path / "empty-owner"
    (owner_root / "artifacts" / "report_catalog").mkdir(parents=True)

    client = TopLevelReportCatalogClient(owner_root)
    runs = client.list_runs(market="CN", security_id="603259")
    assert runs["items"] == []
    assert runs["snapshot"]["state"] == "empty"

    reports = client.list_reports("ENT-absent")
    assert reports["items"] == []
    assert reports["resolved_latest_success_report_id"] is None

    with pytest.raises(CatalogError) as missing_report:
        client.get_report("rf-missing")
    assert missing_report.value.code == "not_found"

    with pytest.raises(CompareError) as missing_compare:
        client.compare_reports({
            "left_report_id": "rf-a",
            "right_report_id": "rf-b",
            "scenario": "base",
            "metric_ids": ["revenue"],
        })
    assert missing_compare.value.code == "not_found"
    assert _file_inventory(owner_root) == {}


def test_error_boundaries_and_concurrent_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REVENUE_REPORT_CATALOG", raising=False)
    owner_root = tmp_path / "concurrent-owner"
    _build_owner_fixture(owner_root)
    before_files = _file_inventory(owner_root)

    client = TopLevelReportCatalogClient(owner_root)

    with pytest.raises(CatalogError) as selector_err:
        client.list_runs("ENT-facade-cn", market="CN")
    assert selector_err.value.code == "invalid_request"

    with pytest.raises(CompareError) as locator_err:
        client.compare_reports({
            "left_report_id": "rf-cn-1",
            "right_report_id": "rf-cn-2",
            "scenario": "base",
            "metric_ids": ["revenue"],
            "owner_root": str(owner_root),
        })
    assert locator_err.value.code == "invalid_request"

    def _worker(iteration: int) -> tuple[str, str, str, str, str, str]:
        r1 = client.list_runs(market="CN", security_id="603259")
        r2 = client.list_reports("ENT-facade-cn")
        r3 = client.get_report("rf-cn-1")
        r4 = client.get_calculation("rf-cn-1", "segment:0:base:2026")
        r5 = client.get_calculation_trace("rf-cn-1", "consolidated:base:2026")
        r6 = client.compare_reports({
            "left_report_id": "rf-cn-1",
            "right_report_id": "rf-cn-2",
            "scenario": "base",
            "metric_ids": ["revenue"],
            "request_id": f"worker-{iteration}",
        })
        return (
            r1["catalog_revision"],
            r2["resolved_latest_success_report_id"],
            r3["view"]["report"]["report_id"],
            r4["calculation"]["node_id"],
            r5["trace"]["node_id"],
            r6["schema_version"],
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(8)))

    revisions = {row[0] for row in results}
    assert len(revisions) == 1
    assert all(
        row[1:] == (
            "rf-cn-2",
            "rf-cn-1",
            "segment:0:base:2026",
            "consolidated:base:2026",
            COMPARISON_SCHEMA_VERSION,
        )
        for row in results
    )
    assert _file_inventory(owner_root) == before_files
