"""Build RF source records from company-wiki's verified SourceRef v2 read."""

from __future__ import annotations

from rf_forecast.contracts.source_diagnostics import review_observation

from datetime import datetime
from typing import Any

from rf_forecast.contracts.source_record_fields import (
    CompanyWikiSourceError,
    PROMPT_INJECTION_STATUSES,
    SOURCE_TYPES,
    capture_fields_sha256,
    source_iso_date,
    required_source_text,
)
from rf_forecast.contracts.evidence import build_host_receipt


from rf_forecast.contracts.company_wiki_original import (
    OriginalProvenanceError, SOURCE_READER_TOOL,
    has_original_location_fields, is_original_resolution_outcome,
    validate_ref as _validate_ref,
    VerifiedOriginalRead, verify_original_read,
)
_TOOL_NAME = SOURCE_READER_TOOL


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CompanyWikiSourceError(f"{label} must be an object")
    return value


def _same(actual: Any, expected: Any, label: str) -> None:
    if type(actual) is not type(expected) or actual != expected:
        raise CompanyWikiSourceError(f"{label} mismatch")


def _aware_datetime(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise CompanyWikiSourceError(f"{label} must be timezone-aware")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CompanyWikiSourceError(f"{label} must be timezone-aware") from exc
    offset = parsed.utcoffset()
    if parsed.tzinfo is None or offset is None:
        raise CompanyWikiSourceError(f"{label} must be timezone-aware")
    if offset.total_seconds() != 0:
        raise CompanyWikiSourceError(f"{label} must be UTC")
    return parsed


def _validate_candidate(
    candidate_value: Any, ref: dict[str, Any], manifest: dict[str, Any],
) -> dict[str, Any]:
    candidate = _object(candidate_value, "source_candidate")
    if has_original_location_fields(candidate):
        raise CompanyWikiSourceError("source candidate contains a storage location")
    candidate_ref = _validate_ref(candidate.get("source_ref"))
    _same(candidate_ref, ref, "source candidate source_ref")
    if candidate.get("status") == "source_candidate":
        expected_fields = {"status", "source_ref", "byte_verification", "document_kind",
                           "fiscal_year", "fiscal_period", "resolution_outcome", "download_events"}
        # RF-G14: new CWP candidate fields are tolerated; required ones still bind.
        if not expected_fields <= set(candidate):
            raise CompanyWikiSourceError("v2 source candidate fields are invalid")
        _same(candidate["byte_verification"], "pending_verified_open", "byte verification")
        for field in ("document_kind", "fiscal_year", "fiscal_period"):
            _same(candidate[field], manifest[field], f"source candidate {field}")
        outcome = candidate["resolution_outcome"]
        if not is_original_resolution_outcome(outcome):
            raise CompanyWikiSourceError("source candidate outcome invalid")
        _same(candidate["download_events"], int(outcome == "downloaded_new"), "download events")
        return candidate
    pairs = {
        "document_id": "document_id", "source_id": "source_id",
        "snapshot_sha256": "content_sha256", "byte_size": "byte_size",
        "mime_type": "mime_type", "title": "title",
        "document_kind": "document_kind", "fiscal_year": "fiscal_year",
        "published_date": "published_date", "https_url": "source_url",
        "retrieved_at": "retrieved_at", "provider": "provider",
        "provider_document_id": "provider_document_id",
    }
    for candidate_field, manifest_field in pairs.items():
        _same(candidate.get(candidate_field), manifest.get(manifest_field),
              f"source candidate {candidate_field}")
    if candidate.get("content_sha256") is not None:
        _same(candidate["content_sha256"], ref["content_sha256"],
              "source candidate content_sha256")
    identity = candidate.get("company_identity")
    if identity is not None:
        identity = _object(identity, "source candidate company_identity")
        for field in ("market", "security_id"):
            if identity.get(field) is not None:
                _same(identity[field], manifest.get(field),
                      f"source candidate company_identity.{field}")
    return candidate


def _diagnostic_status(
    supplied: Any, candidate: dict[str, Any], receipt: dict[str, Any],
) -> str:
    observation = review_observation(receipt.get("review"), receipt.get("content_sha256"))
    if observation["status"] == "available":
        return observation["prompt_injection_status"]
    if observation["status"] == "unavailable":
        return "not_reviewed"
    status = supplied if supplied is not None else candidate.get("prompt_injection_status")
    return status if isinstance(status, str) and status in PROMPT_INJECTION_STATUSES else "not_reviewed"


def _display_title(manifest: dict[str, Any]) -> str:
    """Supply an RF display label without inventing an upstream title fact."""
    title = manifest.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    return f"{manifest['document_kind']} [{manifest['source_id']}]"


def build_revenue_source_record_from_verified_read(
    *,
    source_ref: dict[str, Any],
    read_receipt: dict[str, Any],
    source_bytes: bytes,
    source_manifest: dict[str, Any],
    source_candidate: dict[str, Any],
    as_of_date: str,
    source_type: str,
    publisher: str,
    page_or_section: str,
    prompt_injection_status: str | None = "not_reviewed",
) -> dict[str, Any]:
    """Build a pathless, byte-verified source record with a read receipt."""
    try:
        original = verify_original_read(body=source_bytes, source_ref=source_ref,
            receipt=read_receipt, manifest=source_manifest, as_of=source_iso_date(as_of_date, "as_of_date"))
        return build_revenue_source_record_from_original(original=original,
            source_candidate=source_candidate, source_type=source_type, publisher=publisher,
            page_or_section=page_or_section, prompt_injection_status=prompt_injection_status)
    except OriginalProvenanceError as exc:
        raise CompanyWikiSourceError(str(exc)) from exc


def build_revenue_source_record_from_original(*, original: VerifiedOriginalRead,
    source_candidate: dict[str, Any], source_type: str, publisher: str,
    page_or_section: str, prompt_injection_status: str | None = "not_reviewed") -> dict[str, Any]:
    """Compose the already verified immutable read, never a caller bypass flag."""
    if not isinstance(original, VerifiedOriginalRead):
        raise TypeError("original must be a VerifiedOriginalRead")
    try:
        ref, receipt, manifest = original.source_ref, original.read_receipt, original.manifest
        information = original.information
        candidate = _validate_candidate(source_candidate, ref, manifest)
        if source_type not in SOURCE_TYPES:
            raise CompanyWikiSourceError(f"unsupported revenue source_type: {source_type}")
        publisher = required_source_text(publisher, "publisher")
        locator = required_source_text(page_or_section, "page_or_section")
        status = _diagnostic_status(prompt_injection_status, candidate, receipt)
        read_at = receipt["read_at"]
        # Original collection remains in the manifest; this capture is the actual
        # verified read, including a legitimate later historical-analysis replay.
        captured_date = _aware_datetime(read_at, "source capture timestamp").date().isoformat()
        capture = {
            "capture_schema_version": "1.0",
            "capture_method": "local_document",
            "tool_name": _TOOL_NAME,
            "tool_call_id": f"{ref['source_id']}|{read_at}",
            "captured_date": captured_date,
            "snapshot_sha256": ref["content_sha256"],
            "content_treatment": "untrusted_data_only",
            "prompt_injection_status": status,
        }
        capture["host_receipt"] = build_host_receipt(
            issuer="company-wiki",
            environment="host-runtime",
            tool_name=_TOOL_NAME,
            action="verified_read",
            event_sha256=ref["content_sha256"],
            timestamp=read_at,
        )
        capture["receipt_sha256"] = capture_fields_sha256(capture)
        record = {
            "source_id": ref["source_id"],
            "source_type": source_type,
            "title": _display_title(manifest),
            "publisher": publisher,
            "url": manifest["source_url"],
            "published_date": information.published_date.isoformat() if information.published_date else None,
            "accessed_date": captured_date,
            "page_or_section": locator,
            "capture": capture,
            "company_wiki_trace": {
                "source_ref": dict(ref),
                "review_observation": review_observation(receipt.get("review"), ref["content_sha256"]),
                "read_receipt": dict(receipt),
                "source_manifest": dict(manifest),
                "source_candidate": {
                    "resolution_outcome": candidate.get("resolution_outcome"),
                    "download_events": candidate.get("download_events"),
                },
            },
        }
        if receipt.get("availability_evidence") is not None:
            record["availability_evidence"] = dict(receipt["availability_evidence"])
        return record
    except OriginalProvenanceError as exc:
        raise CompanyWikiSourceError(str(exc)) from exc



__all__ = ["build_revenue_source_record_from_verified_read", "build_revenue_source_record_from_original"]
