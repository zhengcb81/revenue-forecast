"""D2: startup and bad-configuration failure in front of the first external request.

Every case starts a real CLI child with a deliberately broken environment, configuration
or input document, and proves three things at once: the refusal is structured, the child
never reached the network, and the failure was still recorded in the rotating local
diagnostics log while the real user profile stayed untouched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from rf_e2e_harness import (
    ROOT,
    TOOLS,
    canonical_input_bytes,
    child_env,
    diagnostics_log_dir,
    home_write_probe,
    isolated_root,
    loopback_stub,
    assert_no_home_writes,
    run_cli,
    strict_object,
    write_bytes,
    write_json,
    write_text,
)

_FILING_REQUEST = {
    "company_query": "D2 Offline Co",
    "filing_intent": "reuse_only",
    "document_kind": "annual_report",
    "fiscal_year": 2025,
}

_UPSTREAM = '''\
import sys
import urllib.request

sys.stdin.buffer.read()
urllib.request.urlopen({url!r} + "/filing", timeout=5).read()
sys.stdout.write(
    '{{"schema_version": "2.0", "status": "fatal", "error_code": "d2_reached",'
    ' "error": "d2 upstream reached", "retryable": false}}'
)
sys.exit(2)
'''


def _upstream_root(root: Path, base_url: str) -> Path:
    """Create a filing-fetch-shaped upstream whose only side effect is one real HTTP GET."""
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    write_text(upstream / "scripts" / "fetch_filing.py", _UPSTREAM.format(url=base_url))
    return upstream


def _request_file(root: Path) -> Path:
    return write_json(root / "request.json", _FILING_REQUEST)


def _logs(root: Path) -> Path:
    return diagnostics_log_dir(root)


def test_d2_over_long_digit_clamped_env_falls_back_safely(tmp_path: Path) -> None:
    """>4300 digits exceeds CPython's int conversion limit; the knob must fall back safely.

    A clamped operator knob is documented to fall back to its default instead of aborting, so
    the run still completes and still dials the upstream exactly once. The counterpart - the
    same over-long literal inside an input document - is refused outright, which the damaged
    input case below asserts.
    """
    root = isolated_root(tmp_path, "d2-digits")
    digits = "9" * 5000
    with loopback_stub() as stub:
        upstream = _upstream_root(root, stub.base_url)
        env = child_env(
            root,
            overrides={
                "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": digits,
                "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": digits,
                "RF_FILING_FETCH_ROOT": str(upstream),
            },
        )
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(_request_file(root)), env=env
        )
        assert stub.request_count == 1, "a clamped knob must not block the business path"

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert json.loads(completed.stderr)["error_code"] == "fatal"
    assert "exceeds string conversion limit" not in completed.stderr


@pytest.mark.parametrize(
    ("value", "fragment"),
    [
        ("0", "must be > 0"),
        ("-1", "must be > 0"),
        ("1e400", "must be finite"),
        ("10**400", "must be a finite ASCII number"),
        ("nan", "must be finite"),
        ("inf", "must be finite"),
        ("   ", "must be a finite ASCII number"),
        ("12x", "must be a finite ASCII number"),
    ],
    ids=["zero", "negative", "overflow", "python-power-text", "nan", "inf", "blank", "nonsense"],
)
def test_d2_invalid_timeout_fails_before_the_first_external_request(
    tmp_path: Path, value: str, fragment: str
) -> None:
    """A malformed timeout is refused structurally, and the network is never dialled."""
    root = isolated_root(tmp_path, "d2-timeout")
    with loopback_stub() as stub:
        upstream = _upstream_root(root, stub.base_url)
        env = child_env(
            root,
            overrides={
                "RF_FILING_TIMEOUT_SECONDS": value,
                "RF_FILING_FETCH_ROOT": str(upstream),
            },
        )
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(_request_file(root)), env=env
        )
        assert stub.request_count == 0, "a bad timeout must not open the upstream connection"

    assert completed.returncode == 2
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] == "config_error"
    assert error["retryable"] is False
    assert fragment in error["error"]
    assert "RF_FILING_TIMEOUT_SECONDS" in error["error"]


def test_d2_unrelated_broken_variables_do_not_break_scoped_timeout_parsing(
    tmp_path: Path,
) -> None:
    """Only the setting a stage actually reads is in scope; the rest must not poison it."""
    root = isolated_root(tmp_path, "d2-scoped")
    with loopback_stub() as stub:
        upstream = _upstream_root(root, stub.base_url)
        env = child_env(
            root,
            overrides={
                "RF_FILING_TIMEOUT_SECONDS": "5",
                # Neither of these is read on the filing path, and both are broken.
                "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": "not-a-number",
                "RF_STATEMENT_TIMEOUT_SECONDS": "also-not-a-number",
                "RF_FILING_FETCH_ROOT": str(upstream),
            },
        )
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(_request_file(root)), env=env
        )
        assert stub.request_count == 1, "the scoped timeout must still reach the upstream"

    assert completed.returncode == 2
    assert completed.stdout == ""
    decoded = strict_object(completed.stderr)
    assert decoded["error_code"] == "fatal"
    assert "RF_FILING_TIMEOUT_SECONDS" not in completed.stderr
    assert "RF_LOCAL_DIAGNOSTICS_LOG_BYTES" not in completed.stderr
    assert "RF_STATEMENT_TIMEOUT_SECONDS" not in completed.stderr


@pytest.mark.parametrize(
    ("configured", "fragment", "pathless"),
    [
        ("relative/tools", "must be an absolute path", True),
        ("   ", "must be non-empty trimmed path text", True),
        # An empty override is documented as "unset", so resolution falls through to the
        # config file and then fails closed on the missing directory it names.
        ("", "does not exist", False),
    ],
    ids=["relative", "whitespace", "empty-means-unset"],
)
def test_d2_invalid_root_override_is_refused_pathlessly(
    tmp_path: Path, configured: str, fragment: str, pathless: bool
) -> None:
    """A broken root override is a config error and never becomes a filesystem probe."""
    root = isolated_root(tmp_path, "d2-root")
    with loopback_stub() as stub:
        _upstream_root(root, stub.base_url)
        env = child_env(root, overrides={"RF_FILING_FETCH_ROOT": configured})
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(_request_file(root)), env=env
        )
        assert stub.request_count == 0

    assert completed.returncode == 2
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] == "config_error"
    assert fragment in error["error"]
    if pathless:
        assert str(tmp_path) not in combined_text(completed)


def combined_text(completed) -> str:
    """Return both machine channels of a finished child."""
    return completed.stdout + completed.stderr


def test_d2_absent_root_override_is_a_config_error_not_a_guess(tmp_path: Path) -> None:
    """A configured root that does not exist must fail closed, never search siblings."""
    root = isolated_root(tmp_path, "d2-absent")
    missing = root / "missing-root"
    with loopback_stub() as stub:
        _upstream_root(root, stub.base_url)
        env = child_env(root, overrides={"RF_FILING_FETCH_ROOT": str(missing)})
        completed = run_cli(
            "filing_fetch_client.py", "--request-file", str(_request_file(root)), env=env
        )
        assert stub.request_count == 0
    assert completed.returncode == 2
    error = strict_object(completed.stderr)
    assert error["error_code"] == "config_error"
    # The refusal must name the operator-supplied root it could not use, and nothing else.
    assert "does not exist" in error["error"]
    assert "missing-root" in error["error"]
    assert "filing-fetch" not in error["error"], "no sibling directory may be guessed"


def _installed_skill_root(tmp_path: Path) -> Path:
    """Sync a real hosted skill copy so its config file is the one the CLI reads."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from sync_installations import SKILL_NAME, sync_installation

    destination = tmp_path / "skills"
    sync_installation(ROOT, destination)
    return destination / SKILL_NAME


