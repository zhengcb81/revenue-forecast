"""Load the real native engine modules for the generalization matrix.

The tool never re-implements a model.  It imports the shipped ``scripts/``
interfaces and hands them to :class:`native.NativeEngine`.  ``sys.path`` is
arranged so the same imports the test-suite uses resolve identically here.
No network, no source DB, no third-party packages.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace


def repo_root() -> Path:
    # tools/model_generalization_matrix/bootstrap.py -> repo root is parents[2]
    return Path(__file__).resolve().parents[2]


def load_runtime() -> SimpleNamespace:
    root = repo_root()
    for entry in (root / "scripts", root / "tests", root):
        p = str(entry)
        if p not in sys.path:
            sys.path.insert(0, p)

    from rf_forecast.engine.revenue_core import canonical_sha256, validate_document  # noqa: E402
    from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
    from rf_forecast.engine.research.evidence_roles import analyze_operating_research
    from rf_forecast.engine.research.input_quantities import (  # noqa: E402
        convert_input_quantity,
        validate_input_quantity_record,
    )
    from rf_forecast.cli.research_support_diagnostics import build_support_diagnostics  # noqa: E402
    from rf_forecast.contracts.period_flow import period_flow_months  # noqa: E402
    from rf_forecast.engine.forecast.segments import resolve_adjustments  # noqa: E402
    from rf_forecast.reporting.revenue_backtest import create_snapshot, evaluate_snapshot  # noqa: E402
    from rf_forecast.reporting.trust_anchor import verify_input_binding  # noqa: E402

    return SimpleNamespace(
        run_forecast=run_forecast,
        validate_document=validate_document,
        analyze_operating_research=analyze_operating_research,
        convert_input_quantity=convert_input_quantity,
        validate_input_quantity_record=validate_input_quantity_record,
        build_support_diagnostics=build_support_diagnostics,
        period_flow_months=period_flow_months,
        resolve_adjustments=resolve_adjustments,
        canonical_sha256=canonical_sha256,
        verify_input_binding=verify_input_binding,
        create_snapshot=create_snapshot,
        evaluate_snapshot=evaluate_snapshot,
        root=root,
    )
