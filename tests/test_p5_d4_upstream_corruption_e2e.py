"""D4: truncated, corrupted and malformed upstream responses, and torn journals.

The dimension attacks two real boundaries. The first is the strict JSON wire into the
frozen-report comparison CLI, where a duplicate key, a non-finite number, a truncated
document, invalid UTF-8 or an oversized request must each be refused by name. The second
is the upstream filing-fetch CLI itself, whose stdout is the only thing RF trusts: RF
must turn a short, empty, non-UTF-8, oversized or schema-mismatched reply into one
structured refusal while every earlier record stays intact.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rf_e2e_harness import (
    child_env,
    isolated_root,
    jsonl_rows,
    run_cli,
    run_cli_bytes,
    strict_object,
    write_json,
    write_text,
)

_COMPARE = {
    "left_report_id": "rpt-left",
    "right_report_id": "rpt-right",
    "scenario": "base",
    "metric_ids": ["revenue"],
}

_INPUT_LIMIT = 64 * 1024

_REQUEST = {"company_query": "D4 Upstream Co", "filing_intent": "reuse_only"}


def _compare_env(root: Path) -> dict[str, str]:
    return child_env(root)


def _no_traceback(channel: bytes | str) -> bool:
    """Return True when a child diagnostic channel carries no Python traceback."""
    text = channel.decode("utf-8", errors="replace") if isinstance(channel, bytes) else channel
    return "Traceback" not in text


def _error(completed) -> dict:
    """Decode the single structured error object a refused child wrote to stderr."""
    return strict_object(completed.stderr)


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        (
            "duplicate-key",
            b'{"left_report_id":"a","left_report_id":"b","right_report_id":"c",'
            b'"scenario":"base","metric_ids":["revenue"]}',
        ),
        (
            "nan",
            b'{"left_report_id":"a","right_report_id":"c","scenario":"base",'
            b'"metric_ids":["revenue"],"x":NaN}',
        ),
        (
            "infinity",
            b'{"left_report_id":"a","right_report_id":"c","scenario":"base",'
            b'"metric_ids":["revenue"],"x":Infinity}',
        ),
        ("truncated", b'{"left_report_id":"a","right_repo'),
        (
            "invalid-utf8",
            b'{"left_report_id":"a\xff","right_report_id":"c","scenario":"base",'
            b'"metric_ids":["revenue"]}',
        ),
    ],
    ids=["duplicate-key", "nan", "infinity", "truncated", "invalid-utf8"],
)
def test_d4_strict_json_rejects_a_malformed_comparison_request(
    tmp_path: Path, label: str, payload: bytes
) -> None:
    """The comparison wire must refuse every non-RFC-8259 document by name."""
    root = isolated_root(tmp_path, "d4-strict")
    completed = run_cli_bytes(
        "report_catalog_compare_cli.py",
        "compare",
        env=_compare_env(root),
        stdin_bytes=payload,
    )
    assert completed.returncode == 2, label
    assert completed.stdout == b"", label
    error = _error(completed)["error"]
    assert error["code"] == "invalid_json", (label, error)
    assert completed.stderr.count(b"\n") == 1, "exactly one machine diagnostic line"
    assert _no_traceback(completed.stderr)


def test_d4_non_object_request_is_refused_as_an_invalid_request(tmp_path: Path) -> None:
    """Valid JSON that is not a CompareRequest object is refused, never coerced."""
    root = isolated_root(tmp_path, "d4-non-object")
    completed = run_cli_bytes(
        "report_catalog_compare_cli.py", "compare", env=_compare_env(root),
        stdin_bytes=b"[1, 2, 3]",
    )
    assert completed.returncode == 2
    assert completed.stdout == b""
    assert _error(completed)["error"]["code"] == "invalid_request"


def test_d4_oversized_comparison_request_is_refused_without_reading_it_all(
    tmp_path: Path,
) -> None:
    """A request past the bounded input limit is refused by name, not truncated silently."""
    root = isolated_root(tmp_path, "d4-oversize")
    payload = (
        b'{"left_report_id":"a","right_report_id":"c","scenario":"base",'
        b'"metric_ids":["revenue"],"pad":"' + b"x" * (_INPUT_LIMIT + 4096) + b'"}'
    )
    completed = run_cli_bytes(
        "report_catalog_compare_cli.py", "compare", env=_compare_env(root),
        stdin_bytes=payload,
    )
    assert completed.returncode == 2
    assert completed.stdout == b""
    assert _error(completed)["error"]["code"] == "input_too_large"


def test_d4_valid_comparison_request_reaches_the_catalog_boundary(tmp_path: Path) -> None:
    """A well-formed request must get past decoding, proving the refusals above are real."""
    root = isolated_root(tmp_path, "d4-valid")
    completed = run_cli(
        "report_catalog_compare_cli.py",
        "compare",
        env=_compare_env(root),
        stdin_text=json.dumps(_COMPARE),
    )
    assert completed.returncode == 2
    assert completed.stdout == ""
    code = strict_object(completed.stderr)["error"]["code"]
    assert code != "invalid_json", "a valid CompareRequest must not be decoded as bad JSON"
    assert code != "input_too_large"


_FAULTS = {
    "truncated-json": (
        "sys.stdout.write('{\"schema_version\": \"2.0\", \"status\": ')\n"
        "sys.exit(0)\n",
        "filing_fetch_invalid_response_json",
    ),
    "empty-stdout": ("pass\n", "filing_fetch_invalid_response_json"),
    "invalid-utf8": (
        "sys.stdout.buffer.write(b'{\"schema_version\": \"2.0\", \"status\": \"\\xff\"}')\n"
        "sys.exit(0)\n",
        "filing_fetch_invalid_response_json",
    ),
}


@pytest.mark.parametrize("label", sorted(_FAULTS))
def test_d4_upstream_stdout_is_never_trusted(tmp_path: Path, label: str) -> None:
    """A short, absent or non-UTF-8 upstream reply becomes one safe structured refusal."""
    body, reason = _FAULTS[label]
    root = isolated_root(tmp_path, f"d4-{label}")
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    write_text(
        upstream / "scripts" / "fetch_filing.py",
        "import sys\nsys.stdin.buffer.read()\n" + body,
    )
    request = write_json(root / "request.json", _REQUEST)
    completed = run_cli(
        "filing_fetch_client.py",
        "--request-file", str(request),
        env=child_env(root, overrides={"RF_FILING_FETCH_ROOT": str(upstream)}),
    )
    assert completed.returncode == 2, label
    assert completed.stdout == "", label
    error = _error(completed)
    assert error["error_code"] == "fatal", (label, error)
    assert error["retryable"] is False
    assert error["source_failure_reason"] == reason, (label, error)
    assert error["producer_exit_code"] == 0
    assert _no_traceback(completed.stderr)


@pytest.mark.parametrize(
    "label", ["oversized-stdout", "wrong-schema", "nan-in-json"]
)
def test_d4_oversized_or_schema_mismatched_upstream_reply_stays_bounded(
    tmp_path: Path, label: str
) -> None:
    """Three megabytes or a foreign schema must not be adopted or buffered unbounded."""
    bodies = {
        "oversized-stdout": (
            "sys.stdout.write('{\"schema_version\": \"2.0\", \"status\": \"x\", \"pad\": \"'"
            " + 'y' * 3000000 + '\"}')\nsys.exit(0)\n"
        ),
        "wrong-schema": (
            "sys.stdout.write('{\"schema_version\": \"9.9\", \"status\": \"ok\"}')\n"
            "sys.exit(0)\n"
        ),
        "nan-in-json": (
            "sys.stdout.write('{\"schema_version\": \"2.0\", \"status\": \"ok\","
            " \"calls\": NaN}')\nsys.exit(0)\n"
        ),
    }
    root = isolated_root(tmp_path, f"d4-{label}")
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    write_text(
        upstream / "scripts" / "fetch_filing.py",
        "import sys\nsys.stdin.buffer.read()\n" + bodies[label],
    )
    request = write_json(root / "request.json", _REQUEST)
    completed = run_cli(
        "filing_fetch_client.py",
        "--request-file", str(request),
        env=child_env(root, overrides={"RF_FILING_FETCH_ROOT": str(upstream)}),
        timeout=180,
    )
    assert completed.returncode == 2, label
    assert completed.stdout == "", label
    error = _error(completed)
    assert error["error_code"] == "fatal", (label, error)
    assert error["retryable"] is False
    assert _no_traceback(completed.stderr)


def test_d4_torn_journal_append_is_reported_and_history_survives(tmp_path: Path) -> None:
    """A half-written registry line is detected by name while every earlier row survives."""
    root = isolated_root(tmp_path, "d4-journal")
    env = child_env(root)
    forecast = write_json(root / "out" / "forecast.json", {})
    completed = run_cli(
        "revenue_forecast.py",
        str(Path("e2e") / "fixtures" / "biren_input.json"),
        "--output", str(forecast),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    document = json.loads(forecast.read_text(encoding="utf-8"))
    registry = root / "registry" / "publications.jsonl"
    rows = jsonl_rows(registry)
    assert len(rows) == 1
    intact = registry.read_bytes()

    clean = run_cli("publication_registry.py", "audit", env=env)
    assert clean.returncode == 0, clean.stdout + clean.stderr

    with registry.open("ab") as handle:
        handle.write(b'{"artifact_type": "forecast", "torn')

    torn = run_cli("publication_registry.py", "audit", env=env)
    assert torn.returncode == 1
    assert "registry line 2" in torn.stdout + torn.stderr
    assert "invalid JSON" in torn.stdout + torn.stderr

    assert registry.read_bytes().startswith(intact), "the torn append must not rewrite history"

    # While the torn row is present the read path refuses rather than answering from a
    # half-parsed registry: a wrong answer is worse than a named failure.
    blocked = run_cli(
        "publication_registry.py",
        "lookup", "--input-sha", document["input_sha256"],
        env=env,
    )
    assert blocked.returncode == 1
    assert blocked.stdout == ""

    # Removing exactly the truncated tail restores the intact history it started from.
    registry.write_bytes(intact)
    lookup = run_cli(
        "publication_registry.py",
        "lookup", "--input-sha", document["input_sha256"],
        env=env,
    )
    assert lookup.returncode == 0, lookup.stdout + lookup.stderr
    recovered = strict_object(lookup.stdout)
    assert document["input_sha256"] in json.dumps(recovered)
    assert jsonl_rows(registry) == rows


def test_d4_tampered_registry_seal_is_detected_by_audit(tmp_path: Path) -> None:
    """A valid-JSON registry row whose payload was altered breaks its seal on audit."""
    root = isolated_root(tmp_path, "d4-corrupt-seal")
    env = child_env(root)
    forecast = write_json(root / "out" / "forecast.json", {})
    completed = run_cli(
        "revenue_forecast.py",
        str(Path("e2e") / "fixtures" / "biren_input.json"),
        "--output", str(forecast),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    document = json.loads(forecast.read_text(encoding="utf-8"))
    registry = root / "registry" / "publications.jsonl"
    rows = jsonl_rows(registry)
    assert len(rows) == 1

    clean = run_cli("publication_registry.py", "audit", env=env)
    assert clean.returncode == 0, clean.stdout + clean.stderr

    # Mutate a payload field while leaving line_sha256 untouched (still valid JSON).
    tampered_row = dict(rows[0])
    tampered_row["note"] = "tampered after seal"
    write_text(registry, json.dumps(tampered_row, ensure_ascii=False, sort_keys=True) + "\n")

    audited = run_cli("publication_registry.py", "audit", env=env)
    assert audited.returncode == 1
    combined = audited.stdout + audited.stderr
    assert "registry line 1" in combined, combined
    assert "hash mismatch" in combined and "tampered" in combined, combined

    blocked = run_cli(
        "publication_registry.py",
        "lookup", "--input-sha", document["input_sha256"],
        env=env,
    )
    assert blocked.returncode == 1
    assert blocked.stdout == ""
