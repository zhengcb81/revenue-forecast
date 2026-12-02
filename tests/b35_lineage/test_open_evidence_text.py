"""RF-G04: long evidence identifiers, native locators and excerpts read back intact.

Controlled synthetic projections only. The three owner fields (identifier,
native locator, excerpt) must travel unchanged through claim/parameter/source
indexing, locator assembly and the final pathless projection. Only the
non-empty-string contract decides acceptance (2026-11-02 R7); no character
count may truncate or reject a real segment-table excerpt. Legacy semantics
stay: duplicate or empty identifiers, obvious filesystem locators, foreign
report/snapshot bindings and excerpt hash mismatches remain hard errors.
"""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from .fixtures import build, sha
from rf_forecast.catalog.report_catalog import CatalogError
from rf_forecast.catalog.report_catalog_lineage import index, locator, public_pathless
from rf_forecast.engine.revenue_core import text_sha256
from rf_forecast.reporting.publication_registry import canonical_sha256

ROOT = Path(__file__).resolve().parents[2]
ID_LEN = 513  # one character past the retired identifier bound
LOCATOR_LEN = 5_000  # retired native-locator bound was 4,096
EXCERPT_LEN = 20_000  # retired excerpt bound was 8,192


def sentinel(head: str, tail: str, size: int) -> str:
    """Deterministic pathless ASCII text with distinct checkable ends."""
    body = "".join(chr(65 + position % 26) for position in range(size - len(head) - len(tail)))
    text = head + body + tail
    assert len(text) == size and head not in body and tail not in body
    return text


LONG_ID = sentinel("RF-G04-ID-HEAD-", "-RF-G04-ID-TAIL", ID_LEN)
LONG_CLAIM = sentinel("RF-G04-CLAIM-HEAD-", "-RF-G04-CLAIM-TAIL", ID_LEN)
LONG_SOURCE = sentinel("RF-G04-SOURCE-HEAD-", "-RF-G04-SOURCE-TAIL", ID_LEN)
LONG_BIND_CLAIM = sentinel("RF-G04-BIND-HEAD-", "-RF-G04-BIND-TAIL", ID_LEN)
LONG_LOCATOR = sentinel("RF-G04-LOCATOR-HEAD-", "-RF-G04-LOCATOR-TAIL", LOCATOR_LEN)
LONG_EXCERPT = sentinel("RF-G04-EXCERPT-HEAD-", "-RF-G04-EXCERPT-TAIL", EXCERPT_LEN)


def trace(c):
    return c.get_calculation_trace(c.record["report_id"], "consolidated:base:2026")[
        "trace"
    ]


def claim_row(t, claim_id):
    return next(row for row in t["claims"] if row["claim_id"] == claim_id)


def test_excerpt_reads_back_complete_at_twenty_thousand_chars(tmp_path):
    body = b"# Controlled release\n" + LONG_EXCERPT.encode("utf-8") + b"\nplain tail\n"
    c = build(tmp_path, body=body)
    claim = c.result["evidence_claims"][0]
    claim["excerpt"] = LONG_EXCERPT
    claim["excerpt_sha256"] = sha(LONG_EXCERPT.encode("utf-8"))
    t = trace(c)
    assert t["state"] in {"available", "partial"}
    row = claim_row(t, "observed-claim")
    assert row["locator"]["excerpt"] == LONG_EXCERPT
    assert len(row["locator"]["excerpt"]) == EXCERPT_LEN
    assert row["locator"]["excerpt"].startswith("RF-G04-EXCERPT-HEAD-")
    assert row["locator"]["excerpt"].endswith("-RF-G04-EXCERPT-TAIL")
    assert (
        hashlib.sha256(row["locator"]["excerpt"].encode("utf-8")).hexdigest()
        == row["excerpt_sha256"]
    )
    token = next(
        s["source_snapshot_id"] for s in t["sources"] if s["source_id"] == "WEB"
    )
    snapshot = c.get_source_snapshot(c.record["report_id"], token)["source_snapshot"]
    decoded = base64.urlsafe_b64decode(
        snapshot["content_base64url"] + "=" * (-len(snapshot["content_base64url"]) % 4)
    )
    assert LONG_EXCERPT.encode("utf-8") in decoded
    assert hashlib.sha256(decoded).hexdigest() == snapshot["content_sha256"]


