"""RF source-preparation entry for structured historical statements."""
from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry

import json
from pathlib import Path
import sys

from rf_forecast.common.settings import (
    DEFAULT_STATEMENT_TIMEOUT_SECONDS,
    ENV_STATEMENT_TIMEOUT_SECONDS,
)
from rf_forecast.sources.company_wiki_narrative_contracts import NarrativeTransportError, decode_object
from rf_forecast.sources.filing_fetch_client import STATEMENTS_RESPONSE, request_financial_statements


@observed_entry(machine_stderr=True)
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    parser = DiagnosticParser(description=__doc__)
    parser.add_argument("--request-file", type=Path, help="read JSON from this file instead of stdin")
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=None,
        help=(
            f"statement request timeout in seconds "
            f"(default: {ENV_STATEMENT_TIMEOUT_SECONDS} or {DEFAULT_STATEMENT_TIMEOUT_SECONDS})"
        ),
    )
    root = parser.add_mutually_exclusive_group()
    root.add_argument("--filing-fetch-root", type=Path)
    root.add_argument("--filing-fetch-root-config", type=Path)
    parser.add_argument("--company-wiki-config", type=Path, help="connection config passed to filing-fetch")
    parser.add_argument("--pretty", action="store_true", help="pretty-print JSON output")
    args = parser.parse_args(argv)
    runtime.stage = "request-decode"

    try:
        raw = args.request_file.read_bytes() if args.request_file else sys.stdin.buffer.read()
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raw = raw.decode("utf-16").encode("utf-8")
        elif raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        runtime.note_input(raw)
        request = decode_object(raw)
    except (OSError, UnicodeDecodeError, NarrativeTransportError) as error:
        runtime.note_native("invalid_statement_request", kind="refusal", effect="not_started", error=error)
        envelope = {
            "schema_version": STATEMENTS_RESPONSE, "status": "request_error",
            "reason": "invalid_statement_request", "retryable": False,
        }
        exit_code = 2
    else:
        runtime.note_operation("read-financial-statements", external_work_possible=False)
        result = request_financial_statements(
            request, timeout_seconds=args.timeout_seconds, filing_fetch_root=args.filing_fetch_root,
            filing_fetch_root_config=args.filing_fetch_root_config, company_wiki_config=args.company_wiki_config,
        )
        envelope, exit_code = result.envelope, result.exit_code
        if exit_code:
            runtime.note_native(str(envelope.get("reason", "statement_source_failure")))
        if result.diagnostics:
            sys.stderr.buffer.write(result.diagnostics)
    rendered = json.dumps(
        envelope,
        ensure_ascii=False,
        allow_nan=False,
        indent=2 if args.pretty else None,
    )
    sys.stdout.buffer.write((rendered + "\n").encode("utf-8"))
    return exit_code


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True, machine_stderr=True):
        raise SystemExit(console_entry())
