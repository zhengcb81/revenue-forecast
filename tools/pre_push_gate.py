"""Fast developer & CI quality gate for revenue-forecast: ruff, mypy, and offline pytest."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ci", action="store_true")
    parser.add_argument("--workers", default="auto")
    parser.parse_args(argv)

    py = sys.executable
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PROJECT_ROOT / "scripts")
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    mark = "not live and not composition and not posix_only" if os.name == "nt" else "not live and not composition and not windows_only"
    steps = [
        ("ruff", [py, "-B", "-m", "ruff", "check", "scripts", "tests", "tools"]),
        ("mypy", [py, "-B", "-m", "mypy", "scripts"]),
        ("pytest", [py, "-B", "-m", "pytest", "-q", "-n", str(parser.parse_args(argv).workers), "tests", "-m", mark]),
    ]
    for label, cmd in steps:
        print(f"[pre_push_gate] {label}...", flush=True)
        rc = subprocess.run(cmd, cwd=PROJECT_ROOT, env=env, check=False).returncode
        if rc != 0:
            print(f"[pre_push_gate] {label}: FAIL ({rc})", file=sys.stderr)
            return rc
        print(f"[pre_push_gate] {label}: PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