def test_native_locator_reads_back_complete_at_five_thousand_chars(tmp_path):
    c = build(tmp_path)
    c.result["evidence_claims"][0]["locator"] = LONG_LOCATOR
    t = trace(c)
    row = claim_row(t, "observed-claim")
    assert row["native_locator"] == LONG_LOCATOR
    assert row["locator"] == {
        "kind": "section",
        "value": LONG_LOCATOR,
        "page_kind": None,
        "excerpt": "Annual revenue RMB 10 million.",
    }


def test_long_locator_keeps_explicit_single_physical_page_detection():
    raw = "PDF physical8 " + "x" * (LOCATOR_LEN - len("PDF physical8 "))
    got = locator({"locator": raw, "excerpt": LONG_EXCERPT})
    assert (
        got["kind"] == "page"
        and got["page_kind"] == "physical"
        and got["value"] == "8"
    )
    assert got["excerpt"] == LONG_EXCERPT
    public_pathless({"locator": got})


def test_long_identifiers_and_bindings_read_back(tmp_path):
    c = build(tmp_path)
    data = c.result["input_document"]
    for rows in (c.result["parameter_trace"], data["parameters"]):
        observed = next(p for p in rows if p["parameter_id"] == "observed")
        observed["parameter_id"] = LONG_ID
        observed["source_ids"] = ["WEB", LONG_SOURCE]
        observed["claim_ids"] = [LONG_CLAIM, LONG_BIND_CLAIM]
        composed = next(p for p in rows if p["parameter_id"] == "composed")
        composed["input_parameter_ids"] = [LONG_ID, "assumed"]
    for row in c.result["evidence_claims"]:
        if row["claim_id"] == "observed-claim":
            row.update(claim_id=LONG_CLAIM, target_id=LONG_ID)
    # An uncaptured source keeps this unit free of captured-body containment
    # while binding a long source identifier end to end.
    extra = {
        "source_id": LONG_SOURCE,
        "source_type": "company_release",
        "title": "Supplement",
        "publisher": "Controlled publisher",
        "url": None,
        "published_date": None,
        "accessed_date": "2026-11-01",
    }
    data["sources"].append(copy_source := dict(extra))
    c.result["sources"].append({**copy_source, "source_rank": 3})
    c.result["evidence_claims"].append(
        {
            "claim_id": LONG_BIND_CLAIM,
            "target_type": "parameter",
            "target_id": LONG_ID,
            "source_id": LONG_SOURCE,
            "support_type": "rationale_support",
            "locator": "Supplement appendix",
            "excerpt": LONG_EXCERPT,
            "excerpt_sha256": sha(LONG_EXCERPT.encode("utf-8")),
            "content_sha256": None,
            "capture_receipt_sha256": None,
            "verification_status": "opened_and_checked",
            "verified_date": "2026-11-01",
        }
    )
    c.record["input_sha256"] = canonical_sha256(data)
    t = trace(c)
    assert t["state"] == "partial"
    assert any(
        reason == "source_original_unavailable:" + LONG_SOURCE
        for reason in t["missing_reasons"]
    )
    parameter = next(p for p in t["parameters"] if p["parameter_id"] == LONG_ID)
    assert parameter["claim_ids"] == [LONG_CLAIM, LONG_BIND_CLAIM]
    composed = next(p for p in t["parameters"] if p["parameter_id"] == "composed")
    assert composed["input_parameter_ids"][0] == LONG_ID
    bound = claim_row(t, LONG_BIND_CLAIM)
    assert bound["target_id"] == LONG_ID and bound["source_id"] == LONG_SOURCE
    assert bound["locator"]["excerpt"] == LONG_EXCERPT
    source = next(s for s in t["sources"] if s["source_id"] == LONG_SOURCE)
    assert (
        len(source["source_id"]) == ID_LEN
        and source["source_ref"] is None
        and source["original_format"] == "unavailable"
    )


