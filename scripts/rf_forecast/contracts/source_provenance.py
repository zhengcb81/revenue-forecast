"""HTTP provenance or an exact CWP original, without inventing a URL.

The shared original DTO owner supplies the same rules at source preparation
and persisted forecast input. This layer does no IO or source discovery.
"""

from __future__ import annotations
from datetime import date
from typing import Any
from rf_forecast.contracts.evidence import (
    ForecastInputError,
    check,
    valid_source_url,
    validate_source_capture,
)
from rf_forecast.contracts.source_clock import InformationEligibility
from rf_forecast.contracts.company_wiki_original import (
    OriginalProvenanceError,
    validate_ref,
    validate_receipt,
    validate_manifest,
)

_FORBIDDEN = {
    "path",
    "canonical_path",
    "relative_path",
    "storage_path",
    "root_path",
    "filesystem_path",
}


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ForecastInputError(f"original provenance requires {label}")
    if _FORBIDDEN.intersection(value):
        raise ForecastInputError(
            f"original provenance {label} contains a physical path"
        )
    return value


def _same(actual: Any, expected: Any, label: str) -> None:
    if actual != expected or type(actual) is not type(expected):
        raise ForecastInputError(f"original provenance {label} mismatch")


def _validate_optional_source_ref(source: dict[str, Any], capture: dict[str, Any] | None) -> None:
    if source.get("source_ref") is None:
        return
    ref = validate_ref(source["source_ref"])
    if isinstance(capture, dict) and capture.get("snapshot_sha256") is not None:
        _same(
            capture.get("snapshot_sha256"),
            ref["content_sha256"],
            "capture.snapshot_sha256",
        )


def _verified_original_binding(source: dict[str, Any], as_of: date) -> None:
    _object(source, "source")
    capture = _object(source.get("capture"), "capture")
    _validate_optional_source_ref(source, capture)
    raw_trace = source.get("company_wiki_trace")
    if raw_trace is None:
        return
    trace = _object(raw_trace, "company_wiki_trace")
    ref = validate_ref(trace.get("source_ref")) if trace.get("source_ref") is not None else None
    receipt: dict[str, Any] | None = None
    if trace.get("read_receipt") is not None:
        if ref is None:
            raise ForecastInputError("original provenance requires source_ref")
        receipt = validate_receipt(trace["read_receipt"], ref)
    if trace.get("source_manifest") is not None:
        if ref is None:
            raise ForecastInputError("original provenance requires source_ref")
        manifest, _ = validate_manifest(
            trace["source_manifest"],
            ref,
            as_of,
            availability_evidence=receipt.get("availability_evidence") if receipt else None,
            current_read_at=receipt["read_at"] if receipt else None,
        )
        if manifest["source_url"] is not None:
            raise ForecastInputError(
                "original provenance null URL differs from source manifest"
            )
        _same(manifest["published_date"], source.get("published_date"), "published_date")
    if ref is not None:
        _same(
            capture.get("snapshot_sha256"), ref["content_sha256"], "capture.snapshot_sha256"
        )
        if receipt is not None or trace.get("source_manifest") is not None:
            _same(source.get("source_id"), ref["source_id"], "source_id")
    if capture.get("capture_method") is not None and capture.get("capture_method") != "local_document":
        raise ForecastInputError("original provenance requires local_document capture")
    host = capture.get("host_receipt")
    if host is not None:
        host = _object(host, "capture.host_receipt")
        if ref is not None and host.get("event_sha256") is not None:
            _same(
                host.get("event_sha256"),
                ref["content_sha256"],
                "capture.host_receipt.event_sha256",
            )


def validate_source_provenance(
    source: dict[str, Any],
    as_of: date,
    *,
    require_capture: bool = False,
    validate_present_capture: bool = False,
    information_eligibility: InformationEligibility | None = None,
) -> None:
    """Preserve collector semantics; validate HTTP or local capture provenance."""
    try:
        url = source.get("url")
        local_original = url is None
        if local_original:
            _verified_original_binding(source, as_of)
        else:
            if not valid_source_url(url):
                raise ForecastInputError(
                    f"invalid, search-page, or placeholder URL for {source.get('source_id')}"
                )
            capture = source.get("capture")
            _validate_optional_source_ref(
                source, capture if isinstance(capture, dict) else None
            )
        if local_original or require_capture or (validate_present_capture and source.get("capture") is not None):
            validate_source_capture(
                source, as_of, information_eligibility=information_eligibility
            )
    except (OriginalProvenanceError, ForecastInputError) as exc:
        check(False, str(exc))
