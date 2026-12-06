"""Read and authenticate registered original artifacts under the RF workspace."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath

from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.catalog.report_catalog_artifacts import CatalogArtifactStore
from rf_forecast.catalog.report_catalog_common import CatalogError, need
from rf_forecast.catalog.report_catalog_journal import CatalogJournal
from rf_forecast.catalog.report_catalog_research_capture import (
    BoundObservation,
    owned_unlinked_path,
    read_recorded_object,
)
from rf_forecast.catalog.report_catalog_retained_source import retained_response


def _registered_run(run: object) -> dict:
    """Require the journal run record, returning it narrowed for the caller."""
    if isinstance(run, dict):
        return run
    need(False, "report run is absent")
    raise AssertionError("unreachable")


class FilesystemCatalogRepository:
    """Read a registered report's originals within one catalog request."""

    def __init__(self, root: Path, artifacts: CatalogArtifactStore, journal: CatalogJournal) -> None:
        self.__root = root
        self.__artifacts = artifacts
        self.__journal = journal
        self.__seals: dict[str, dict | None] = {}

    def read_report_input(self, report: dict) -> dict:
        return self.__artifacts.read_json(report["input_artifact"])

    def _publication_seal(self, report: dict) -> dict | None:
        report_id = report["report_id"]
        if report_id not in self.__seals:
            self.__seals[report_id] = self._read_publication_seal(report)
        return self.__seals[report_id]

    def _read_publication_seal(self, report: dict) -> dict | None:
        runs, _, _, _ = self.__journal.registered_snapshot()
        run = _registered_run(runs.get(report["run_id"]))
        ref = run.get("source_evidence")
        if not isinstance(ref, dict) or set(ref) != {"relative_path", "bytes_sha256"}:
            return None
        relative = ref.get("relative_path")
        need(
            isinstance(relative, str) and "\\" not in relative,
            "registered source seal locator is invalid",
        )
        assert isinstance(relative, str)
        parts = PurePosixPath(relative)
        need(
            not parts.is_absolute()
            and not any(part in {".", ".."} for part in parts.parts),
            "registered source seal locator is invalid",
        )
        owned_unlinked_path(self.__root, self.__root / Path(*parts.parts))
        raw = self.__artifacts.read_bytes(ref)
        try:
            seal = read_recorded_object(raw)
        except (ValueError, UnicodeError) as exc:
            raise CatalogError(
                "lineage_evidence_mismatch", "registered source seal is invalid"
            ) from exc
        if (
            not isinstance(seal, dict)
            or seal.get("schema_version") != "rf-research-publication-admission/1"
        ):
            return None
        need(
            hashlib.sha256(raw).hexdigest() == run.get("artifact_revision"),
            "registered source seal revision differs",
        )
        need(
            seal.get("report_id") == report["report_id"]
            and seal.get("run_id") == report["run_id"],
            "registered source seal names another report",
        )
        company = {
            k: report["company"].get(k)
            for k in ("entity_id", "listing_id", "analysis_subject_id")
        }
        need(
            seal.get("company") == company,
            "registered source seal names another company scope",
        )
        return seal

    def read_retained_source(self, report: dict, source: dict) -> bytes | None:
        seal = self._publication_seal(report)
        if seal is None:
            return None
        recovery = seal.get("source_recovery")
        need(isinstance(recovery, dict), "registered source recovery is absent")
        assert isinstance(recovery, dict)
        if recovery.get("schema_version") == "rf-research-source-evidence/1":
            rows = recovery.get("sources")
            need(isinstance(rows, list) and 2 <= len(rows) <= 16,
                 "registered multi-source evidence is invalid")
            assert isinstance(rows, list)
            selected_rows = [r for r in rows if isinstance(r, dict)
                             and r.get("source_id") == source["source_id"]]
            need(len(selected_rows) == 1, "registered source evidence is absent or ambiguous")
            row = selected_rows[0]
            if row.get("kind") == "company_wiki_anchor":
                need(row.get("source_record_sha256") == canonical_sha256(source),
                     "registered original source record changed")
                return None
            run_id = report["run_id"]
            need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", run_id),
                 "registered run basename is invalid")
            run = self.__root / "delivery" / run_id
            owned_unlinked_path(self.__root, run)
            observations = seal.get("input_observations")
            need(isinstance(observations, list) and len(observations) <= 4096,
                 "registered source observation manifest is invalid")
            assert isinstance(observations, list)
            relative = row.get("response_artifact")
            need(isinstance(relative, str), "registered response artifact is invalid")
            entries = [entry for entry in observations if isinstance(entry, dict)
                       and entry.get("artifact") == "delivery/" + run_id + "/" + relative]
            need(len(entries) == 1, "registered source response observation is missing")
            obs = BoundObservation(run)
            try:
                body = retained_response(obs, run, source, row)
                raw = obs.read(run / relative)
            except (CatalogError, ValueError, TypeError, KeyError) as exc:
                raise CatalogError("lineage_evidence_mismatch",
                                   "registered retained source response differs") from exc
            need(type(entries[0].get("bytes")) is int
                 and entries[0]["bytes"] == len(raw)
                 and entries[0].get("sha256") == hashlib.sha256(raw).hexdigest(),
                 "registered source response bytes changed")
            return body
        # RF-G07: one generic source_evidence manifest binding only; no
        # hardcoded historical capture filenames are recovered here.
        return None
        return body