@pytest.mark.parametrize(
    ("configured", "fragment"),
    [
        ("${UNCLOSED/bin/tools", "unsupported token in filing_fetch_root"),
        ("${OTHER_TOKEN}/tools", "unsupported token in filing_fetch_root"),
        ("relative/tools", "must be absolute after token expansion"),
        ("   ", "must be non-empty trimmed text"),
    ],
    ids=["unclosed-token", "unknown-token", "relative", "blank"],
)
def test_d2_config_file_tokens_are_validated_before_use(
    tmp_path: Path, configured: str, fragment: str
) -> None:
    """The shipped-config loader rejects a malformed, unknown, relative or empty root."""
    root = isolated_root(tmp_path, "d2-config")
    installed = _installed_skill_root(tmp_path)
    config = installed / "config" / "filing_fetch.json"
    write_json(config, {"schema_version": "1.0", "filing_fetch_root": configured})
    env = child_env(root)
    with loopback_stub() as stub:
        completed = run_cli(
            "filing_fetch_client.py",
            "--request-file", str(_request_file(root)),
            env=env,
            runtime_root=installed,
        )
        assert stub.request_count == 0
    assert completed.returncode == 2
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] == "config_error"
    assert fragment in error["error"]


def test_d2_config_with_extra_fields_is_refused(tmp_path: Path) -> None:
    """Forbidden allowlist keys in filing_fetch.json are refused before use."""
    root = isolated_root(tmp_path, "d2-extra")
    installed = _installed_skill_root(tmp_path)
    write_json(
        installed / "config" / "filing_fetch.json",
        {"schema_version": "1.0", "filing_fetch_root": str(root), "allowed_handle_roots": [str(root)]},
    )
    completed = run_cli(
        "filing_fetch_client.py",
        "--request-file", str(_request_file(root)),
        env=child_env(root),
        runtime_root=installed,
    )
    assert completed.returncode == 2
    error = strict_object(completed.stderr)
    assert error["error_code"] == "config_error"
    assert "forbidden allowlist keys" in error["error"]


