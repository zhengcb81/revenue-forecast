"""Pure company-wiki original DTO rules shared by preparation and evidence.

No provider, filesystem, identity refresh, access approval or forecast logic.
Legacy opaque document IDs and reader 2.1/2.2 shapes retain their exact rules.
"""

from __future__ import annotations
from datetime import date, datetime
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any
from rf_forecast.contracts.evidence import valid_source_url
from rf_forecast.contracts.source_clock import (
    InformationEligibility,
    SourceClockError,
    qualify_source_information,
    validate_availability_evidence,
    validate_source_events,
)
from rf_forecast.sources.source_period_semantics import valid_fiscal_year


class OriginalProvenanceError(ValueError):
    """The supplied original DTO contradicts the existing CWP source contract."""


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PROMPT_INJECTION_STATUSES = {"not_reviewed", "not_detected", "detected_and_ignored"}
SOURCE_READER_TOOL = "company-wiki-source-version-reader"

_REF_FIELDS = {
    "schema_version",
    "document_id",
    "source_id",
    "content_sha256",
    "byte_size",
    "mime_type",
}
_RECEIPT_FIELDS = {
    "schema_version",
    "status",
    "document_id",
    "source_id",
    "content_sha256",
    "byte_size",
    "read_at",
}
_OPTIONAL_RECEIPT_FIELDS = {"review", "extensions", "policy_sha256", "source_read_policy_sha256"}
_MANIFEST_FIELDS = {
    "document_id",
    "source_id",
    "content_sha256",
    "byte_size",
    "mime_type",
    "title",
    "document_kind",
    "published_date",
    "source_url",
    "retrieved_at",
    "collector_name",
    "collector_version",
    "canonical_entity_id",
    "display_name",
    "market",
    "security_id",
    "fiscal_year",
    "fiscal_period",
    "period_end",
    "form_type",
    "provider",
    "provider_document_id",
    "language",
}
_REVIEW_FIELDS = {
    "status",
    "source_sha256",
    "evidence_sha256",
    "policy_hash",
    "reviewed_at",
}
_OUTCOMES = {"reused_existing", "reused_after_discovery", "downloaded_new"}
_FORBIDDEN_LOCATION_FIELDS = {
    "path",
    "canonical_path",
    "relative_path",
    "storage_path",
    "canonical_location_id",
    "root_path",
    "filesystem_path",
}
_TOOL_NAME = "company-wiki-source-version-reader"


def _required_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise OriginalProvenanceError(f"{field_name} must be non-empty trimmed text")
    return value