def test_identifier_indexing_keeps_nonempty_and_unique_contract():
    row = {"parameter_id": LONG_ID}
    assert index([row], "parameter_id") == {LONG_ID: row}
    for rows in ([{"parameter_id": ""}], [{"parameter_id": None}]):
        with pytest.raises(CatalogError):
            index(rows, "parameter_id")
    with pytest.raises(CatalogError):
        index([{"parameter_id": "a"}, {"parameter_id": "a"}], "parameter_id")


def test_missing_locator_or_excerpt_stays_rejected():
    for claim in (
        {"locator": "", "excerpt": "x"},
        {"locator": "section", "excerpt": ""},
        {"excerpt": "x"},
    ):
        with pytest.raises(CatalogError):
            locator(claim)


def test_projection_carries_the_three_fields_without_text_caps():
    assert (
        public_pathless(
            {
                "parameter_id": LONG_ID,
                "claim_id": LONG_CLAIM,
                "source_id": LONG_SOURCE,
                "target_id": LONG_ID,
                "native_locator": LONG_LOCATOR,
                "excerpt": LONG_EXCERPT,
                "locator": {
                    "kind": "section",
                    "value": LONG_LOCATOR,
                    "page_kind": None,
                    "excerpt": LONG_EXCERPT,
                },
            }
        )
        is None
    )


def test_projection_still_bounds_fields_outside_this_gate():
    with pytest.raises(CatalogError) as long_definition:
        public_pathless({"definition": "x" * 8_193})
    assert long_definition.value.code == "lineage_limit_exceeded"
    with pytest.raises(CatalogError) as long_value:
        public_pathless({"value": "9" * 161})
    assert long_value.value.code == "lineage_limit_exceeded"


def test_obvious_filesystem_locator_in_long_fields_stays_rejected(tmp_path):
    private = str(Path(tmp_path.anchor) / "home" / "lineage-private")
    with pytest.raises(CatalogError) as leak:
        public_pathless({"excerpt": LONG_EXCERPT[:100] + private})
    assert leak.value.code == "path_leak"
    with pytest.raises(CatalogError) as locator_leak:
        public_pathless(
            {
                "locator": {
                    "kind": "section",
                    "value": private,
                    "page_kind": None,
                    "excerpt": "x",
                }
            }
        )
    assert locator_leak.value.code == "path_leak"


def test_cli_get_calculation_trace_reads_back_long_evidence(tmp_path):
    from test_recognition_bridge import forecast_document
    from test_report_catalog_deployment import (
        LEFT_REPORT_ID,
        _file_set,
        _owner_workspace,
    )

    data = forecast_document()
    driver_id = data["segments"][0]["scenarios"]["base"]["driver_parameter_ids"][
        "revenue"
    ][0]
    claim = next(
        row
        for row in data["evidence_claims"]
        if row["claim_id"] == "claim_parameter_" + driver_id
    )
    claim["excerpt"] = LONG_EXCERPT
    claim["locator"] = LONG_LOCATOR
    claim["excerpt_sha256"] = text_sha256(LONG_EXCERPT)
    workspace = tmp_path / "owner"
    registered = _owner_workspace(workspace, data=data)
    before = _file_set(workspace)
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            "-X",
            "utf8",
            str(ROOT / "scripts/report_catalog_cli.py"),
            "--owner-root",
            str(workspace),
            "get-calculation-trace",
            "--report-id",
            LEFT_REPORT_ID,
            "--node-id",
            "segment:0:base:2026",
        ],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    envelope = json.loads(completed.stdout)
    t = envelope["trace"]
    assert t["input_sha256"] == registered["report"]["input_sha256"]
    row = claim_row(t, "claim_parameter_" + driver_id)
    assert row["excerpt_sha256"] == text_sha256(LONG_EXCERPT)
    assert row["native_locator"] == LONG_LOCATOR
    assert row["locator"]["value"] == LONG_LOCATOR
    assert row["locator"]["excerpt"] == LONG_EXCERPT
    assert len(row["locator"]["excerpt"]) == EXCERPT_LEN
    # The read-only public entry never touched the temp report root.
    assert _file_set(workspace) == before
