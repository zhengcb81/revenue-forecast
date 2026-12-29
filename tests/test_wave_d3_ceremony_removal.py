"""Wave D3 targeted tests: ceremony/cap removal with core safety rails intact."""

from __future__ import annotations

import copy
from datetime import date
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]

from rf_forecast.catalog.report_catalog import CatalogError  # noqa: E402
from rf_forecast.catalog.report_catalog_lineage import public_pathless  # noqa: E402
from rf_forecast.contracts.document import validate_document, validate_sources  # noqa: E402
from rf_forecast.contracts.evidence import (  # noqa: E402
    ForecastInputError,
    canonical_sha256,
    validate_source_capture,
)
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.revenue_publication import (  # noqa: E402
    validate_publication_attestation,
    validate_publication_receipt,
)
from rf_forecast.reporting.revenue_report import (  # noqa: E402
    render_markdown,
    validate_forecast_output,
)
from rf_forecast.sources.company_wiki_narrative_contracts import (  # noqa: E402
    NarrativeTransportError,
    validate_evidence_span_record,
    validate_narrative_response,
    validate_summary_claim_record,
)
from test_company_wiki_narrative_reader import _resign, _valid  # noqa: E402
from test_company_wiki_source_v2 import _inputs  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


def test_narrative_wire_accepts_additive_cwp_keys_on_all_subobjects() -> None:
    request, body, raw_receipt = _valid()
    bundle, receipt = json.loads(body), json.loads(raw_receipt)
    receipt["manifest"]["cwp_additive_manifest_key"] = {"v": 1}
    bundle["selection"]["cwp_additive_selection_key"] = "extra"
    bundle["summary"]["cwp_additive_summary_key"] = True
    bundle["summary"]["draft"]["cwp_additive_draft_key"] = 42
    bundle["summary"]["draft"]["claims"][0]["cwp_additive_claim_key"] = ["a"]
    bundle["summary"]["model"]["cwp_additive_model_key"] = "meta"
    bundle["cwp_additive_bundle_key"] = {"note": "allowed"}
    resigned, raw = _resign(request, bundle, receipt)
    context = validate_narrative_response(request, resigned, raw).to_dict()
    assert context["manifest"]["cwp_additive_manifest_key"] == {"v": 1}
    assert context["selection"]["cwp_additive_selection_key"] == "extra"
    assert context["summary"]["cwp_additive_summary_key"] is True
    assert context["summary"]["draft"]["cwp_additive_draft_key"] == 42


def test_narrative_wire_still_blocks_physical_paths_and_future_pit() -> None:
    request, body, raw_receipt = _valid()
    bundle, receipt = json.loads(body), json.loads(raw_receipt)
    bundle["selection"]["local_path"] = "/private/file.pdf"
    resigned, raw = _resign(request, bundle, receipt)
    with pytest.raises(NarrativeTransportError, match="physical_location_forbidden"):
        validate_narrative_response(request, resigned, raw)

    request, body, raw_receipt = _valid()
    receipt = json.loads(raw_receipt)
    receipt["manifest"]["published_date"] = "2026-09-02"
    raw = json.dumps(receipt).encode("utf-8") + b"\n"
    with pytest.raises(NarrativeTransportError, match="source_after_as_of"):
        validate_narrative_response(request, body, raw)


def test_lineage_accepts_over_micro_cap_counts_and_texts_while_detecting_cycles(tmp_path) -> None:
    from b35_lineage.fixtures import build

    # Over previous formula<=2048 and value<=160 caps
    public_pathless({"formula": "x0 + " + "1 + " * 1200 + "0", "value": "9" * 300})

    # Over previous parameters<=128 and MAX_DEPTH=32 caps
    c = build(tmp_path)
    rows = c.result["parameter_trace"]
    template = copy.deepcopy(rows[2])
    rows[2]["input_parameter_ids"] = ["chain0"]
    rows[2]["formula"] = "x0"
    for i in range(135):
        p = copy.deepcopy(template)
        p.update(
            parameter_id=f"chain{i}",
            input_parameter_ids=[f"chain{i + 1}"] if i < 134 else ["observed"],
            formula="x0",
        )
        rows.append(p)
    traced = c.get_calculation_trace(c.record["report_id"], "consolidated:base:2026")["trace"]
    assert traced["state"] == "available"
    assert len(traced["parameters"]) > 128

    # Cycle detection remains 100% intact
    rows[-1]["input_parameter_ids"] = ["chain0"]
    with pytest.raises(CatalogError) as exc:
        c.get_calculation_trace(c.record["report_id"], "consolidated:base:2026")
    assert exc.value.code == "lineage_evidence_mismatch"


