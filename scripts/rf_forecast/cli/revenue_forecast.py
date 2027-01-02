#!/usr/bin/env python3
"""CLI for auditable revenue-only forecasts."""

from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.common.owner_atomic_io import replace_file_bytes

import json
from rf_forecast.common.installation_manifest import runtime_manifest_sha256
import sys
from pathlib import Path
from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry
from rf_forecast.observability.rf_local_diagnostics import redact_text

from rf_forecast.cli.input_io import read_json_bytes_text, resolve_input_json_path
from rf_forecast.engine.revenue_core import Collector, ENGINE_VERSION, ForecastInputError, validate_document
from rf_forecast.reporting.forecast_application import run_forecast, validate_formal_candidate
from rf_forecast.reporting.revenue_report import render_markdown


def prepare_forecast(data: dict, *, mode: str = "formal") -> dict:
    """ZR-701: compute and strongly validate a forecast result.

    The deterministic engine has no hidden clock, network or disk input, so the
    same input yields the same result. The caller owns output files.

    *mode*: ``"formal"`` registers the publication in the owner's rebuildable
    index (an explicit write side effect of the engine), while ``"draft"``
    validates computations and reports missing publication evidence without registering the draft.
    """
    result = run_forecast(data, mode=mode)
    return result


@observed_entry
def main(*, runtime: Invocation) -> int:
    parser = DiagnosticParser(description="Calculate a source-traceable revenue-only forecast")
    parser.add_argument(
        "input", type=Path, nargs="?", help="input JSON document (required unless --version)"
    )
    parser.add_argument("--output", type=Path, help="JSON output path; stdout when omitted")
    parser.add_argument("--markdown", type=Path, help="optional Markdown report path")
    publication_mode = parser.add_mutually_exclusive_group()
    publication_mode.add_argument("--validate-only", action="store_true", help="validate formal output without writing")
    publication_mode.add_argument("--draft", action="store_true", help="write a research draft without publishing")
    parser.add_argument("--verbose", action="store_true", help="with --validate-only, report every input violation in one pass")
    parser.add_argument(
        "--version",
        action="store_true",
        help="print engine version and this installation's manifest hash (R4.2)",
    )
    args = parser.parse_args()
    if args.version:
        # The shared owned-byte inventory matches the installer exactly.
        # This is a diagnostic digest, never a publication permission token.
        print(f"revenue-forecast {ENGINE_VERSION} manifest_sha256={runtime_manifest_sha256()[:16]}")
        return 0
    if args.input is None:
        parser.error("the following arguments are required: input")
    runtime.stage = "input-decode"
    try:
        input_path = resolve_input_json_path(args.input)
        raw = read_json_bytes_text(input_path)
        runtime.note_input(raw)
        data = json.loads(raw)
        runtime.stage = "compute"
        if args.validate_only and args.verbose:
            validate_document(data, collector=Collector())
        if args.validate_only:
            validate_formal_candidate(data)
            print("valid")
            return 0
        result = prepare_forecast(data, mode="draft" if args.draft else "formal")
        rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            replace_file_bytes(args.output, rendered.encode("utf-8"))
        else:
            print(rendered, end="")
        if args.markdown:
            replace_file_bytes(args.markdown, render_markdown(result).encode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ForecastInputError) as exc:
        runtime.note_native(type(exc).__name__, kind="refusal" if isinstance(exc, (UnicodeDecodeError, json.JSONDecodeError, ForecastInputError)) else "failure",
                    effect="not_started" if isinstance(exc, (UnicodeDecodeError, json.JSONDecodeError)) else "unknown")
        print(redact_text(f"error: {exc}"), file=sys.stderr)
        return 2
    except Exception as exc:
        # The process owns the public message and status. F4 stores the
        # original exception type and source frames without request values.
        error_type = type(exc).__name__
        runtime.note_native(error_type)
        suffix = f" ({error_type})" if error_type.isidentifier() else ""
        print(f"error: internal forecast failure{suffix}", file=sys.stderr)
        return 1
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        raise SystemExit(console_entry())