def test_d2_broken_input_document_is_refused_without_writing_output(tmp_path: Path) -> None:
    """A damaged input document is a clean single-line refusal, never a partial report."""
    root = isolated_root(tmp_path, "d2-input")
    env = child_env(root)
    canonical = canonical_input_bytes()
    cases = {
        "duplicate-key": canonical.rstrip()[:-1] + b', "schema_version": "duplicated"}\n',
        "nonfinite": canonical.replace(b'"forecast_years": [', b'"forecast_years": [NaN, ', 1),
        "huge-integer": canonical.replace(
            b'"forecast_years": [', b'"forecast_years": [' + b"9" * 5000 + b", ", 1
        ),
        "invalid-utf8": canonical.replace(b'"currency"', b'"curr\xffency"', 1),
    }
    for label, payload in cases.items():
        source = write_bytes(root / f"{label}.json", payload)
        output = root / "out" / f"{label}.out.json"
        completed = run_cli(
            "revenue_forecast.py", str(source), "--output", str(output), env=env
        )
        assert completed.returncode != 0, label
        assert completed.stdout == "", label
        assert not output.exists(), f"{label} wrote a partial report"
        lines = [line for line in completed.stderr.splitlines() if line.strip()]
        assert len(lines) == 1, (label, completed.stderr[:500])
        assert lines[0].startswith("error: "), (label, lines[0])
        assert "Traceback" not in completed.stderr, label
        assert str(tmp_path) not in completed.stderr, label


def test_d2_failfast_still_rotates_local_diagnostics_and_never_touches_real_home(
    tmp_path: Path,
) -> None:
    """A refused run is still observable locally, and the real profile stays clean."""
    real_home = Path.home()
    before = home_write_probe(real_home)

    root = isolated_root(tmp_path, "d2-log")
    env = child_env(
        root,
        overrides={
            "RF_FILING_TIMEOUT_SECONDS": "0",
            "RF_LOCAL_DIAGNOSTICS_LOG_BYTES": "512",
            "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": "3",
        },
    )
    request = _request_file(root)
    for _ in range(4):
        completed = run_cli("filing_fetch_client.py", "--request-file", str(request), env=env)
        assert completed.returncode == 2

    logs = _logs(root)
    primary = logs / "runtime-errors.jsonl"
    assert primary.is_file(), f"no local diagnostics log at {logs}"
    archives = sorted(
        path for path in logs.iterdir()
        if path.name.startswith("runtime-errors.jsonl.")
    )
    assert archives, "a small bounded log must roll over into at least one archive"
    generations = [primary, *archives]
    assert len(generations) <= 4, "rotation must respect the configured generation bound"
    for generation in generations:
        for number, line in enumerate(
            generation.read_text(encoding="utf-8").splitlines(), 1
        ):
            if not line.strip():
                continue
            row = json.loads(line)
            assert isinstance(row, dict), (generation.name, number)
    assert any(
        "timeout" in generation.read_text(encoding="utf-8").lower()
        for generation in generations
    ), "the refused timeout must be recorded in the rotating log"

    assert_no_home_writes(before, home_write_probe(real_home))
