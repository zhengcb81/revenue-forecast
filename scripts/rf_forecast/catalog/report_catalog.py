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

import base64
from rf_forecast.common.runtime_layout import runtime_directory
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, TypeVar

from rf_forecast.contracts.constants import MONETARY_DIMENSIONS
from rf_forecast.reporting.forecast_output_validation import validate_published_forecast
from rf_forecast.common.owner_atomic_io import replace_file_bytes
from rf_forecast.common.owner_file_lock import OwnerFileLock
from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.common.jsonl_chain import chain_line
from rf_forecast.catalog.report_catalog_artifacts import CatalogArtifactStore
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
        self.__journal = CatalogJournal(self.file, root=self.root, artifacts=self.__artifacts)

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
        line = chain_line(
            {"schema_version": SCHEMA_VERSION, "registered_at": _utc_now(),
             "runs": runs, "attempts": attempts, "reports": reports},
            entries[-1]["line_sha256"] if entries else None,
        )
        line_sha = line["line_sha256"]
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


def import_w09(catalog: ReportCatalog, *, entity_id: str, analysis_subject_id: str | None,
               identity_evidence: dict[str, Any], listing_id: str | None = None,
               identity_resolver: Callable[[str], dict[str, Any]] | None = None,
               source_alias_resolver: Callable[..., dict[str, Any]] | None = None) -> dict:
    """Deprecated compatibility shim; the W09 migration lives in scripts/migrations."""
    from migrations.w09_import import import_w09 as _import_w09

    return _import_w09(
        catalog,
        entity_id=entity_id,
        analysis_subject_id=analysis_subject_id,
        identity_evidence=identity_evidence,
        listing_id=listing_id,
        identity_resolver=identity_resolver,
        source_alias_resolver=source_alias_resolver,
    )