def test_minimal_capture_and_null_url_local_validate_end_to_end() -> None:
    data = forecast_document()
    ref, _, _ = _inputs()
    sha = ref["content_sha256"]
    source = data["sources"][0]
    source["url"] = None
    source["accessed_date"] = "2026-07-05"  # differs from captured_date
    source["source_ref"] = ref
    source["capture"] = {
        "snapshot_sha256": sha,
        "captured_date": "2026-07-01",
    }
    for claim in data["evidence_claims"]:
        if claim["source_id"] == source["source_id"]:
            claim["content_sha256"] = sha
            claim.pop("capture_receipt_sha256", None)

    validate_document(data)
    result = run_forecast(
        data,
        include_publication_receipt=False,
        include_workflow_receipt=False,
    )
    validate_forecast_output(result)
    assert "# " in render_markdown(result)
    assert "publication_receipt" not in result
    assert "workflow_compliance_receipt" not in result
    assert result["input_sha256"] == canonical_sha256(result["input_document"])

    # Future published_date is still rejected on minimal capture
    future_source = copy.deepcopy(source)
    future_source["published_date"] = "2026-07-13"
    with pytest.raises(ForecastInputError, match="future information leak|source_publication_after_asof"):
        validate_sources({"sources": [future_source]}, date(2026, 7, 12), require_capture=True)

    # Mismatched snapshot_sha256 vs source_ref is still rejected
    bad_source = copy.deepcopy(source)
    bad_source["capture"]["snapshot_sha256"] = "f" * 64
    with pytest.raises(ForecastInputError, match="snapshot_sha256"):
        validate_sources({"sources": [bad_source]}, date(2026, 7, 12), require_capture=True)


def test_optional_receipts_and_attestation_are_non_blocking_but_hashes_stay_bound() -> None:
    result = run_forecast(
        forecast_document(),
        include_publication_receipt=False,
        include_workflow_receipt=False,
    )
    validate_publication_receipt(result)
    validate_publication_attestation(result, {"attestation_status": "unattested"})
    with pytest.raises(ForecastInputError, match="attestation_missing_record"):
        validate_publication_attestation(result, {"attestation_status": "host_signed"})
    validate_forecast_output(result)

    # Tampering with result_sha256 still fails
    bad = copy.deepcopy(result)
    bad["consolidated_forecast"]["base"]["terminal_revenue"] += 1.0
    with pytest.raises(ForecastInputError):
        validate_forecast_output(bad)

    # Minimal capture validates directly through validate_source_capture
    minimal = {
        "source_id": "local_doc",
        "source_type": "exchange_filing",
        "title": "Annual Report",
        "publisher": "Issuer",
        "url": None,
        "published_date": "2026-03-01",
        "accessed_date": "2026-07-10",
        "page_or_section": "Note 1",
        "capture": {"snapshot_sha256": "a" * 64, "captured_date": "2026-07-01"},
    }
    checked = validate_source_capture(minimal, date(2026, 7, 12))
    assert checked["snapshot_sha256"] == "a" * 64


