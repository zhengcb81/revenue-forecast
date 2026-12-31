"""Recompute and sync schema input-side hashes.

The schema input embeds a small hash ring. Only two layers are *computable*
from the input itself; the other two are opaque external fingerprints that must
be *copied* from the source capture, never recomputed:

  1. ``source.capture.receipt_sha256`` = ``canonical_sha256(capture without receipt_sha256)``
  2. ``claim.excerpt_sha256``           = ``text_sha256(excerpt)``           (stripped)
  3. ``claim.capture_receipt_sha256``   = its source capture's ``receipt_sha256`` (copy)
  4. ``claim.content_sha256``           = its source capture's ``snapshot_sha256`` (copy)

``snapshot_sha256`` is opaque (produced by the capture tool); this tool never
overwrites it. The canonical serialization is reused verbatim from
``contracts.evidence`` so recomputed hashes match the engine byte-for-byte.

CLI mirrors ``revenue_forecast.py``: positional input path, exit 0 on success /
exit 2 on expected error or detected drift in ``--check`` mode.
"""
from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry
from rf_forecast.observability.rf_local_diagnostics import redact_text

import json
import re
import sys
from pathlib import Path
from typing import Any

from rf_forecast.contracts.evidence import (  # noqa: F401
    SIGNATURE_FIELDS,
    ForecastInputError,
    canonical_sha256,
    text_sha256,
)

_HEX64 = re.compile(r"[0-9a-f]{64}")


def _expected_host_receipt_sha256(capture: dict[str, Any]) -> str | None:
    """Recompute unsigned capture.host_receipt.receipt_sha256 when present.

    Signed host receipts (carrying Ed25519 signature/public_key_fingerprint) are
    never rewritten because mutating them would invalidate the signature.
    """
    host_receipt = capture.get("host_receipt")
    if not isinstance(host_receipt, dict):
        return None
    if host_receipt.get("receipt_sha256") is None:
        return None
    if SIGNATURE_FIELDS & set(host_receipt):
        return None
    payload = {
        key: value
        for key, value in host_receipt.items()
        if key != "receipt_sha256" and key not in SIGNATURE_FIELDS
    }
    return canonical_sha256(payload)


def _corrected_receipts(data: dict[str, Any]) -> dict[Any, str]:
    """Map each source_id whose capture carries receipt_sha256 to its recomputed hash.

    Minimal captures (``{captured_date, snapshot_sha256}``) omit ``receipt_sha256``
    and stay omitted rather than having a ceremony receipt hash fabricated.
    When an unsigned ``host_receipt`` is present, compute the outer receipt hash
    against the synced ``host_receipt.receipt_sha256`` so one pass converges.
    """
    receipts: dict[Any, str] = {}
    for source in data.get("sources", []):
        if not isinstance(source, dict):
            continue
        capture = source.get("capture")
        if not isinstance(capture, dict):
            continue
        if capture.get("receipt_sha256") is None:
            continue
        payload = {key: value for key, value in capture.items() if key != "receipt_sha256"}
        expected_host = _expected_host_receipt_sha256(capture)
        if expected_host is not None and isinstance(payload.get("host_receipt"), dict):
            payload["host_receipt"] = {**payload["host_receipt"], "receipt_sha256": expected_host}
        receipts[source.get("source_id")] = canonical_sha256(payload)
    return receipts


def _source_by_id(data: dict[str, Any]) -> dict[Any, dict[str, Any]]:
    return {
        source.get("source_id"): source
        for source in data.get("sources", [])
        if isinstance(source, dict)
    }


def _format_warnings(data: dict[str, Any]) -> list[str]:
    """Opaque snapshot hashes are not recomputed; only surface malformed ones."""
    warnings: list[str] = []
    for i, source in enumerate(data.get("sources", [])):
        capture = source.get("capture") if isinstance(source, dict) else None
        if isinstance(capture, dict):
            snapshot = capture.get("snapshot_sha256")
            if not (isinstance(snapshot, str) and _HEX64.fullmatch(snapshot)):
                warnings.append(f"sources[{i}].capture.snapshot_sha256 is not a 64-hex digest (opaque, left unchanged)")
    return warnings


