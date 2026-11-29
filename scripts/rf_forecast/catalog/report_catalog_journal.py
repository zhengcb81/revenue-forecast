"""Own the hash-chained RF report catalog journal and registered index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rf_forecast.reporting.publication_registry import canonical_sha256
from rf_forecast.catalog.report_catalog_common import SCHEMA_VERSION, CatalogError, clean_id
from rf_forecast.catalog.report_catalog_common import require as _require


class CatalogJournal:
    def __init__(self, file: Path) -> None:
        self.__file = file

    def read_bytes(self) -> bytes:
        try:
            return self.__file.read_bytes()
        except FileNotFoundError:
            return b""
        except OSError as exc:
            raise CatalogError("catalog_unavailable", "catalog cannot be read") from exc

    def registered_entries(self, raw_bytes: bytes | None = None) -> list[dict[str, Any]]:
        data = self.read_bytes() if raw_bytes is None else raw_bytes
        try:
            lines = data.decode("utf-8").splitlines()
        except UnicodeError as exc:
            raise CatalogError("catalog_corrupt", "catalog is not UTF-8") from exc
        entries: list[dict[str, Any]] = []
        previous: str | None = None
        for number, raw in enumerate(lines, 1):
            _require(bool(raw), "catalog_corrupt", f"blank catalog line {number}")
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise CatalogError("catalog_corrupt", f"invalid catalog line {number}") from exc
            _require(isinstance(entry, dict), "catalog_corrupt", f"invalid catalog line {number}")
            claimed = entry.get("line_sha256")
            payload = {key: value for key, value in entry.items() if key != "line_sha256"}
            _require(canonical_sha256(payload) == claimed, "catalog_corrupt",
                     f"catalog line {number} hash mismatch")
            _require(entry.get("prev_line_sha256") == previous, "catalog_corrupt",
                     f"catalog line {number} chain mismatch")
            _require(entry.get("schema_version") == SCHEMA_VERSION, "catalog_incompatible",
                     f"catalog line {number} schema unsupported")
            previous = claimed
            entries.append(entry)
        return entries

    def registered_snapshot(self) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        return self.snapshot_from_entries(self.registered_entries())

    def snapshot_from_entries(self, entries: list[dict[str, Any]]) -> tuple[dict[str, dict], dict[tuple[str, str], dict], dict[str, dict], str]:
        runs: dict[str, dict] = {}
        attempts: dict[tuple[str, str], dict] = {}
        reports: dict[str, dict] = {}
        for entry in entries:
            for run in entry.get("runs", []):
                run_id = clean_id(run.get("run_id"), "run_id")
                _require(run_id not in runs, "catalog_corrupt", "duplicate run ID in catalog")
                runs[run_id] = run
            for attempt in entry.get("attempts", []):
                key = (clean_id(attempt.get("run_id"), "run_id"),
                       clean_id(attempt.get("attempt_id"), "attempt_id"))
                _require(key not in attempts, "catalog_corrupt", "duplicate attempt ID in catalog")
                attempts[key] = attempt
            for report in entry.get("reports", []):
                report_id = clean_id(report.get("report_id"), "report_id")
                _require(report_id not in reports, "catalog_corrupt", "duplicate report ID in catalog")
                reports[report_id] = report
        for (run_id, _), attempt in attempts.items():
            _require(run_id in runs, "catalog_corrupt", "attempt has no catalog run")
            _require(attempt.get("status") in {"queued", "running", "succeeded", "failed", "cancelled", "unknown"},
                     "catalog_corrupt", "attempt status invalid")
        for report in reports.values():
            report_run_id = clean_id(report.get("run_id"), "run_id")
            report_attempt_id = clean_id(report.get("attempt_id"), "attempt_id")
            _require(report_run_id in runs, "catalog_corrupt", "report has no catalog run")
            _require((report_run_id, report_attempt_id) in attempts, "catalog_corrupt",
                     "report has no catalog attempt")
        self.verify_attempt_report_links(attempts, reports, code="catalog_corrupt")
        return runs, attempts, reports, entries[-1]["line_sha256"] if entries else "0" * 64

    @staticmethod
    def verify_attempt_report_links(attempts: dict[tuple[str, str], dict],
                                     reports: dict[str, dict], *, code: str) -> None:
        linked: dict[tuple[str, str], set[str]] = {key: set() for key in attempts}
        for report_id, report in reports.items():
            key = (clean_id(report.get("run_id"), "run_id"),
                   clean_id(report.get("attempt_id"), "attempt_id"))
            _require(key in linked, code, "report has no matching attempt")
            linked[key].add(report_id)
        for key, attempt in attempts.items():
            declared = attempt.get("report_ids")
            _require(isinstance(declared, list) and
                     all(isinstance(value, str) for value in declared) and
                     len(declared) == len(set(declared)) and
                     set(declared) == linked[key],
                     code, "attempt report IDs disagree with catalog reports")