def test_lineage_iterative_1100_deep_acyclic_and_cyclic_never_hits_recursion_error(tmp_path) -> None:
    from b35_lineage.fixtures import build

    # 1,100-level nested dict/list in public_pathless
    nested: dict = {"leaf": "ok"}
    for _ in range(1100):
        nested = {"child": [nested]}
    public_pathless(nested)

    leaked: dict = {"path": "/etc/passwd"}
    for _ in range(1100):
        leaked = {"child": leaked}
    with pytest.raises(CatalogError) as leak_exc:
        public_pathless(leaked)
    assert leak_exc.value.code == "path_leak"

    # 1,100-node deep acyclic parameter dependency chain
    c = build(tmp_path)
    rows = c.result["parameter_trace"]
    template = copy.deepcopy(rows[2])
    rows[2]["input_parameter_ids"] = ["deep0"]
    rows[2]["formula"] = "x0"
    for i in range(1100):
        p = copy.deepcopy(template)
        p.update(
            parameter_id=f"deep{i}",
            input_parameter_ids=[f"deep{i + 1}"] if i < 1099 else ["observed"],
            formula="x0",
        )
        rows.append(p)
    traced = c.get_calculation_trace(c.record["report_id"], "consolidated:base:2026")["trace"]
    assert traced["state"] == "available"
    assert len(traced["parameters"]) >= 1100

    # 1,100-node deep cyclic parameter dependency chain raises CatalogError, never RecursionError
    rows[-1]["input_parameter_ids"] = ["deep0"]
    with pytest.raises(CatalogError) as cycle_exc:
        c.get_calculation_trace(c.record["report_id"], "consolidated:base:2026")
    assert cycle_exc.value.code == "lineage_evidence_mismatch"


def test_receipt_free_draft_rejected_by_formal_validator_and_rendered_as_draft() -> None:
    draft = run_forecast(
        forecast_document(),
        mode="draft",
        include_publication_receipt=False,
        include_workflow_receipt=False,
    )
    assert "publication_receipt" not in draft
    assert "draft_limitations" in draft

    # Formal validation MUST reject any artifact carrying draft_limitations
    with pytest.raises(ForecastInputError, match="draft_limitations"):
        validate_forecast_output(draft)

    # render_markdown detects draft mode via draft_limitations and emits draft banner cleanly
    rendered = render_markdown(draft)
    assert "预测草稿，仅供研究，未正式发布。" in rendered


def test_public_narrative_validators_block_paths_and_tolerate_additive_coords_and_constraints() -> None:
    request, body, raw_receipt = _valid()
    bundle, receipt = json.loads(body), json.loads(raw_receipt)

    # P1-4: physical path keys rejected directly by public span/claim validators
    bad_span = copy.deepcopy(bundle["evidence_spans"][0])
    bad_span["local_path"] = "/private/filing.pdf"
    with pytest.raises(NarrativeTransportError, match="physical_location_forbidden"):
        validate_evidence_span_record(bad_span)

    nested_bad_span = copy.deepcopy(bundle["evidence_spans"][0])
    nested_bad_span["structured_value"]["root_path"] = "C:\\secret"
    with pytest.raises(NarrativeTransportError, match="physical_location_forbidden"):
        validate_evidence_span_record(nested_bad_span)

    bad_claim = copy.deepcopy(bundle["summary"]["draft"]["claims"][0])
    bad_claim["local_path"] = "/private/claim.json"
    with pytest.raises(NarrativeTransportError, match="physical_location_forbidden"):
        validate_summary_claim_record(bad_claim, bundle["evidence_spans"])

    # P2: additive keys on coordinates and expected_source do not crash or falsely reject
    bundle["evidence_spans"][0]["coordinates"]["section_label"] = "MD&A"
    request["expected_source"]["additive_filter_tag"] = "q2-check"
    resigned, raw = _resign(request, bundle, receipt)
    context = validate_narrative_response(request, resigned, raw).to_dict()
    assert context["evidence_spans"][0]["coordinates"]["section_label"] == "MD&A"


