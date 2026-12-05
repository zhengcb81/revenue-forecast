"""RF-G03: recorder evidence has no fixed byte, node, depth or event cap."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from rf_forecast.catalog.report_catalog_research_capture import (
    BoundObservation,
    read_recorded_events,
)

from .fixtures import admit, doc, refresh_review, write


def _owned_root(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    (root / "execution").mkdir(parents=True, exist_ok=True)
    return root


def test_twelve_mebibyte_result_json_is_observed(tmp_path):
    root = _owned_root(tmp_path)
    path = root / "execution/result.json"
    payload = json.dumps({"rows": ["x" * 64 for _ in range(200_000)]}).encode("utf-8")
    assert len(payload) > 8 * 1024 * 1024
    path.write_bytes(payload)
    obs = BoundObservation(root)
    raw = obs.read(path)
    assert raw == payload
    assert obs.manifest() == [
        {
            "artifact": "execution/result.json",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    ]


def test_deeply_nested_json_has_no_depth_cutoff(tmp_path):
    root = _owned_root(tmp_path)
    value: dict = {"leaf": True}
    for _ in range(80):
        value = {"child": value}
    path = root / "execution/deep.json"
    path.write_bytes(json.dumps(value).encode("utf-8"))
    assert BoundObservation(root).document(path) == value


def test_thousand_event_lines_are_read_in_one_pass(tmp_path):
    root = _owned_root(tmp_path)
    directory = root / "roles" / "executor"
    directory.mkdir(parents=True, exist_ok=True)
    start = datetime.now(timezone.utc) - timedelta(hours=1)
    created = start - timedelta(seconds=1)
    closed = start + timedelta(hours=2)
    capture = "a" * 32
    events = [
        {
            "schema_version": "1.0",
            "event_id": f"note-{index:04}",
            "run_id": root.name,
            "role": "executor",
            "kind": "observation_note",
            "recorded_at": (start + timedelta(seconds=index)).isoformat(),
            "data": {"note": index},
        }
        for index in range(998)
    ]
    events.append(
        {
            "schema_version": "1.0",
            "event_id": "start-0001",
            "run_id": root.name,
            "role": "executor",
            "kind": "command_started",
            "recorded_at": (start + timedelta(seconds=999)).isoformat(),
            "data": {
                "capture_id": capture,
                "started_at": (start + timedelta(seconds=999)).isoformat(),
            },
        }
    )
    events.append(
        {
            "schema_version": "1.0",
            "event_id": "finish-0001",
            "run_id": root.name,
            "role": "executor",
            "kind": "command_finished",
            "recorded_at": (start + timedelta(seconds=1000)).isoformat(),
            "data": {
                "capture_id": capture,
                "started_at": (start + timedelta(seconds=999)).isoformat(),
                "finished_at": (start + timedelta(seconds=1000)).isoformat(),
            },
        }
    )
    path = directory / "events.jsonl"
    path.write_bytes(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events).encode(
            "utf-8"
        )
    )
    started, finished = read_recorded_events(
        BoundObservation(root), root, root.name, created=created, closed=closed
    )
    assert set(started) == set(finished) == {capture}


def test_recheck_helper_is_gone():
    """The previous whole-evidence second read is not part of the reader."""
    assert not hasattr(BoundObservation, "recheck")


@pytest.mark.parametrize("count", [1_000])
def test_every_event_line_is_consumed(tmp_path, count):
    root = _owned_root(tmp_path)
    directory = root / "roles" / "executor"
    directory.mkdir(parents=True, exist_ok=True)
    start = datetime.now(timezone.utc) - timedelta(hours=1)
    events = [
        {
            "schema_version": "1.0",
            "event_id": f"note-{index:04}",
            "run_id": root.name,
            "role": "executor",
            "kind": "observation_note",
            "recorded_at": start.isoformat(),
            "data": {},
        }
        for index in range(count)
    ]
    (directory / "events.jsonl").write_bytes(
        "".join(json.dumps(event) + "\n" for event in events).encode("utf-8")
    )
    assert read_recorded_events(
        BoundObservation(root),
        root,
        root.name,
        created=start - timedelta(seconds=1),
        closed=start + timedelta(seconds=1),
    ) == ({}, {})


def test_twelve_megabyte_evidence_and_thousand_events_are_admitted(case):
    """RF-G03 end to end: a 12 MiB artifact and 1,000 recorder lines admit."""
    run = case["run"]
    ledger_path = run / "execution/step-ledger.json"
    ledger = doc(ledger_path)
    ledger["steps"] = [
        {
            "step": "bulk-evidence",
            "state": "SUCCEEDED",
            "note": "x" * (12 * 1024 * 1024),
        }
    ]
    write(ledger_path, ledger)
    assert ledger_path.stat().st_size > 12 * 1024 * 1024

    events_path = run / "roles/executor/events.jsonl"
    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
    ]
    template = events[0]
    events.extend(
        dict(
            template,
            event_id=f"observation-note-{index:04}",
            kind="observation_note",
            data={},
        )
        for index in range(1000)
    )
    events_path.write_text(
        "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events),
        encoding="utf-8",
    )
    case["review_sha"] = refresh_review(run)
    assert admit(case)["status"] == "succeeded"