def find_hash_drift(data: dict[str, Any]) -> list[dict[str, str]]:
    """Return one entry per input-side hash whose stored value != recomputed value."""
    drift: list[dict[str, str]] = []
    corrected_receipts = _corrected_receipts(data)

    for i, source in enumerate(data.get("sources", [])):
        capture = source.get("capture") if isinstance(source, dict) else None
        if not isinstance(capture, dict):
            continue
        expected_host = _expected_host_receipt_sha256(capture)
        host_receipt = capture.get("host_receipt")
        if (
            expected_host is not None
            and isinstance(host_receipt, dict)
            and host_receipt.get("receipt_sha256") != expected_host
        ):
            drift.append({
                "path": f"sources[{i}].capture.host_receipt.receipt_sha256",
                "kind": "host_receipt",
                "stored": str(host_receipt.get("receipt_sha256")),
                "expected": expected_host,
            })
        expected = corrected_receipts.get(source.get("source_id"))
        if expected is not None and capture.get("receipt_sha256") != expected:
            drift.append({
                "path": f"sources[{i}].capture.receipt_sha256",
                "kind": "capture_receipt",
                "stored": str(capture.get("receipt_sha256")),
                "expected": str(expected),
            })

    source_by_id = _source_by_id(data)
    for i, claim in enumerate(data.get("evidence_claims", [])):
        if not isinstance(claim, dict):
            continue
        expected_excerpt = text_sha256(str(claim.get("excerpt", "")))
        if claim.get("excerpt_sha256") != expected_excerpt:
            drift.append({
                "path": f"evidence_claims[{i}].excerpt_sha256",
                "kind": "claim_excerpt",
                "stored": str(claim.get("excerpt_sha256")),
                "expected": expected_excerpt,
            })
        capture = source_by_id.get(claim.get("source_id"), {}).get("capture")
        if not isinstance(capture, dict):
            continue
        expected_receipt = corrected_receipts.get(claim.get("source_id"))
        if expected_receipt is not None and claim.get("capture_receipt_sha256") != expected_receipt:
            drift.append({
                "path": f"evidence_claims[{i}].capture_receipt_sha256",
                "kind": "claim_capture_receipt",
                "stored": str(claim.get("capture_receipt_sha256")),
                "expected": expected_receipt,
            })
        elif expected_receipt is None and claim.get("capture_receipt_sha256") is not None:
            drift.append({
                "path": f"evidence_claims[{i}].capture_receipt_sha256",
                "kind": "claim_capture_receipt",
                "stored": str(claim.get("capture_receipt_sha256")),
                "expected": "None",
            })
        expected_snapshot = capture.get("snapshot_sha256")
        if claim.get("content_sha256") != expected_snapshot:
            drift.append({
                "path": f"evidence_claims[{i}].content_sha256",
                "kind": "claim_content",
                "stored": str(claim.get("content_sha256")),
                "expected": str(expected_snapshot),
            })
    return drift


def apply_hash_fixes(data: dict[str, Any]) -> list[str]:
    """Recompute and sync every drifting input-side hash in place; return changed paths."""
    changes: list[str] = []
    corrected_receipts = _corrected_receipts(data)

    for i, source in enumerate(data.get("sources", [])):
        capture = source.get("capture") if isinstance(source, dict) else None
        if not isinstance(capture, dict):
            continue
        expected_host = _expected_host_receipt_sha256(capture)
        host_receipt = capture.get("host_receipt")
        if (
            expected_host is not None
            and isinstance(host_receipt, dict)
            and host_receipt.get("receipt_sha256") != expected_host
        ):
            host_receipt["receipt_sha256"] = expected_host
            changes.append(f"sources[{i}].capture.host_receipt.receipt_sha256")
        expected = corrected_receipts.get(source.get("source_id"))
        if expected is not None and capture.get("receipt_sha256") != expected:
            capture["receipt_sha256"] = expected
            changes.append(f"sources[{i}].capture.receipt_sha256")

    source_by_id = _source_by_id(data)
    for i, claim in enumerate(data.get("evidence_claims", [])):
        if not isinstance(claim, dict):
            continue
        expected_excerpt = text_sha256(str(claim.get("excerpt", "")))
        if claim.get("excerpt_sha256") != expected_excerpt:
            claim["excerpt_sha256"] = expected_excerpt
            changes.append(f"evidence_claims[{i}].excerpt_sha256")
        capture = source_by_id.get(claim.get("source_id"), {}).get("capture")
        if not isinstance(capture, dict):
            continue
        expected_receipt = corrected_receipts.get(claim.get("source_id"))
        if expected_receipt is not None and claim.get("capture_receipt_sha256") != expected_receipt:
            claim["capture_receipt_sha256"] = expected_receipt
            changes.append(f"evidence_claims[{i}].capture_receipt_sha256")
        elif expected_receipt is None and claim.get("capture_receipt_sha256") is not None:
            claim.pop("capture_receipt_sha256", None)
            changes.append(f"evidence_claims[{i}].capture_receipt_sha256")
        expected_snapshot = capture.get("snapshot_sha256")
        if claim.get("content_sha256") != expected_snapshot:
            claim["content_sha256"] = expected_snapshot
            changes.append(f"evidence_claims[{i}].content_sha256")
    return changes


@observed_entry
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    parser = DiagnosticParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path, help="input JSON path (see contracts.constants.FORECAST_SCHEMA_VERSION)")
    parser.add_argument("--output", type=Path, help="write fixed JSON here instead of in place")
    parser.add_argument("--check", action="store_true", help="report drift only, write nothing (exit 2 on drift)")
    parser.add_argument("--dry-run", action="store_true", help="print planned fixes, write nothing")
    args = parser.parse_args(argv)

    try:
        raw_bytes = args.input.read_bytes()
        if raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw_bytes.decode("utf-16")
        else:
            text = raw_bytes.decode("utf-8-sig")
        data = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ForecastInputError) as exc:
        runtime.note_native(type(exc).__name__, kind="refusal", effect="not_started", error=exc)
        print(redact_text(f"error: {exc}"), file=sys.stderr)
        return 2

    for warning in _format_warnings(data):
        print(f"warning: {warning}", file=sys.stderr)

    drift = find_hash_drift(data)

    if args.check:
        for entry in drift:
            print(f"drift: {entry['path']} ({entry['kind']}) expected {entry['expected']}")
        if drift:
            runtime.note_native("hash_drift", kind="refusal", effect="not_started")
            return 2
        print("ok: no hash drift")
        return 0

    if not drift:
        print("ok: no hash drift")
        return 0

    if args.dry_run:
        for entry in drift:
            print(f"would fix: {entry['path']} ({entry['kind']})")
        return 0

    for change in apply_hash_fixes(data):
        print(f"fixed: {change}")
    target = args.output if args.output else args.input
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        raise SystemExit(console_entry())
