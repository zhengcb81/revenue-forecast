"""Single-pass developer and CI quality gate: ruff check, mypy, and pytest."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import cli_bootstrap
else:
    from rf_owner_runtime import cli_bootstrap

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HOST_ENVIRONMENT = {
    "APPDATA", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LANG",
    "LC_ALL", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "PATH", "PATHEXT",
    "PROCESSOR_ARCHITECTURE", "PROGRAMDATA", "PROGRAMFILES", "SYSTEMDRIVE",
    "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "WINDIR",
}


def _subprocess_environment(profile: Path | None = None) -> dict[str, str]:
    """Give engineering checks only the host environment they need."""
    environment = {
        key: value for key, value in os.environ.items() if key.upper() in _HOST_ENVIRONMENT
    }
    environment.update(
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONUTF8="1",
        PYTHON_DOTENV_DISABLED="1",
        REVENUE_ATTESTATION_PROVIDER="",
        GIT_TERMINAL_PROMPT="0",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
    )
    if profile is not None:
        for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_STATE_HOME"):
            environment[name] = str(profile)
    return environment


def _safe_console() -> None:
    """Reconfigure stdout/stderr to UTF-8 with replacement on non-UTF-8 consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def _run(cmd: list[str], label: str, timeout: int = 300, *, profile: Path | None = None) -> int:
    print(f"\n=== {label} ===", flush=True)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            creationflags=_NO_CONSOLE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_subprocess_environment(profile),
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as error:
        for stream, partial in ((sys.stdout, error.stdout), (sys.stderr, error.stderr)):
            if partial:
                text = partial.decode("utf-8", errors="replace") if isinstance(partial, bytes) else partial
                print(text, end="", file=stream)
        print(f"FAILED: {label} exceeded {timeout:g}s", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"FAILED: {label} could not start ({type(error).__name__})", file=sys.stderr)
        return 1
    if proc.returncode != 0:
        if proc.stdout:
            print(proc.stdout, end="")
        if proc.stderr:
            print(proc.stderr, end="", file=sys.stderr)
        print(f"FAILED: {label}")
    else:
        print(((proc.stdout or "") + (proc.stderr or "")).strip()[-3000:] or "ok")
    return proc.returncode


# Fast smoke targets for local pre-push runs; CI runs the full offline suite.
LOCAL_SMOKE_TESTS = (
    "tests/test_p5_source_default_v2.py::test_default_entry_uses_source_ref_v2_without_opt_in",
    "tests/test_p5_source_default_v2.py::test_repeated_default_preparation_reuses_without_shadow_jobs",
    "tests/test_company_wiki_source_ref_v2.py::test_producer_golden_is_pinned_and_accepted_by_reader",
    "tests/test_company_wiki_source_ref_v2.py::test_malformed_source_ref_is_rejected_before_reader_io",
    "tests/test_company_wiki_source_v2.py::test_verified_ref_builds_schema_compatible_record_without_physical_path",
    "tests/test_data_contract.py::DataContractTests::test_valid_document",
    "tests/test_data_contract.py::DataContractTests::test_claim_must_bind_to_captured_snapshot",
    "tests/test_data_contract.py::DataContractTests::test_rejects_future_information",
    "tests/test_data_contract.py::DataContractTests::test_reported_revenue_dimension_is_enforced",
    "tests/test_recognition_bridge.py::RecognitionBridgeTests::test_company_aggregates_recognized_segments",
    "tests/test_published_foundation_roundtrip.py::test_foundation_inventory_roundtrips_actual_base_total_and_stock_ids",
    "tests/test_published_foundation_roundtrip.py::test_forged_opening_base_or_adjustment_is_rejected",
)

REDACTION_TESTS = (
    "tests/contract/test_redaction_compliance.py",
)

CI_TEST_ROOTS = ("tests", "tools/tests")


def _offline_markexpr(platform: str) -> str:
    if platform == "windows":
        return "not live and not composition and not posix_only"
    return "not live and not composition and not windows_only"


def _ci_commands(scratch: Path, platform: str, *, workers: int = 1) -> list[tuple[list[str], str]]:
    scratch.mkdir(parents=True, exist_ok=True)
    executor = [] if workers == 1 else ["-p", "xdist.plugin", "-n", str(workers), "--dist", "loadfile"]
    pytest_cmd = [
        sys.executable, "-m", "pytest", "-q", "--tb=short", "--capture=sys", "-p", "no:cacheprovider",
        "-m", _offline_markexpr(platform), *executor, "--durations=20",
        "--basetemp", str(scratch / "pytest"), *CI_TEST_ROOTS,
    ]
    return [
        (pytest_cmd, "offline test suite"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ci", action="store_true", help="Run the full offline test suite for CI.")
    parser.add_argument("--workers", type=int, choices=(1, 2, 4), help="Test workers for CI execution only.")
    options = parser.parse_args(argv)
    if not options.ci and options.workers:
        parser.error("--workers applies to --ci")
    _safe_console()
    platform = {"win32": "windows", "linux": "linux"}.get(sys.platform, sys.platform)
    gates: list[tuple[list[str], str]] = [
        ([sys.executable, "-m", "ruff", "check", "--no-cache", "scripts", "tests", "tools", "e2e"], "ruff"),
        ([sys.executable, "-m", "mypy", "scripts", "tools", "e2e"], "mypy"),
    ]
    with tempfile.TemporaryDirectory(prefix="rf-ci-" if options.ci else "rf-local-") as scratch:
        temporary = Path(scratch)
        if options.ci:
            gates.extend(_ci_commands(temporary / "t", platform, workers=options.workers or 1))
        else:
            gates.append((
                [
                    sys.executable, "-m", "pytest", "-q", "--tb=short", "--capture=sys",
                    "-p", "no:cacheprovider", *LOCAL_SMOKE_TESTS, *REDACTION_TESTS,
                    "--basetemp", str(temporary / "t"),
                ],
                "local smoke and redaction",
            ))
        profile = temporary / "home"
        profile.mkdir()
        for command, label in gates:
            code = _run(command, label, timeout=900 if options.ci else 180, profile=profile)
            if code:
                return code
    print("\nCI quality gate GREEN" if options.ci else "\nlocal_fast_pass: smoke and redaction GREEN")
    return 0


if __name__ == "__main__":
    with cli_bootstrap(__file__):
        raise SystemExit(main(sys.argv[1:]))
