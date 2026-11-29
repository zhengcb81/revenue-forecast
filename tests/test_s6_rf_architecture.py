"""RF S6 P3-04 real calculation and application boundary."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import textwrap

from test_golden_behavior_lock import model_document

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_revenue_core_computes_without_publication_network_or_process_imports(tmp_path):
    document = model_document("volume")
    command = """
    import json
    import sys

    sys.path.insert(0, sys.argv[1])

    class Blocker:
        def find_spec(self, name, path=None, target=None):
            if name.startswith('rf_forecast.reporting') or name == 'urllib.request' or name.split('.')[0] in {
                'requests', 'httpx', 'sqlite3', 'subprocess', 'cryptography',
            }:
                raise ImportError('pure calculation reached ' + name)
            return None

    sys.meta_path.insert(0, Blocker())
    from rf_forecast.engine.revenue_core import build_forecast_draft

    raw = json.load(sys.stdin)
    before = json.dumps(raw, sort_keys=True)
    result = build_forecast_draft(raw)
    assert json.dumps(raw, sort_keys=True) == before
    assert result['consolidated_forecast']['base']['annual_revenue']
    assert len(result['input_sha256']) == 64
    assert 'publication_receipt' not in result and 'result_sha256' not in result
    """
    result = subprocess.run(
        [sys.executable, "-S", "-B", "-X", "utf8", "-c", textwrap.dedent(command), str(SCRIPTS)],
        cwd=tmp_path, input=json.dumps(document), capture_output=True, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr


def test_actual_output_validator_runs_without_the_markdown_renderer(tmp_path):
    command = """
    import json
    import sys

    sys.path.insert(0, sys.argv[1])

    class Blocker:
        def find_spec(self, name, path=None, target=None):
            if name in {'rf_forecast.reporting.revenue_report', 'rf_forecast.reporting.forecast_application',
                        'rf_forecast.reporting.revenue_attestation'}:
                raise ImportError('artifact validation reached ' + name)
            return None

    sys.meta_path.insert(0, Blocker())
    from rf_forecast.contracts.evidence import ForecastInputError
    from rf_forecast.reporting.forecast_output_validation import validate_published_forecast
    from rf_forecast.engine.revenue_core import build_forecast_draft

    result = build_forecast_draft(json.load(sys.stdin))
    document = result['input_document']
    assert validate_published_forecast(result, document).validated_input_sha256 == result['input_sha256']
    values = result['consolidated_forecast']['base']['annual_revenue']
    values[next(iter(values))] += 1000
    try:
        validate_published_forecast(result, document)
    except ForecastInputError as error:
        assert 'mismatch' in str(error), str(error)
    else:
        raise AssertionError('corrupted annual revenue became a valid result')
    """
    result = subprocess.run(
        [sys.executable, "-S", "-B", "-X", "utf8", "-c", textwrap.dedent(command), str(SCRIPTS)],
        cwd=tmp_path, input=json.dumps(model_document("volume")), capture_output=True, encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
