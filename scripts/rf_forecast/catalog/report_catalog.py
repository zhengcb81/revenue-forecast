"""Owner-managed, append-only index of exact revenue-forecast publications.

The catalog is deliberately separate from ``publication_registry``: that
registry proves an input/result publication, whereas this one records a
company/run/attempt/report relationship.  Queries consult only this index and
then open the one registered artifact by ID.  No query discovers artifacts by
walking ``delivery`` or ``output``.

Only owner code may call ``add_records``.  The public CLI accepts IDs and fixed
commands, never a filesystem path or SQL.  Artifact locators stay private in
the index and every read rechecks their byte SHA and declared schema.
"""

from __future__ import annotations

from rf_forecast.catalog.report_catalog_source_alias import w09_primary_source_refs

import base64
from rf_forecast.common.runtime_layout import runtime_directory
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, TypeVar

from rf_forecast.contracts.constants import MONETARY_DIMENSIONS
from rf_forecast.reporting.forecast_output_validation import validate_published_forecast
from rf_forecast.common.owner_atomic_io import replace_file_bytes
from rf_forecast.common.owner_file_lock import OwnerFileLock
from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.catalog.report_catalog_artifacts import (
    CatalogArtifactStore,
    artifact_sha256,
    bounded_artifact_bytes,
)
from rf_forecast.catalog.report_catalog_calculations import (
    decimal_metric_number,
    metric_projection,
    node_ids,
    project_calculation,
    record_provenance,
    source_references,
)
from rf_forecast.catalog.report_catalog_common import (
    SCHEMA_VERSION,
    assert_pathless,
    clean_id,
    clean_natural_key_token,
)
from rf_forecast.catalog.report_catalog_common import (
    SOURCE_REF_FIELDS as SOURCE_REF_FIELDS,
)
from rf_forecast.catalog.report_catalog_common import (
    CatalogError as CatalogError,
)
from rf_forecast.catalog.report_catalog_common import (
    require as _require,
)
from rf_forecast.catalog.report_catalog_evidence_validation import (
    frozen_reporting_scale,
    read_retained_registry,
    verify_bound_forecast_snapshot,
)
from rf_forecast.catalog.report_catalog_filesystem import FilesystemCatalogRepository
from rf_forecast.catalog.report_catalog_journal import CatalogJournal
from rf_forecast.catalog.report_catalog_lineage import get_calculation_trace, get_source_snapshot
from rf_forecast.catalog.report_catalog_rf_job_evidence import validate_retained_attempt
from rf_forecast.engine.research.input_quantities import (
    money_currency,
    money_scale_factor,
    money_unit_currency,
    money_unit_scale_factor,
)
from rf_forecast.common.settings import ENV_REPORT_CATALOG
from rf_forecast.contracts.schema_compatibility import validating_engine_allowed

_T = TypeVar("_T")
ENV_CATALOG = ENV_REPORT_CATALOG
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _date(value: Any, name: str) -> str:
    _require(isinstance(value, str), "invalid_date", f"{name} is required")
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CatalogError("invalid_date", f"{name} must be ISO date or timestamp") from exc
    return value


