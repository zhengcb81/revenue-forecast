"""Regression tests for Batch 1 (over-gating cleanup) and Batch 2 (SQLite read index)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from rf_forecast.catalog import report_catalog as rc_mod  # noqa: E402
from rf_forecast.catalog.report_catalog import ReportCatalog  # noqa: E402
from rf_forecast.catalog.report_catalog_artifacts import CatalogArtifactStore  # noqa: E402
from rf_forecast.catalog.report_catalog_compare import compare_reports  # noqa: E402
from rf_forecast.catalog.report_catalog_journal import CatalogJournal  # noqa: E402
from rf_forecast.cli import report_catalog_cli as catalog_cli  # noqa: E402
from rf_forecast.contracts.evidence import ForecastInputError, canonical_sha256  # noqa: E402
from rf_forecast.contracts.schema_compatibility import SCHEMA_EMIT_ENGINES, validating_engine_allowed  # noqa: E402
from rf_forecast.reporting import revenue_publication as pub_mod  # noqa: E402
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.forecast_output_envelope import validate_output_envelope  # noqa: E402
from rf_forecast.reporting.forecast_output_validation import validate_forecast_output  # noqa: E402
from rf_forecast.reporting.revenue_publication import (  # noqa: E402
    VerificationContext,
    build_draft_receipt,
    build_publication_receipt,
    expected_publication_gates,
    validate_publication_receipt,
)
from rf_forecast.sources import company_wiki_source_reader_v2 as reader_v2  # noqa: E402
from rf_forecast.sources.filing_fetch_client import _ClientError, load_filing_fetch_root  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402
from test_report_catalog import _fixture  # noqa: E402


# ---------------------------------------------------------------------------
# Batch 1.1: ENGINE_VERSION read-time historical compatibility
# ---------------------------------------------------------------------------


def test_historical_published_artifact_remains_valid_after_engine_version_bump(monkeypatch):
    """Bumping ENGINE_VERSION must not break reading historical 4.3.0 / 4.2.1 artifacts."""
    result = run_forecast(forecast_document())
    assert result["engine_version"] == "4.3.0"
    assert result["publication_receipt"]["engine_version"] == "4.3.0"
    assert result["publication_receipt"]["validator_version"] == "4.3.0"

    # Simulate a future release bumping ENGINE_VERSION to 4.4.0.
    monkeypatch.setattr(pub_mod, "ENGINE_VERSION", "4.4.0")
    validate_publication_receipt(result)
    validate_forecast_output(result)

    # Mint-time strict check still requires == ENGINE_VERSION.
    with pytest.raises(ForecastInputError, match="engine_version mismatch"):
        validate_publication_receipt(result, require_current_engine=True)


def test_historical_4_2_1_receipt_validates_on_read_and_unknown_engine_fails():
    result = run_forecast(forecast_document())
    historical = copy.deepcopy(result)
    historical["engine_version"] = "4.2.1"
    gates = expected_publication_gates(historical)
    ctx = VerificationContext(historical["input_sha256"], gates, "4.2.1")
    receipt = build_publication_receipt(historical, ctx, attestation_status="unattested")
    receipt["engine_version"] = "4.2.1"
    receipt["receipt_sha256"] = canonical_sha256(
        {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    )
    historical["publication_receipt"] = receipt
    historical["result_sha256"] = canonical_sha256(
        {k: v for k, v in historical.items() if k != "result_sha256"}
    )
    validate_publication_receipt(historical)

    # Unknown engine fails closed on read.
    bad = copy.deepcopy(historical)
    bad["engine_version"] = "9.9.9"
    bad["publication_receipt"]["engine_version"] = "9.9.9"
    bad["publication_receipt"]["receipt_sha256"] = canonical_sha256(
        {k: v for k, v in bad["publication_receipt"].items() if k != "receipt_sha256"}
    )
    with pytest.raises(ForecastInputError, match="engine_version mismatch"):
        validate_publication_receipt(bad)


def test_schema_emit_engines_pins_4_3_0_literally_for_modern_schemas():
    for schema in ("3.7", "3.8", "3.9", "3.10"):
        assert "4.3.0" in SCHEMA_EMIT_ENGINES[schema]
        assert validating_engine_allowed(schema, "4.3.0", "output")


def test_historical_draft_receipt_survives_engine_bump(monkeypatch):
    draft = run_forecast(forecast_document(), mode="draft")
    monkeypatch.setattr(pub_mod, "ENGINE_VERSION", "4.4.0")
    assert build_draft_receipt(draft, engine_version="4.3.0", validator_version="4.3.0") == draft["publication_receipt"]
    from rf_forecast.reporting.forecast_output_validation import validate_draft_forecast

    validate_draft_forecast(draft, draft["input_document"])


# ---------------------------------------------------------------------------
# Batch 1.3a: Canonical entity_id binding vs display_name string equality
# ---------------------------------------------------------------------------


def test_report_catalog_binds_by_canonical_entity_id_across_display_name_variants(tmp_path):
    catalog, _, result, run, attempt, report = _fixture(tmp_path)
    # Report artifact carries short name "Test Co"; canonical entity display_name is full legal name.
    assert result["company_name"] == "Test Co"
    canonical_company = {
        **run["company"],
        "entity_id": "ENT_2a41e04d-8679-4be5-9e30-3aaf89bdd00e",
        "listing_id": "LST_f26e4cea-69f3-4525-885f-c13885c731f8",
        "analysis_subject_id": None,
        "display_name": "无锡药明康德新药开发股份有限公司",
    }
    run["company"] = canonical_company
    report["company"] = canonical_company
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    view = catalog.get_report(report["report_id"])["view"]
    assert view["report"]["company"]["entity_id"] == canonical_company["entity_id"]
    assert view["report"]["company"]["display_name"] == "无锡药明康德新药开发股份有限公司"


# ---------------------------------------------------------------------------
# Batch 1.3d: Additive forward-compatibility (reader v2 + filing-fetch config)
# ---------------------------------------------------------------------------


def test_source_reader_v2_accepts_additive_source_ref_fields_and_rejects_missing():
    valid = {
        "schema_version": "2.0",
        "document_id": "urn:company-wiki:document:sha256:" + "a" * 64,
        "source_id": "urn:company-wiki:source:sha256:" + "a" * 64,
        "content_sha256": "a" * 64,
        "byte_size": 128,
        "mime_type": "application/pdf",
        "cwp_future_extension": "v2.3-additive",
    }
    reader_v2._validate_ref(valid)
    missing = {k: v for k, v in valid.items() if k != "mime_type"}
    with pytest.raises(reader_v2.SourceVersionTransportError, match="missing required fields"):
        reader_v2._validate_ref(missing)


def test_filing_fetch_config_accepts_additive_metadata_while_blocking_allowlist(tmp_path):
    ff_root = tmp_path / "ff"
    (ff_root / "scripts").mkdir(parents=True)
    (ff_root / "scripts" / "fetch_filing.py").write_text("# stub\n", encoding="utf-8")

    additive_cfg = tmp_path / "additive.json"
    additive_cfg.write_text(
        json.dumps({
            "schema_version": "1.0",
            "filing_fetch_root": str(ff_root),
            "description": "operator note",
        }),
        encoding="utf-8",
    )
    assert load_filing_fetch_root(config_path=additive_cfg) == ff_root.resolve()

    smuggled_cfg = tmp_path / "smuggled.json"
    smuggled_cfg.write_text(
        json.dumps({
            "schema_version": "1.0",
            "filing_fetch_root": str(ff_root),
            "allowed_handle_roots": ["/etc"],
        }),
        encoding="utf-8",
    )
    with pytest.raises(_ClientError) as err:
        load_filing_fetch_root(config_path=smuggled_cfg)
    assert err.value.error_code == "config_error"


# ---------------------------------------------------------------------------
# Batch 1.3e: Scoped PROHIBITED_OUTPUT_KEYS
# ---------------------------------------------------------------------------


def test_prohibited_output_keys_scoped_to_top_level_and_forecast_sections():
    result = run_forecast(forecast_document())

    # Nested metadata inside sources is NOT rejected by deep recursive walk.
    with_meta = copy.deepcopy(result)
    with_meta["sources"][0]["source_metadata"] = {"profit": 123, "pe": 15.0}
    validate_output_envelope(with_meta, None)

    # Top-level prohibited key IS rejected.
    top_bad = copy.deepcopy(result)
    top_bad["valuation"] = {"multiple": 10}
    with pytest.raises(ForecastInputError, match="prohibited non-revenue output key"):
        validate_output_envelope(top_bad, None)

    # Direct key on a top-level forecast section IS rejected.
    sec_bad = copy.deepcopy(result)
    sec_bad["consolidated_forecast"]["profit"] = 42.0
    with pytest.raises(ForecastInputError, match="prohibited non-revenue output key"):
        validate_output_envelope(sec_bad, None)

    seg_bad = copy.deepcopy(result)
    seg_bad["segments"][0]["gross_margin"] = 0.55
    with pytest.raises(ForecastInputError, match="prohibited non-revenue output key"):
        validate_output_envelope(seg_bad, None)


# ---------------------------------------------------------------------------
# Batch 2: SQLite WAL read index sync, invalidation, fallback, & skip recompute
# ---------------------------------------------------------------------------


def test_sqlite_read_index_syncs_on_write_and_reads_skip_jsonl_replay_and_recompute(
    tmp_path, monkeypatch,
):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    run["company"]["listing_id"] = "LST-idx"
    run["company"]["analysis_subject_id"] = None
    second = {**report, "report_id": "rf-two", "created_at": "2026-10-24T12:02:00Z"}
    attempt["report_ids"] = ["rf-one", "rf-two"]
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report, second])

    # Index file exists beside catalog.jsonl with zero stray WAL/SHM sidecars.
    assert catalog.index_file.is_file()
    assert not catalog.index_file.with_name(catalog.index_file.name + "-wal").exists()
    assert not catalog.index_file.with_name(catalog.index_file.name + "-shm").exists()

    # Open a brand-new ReportCatalog instance (cold in-memory cache, warm SQLite index).
    reader = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")

    def forbid_jsonl_replay(*_args, **_kwargs):
        raise AssertionError("read path unexpectedly replayed catalog.jsonl")

    def forbid_recompute(*_args, **_kwargs):
        raise AssertionError("read path unexpectedly re-ran validate_published_forecast")

    monkeypatch.setattr(CatalogJournal, "registered_entries", forbid_jsonl_replay)
    monkeypatch.setattr(rc_mod, "validate_published_forecast", forbid_recompute)

    # list_reports should also NOT hash forecast_artifact files before pagination.
    read_bytes_calls = 0
    orig_read_bytes = CatalogArtifactStore.read_bytes

    def counting_read_bytes(self, ref):
        nonlocal read_bytes_calls
        read_bytes_calls += 1
        return orig_read_bytes(self, ref)

    monkeypatch.setattr(CatalogArtifactStore, "read_bytes", counting_read_bytes)
    listed = reader.list_reports("ENT-test", limit=1)
    assert len(listed["items"]) == 1
    assert listed["page"]["total"] == 2
    assert read_bytes_calls == 0

    # All exact read paths work without replaying JSONL or recomputing forecast.
    assert reader.get_run("run-1")["run"]["run_id"] == "run-1"
    assert reader.get_attempt("run-1", "attempt-ok")["attempt"]["attempt_id"] == "attempt-ok"
    assert reader.list_runs("ENT-test")["page"]["total"] == 1
    assert reader.get_report("rf-one")["view"]["report"]["report_id"] == "rf-one"
    assert reader.get_model("rf-one")["state"] == "available"
    assert reader.get_calculation("rf-one", "consolidated:base:2026")["calculation"]["report_id"] == "rf-one"
    assert reader.get_calculation_trace("rf-one", "consolidated:base:2026")["trace"]["report_id"] == "rf-one"
    cmp_out = compare_reports(
        {"left_report_id": "rf-one", "right_report_id": "rf-two",
         "scenario": "base", "metric_ids": ["revenue"]},
        catalog=reader,
    )
    assert all(row["comparable"] for row in cmp_out["comparison"]["metrics"])


def test_sqlite_read_index_invalidates_on_jsonl_change_and_heals_corruption(tmp_path):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    assert catalog.index_file.is_file()

    # Corrupt index with random garbage -> reader heals cleanly from catalog.jsonl.
    catalog.index_file.write_bytes(b"corrupted-not-sqlite-bytes")
    healed = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    assert healed.get_report("rf-one")["view"]["report"]["report_id"] == "rf-one"
    assert healed.index_file.read_bytes().startswith(b"SQLite format 3\x00")

    # External append to catalog.jsonl invalidates index automatically.
    run2 = {**run, "run_id": "run-external", "created_at": "2026-10-25T12:00:00Z"}
    catalog.add_records(runs=[run2])
    assert healed.get_run("run-external")["run"]["run_id"] == "run-external"


def test_sqlite_read_index_gracefully_falls_back_when_directory_unwritable(tmp_path, monkeypatch):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])
    catalog.index_file.unlink()

    # Simulate read-only directory where _write_sqlite_index cannot write.
    monkeypatch.setattr(CatalogJournal, "_write_sqlite_index", lambda self, *a, **kw: False)
    ro_catalog = ReportCatalog(root=tmp_path, catalog_file=tmp_path / "catalog.jsonl")
    assert ro_catalog.list_reports("ENT-test")["page"]["total"] == 1
    assert ro_catalog.get_report("rf-one")["view"]["report"]["report_id"] == "rf-one"
    assert not catalog.index_file.exists()


def test_explicit_verify_path_runs_full_hash_chain_and_strong_validation(tmp_path, monkeypatch, capsys):
    catalog, _, _, run, attempt, report = _fixture(tmp_path)
    catalog.add_records(runs=[run], attempts=[attempt], reports=[report])

    recompute_calls = 0
    orig_validate = rc_mod.validate_published_forecast

    def counting_validate(result, source_input):
        nonlocal recompute_calls
        recompute_calls += 1
        return orig_validate(result, source_input)

    monkeypatch.setattr(rc_mod, "validate_published_forecast", counting_validate)
    summary = catalog.verify()
    assert summary["status"] == "verified"
    assert summary["verified_reports"] == 1
    assert recompute_calls == 1

    # Also test CLI `verify` command against an owner workspace.
    owner = tmp_path / "owner_cli"
    owner_cat = ReportCatalog(root=owner)
    _, _, _, run2, attempt2, report2 = _fixture(owner)
    owner_cat.add_records(runs=[run2], attempts=[attempt2], reports=[report2])
    assert catalog_cli.main(["--owner-root", str(owner), "verify"]) == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["status"] == "verified"
    assert cli_out["verified_reports"] == 1

    # Tampering input.json is caught by explicit verify().
    (owner / "input.json").write_text("{}", encoding="utf-8")
    assert catalog_cli.main(["--owner-root", str(owner), "verify", "--report-id", "rf-one"]) == 2
    err = json.loads(capsys.readouterr().err)
    assert err["error"]["code"] == "artifact_sha_mismatch"
