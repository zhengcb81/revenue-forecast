"""Exercise RF startup when a published business module is absent."""

import json
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns

import pytest
from test_s6_runtime_faults import events, invoke, observed_source
from test_s6_runtime_faults import isolation as isolation


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
@pytest.mark.parametrize("entry", [
    "rf_job_cli", "report_catalog_cli", "report_catalog_compare_cli",
    "report_catalog_identity_cli", "report_catalog_verified_compare_cli",
])
def test_unavailable_business_module_is_observable_at_public_rf_startup(tmp_path, isolation, entry):
    env, state = isolation
    bundle = tmp_path / "installed" / "scripts"
    bundle.mkdir(parents=True)
    copyfile(SCRIPTS / (entry + ".py"), bundle / (entry + ".py"))
    copytree(
        SCRIPTS / "rf_forecast", bundle / "rf_forecast",
        ignore=ignore_patterns("__pycache__", "*.pyc"),
    )
    unavailable = observed_source(f"scripts/{entry}.py").relative_to(SCRIPTS)
    (bundle / unavailable).unlink()

    result = invoke(tmp_path, env, bundle / (entry + ".py"), "--help")
    assert result.returncode == 1 and not result.stdout
    failure, = [row for row in events(state) if row.get("entrypoint") == entry]
    assert result.stderr.splitlines() == [b"error: ModuleNotFoundError"]
    assert failure["run_id"] == env["RESEARCH_FEEDBACK_RUN_ID"]
    assert failure["attempt_id"] == env["RESEARCH_FEEDBACK_ATTEMPT_ID"]
    assert failure["stage"] == "startup-imports" and failure["side_effect_state"] == "not_started"
    assert failure["cause_chain"][0]["type"] == "ModuleNotFoundError"
    assert any(frame["file"] == entry + ".py" and frame["function"] == "<module>" and frame["line"] > 0
               for frame in failure["cause_chain"][0]["frames"])

    outbox = Path(env["RESEARCH_FEEDBACK_OUT"])
    row, = [json.loads(line) for line in outbox.read_bytes().splitlines()]
    assert row["run_id"] == failure["run_id"] and row["attempt_id"] == failure["attempt_id"]
    assert row["evidence_ref"] == "rf-cli/1/" + failure["id"]
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    cold = invoke(tmp_path, env, "scripts/rf_job_feedback.py", "get-failure", failure["id"])
    assert cold.returncode == 0 and not cold.stderr
    assert json.loads(cold.stdout)["cause_chain"] == failure["cause_chain"]
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before