class ReportCatalog:
    def __init__(self, *, root: Path | None = None, catalog_file: Path | None = None):
        self.root = (root or runtime_directory()).resolve()
        configured = os.environ.get(ENV_CATALOG)
        managed_root = (self.root / "artifacts" / "report_catalog").resolve()
        if catalog_file is not None:
            # A trusted owner caller or isolated test can inject its own file.
            self.file = catalog_file.resolve()
        else:
            candidate = Path(configured).expanduser() if configured else managed_root / "catalog.jsonl"
            self.file = candidate.resolve()
            _require(managed_root.is_relative_to(self.root)
                     and self.file.is_relative_to(managed_root) and self.file.suffix == ".jsonl",
                     "catalog_path_forbidden", "catalog path must stay in owner-managed catalog root")

        self.__artifacts = CatalogArtifactStore(self.root)
        self.__journal = CatalogJournal(self.file)

    @property
    def index_file(self) -> Path:
        return self.__journal.index_file

    def artifact_ref(self, path: Path) -> dict[str, Any]:
        return self.__artifacts.bind(path)

    def registered_snapshot(self) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        """Read the registered run, attempt and report indexes and their revision."""
        return self.__journal.registered_snapshot()

    def registered_entries(self) -> list[dict[str, Any]]:
        """Read intact, ordered registration events for admission replay."""
        return self.__journal.registered_entries()

    def read_admitted_artifact(self, ref: dict[str, Any]) -> bytes:
        """Verify and return admitted byte content for an explicit reference."""
        return self.__artifacts.read_bytes(ref)

    def read_admitted_document(self, ref: dict[str, Any]) -> dict[str, Any]:
        """Verify and decode an admitted JSON document."""
        return self.__artifacts.read_json(ref)


    @staticmethod
    def _check_report_company_identity(result: dict[str, Any], record: dict[str, Any]) -> None:
        company = record.get("company")
        _require(isinstance(company, dict), "artifact_identity_mismatch", "report company identity missing")
        assert isinstance(company, dict)
        result_name = result.get("company_name")
        display_name = company.get("display_name")
        _require(
            isinstance(result_name, str) and bool(result_name.strip())
            and isinstance(display_name, str) and bool(display_name.strip()),
            "artifact_identity_mismatch", "report company identity changed",
        )
        entity_id = company.get("entity_id")
        if (
            isinstance(entity_id, str)
            and bool(entity_id.strip())
            and entity_id != "PENDING"
            and company.get("resolution_status") == "resolved"
        ):
            embedded_entity = result.get("entity_id")
            _require(
                embedded_entity is None or embedded_entity == entity_id,
                "artifact_identity_mismatch", "report canonical entity identity changed",
            )
            sources = result.get("sources")
            if isinstance(sources, list):
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    trace = source.get("company_wiki_trace")
                    manifest = trace.get("source_manifest") if isinstance(trace, dict) else None
                    if isinstance(manifest, dict):
                        source_entity = manifest.get("canonical_entity_id")
                        if (
                            isinstance(source_entity, str)
                            and source_entity.startswith("ENT_")
                            and entity_id.startswith("ENT_")
                        ):
                            _require(
                                source_entity == entity_id,
                                "artifact_identity_mismatch", "report source canonical entity identity changed",
                            )
            return
        _require(result_name == display_name,
                 "artifact_identity_mismatch", "report company identity changed")

    def _read_report_artifact(self, record: dict[str, Any]) -> dict[str, Any]:
        """Fast verified read of an already-admitted forecast artifact.

        Verifies path confinement, byte SHA-256, schema/engine compatibility,
        monetary dimensions, canonical company identity, and embedded hashes
        without re-running the full forecast engine on every read.
        """
        result = self.__artifacts.read_json(record["forecast_artifact"])
        _require(result.get("schema_version") == record.get("schema_version"),
                 "artifact_schema_mismatch", "report emitting schema changed")
        _require(result.get("engine_version") == record.get("engine_version"),
                 "artifact_schema_mismatch", "report emitting engine changed")
        currency = result.get("currency")
        _require(isinstance(currency, str) and bool(currency.strip()) and
                 record.get("reporting_currency") == currency,
                 "artifact_currency_mismatch",
                 "catalog currency differs from the frozen report currency")
        frozen_scale = frozen_reporting_scale(result)
        _require(type(record.get("reporting_scale")) is int and
                 record["reporting_scale"] == frozen_scale,
                 "artifact_scale_mismatch",
                 "catalog scale differs from the frozen report monetary unit")
        self._check_report_company_identity(result, record)
        _require(result.get("as_of_date") == record.get("information_as_of"),
                 "artifact_identity_mismatch", "report information date changed")
        _require(result.get("input_sha256") == record.get("input_sha256") and
                 result.get("result_sha256") == record.get("result_sha256"),
                 "artifact_sha_mismatch", "report embedded anchor changed")
        if record.get("status") in {"validated", "published"}:
            _require(validating_engine_allowed(record["schema_version"], record["engine_version"], "output"),
                     "schema_incompatible", "emitting schema and engine are incompatible")
        return result

    def verify_report_evidence(self, record: dict[str, Any]) -> dict[str, Any]:
        result = self._read_report_artifact(record)
        if record.get("status") in {"validated", "published"}:
            source_input = self.__artifacts.read_json(record["input_artifact"])
            _require(canonical_sha256(source_input) == record["input_sha256"],
                     "artifact_sha_mismatch", "bound input SHA changed")
            _require(canonical_sha256({k: v for k, v in result.items() if k != "result_sha256"}) ==
                     record["result_sha256"], "artifact_sha_mismatch", "result payload SHA changed")
            try:
                validate_published_forecast(result, source_input)
            except Exception as exc:
                raise CatalogError("report_validation_failed", "strong forecast validation failed") from exc
        if record.get("markdown_artifact") is not None:
            self.__artifacts.read_bytes(record["markdown_artifact"])
        if record.get("snapshot_artifact") is not None:
            self._read_forecast_snapshot(record)
        return result

    def _read_forecast_snapshot(self, record: dict) -> dict:
        snapshot = self.__artifacts.read_json(record["snapshot_artifact"])
        _require(snapshot.get("snapshot_id") == record.get("snapshot_id"),
                 "artifact_identity_mismatch", "snapshot ID changed")
        verify_bound_forecast_snapshot(snapshot, record)
        return snapshot

    def verify_attempt_evidence(self, attempt: dict[str, Any]) -> None:
        evidence = attempt.get("source_evidence")
        _require(isinstance(evidence, dict), "attempt_unverified", "attempt lacks owner evidence")
        assert isinstance(evidence, dict)
        kind = evidence.get("kind")
        if kind == "native_calls_jsonl":
            lines = self.__artifacts.read_bytes(evidence["artifact"]).decode("utf-8").splitlines()
            matches = [json.loads(line) for line in lines if line]
            matches = [line for line in matches if line.get("capture", {}).get("capture_id") ==
                       evidence.get("capture_id")]
            _require(len(matches) == 1, "attempt_unverified", "attempt capture not unique")
            capture = matches[0].get("capture", {})
            succeeded = matches[0].get("capture_exit") == 0 and capture.get("exit_code") == 0 and not capture.get("timed_out")
            _require((attempt["status"] == "succeeded") == succeeded,
                     "attempt_unverified", "attempt status contradicts recorder")
            if not succeeded:
                _require(attempt["status"] in {"failed", "cancelled", "unknown"},
                         "attempt_unverified", "failed capture status invalid")
        elif kind == "attempt_receipt_json":
            receipt = self.__artifacts.read_json(evidence["artifact"])
            _require(receipt.get("attempt_id") == attempt["attempt_id"],
                     "attempt_unverified", "attempt receipt ID mismatch")
            _require(receipt.get("status") == attempt["status"],
                     "attempt_unverified", "attempt receipt status mismatch")
        elif kind == "rf_job_record":
            validate_retained_attempt(attempt, self.__artifacts.read_bytes)
        else:
            raise CatalogError("attempt_unverified", "unsupported owner attempt evidence")
        if attempt["status"] in {"failed", "cancelled"}:
            _require(bool(attempt.get("error_code")), "attempt_unverified", "failed attempt needs error code")

    def find_registered_binding(
        self, run_id: str, attempt_id: str, report_id: str,
    ) -> tuple[dict, dict | None, dict | None, str] | None:
        """Read one revision of the owner index for an admission replay."""
        runs, attempts, reports, revision = self.__journal.registered_snapshot()
        if run_id not in runs:
            return None
        return runs[run_id], attempts.get((run_id, attempt_id)), reports.get(report_id), revision

    def verify_registered_binding(self, attempt: dict, report: dict) -> None:
        """Re-check the retained evidence of an already admitted replay."""
        self.verify_attempt_evidence(attempt)
        self.verify_report_evidence(report)

    def add_records(self, *, runs: list[dict] | None = None,
                    attempts: list[dict] | None = None,
                    reports: list[dict] | None = None,
                    before_append: Callable[[], None] | None = None) -> dict[str, Any]:
        """Append one verified batch; an optional trusted guard runs under its lock.

        The guard is owner-installed Python code, never a public DTO. It runs
        after all local validation and staging, immediately before the
        atomic replacement. It cannot make two independent owners atomic.
        """
        _require(before_append is None or callable(before_append),
                 "invalid_admission_guard", "pre-append guard must be callable")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        lock = OwnerFileLock(self.file.with_name(self.file.name + ".lock"))
        if not lock.acquire():
            raise CatalogError("catalog_busy", "another catalog registration is active")
        try:
            if before_append is None:
                return self._add_records_locked(runs=runs, attempts=attempts, reports=reports)
            return self._add_records_locked(runs=runs, attempts=attempts, reports=reports,
                                            before_append=before_append)
        finally:
            lock.release()

    def _add_records_locked(self, *, runs: list[dict] | None = None,
                            attempts: list[dict] | None = None,
                            reports: list[dict] | None = None,
                            before_append: Callable[[], None] | None = None) -> dict[str, Any]:
        runs, attempts, reports = runs or [], attempts or [], reports or []
        _require(bool(runs or attempts or reports), "empty_batch", "catalog batch is empty")
        previous_bytes = self.__journal.read_bytes()
        entries = self.__journal.registered_entries(previous_bytes)
        old_runs, old_attempts, old_reports, _ = self.__journal.snapshot_from_entries(entries)
        next_runs, next_attempts, next_reports = dict(old_runs), dict(old_attempts), dict(old_reports)
        for run in runs:
            key = clean_id(run.get("run_id"), "run_id")
            _require(key not in next_runs, "immutable_id", "run ID already registered")
            company = run.get("company", {})
            clean_id(company.get("entity_id"), "entity_id")
            if company.get("analysis_subject_id") is not None:
                clean_id(company["analysis_subject_id"], "analysis_subject_id")
            _require(company.get("resolution_status") == "resolved" and bool(company.get("display_name")),
                     "unresolved_identity", "run needs a resolved canonical company")
            _date(run.get("source_as_of"), "source_as_of")
            _date(run.get("created_at"), "created_at")
            next_runs[key] = run
        for attempt in attempts:
            attempt_key = (clean_id(attempt.get("run_id"), "run_id"),
                           clean_id(attempt.get("attempt_id"), "attempt_id"))
            _require(attempt_key not in next_attempts, "immutable_id", "attempt ID already registered")
            _require(attempt_key[0] in next_runs, "missing_run", "attempt has no registered run")
            _require(attempt.get("status") in {"queued", "running", "succeeded", "failed", "cancelled", "unknown"},
                     "invalid_attempt", "attempt status invalid")
            self.verify_attempt_evidence(attempt)
            next_attempts[attempt_key] = attempt
        for report in reports:
            key = clean_id(report.get("report_id"), "report_id")
            _require(key not in next_reports, "immutable_id", "report ID already registered")
            run_id = clean_id(report.get("run_id"), "run_id")
            attempt_id = clean_id(report.get("attempt_id"), "attempt_id")
            _require(run_id in next_runs and (run_id, attempt_id) in next_attempts,
                     "missing_attempt", "report has no registered run and attempt")
            _require(next_attempts[(run_id, attempt_id)]["status"] == "succeeded",
                     "invalid_report", "report cannot bind to unsuccessful attempt")
            _require(report.get("company") == next_runs[run_id]["company"],
                     "artifact_identity_mismatch", "report canonical company differs from run")
            _require(report.get("status") in {"validated", "published", "legacy"},
                     "invalid_report", "report status invalid")
            if report["status"] == "legacy":
                _require(bool(report.get("missing_reason")), "invalid_report",
                         "legacy report needs missing reason")
            self.verify_report_evidence(report)
            next_reports[key] = report
        self.__journal.verify_attempt_report_links(next_attempts, next_reports,
                                          code="attempt_report_mismatch")
        payload = {"schema_version": SCHEMA_VERSION, "registered_at": _utc_now(),
                   "runs": runs, "attempts": attempts, "reports": reports,
                   "prev_line_sha256": entries[-1]["line_sha256"] if entries else None}
        line_sha = canonical_sha256(payload)
        line = {**payload, "line_sha256": line_sha}
        serialized = json.dumps(line, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
        try:
            separator = b"\n" if previous_bytes and not previous_bytes.endswith(b"\n") else b""
            replace_file_bytes(self.file, previous_bytes + separator + serialized.encode("utf-8"),
                               before_replace=before_append)
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog append failed") from exc
        self.__journal.sync_index_from_snapshot(
            next_runs, next_attempts, next_reports, line_sha,
        )
        return {"schema_version": SCHEMA_VERSION, "catalog_revision": line_sha,
                "registered": {"runs": [r["run_id"] for r in runs],
                               "attempts": [a["attempt_id"] for a in attempts],
                               "reports": [r["report_id"] for r in reports]}}

    def _snapshot(self, revision: str, *, run_id: str | None = None,
                  state: str = "available", reasons: list[str] | None = None) -> dict:
        now = _utc_now()
        return {"owner": "revenue-forecast", "schema_version": SCHEMA_VERSION,
                "revision": revision, "run_id": run_id, "generated_at": None,
                "data_as_of": None, "retrieved_at": now, "state": state,
                "reason_codes": reasons or [], "capabilities": ["read", "exact_report", "calculation"]}

    @staticmethod
    def _page(items: list[_T], revision: str, *, cursor: str | None,
              limit: int, filter_key: str) -> tuple[list[_T], dict]:
        _require(1 <= limit <= 100, "invalid_limit", "limit must be 1..100")
        offset = 0
        if cursor:
            try:
                value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
            except (ValueError, UnicodeError, json.JSONDecodeError) as exc:
                raise CatalogError("invalid_cursor", "cursor is invalid") from exc
            _require(isinstance(value, dict), "invalid_cursor", "cursor is invalid")
            _require(value == {"revision": revision, "filter": filter_key, "offset": value.get("offset")}
                     and isinstance(value.get("offset"), int) and value["offset"] >= 0,
                     "stale_cursor", "cursor does not match catalog snapshot and filter")
            offset = value["offset"]
        selected = items[offset:offset + limit]
        next_offset = offset + len(selected)
        next_cursor = None
        if next_offset < len(items):
            payload = json.dumps({"revision": revision, "filter": filter_key,
                                  "offset": next_offset}, sort_keys=True).encode("utf-8")
            next_cursor = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        return selected, {"next_cursor": next_cursor, "snapshot_id": revision,
                          "total": len(items), "total_status": "exact"}

    @staticmethod
    def _public_attempt(attempt: dict) -> dict:
        return {key: attempt.get(key) for key in
                ("attempt_id", "status", "started_at", "ended_at", "report_ids", "error_code")}

    def get_attempt(self, run_id: str, attempt_id: str) -> dict:
        clean_run_id = clean_id(run_id, "run_id")
        clean_attempt_id = clean_id(attempt_id, "attempt_id")
        attempt, linked, revision = self.__journal.get_attempt_bundle(clean_run_id, clean_attempt_id)
        _require(attempt is not None, "not_found", "attempt ID is not registered")
        assert attempt is not None
        _require(linked == sorted(attempt.get("report_ids", [])), "catalog_corrupt",
                 "attempt report IDs disagree with catalog")
        output = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                  "run_id": clean_run_id, "attempt": self._public_attempt(attempt)}
        assert_pathless(output)
        return output

    def _run_view_bundle(
        self,
        run: dict,
        run_attempts: list[dict],
        linked_reports: dict[str, list[str]],
        revision: str,
    ) -> dict:
        run_id = run["run_id"]
        rows = [self._public_attempt(a) for a in run_attempts]
        rows.sort(key=lambda row: (row.get("started_at") or "", row["attempt_id"]))
        for row in rows:
            actual = linked_reports.get(row["attempt_id"], [])
            _require(actual == sorted(row.get("report_ids", [])), "catalog_corrupt",
                     "attempt report IDs disagree with catalog")
        public = {key: run.get(key) for key in ("run_id", "parent_run_id", "company", "source_as_of",
                 "created_at", "status", "scenario_set", "reporting_currency", "model_metadata",
                 "artifact_revision", "source_snapshot_refs")}
        public["attempts"] = rows
        public["snapshot"] = self._snapshot(revision, run_id=run_id,
                                            state="partial" if run.get("status") == "partial" else "available")
        return public

    def get_run(self, run_id: str) -> dict:
        key = clean_id(run_id, "run_id")
        run, run_attempts, linked_reports, revision = self.__journal.get_run_bundle(key)
        _require(run is not None, "not_found", "run ID is not registered")
        assert run is not None
        output = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                  "run": self._run_view_bundle(run, run_attempts, linked_reports, revision)}
        assert_pathless(output)
        return output

    @staticmethod
    def _query_identity(
        entity_id: str | None, *,
        market: str | None, security_id: str | None, ticker: str | None,
    ) -> str | None:
        """Validate the Card 3A query selector shape (entity_id or natural key)."""
        if entity_id is not None:
            clean_id(entity_id, "entity_id")
            if market is not None or security_id is not None or ticker is not None:
                raise CatalogError(
                    "invalid_request",
                    "query by entity_id or by (market, security_id/ticker), not both",
                )
            return entity_id
        if market is None or (security_id is None and ticker is None):
            raise CatalogError(
                "invalid_request", "natural-key query requires market and security_id or ticker"
            )
        clean_natural_key_token(market, "market")
        if security_id is not None:
            clean_natural_key_token(security_id, "security_id")
        if ticker is not None:
            clean_natural_key_token(ticker, "ticker")
        return None

    def list_runs(self, entity_id: str | None = None, *, market: str | None = None,
                  security_id: str | None = None, ticker: str | None = None,
                  analysis_subject_id: str | None = None,
                  information_as_of: str | None = None, cursor: str | None = None,
                  limit: int = 50) -> dict:
        entity_id = self._query_identity(entity_id, market=market, security_id=security_id, ticker=ticker)
        bundles, revision = self.__journal.query_runs(
            entity_id,
            market=market, security_id=security_id, ticker=ticker,
            analysis_subject_id=analysis_subject_id,
            information_as_of=information_as_of,
        )
        filter_key = canonical_sha256(
            [entity_id, market, security_id, ticker, analysis_subject_id, information_as_of]
        )
        selected_bundles, page = self._page(
            bundles, revision, cursor=cursor, limit=limit, filter_key=filter_key,
        )
        selected = [
            self._run_view_bundle(run, run_attempts, linked_reports, revision)
            for run, run_attempts, linked_reports in selected_bundles
        ]
        output = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                  "items": selected, "page": page,
                  "snapshot": self._snapshot(revision, state="available" if bundles else "empty")}
        assert_pathless(output)
        return output

    @staticmethod
    def _public_report(report: dict) -> dict:
        return {key: report.get(key) for key in
                ("report_id", "run_id", "attempt_id", "company", "artifact_kind", "artifact_revision",
                 "input_sha256", "result_sha256", "created_at", "status", "schema_version",
                 "engine_version", "information_as_of", "forecast_horizon", "supersedes_report_id",
                 "missing_reason")}

    def list_reports(self, entity_id: str | None = None, *, market: str | None = None,
                     security_id: str | None = None, ticker: str | None = None,
                     analysis_subject_id: str | None = None,
                     information_as_of: str | None = None, cursor: str | None = None,
                     limit: int = 50) -> dict:
        entity_id = self._query_identity(entity_id, market=market, security_id=security_id, ticker=ticker)
        rows, revision = self.__journal.query_reports(
            entity_id,
            market=market, security_id=security_id, ticker=ticker,
            analysis_subject_id=analysis_subject_id,
            information_as_of=information_as_of,
        )
        selected, page = self._page(
            rows, revision, cursor=cursor, limit=limit,
            filter_key=canonical_sha256(
                [entity_id, market, security_id, ticker, analysis_subject_id, information_as_of]
            ),
        )
        latest = next((row["report_id"] for row in rows if row["status"] in {"validated", "published"}), None)
        output = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                  "items": [self._public_report(row) for row in selected], "page": page,
                  "snapshot": self._snapshot(revision, state="available" if rows else "empty"),
                  "resolved_latest_success_report_id": latest,
                  "resolved_at": _utc_now()}
        assert_pathless(output)
        return output

    def _report_record(self, report_id: str) -> tuple[dict, str]:
        key = clean_id(report_id, "report_id")
        record, revision = self.__journal.get_report_record(key)
        _require(record is not None, "not_found", "report ID is not registered")
        assert record is not None
        return record, revision

    def _exact_report(self, report_id: str) -> tuple[dict, dict, str]:
        record, revision = self._report_record(report_id)
        result = self._read_report_artifact(record)
        return record, result, revision

    def verify(self, *, report_id: str | None = None) -> dict[str, Any]:
        """Explicit full audit: cryptographic hash-chain replay + strong forecast validation."""
        runs, attempts, reports, revision = self.__journal.verify_journal()
        if report_id is not None:
            key = clean_id(report_id, "report_id")
            _require(key in reports, "not_found", "report ID is not registered")
            record = reports[key]
            attempt_key = (record["run_id"], record["attempt_id"])
            self.verify_attempt_evidence(attempts[attempt_key])
            self.verify_report_evidence(record)
            output = {
                "schema_version": SCHEMA_VERSION,
                "catalog_revision": revision,
                "status": "verified",
                "verified_runs": 1,
                "verified_attempts": 1,
                "verified_reports": 1,
            }
            assert_pathless(output)
            return output
        for attempt in attempts.values():
            self.verify_attempt_evidence(attempt)
        for record in reports.values():
            self.verify_report_evidence(record)
        output = {
            "schema_version": SCHEMA_VERSION,
            "catalog_revision": revision,
            "status": "verified",
            "verified_runs": len(runs),
            "verified_attempts": len(attempts),
            "verified_reports": len(reports),
        }
        assert_pathless(output)
        return output

    def get_forecast_snapshot(self, report_id: str) -> dict:
        """Return verified frozen model anchors without its owner-local input."""
        record, revision = self._report_record(report_id)
        _require(record.get("snapshot_artifact") is not None,
                 "not_found", "forecast snapshot is not registered for this report")
        snapshot = self._read_forecast_snapshot(record)
        view = {field: snapshot[field] for field in (
            "snapshot_id", "snapshot_schema_version", "input_sha256", "forecast_result_sha256",
            "as_of_date", "forecast_version",
        )}
        output = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                  "forecast_snapshot": {
                      **view, "report_id": report_id, "result_sha256": record["result_sha256"],
                      "bytes_sha256": record["snapshot_artifact"]["bytes_sha256"],
                  }}
        assert_pathless(output)
        return output

    def _sensitivity_input(self, item: dict, result: dict, record: dict) -> tuple[dict, str]:
        """Preserve native absolute shock dimensions; never infer them from magnitude."""
        if item.get("shock_type") == "relative":
            return decimal_metric_number(item.get("shock_value"), record, year=None,
                                 scenario=None, unit="ratio"), "sensitivity_lineage_not_projected"
        rows = [p for p in result.get("parameter_trace", [])
                if p.get("parameter_id") == item.get("parameter_id")]
        if item.get("shock_type") == "absolute" and len(rows) == 1:
            parameter = rows[0]
            currency = money_currency(parameter.get("currency"))
            factor = money_unit_scale_factor(parameter.get("unit"))
            if (parameter.get("dimension") in MONETARY_DIMENSIONS and currency is not None
                    and money_unit_currency(parameter.get("unit")) == currency
                    and factor is not None and factor == money_scale_factor(parameter.get("scale"))):
                exponent = Decimal(str(factor)).normalize().as_tuple()
                if exponent.digits == (1,) and isinstance(exponent.exponent, int):
                    context = dict(record, reporting_currency=parameter["currency"],
                                   reporting_scale=exponent.exponent)
                    return decimal_metric_number(item.get("shock_value"), context, year=None,
                                         scenario=None), "sensitivity_lineage_not_projected"
        value = decimal_metric_number(None, record, year=None, scenario=None, unit=None)
        value["scale"] = None
        return value, "sensitivity_input_unit_unavailable"

    def get_report(self, report_id: str) -> dict:
        record, result, revision = self._exact_report(report_id)
        available = record["status"] in {"validated", "published"}
        metrics: list[dict] = []
        segment_paths: list[dict] = []
        drivers: list[dict] = []
        sensitivities: list[dict] = []
        citations: list[dict] = []
        source_refs = source_references(result)
        for ref in source_refs:
            citations.append(record_provenance(record, kind="fact", source_refs=[ref],
                                              missing_reason="citation_locator_unavailable"))
        if available:
            for scenario, forecast in result.get("consolidated_forecast", {}).items():
                for year_text, value in forecast.get("annual_revenue", {}).items():
                    metrics.append(metric_projection(record, value=value, year=int(year_text),
                                                scenario=scenario))
            for index, segment in enumerate(result.get("segments", [])):
                for scenario, detail in segment.get("scenarios", {}).items():
                    path_metrics = [metric_projection(record, value=value, year=int(year_text),
                                                 scenario=scenario, segment_id=str(index))
                                    for year_text, value in detail.get("effective_revenue",
                                                                       detail.get("recognized_revenue", {})).items()]
                    segment_paths.append({"segment_id": str(index), "label": segment["name"],
                                          "parent_segment_id": None, "scenario": scenario,
                                          "metrics": path_metrics})
            for driver in result.get("growth_driver_analysis", {}).get("drivers", []):
                drivers.append({"driver_id": str(driver["driver_id"]), "parent_driver_id": None,
                                "label": str(driver.get("title") or driver["driver_id"]),
                                "mechanism": driver.get("thesis"), "linked_metric_ids": ["revenue"],
                                "provenance": [record_provenance(record, kind="interpretation",
                                                               missing_reason="driver_source_binding_not_projected")]})
            for index, item in enumerate(result.get("sensitivities", [])):
                input_change, sensitivity_reason = self._sensitivity_input(item, result, record)
                sensitivities.append({"sensitivity_id": f"sensitivity:{index}",
                                      "input_metric_id": str(item.get("parameter_id") or "unknown"),
                                      "input_change": input_change,
                                      "output_metric_id": "terminal_revenue",
                                      "output_change": decimal_metric_number(item.get("max_absolute_terminal_impact"),
                                                                     record, year=None, scenario="base"),
                                      "provenance": [record_provenance(record, kind="calculation",
                                                                      missing_reason=sensitivity_reason)]})
        gaps = [str(value) for value in result.get("data_gaps", []) if isinstance(value, str)]
        if not available:
            gaps.append(record.get("missing_reason") or "legacy_model_unavailable")
        if result.get("management_target_coverage", {}).get("targets"):
            gaps.append("management_targets_not_projected")
        view = {"report": self._public_report(record), "executive_summary": None,
                "metrics": metrics, "segment_paths": segment_paths, "driver_tree": drivers,
                "sensitivities": sensitivities, "management_targets": [],
                "calculation_node_ids": node_ids(result) if available else [],
                "assumptions": [], "counter_evidence": [], "quality_gaps": gaps,
                "citations": citations, "snapshot": self._snapshot(revision,
                run_id=record.get("run_id"), state="available" if available else "partial",
                reasons=[] if available else [record["missing_reason"]])}
        assert_pathless(view)
        return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision, "view": view}

    def get_model(self, report_id: str) -> dict:
        """Return exact-report model metadata, not raw input with private locators."""
        record, result, revision = self._exact_report(report_id)
        if record["status"] not in {"validated", "published"}:
            return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                    "report_id": report_id, "state": "unavailable",
                    "missing_reason": record.get("missing_reason") or "legacy_model_unavailable",
                    "segments": [], "parameters": []}
        source_map = {source.get("source_id"): source.get("company_wiki_trace", {}).get("source_ref")
                      for source in result.get("sources", [])}
        parameters = []
        for row in result.get("parameter_trace", []):
            refs = [source_map[source_id] for source_id in row.get("source_ids", [])
                    if isinstance(source_map.get(source_id), dict) and
                    set(source_map[source_id]) == SOURCE_REF_FIELDS]
            parameters.append({"parameter_id": row.get("parameter_id"), "kind": row.get("kind"),
                               "definition": row.get("definition"), "value": row.get("value"),
                               "unit": row.get("unit"), "period": row.get("period"),
                               "scenario": row.get("scenario"), "claim_ids": row.get("claim_ids", []),
                               "source_refs": refs})
        segments = [{"segment_id": str(index), "name": segment.get("name"),
                     "base_revenue": segment.get("base_revenue"),
                     "scenarios": {scenario: {"model": detail.get("model"),
                                              "formula": detail.get("formula"),
                                              "driver_parameter_ids": detail.get("driver_parameter_ids", {})}
                                   for scenario, detail in segment.get("scenarios", {}).items()}}
                    for index, segment in enumerate(result.get("segments", []))]
        view = {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                "report_id": report_id, "state": "available", "missing_reason": None,
                "emitting_schema_version": record["schema_version"],
                "emitting_engine_version": record["engine_version"],
                "segments": segments, "parameters": parameters}
        assert_pathless(view)
        return view

    def get_calculation(self, report_id: str, node_id: str) -> dict:
        record, result, revision = self._exact_report(report_id)
        return project_calculation(record, result, revision, node_id)

    def get_calculation_trace(self, report_id: str, node_id: str) -> dict:
        record, result, revision = self._exact_report(report_id)
        if record.get("input_artifact") is not None:
            self.__artifacts.read_bytes(record["input_artifact"])
        return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                "trace": get_calculation_trace(
                    FilesystemCatalogRepository(self.root, self.__artifacts, self.__journal), record, result, revision, node_id)}

    def get_source_snapshot(self, report_id: str, snapshot_id: str) -> dict:
        record, result, revision = self._exact_report(report_id)
        if record.get("input_artifact") is not None:
            self.__artifacts.read_bytes(record["input_artifact"])
        return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                "source_snapshot": get_source_snapshot(
                    FilesystemCatalogRepository(self.root, self.__artifacts, self.__journal), record, result, snapshot_id)}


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
        receipt = _w09_registered_replay(catalog, run, attempts, reports, fresh_proof=proof,
                                         verify_current=verify_identity_before_append)
        if receipt is None:
            receipt = catalog.add_records(runs=[run], attempts=attempts, reports=reports,
                                          before_append=verify_identity_before_append)
    else:
        def verify_current_identity() -> None:
            _require(identity_resolver(entity_id) == identity_evidence,
                     "identity_unverified", "canonical identity changed before W09 replay")
        receipt = _w09_registered_replay(catalog, run, attempts, reports, fresh_proof=None,
                                         verify_current=verify_current_identity)
        if receipt is None:
            receipt = catalog.add_records(runs=[run], attempts=attempts, reports=reports)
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