def test_input_builders_accept_minimal_two_key_capture_and_still_reject_tampered_receipt() -> None:
    from rf_forecast.engine.research.input_evidence import bind_parameter_evidence
    from rf_forecast.engine.research.input_targets import build_management_target

    minimal_capture = {
        "captured_date": "2026-07-01",
        "snapshot_sha256": "a" * 64,
    }
    minimal_source = {
        "source_id": "filing",
        "capture": dict(minimal_capture),
    }
    parameter = {
        "parameter_id": "p_minimal",
        "kind": "analyst_assumption",
        "value": 0.1,
        "unit": "ratio",
        "period": "FY2026",
        "definition": "minimal capture test parameter",
        "dimension": "ratio",
        "scenario": "base",
        "rationale": "Minimal capture binding check",
        "source_ids": [],
        "claim_ids": [],
    }
    bound = bind_parameter_evidence(
        parameter,
        evidence_bindings=[
            {
                "role": "mechanism_direction",
                "locator": "MD&A p.12",
                "excerpt": "Management noted expanding enterprise volume.",
            }
        ],
        source=minimal_source,
        verified_by="tester",
        verified_date="2026-07-01",
    )
    assert bound["claims"][0]["content_sha256"] == "a" * 64
    assert "capture_receipt_sha256" not in bound["claims"][0]

    # Tampered receipt_sha256 when present is still rejected.
    tampered_source = {
        "source_id": "filing",
        "capture": {**minimal_capture, "receipt_sha256": "f" * 64},
    }
    with pytest.raises(ForecastInputError, match="capture receipt hash mismatch"):
        bind_parameter_evidence(
            parameter,
            evidence_bindings=[
                {
                    "role": "mechanism_direction",
                    "locator": "MD&A p.12",
                    "excerpt": "Management noted expanding enterprise volume.",
                }
            ],
            source=tampered_source,
            verified_by="tester",
            verified_date="2026-07-01",
        )

    # build_management_target accepts minimal 2-key capture without KeyError.
    built = build_management_target(
        "Management expects Q2 revenue of USD 40 million.",
        target_id="t_minimal_capture",
        metric_name="revenue",
        metric_definition="recognized revenue",
        source_id="filing",
        locator="Release p.2",
        excerpt="Management expects Q2 revenue of USD 40 million.",
        verified_by="tester",
        verified_date="2026-07-01",
        raw_unit="USD million",
        raw_currency="USD",
        raw_scale="million",
        period_label="Q2 FY2026",
        measurement_basis="quarterly_period",
        target_quarter="Q2",
        rationale="Quarterly disclosure preserved verbatim.",
        measurement_rationale="Single-quarter statement.",
        perimeter_notes="Consolidated recognized revenue.",
        raw_value=40.0,
        source_capture=minimal_capture,
    )
    assert built["claims"][0]["content_sha256"] == "a" * 64
    assert "capture_receipt_sha256" not in built["claims"][0]


def test_catalog_source_ref_and_helper_readers_allow_additive_keys_and_no_micro_caps(tmp_path: Path) -> None:
    from rf_forecast.catalog.report_catalog_calculations import source_references
    from rf_forecast.catalog.report_catalog_rf_job_import import _source_ref

    digest = "b" * 64
    additive_ref = {
        "schema_version": "2.0",
        "document_id": f"urn:company-wiki:document:sha256:{digest}",
        "source_id": f"urn:company-wiki:source:sha256:{digest}",
        "content_sha256": digest,
        "byte_size": 1024,
        "mime_type": "application/pdf",
        "cwp_additive_tag": "issuer-primary",
    }
    checked = _source_ref(additive_ref)
    assert checked["cwp_additive_tag"] == "issuer-primary"

    projected = source_references(
        {"sources": [{"company_wiki_trace": {"source_ref": additive_ref}}]}
    )
    assert len(projected) == 1
    assert projected[0]["content_sha256"] == digest

    # Physical path keys and physical locator strings in SourceRef are still rejected.
    leaked_ref = {**additive_ref, "local_path": "forbidden-location"}
    with pytest.raises(CatalogError) as exc:
        _source_ref(leaked_ref)
    assert exc.value.code == "path_leak"

    leaked_value_ref = {**additive_ref, "cwp_additive_tag": str(tmp_path / "secret.pdf")}
    with pytest.raises(CatalogError) as exc_val:
        _source_ref(leaked_value_ref)
    assert exc_val.value.code == "path_leak"