def _iso_date(value: Any, field_name: str) -> date:
    text = _required_text(value, field_name)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise OriginalProvenanceError(f"{field_name} must use YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise OriginalProvenanceError(f"{field_name} must be canonical YYYY-MM-DD")
    return parsed


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OriginalProvenanceError(f"{label} must be an object")
    return value


def _same(actual: Any, expected: Any, label: str) -> None:
    if type(actual) is not type(expected) or actual != expected:
        raise OriginalProvenanceError(f"{label} mismatch")


def _aware_datetime(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise OriginalProvenanceError(f"{label} must be timezone-aware")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OriginalProvenanceError(f"{label} must be timezone-aware") from exc
    offset = parsed.utcoffset()
    if parsed.tzinfo is None or offset is None:
        raise OriginalProvenanceError(f"{label} must be timezone-aware")
    if offset.total_seconds() != 0:
        raise OriginalProvenanceError(f"{label} must be UTC")
    return parsed


def _validate_ref_schema(ref: dict[str, Any]) -> None:
    # RF-G14: tolerant reader; new CWP fields are carried through.
    if not _REF_FIELDS <= set(ref) or ref.get("schema_version") != "2.0":
        raise OriginalProvenanceError("source_ref fields/schema are unsupported")


def _validate_ref_metadata(ref: dict[str, Any]) -> None:
    for field in ("document_id", "source_id", "mime_type"):
        _required_text(ref.get(field), f"source_ref.{field}")


def _validate_ref_digest_and_size(ref: dict[str, Any]) -> None:
    digest = ref.get("content_sha256")
    if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
        raise OriginalProvenanceError("source_ref content_sha256 is invalid")
    size = ref.get("byte_size")
    if type(size) is not int or size < 0:
        raise OriginalProvenanceError("source_ref byte_size is invalid")


def validate_ref(source_ref: Any) -> dict[str, Any]:
    ref = _object(source_ref, "source_ref")
    _validate_ref_schema(ref)
    if has_original_location_fields(ref):
        raise OriginalProvenanceError("source_ref contains a storage location")
    _validate_ref_metadata(ref)
    _validate_ref_digest_and_size(ref)
    return ref


def validate_receipt(
    receipt_value: Any, ref: dict[str, Any], *, expected_version: str | None = None,
) -> dict[str, Any]:
    receipt = _object(receipt_value, "read_receipt")
    version = receipt.get("schema_version")
    if version not in ("2.1", "2.2") or (expected_version is not None and version != expected_version):
        raise OriginalProvenanceError("source read receipt version is unsupported")
    expected = _RECEIPT_FIELDS if version == "2.1" else _RECEIPT_FIELDS | {"availability_evidence"}
    if set(receipt) - _OPTIONAL_RECEIPT_FIELDS != expected:
        raise OriginalProvenanceError("source read receipt fields are invalid")
    if receipt.get("status") != "ok":
        raise OriginalProvenanceError("source read receipt is not successful")
    for field in ("document_id", "source_id", "content_sha256", "byte_size"):
        _same(receipt.get(field), ref[field], f"source read receipt {field}")
    for field in ("policy_sha256", "source_read_policy_sha256"):
        if field in receipt:
            value = receipt.get(field)
            if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
                raise OriginalProvenanceError(f"source read receipt {field} is invalid")
    _aware_datetime(receipt.get("read_at"), "source read receipt read_at")
    try:
        validate_availability_evidence(
            receipt.get("availability_evidence"), ref["content_sha256"]
        )
    except SourceClockError as exc:
        raise OriginalProvenanceError(str(exc)) from exc
    if "extensions" in receipt and not isinstance(receipt["extensions"], dict):
        # Unknown diagnostics do not change the verified read.
        return {key: value for key, value in receipt.items() if key != "extensions"}
    return receipt


def _validate_manifest_identity(
    manifest: dict[str, Any],
    ref: dict[str, Any],
) -> None:
    fields = ("document_id", "source_id", "content_sha256", "byte_size", "mime_type")
    for field in fields:
        _same(manifest.get(field), ref[field], f"source manifest {field}")


def _validate_manifest_metadata(manifest: dict[str, Any]) -> None:
    title = manifest.get("title")
    if title is not None and not isinstance(title, str):
        raise OriginalProvenanceError("source manifest title must be text or null")
    _required_text(manifest.get("document_kind"), "source manifest document_kind")
    if not valid_fiscal_year(manifest["document_kind"], manifest.get("fiscal_year")):
        raise OriginalProvenanceError("source manifest fiscal_year is invalid")
    fields = (
        "collector_name",
        "collector_version",
        "canonical_entity_id",
        "display_name",
        "market",
        "security_id",
        "form_type",
        "fiscal_period",
        "provider",
        "provider_document_id",
        "language",
    )
    for field in fields:
        if manifest.get(field) is not None:
            _required_text(manifest[field], f"source manifest {field}")


def _validate_manifest_dates(
    manifest: dict[str, Any],
    as_of: date,
    *,
    availability_evidence: Any = None,
    current_read_at: str | None = None,
) -> InformationEligibility:
    try:
        information = qualify_source_information(
            source_sha256=manifest["content_sha256"],
            published_date=manifest.get("published_date"),
            as_of=as_of,
            availability_evidence=availability_evidence,
        )
        validate_source_events(
            eligibility=information,
            original_retrieved_at=manifest.get("retrieved_at"),
            current_read_at=current_read_at,
        )
    except SourceClockError as exc:
        raise OriginalProvenanceError(str(exc)) from exc
    period_end = manifest.get("period_end")
    if (
        period_end is not None
        and information.available_by is not None
        and _iso_date(period_end, "source manifest period_end")
        > information.available_by
    ):
        label = (
            "publication"
            if information.published_date is not None
            else "verified availability"
        )
        raise OriginalProvenanceError(f"source manifest period ends after {label}")
    return information


def _validate_manifest_url(manifest: dict[str, Any]) -> None:
    if manifest.get("source_url") is None:
        return
    source_url = _required_text(
        manifest.get("source_url"), "source manifest source_url"
    )
    if not valid_source_url(source_url):
        raise OriginalProvenanceError("source manifest source_url is invalid")


def validate_manifest(
    manifest_value: Any,
    ref: dict[str, Any],
    as_of: date,
    *,
    availability_evidence: Any = None,
    current_read_at: str | None = None,
) -> tuple[dict[str, Any], InformationEligibility]:
    manifest = _object(manifest_value, "source_manifest")
    # RF-G14: required CWP manifest fields must exist; extensions are tolerated.
    if not _MANIFEST_FIELDS <= set(manifest):
        raise OriginalProvenanceError("source manifest fields are invalid")
    if has_original_location_fields(manifest):
        raise OriginalProvenanceError("source manifest contains a storage location")
    _validate_manifest_identity(manifest, ref)
    _validate_manifest_metadata(manifest)
    published = _validate_manifest_dates(
        manifest,
        as_of,
        availability_evidence=availability_evidence,
        current_read_at=current_read_at,
    )
    _validate_manifest_url(manifest)
    return manifest, published


_UNSPECIFIED_YEAR = object()


@dataclass(frozen=True, init=False)
class VerifiedOriginalRead:
    """One immutable, source-owned verification result; not a permission token.

    Nested public dictionaries are materialized from frozen bytes. Callers may
    edit those copies but cannot change the verified read being composed.
    """
    body: bytes
    _ref: bytes
    _receipt: bytes
    _manifest: bytes
    information: InformationEligibility
    as_of: date

    def __init__(self):
        raise TypeError("raw source data must pass verify_original_read")

    @property
    def source_ref(self) -> dict:
        return json.loads(self._ref)

    @property
    def read_receipt(self) -> dict:
        return json.loads(self._receipt)

    @property
    def manifest(self) -> dict:
        return json.loads(self._manifest)

    def __iter__(self):
        # Preserve the public reader's historical body, receipt, manifest unpack.
        return iter((self.body, self.read_receipt, self.manifest))


def verify_original_read(*, body: bytes, source_ref: dict, receipt: dict,
                         manifest: dict, as_of: date,
                         expected_fiscal_year: Any = _UNSPECIFIED_YEAR,
                         expected_receipt_version: str | None = None,
                         reverify_bytes: bool = True) -> VerifiedOriginalRead:
    """Trust the already verified read receipt only where the caller declares it.

    The trusted CWP CLI path supplies bytes whose ``read_receipt`` was verified
    upstream and passes ``reverify_bytes=False``; re-hashing a whole (possibly
    100 MB) original is redundant there. Every other byte source keeps the full
    SHA-256 check, and ``--reverify-bytes`` restores it explicitly.
    """
    ref = validate_ref(source_ref)
    read = validate_receipt(receipt, ref, expected_version=expected_receipt_version)
    observed, information = validate_manifest(manifest, ref, as_of,
        availability_evidence=read.get("availability_evidence"), current_read_at=read["read_at"])
    if expected_fiscal_year is not _UNSPECIFIED_YEAR:
        if type(observed["fiscal_year"]) is not type(expected_fiscal_year) or observed["fiscal_year"] != expected_fiscal_year:
            raise OriginalProvenanceError("fiscal_year_mismatch: source manifest fiscal_year mismatch")
    if not isinstance(body, bytes) or len(body) != ref["byte_size"]:
        raise OriginalProvenanceError("source_bytes_mismatch: source bytes SHA-256/size mismatch")
    if reverify_bytes and hashlib.sha256(body).hexdigest() != ref["content_sha256"]:
        raise OriginalProvenanceError("source_bytes_mismatch: source bytes SHA-256/size mismatch")
    result = object.__new__(VerifiedOriginalRead)
    for key, value in (("body", body), ("_ref", ref), ("_receipt", read), ("_manifest", observed),
                       ("information", information), ("as_of", as_of)):
        object.__setattr__(result, key, json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
                           if key in {"_ref", "_receipt", "_manifest"} else value)
    return result


def has_original_location_fields(metadata: Any) -> bool:
    """The public original-reference envelope carries no private path, at any depth.

    RF-G14 makes the readers tolerant of new CWP fields, so the location guard
    must walk the whole structure instead of only its top-level keys.
    """
    pending = [metadata]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if not _FORBIDDEN_LOCATION_FIELDS.isdisjoint(value):
                return True
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def is_original_resolution_outcome(value: Any) -> bool:
    return isinstance(value, str) and value in _OUTCOMES
