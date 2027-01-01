#!/usr/bin/env python3
"""Apply reviewed scope/scenario explanations before native input freezing.

The plan is authoring data, not a native schema, permission file or fee ledger.
This command changes explanations only; native validation remains downstream.
"""
from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry

import hashlib
import json
from pathlib import Path

from rf_forecast.engine.research.authoring_projection import reconcile_authoring_explanations
from rf_forecast.common.owner_atomic_io import replace_file_bytes


@observed_entry
def main(*, runtime: Invocation):
    parser = DiagnosticParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    result = reconcile_authoring_explanations(data, plan)
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    replace_file_bytes(args.output, rendered.encode("utf-8"))
    print(json.dumps({"output": str(args.output),
                      "sha256": hashlib.sha256(rendered.encode()).hexdigest(),
                      "operation": "reviewed_explanation_projection_not_quality_acceptance"}))
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        raise SystemExit(console_entry())
