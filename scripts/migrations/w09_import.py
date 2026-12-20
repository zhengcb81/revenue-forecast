"""W09 migration: explicitly register the fixed, frozen W09 main/stress package.

This is a one-off historical migration, not part of the core report catalog.
The core catalog keeps a thin compatibility re-export of ``import_w09`` for
existing CLI/tests; all W09-specific logic lives here.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Callable

from rf_forecast.catalog.forecast_admission import (
    AdmissionBundle,
    PreparedAdapter,
    admit_forecast_run,
)
from rf_forecast.catalog.report_catalog_artifacts import (
    artifact_sha256,
    bounded_artifact_bytes,
)
from rf_forecast.catalog.report_catalog_common import (
    SCHEMA_VERSION,
    clean_id,
    require as _require,
)
from rf_forecast.catalog.report_catalog_evidence_validation import (
    frozen_reporting_scale,
    read_retained_registry,
)
from rf_forecast.catalog.report_catalog_source_alias import w09_primary_source_refs
from rf_forecast.contracts.evidence import canonical_sha256

if TYPE_CHECKING:
    from rf_forecast.catalog.report_catalog import ReportCatalog

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _source_alias_stable_facts(value: Any) -> dict:
    """Keep every authority fact; only the two observation-time fields vary."""
    _require(isinstance(value, dict) and
             isinstance(value.get("issuer_proof_receipt_sha256"), str) and
             bool(HEX64.fullmatch(value["issuer_proof_receipt_sha256"])),
             "w09_import_conflict", "stored source identity proof is incompatible")
    query = value.get("issuer_proof_query")
    _require(isinstance(query, dict) and set(query) == {"entity_id", "listing_id", "as_of"}
             and isinstance(query.get("as_of"), str) and bool(query["as_of"]),
             "w09_import_conflict", "stored source identity query is incompatible")
    result = {key: child for key, child in value.items() if key != "issuer_proof_receipt_sha256"}
    result["issuer_proof_query"] = {key: child for key, child in query.items() if key != "as_of"}
    return result


def _w09_registered_replay(catalog: ReportCatalog, run: dict, attempts: list[dict],
                          reports: list[dict], *, fresh_proof: dict | None,
                          verify_current: Callable[[], None]) -> dict | None:
    """Return the first exact immutable admission after fresh owner verification.

    Stored proof is lineage, never the current authority. The operation must
    validate the owner again before reusing the first observation's bytes.
    """
    if not catalog.file.exists():
        return None
    observed = bounded_artifact_bytes(catalog.file)
    matches = [line for line in catalog.registered_entries()
               if any(item.get("run_id") == run["run_id"] for item in line["runs"])]
    if not matches:
        return None
    _require(len(matches) == 1 and len(matches[0]["runs"]) == 1,
             "w09_import_conflict", "W09 run does not have one immutable original admission")
    line = matches[0]
    stored = line["runs"][0]
    if fresh_proof is not None:
        original_proof = stored.get("source_bound_identity_evidence")
        _require(_source_alias_stable_facts(original_proof) == _source_alias_stable_facts(fresh_proof),
                 "w09_import_conflict", "current source identity authority differs from the first W09 admission")
        run["source_bound_identity_evidence"] = original_proof
    _require(line["runs"] == [run] and line["attempts"] == attempts and line["reports"] == reports,
             "w09_import_conflict", "W09 immutable IDs bind different admission content or company scope")
    for attempt in attempts:
        catalog.verify_attempt_evidence(attempt)
    for report in reports:
        catalog.verify_report_evidence(report)
    verify_current()
    _require(bounded_artifact_bytes(catalog.file) == observed, "catalog_busy",
             "catalog changed while verifying W09 replay")
    return {"schema_version": SCHEMA_VERSION, "catalog_revision": line["line_sha256"],
            "registered": {"runs": [run["run_id"]],
                           "attempts": [a["attempt_id"] for a in attempts],
                           "reports": [r["report_id"] for r in reports]}}


def import_w09(catalog: ReportCatalog, *, entity_id: str, analysis_subject_id: str | None,
               identity_evidence: dict[str, Any], listing_id: str | None = None,
               identity_resolver: Callable[[str], dict[str, Any]] | None = None,
               source_alias_resolver: Callable[..., dict[str, Any]] | None = None) -> dict:
    """Explicitly register the fixed, already-frozen W09 main/stress package.

    ``entity_id`` must come from the StockWiki identity owner.  This function
    requires a trusted owner-installed resolver to obtain the public StockWiki
    response; caller JSON alone never proves identity. It then checks W09's
    registry, recorder and frozen bytes before append. It does not run research.
    """
    # An owner-installed resolver must perform the public StockWiki lookup.
    # The CLI deliberately installs none until that public seam is available.
    # Caller-provided JSON and its self-claimed hash cannot establish authority.
    _require(callable(identity_resolver), "identity_resolver_unavailable",
             "W09 import requires an owner-installed public StockWiki identity resolver")
    clean_id(entity_id, "entity_id")
    assert identity_resolver is not None
    resolved_identity = identity_resolver(entity_id)
    _require(isinstance(resolved_identity, dict) and resolved_identity == identity_evidence,
             "identity_unverified", "identity evidence differs from the public StockWiki resolution")
    if analysis_subject_id is not None:
        clean_id(analysis_subject_id, "analysis_subject_id")
    _require(isinstance(identity_evidence, dict) and
             identity_evidence.get("authority") == "stockwiki" and
             identity_evidence.get("entity_id") == entity_id and
             identity_evidence.get("resolution_status") == "resolved" and
             isinstance(identity_evidence.get("source_revision"), str) and
             bool(identity_evidence["source_revision"]) and
             isinstance(identity_evidence.get("lookup_receipt_sha256"), str) and
             bool(HEX64.fullmatch(identity_evidence["lookup_receipt_sha256"])),
             "identity_unverified", "W09 import requires an explicit StockWiki identity receipt")
    package = catalog.root / "delivery" / "w09"
    run_path = package / "recorder" / "w09-rf-research-20261023" / "run.json"
    native_path = package / "recorder" / "native-calls.jsonl"
    registry_path = package / "registry" / "publications.jsonl"
    run_receipt = json.loads(bounded_artifact_bytes(run_path))
    native_calls = [json.loads(line) for line in bounded_artifact_bytes(native_path).decode("utf-8").splitlines()]
    registry = read_retained_registry(registry_path)
    _require(run_receipt.get("schema_version") == "1.0" and
             run_receipt.get("run_id") == "w09-rf-research-20261023",
             "w09_receipt_invalid", "W09 run receipt is incompatible")
    source_alias_needed = identity_evidence.get("display_name") != run_receipt.get("company_query")
    _require(not source_alias_needed or callable(source_alias_resolver),
             "identity_unverified", "identity receipt company name differs from W09")
    company = {"entity_id": entity_id, "listing_id": listing_id,
               "analysis_subject_id": analysis_subject_id, "resolution_status": "resolved",
               "display_name": run_receipt["company_query"]}
    run = {"run_id": run_receipt["run_id"], "parent_run_id": None, "company": company,
           "source_as_of": run_receipt["as_of_date"], "created_at": run_receipt["created_at"],
           "status": "succeeded", "scenario_set": ["low", "base", "high"],
           "reporting_currency": "CNY", "model_metadata": {"engine_version": "4.3.0",
           "research_package": "W09-RF-RESEARCH"}, "artifact_revision": "W09-RF-RESEARCH",
           "source_snapshot_refs": [], "source_evidence": catalog.artifact_ref(run_path)}
    run["identity_evidence"] = identity_evidence
    attempts: list[dict] = []
    reports: list[dict] = []
    for variant in ("main", "stress"):
        forecast_path = package / "forecast" / f"{variant}-forecast.json"
        input_path = package / "forecast" / f"{variant}-input.json"
        markdown_path = package / "forecast" / f"{variant}-forecast.md"
        snapshot_path = package / "snapshots" / f"{variant}-v1.json"
        result = json.loads(bounded_artifact_bytes(forecast_path))
        snapshot = json.loads(bounded_artifact_bytes(snapshot_path))
        _require(result.get("company_name") == company["display_name"] and
                 result.get("as_of_date") == run["source_as_of"],
                 "w09_receipt_invalid", "W09 forecast identity mismatch")
        forecast_publications = [entry for entry in registry if entry.get("artifact_type") == "forecast"
                                 and entry.get("input_sha256") == result.get("input_sha256") and
                                 entry.get("result_sha256") == result.get("result_sha256") and
                                 entry.get("validation_status") == "validated"]
        snapshot_publications = [entry for entry in registry if entry.get("artifact_type") == "snapshot"
                                 and entry.get("artifact_id") == snapshot.get("snapshot_id") and
                                 entry.get("input_sha256") == result.get("input_sha256") and
                                 entry.get("result_sha256") == snapshot.get("forecast_result_sha256")]
        _require(bool(forecast_publications) and bool(snapshot_publications),
                 "w09_publication_missing", "W09 private registry lacks a matching formal publication")
        calls = [call for call in native_calls if call.get("request_id") == f"w09-{variant}-compute"]
        _require(len(calls) == 1, "w09_receipt_invalid", "W09 compute capture is not unique")
        capture = calls[0]["capture"]
        _require(calls[0].get("capture_exit") == 0 and capture.get("exit_code") == 0 and
                 not capture.get("timed_out"), "w09_receipt_invalid", "W09 compute capture failed")
        attempt_id = capture["capture_id"]
        bytes_sha = catalog.artifact_ref(forecast_path)["bytes_sha256"]
        report_id = "rf-" + canonical_sha256({"input_sha256": result["input_sha256"],
                                               "result_sha256": result["result_sha256"],
                                               "bytes_sha256": bytes_sha})
        attempt = {"run_id": run["run_id"], "attempt_id": attempt_id, "status": "succeeded",
                   "started_at": capture.get("runtime_observation", {}).get("observed_at"),
                   "ended_at": forecast_publications[-1]["registered_at"],
                   "report_ids": [report_id], "error_code": None,
                   "source_evidence": {"kind": "native_calls_jsonl", "artifact": catalog.artifact_ref(native_path),
                                       "capture_id": attempt_id}}
        years = result["forecast_years"]
        report = {"report_id": report_id, "run_id": run["run_id"], "attempt_id": attempt_id,
                  "company": company, "artifact_kind": "revenue_forecast",
                  "artifact_revision": result["forecast_version"],
                  "input_sha256": result["input_sha256"], "result_sha256": result["result_sha256"],
                  "created_at": forecast_publications[-1]["registered_at"], "status": "validated",
                  "schema_version": result["schema_version"], "engine_version": result["engine_version"],
                  "information_as_of": result["as_of_date"],
                  "forecast_horizon": f"{min(years)}-{max(years)}", "supersedes_report_id": None,
                  "missing_reason": None, "reporting_currency": result["currency"],
                  "reporting_scale": frozen_reporting_scale(result),
                  "forecast_artifact": catalog.artifact_ref(forecast_path),
                  "input_artifact": catalog.artifact_ref(input_path),
                  "markdown_artifact": catalog.artifact_ref(markdown_path),
                  "snapshot_artifact": catalog.artifact_ref(snapshot_path),
                  "snapshot_id": snapshot["snapshot_id"]}
        attempts.append(attempt)
        reports.append(report)
    if source_alias_needed:
        # Validate the complete frozen reports and their native evidence BEFORE
        # asking the trusted owner whether their primary original binds this
        # canonical issuer. Nothing has been appended at this point.
        for attempt in attempts:
            catalog.verify_attempt_evidence(attempt)
        for report in reports:
            catalog.verify_report_evidence(report)
        frozen_results = [catalog.read_admitted_document(report["forecast_artifact"]) for report in reports]
        source_refs = w09_primary_source_refs(frozen_results, run_receipt["company_query"])
        assert source_alias_resolver is not None
        proof = source_alias_resolver(entity_id, run_receipt["company_query"], source_refs, identity_evidence)
        run["source_bound_identity_evidence"] = proof

        def verify_identity_before_append() -> None:
            # This is called under the catalog lock AFTER its final expensive
            # artifact/index checks. The factory pins as_of for this operation.
            # It is the last owner lookup before append, not a cross-owner lock.
            assert source_alias_resolver is not None
            _require(source_alias_resolver(entity_id, run_receipt["company_query"], source_refs,
                                           identity_evidence) == proof,
                     "identity_unverified", "source-bound identity changed before admission")

        bundle = AdmissionBundle(
            runs=[run], attempts=attempts, reports=reports,
            before_append=verify_identity_before_append,
            replay=lambda: _w09_registered_replay(
                catalog, run, attempts, reports, fresh_proof=proof,
                verify_current=verify_identity_before_append,
            ),
        )
    else:
        def verify_current_identity() -> None:
            _require(identity_resolver(entity_id) == identity_evidence,
                     "identity_unverified", "canonical identity changed before W09 replay")

        bundle = AdmissionBundle(
            runs=[run], attempts=attempts, reports=reports,
            replay=lambda: _w09_registered_replay(
                catalog, run, attempts, reports, fresh_proof=None,
                verify_current=verify_current_identity,
            ),
        )
    receipt = admit_forecast_run(package, identity_evidence, PreparedAdapter(catalog, bundle))
    receipt["source_package"] = "W09-RF-RESEARCH"
    receipt["source_run_id"] = run["run_id"]
    receipt["source_registry_sha256"] = artifact_sha256(bounded_artifact_bytes(registry_path))
    receipt["source_native_calls_sha256"] = artifact_sha256(bounded_artifact_bytes(native_path))
    receipt["identity_authority"] = "owner_installed_stockwiki_public_resolver"
    receipt["identity_receipt_sha256"] = identity_evidence["lookup_receipt_sha256"]
    if source_alias_needed:
        receipt["identity_binding_mode"] = "source_bound_primary_annual"
        receipt["identity_alias_proof_sha256"] = run["source_bound_identity_evidence"]["issuer_proof_receipt_sha256"]
    receipt["failed_attempt_sample"] = "OPEN_no_recorded_failure"
    return receipt


__all__ = ["import_w09"]
