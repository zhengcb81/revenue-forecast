"""Read and authenticate registered original artifacts under the RF workspace."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath

from rf_forecast.reporting.publication_registry import canonical_sha256
from rf_forecast.catalog.report_catalog_artifacts import CatalogArtifactStore
from rf_forecast.catalog.report_catalog_common import CatalogError, need
from rf_forecast.catalog.report_catalog_journal import CatalogJournal
from rf_forecast.catalog.report_catalog_research_capture import (
    BoundObservation,
    owned_unlinked_path,
    read_recorded_object,
)
from rf_forecast.catalog.report_catalog_retained_source import retained_response

MAX_BODY = 262144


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
        run = runs.get(report["run_id"])
        need(isinstance(run, dict), "report run is absent")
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
            need(0 < len(body) <= MAX_BODY, "captured source exceeds its byte bound",
                 "lineage_limit_exceeded")
            obs.recheck()  # Only this selected response, never shared mutable state.
            return body
        if recovery.get("source_id") != source["source_id"]:
            return None
        run_id = report["run_id"]
        need(
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", run_id),
            "registered run basename is invalid",
        )
        run = self.__root / "delivery" / run_id
        owned_unlinked_path(self.__root, run)
        obs = BoundObservation(run)
        rows = seal.get("input_observations")
        need(
            isinstance(rows, list) and len(rows) <= 4096,
            "registered source observation manifest is invalid",
        )
        assert isinstance(rows, list)
        selected: dict[str, dict] = {}
        for row in rows:
            need(
                isinstance(row, dict) and isinstance(row.get("artifact"), str),
                "source observation row is invalid",
            )
            key = row["artifact"]
            need(
                key not in selected,
                "source observation manifest has duplicate artifacts",
            )
            selected[key] = row
        # These roles are fixed by the admitted schema, never chosen from a
        # caller path, a directory scan or a filename supplied by the source.
        names = {
            "body": "execution/web-capture-q3-2026/source.markdown",
            "transport": "execution/web-capture-q3-2026/tool-response.json",
            "observation": "execution/web-capture-q3-2026/acquisition-observation.json",
            "event": "execution/company-release-capture-event.json",
            "source": "execution/company-release-q3-2026-source.json",
        }
        blobs: dict[str, bytes] = {}
        for role, relative in names.items():
            entry = selected.get("delivery/" + run_id + "/" + relative)
            need(isinstance(entry, dict), "registered source observation is missing")
            assert isinstance(entry, dict)
            if role == "body":
                need(
                    type(entry.get("bytes")) is int and 0 < entry["bytes"] <= MAX_BODY,
                    "captured source exceeds its registered byte bound",
                    "lineage_limit_exceeded",
                )
            raw = obs.read(run / relative)
            need(
                type(entry.get("bytes")) is int
                and entry["bytes"] == len(raw)
                and entry.get("sha256") == hashlib.sha256(raw).hexdigest(),
                "registered captured source bytes changed",
            )
            blobs[role] = raw
        body = blobs["body"]
        need(
            0 < len(body) <= MAX_BODY,
            "captured source exceeds its byte bound",
            "lineage_limit_exceeded",
        )
        try:
            decoded = body.decode("utf-8", errors="strict")
            parsed = {
                key: read_recorded_object(value) for key, value in blobs.items() if key != "body"
            }
        except (ValueError, UnicodeError) as exc:
            raise CatalogError(
                "lineage_evidence_mismatch", "captured source is not strict UTF-8 data"
            ) from exc
        capture = source.get("capture", {})
        need(isinstance(capture, dict), "source capture is not typed metadata")
        assert isinstance(capture, dict)
        event = parsed["event"]
        response = parsed["transport"]
        observation = parsed["observation"]
        need(
            isinstance(response, dict)
            and isinstance(response.get("results"), list)
            and len(response["results"]) == 1
            and response.get("failed_results") == [],
            "captured source response is not complete",
        )
        page = response["results"][0]
        need(
            isinstance(page, dict)
            and page.get("raw_content") == decoded
            and page.get("url") == source.get("url")
            and page.get("title") == source.get("title"),
            "captured source does not bind its actual tool body",
        )
        body_sha = hashlib.sha256(body).hexdigest()
        transport_sha = hashlib.sha256(blobs["transport"]).hexdigest()
        need(
            canonical_sha256(parsed["source"])
            == canonical_sha256(source)
            == recovery.get("source_record_sha256"),
            "captured source record differs from registered input",
        )
        need(
            body_sha
            == capture.get("snapshot_sha256")
            == recovery.get("snapshot_sha256")
            == event.get("retrieved_markdown_sha256")
            and transport_sha
            == recovery.get("transport_sha256")
            == event.get("response_artifact_sha256")
            and canonical_sha256(event)
            == recovery.get("capture_event_sha256")
            == capture.get("host_receipt", {}).get("event_sha256"),
            "captured source registered hashes disagree",
        )
        request = event.get("request")
        need(
            isinstance(request, dict)
            and request.get("query_omitted") is True
            and request.get("urls") == [source.get("url")]
            and request.get("format") == "markdown"
            and request == observation.get("request"),
            "captured source observation targets another source",
        )
        need(
            event.get("request_id")
            == observation.get("request_id")
            == response.get("request_id")
            == capture.get("tool_call_id")
            and event.get("tool") == observation.get("tool") == capture.get("tool_name")
            and event.get("raw_artifact_kind")
            == "tool-returned complete markdown; not raw HTML",
            "captured source event disagrees with its receipt",
        )
        obs.recheck()  # Only the five selected source files, not mutable registry/ledger.
        return body
