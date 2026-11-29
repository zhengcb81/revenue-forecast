"""Run actual wheel-generated RF commands from a blank unrelated directory."""

import argparse
from hashlib import sha256
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--wheel", required=True, type=Path)
parser.add_argument("--evidence", required=True, type=Path)
parser.add_argument("--archived-stage", type=Path, help="immutable pre-package RF source-stage artifact")
args = parser.parse_args()
known_source = Path(__file__).resolve().parents[1]
wheel = args.wheel.resolve(strict=True)
receipt = args.evidence.resolve()
receipt.parent.mkdir(parents=True, exist_ok=True)
sys.path[0:0] = [str(known_source), str(known_source / "scripts"), str(known_source / "tests")]
from test_rf_job_facade_cli import _deployment  # noqa: E402
from test_rf_job_facade import _request  # noqa: E402
from test_rf_job_feedback_roots import lookup_request  # noqa: E402
from test_f4_failure_coverage import observations  # noqa: E402
from b34_admin import test_research_attempt as archived  # noqa: E402

proof = {"wheel": wheel.name, "wheel_sha256": sha256(wheel.read_bytes()).hexdigest(), "operations": []}
env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
           PYTHON_DOTENV_DISABLED="1", PYTHONNOUSERSITE="1", PIP_NO_INDEX="1")
for key in ("PYTHONPATH", "PYTHONHOME", "RESEARCH_FEEDBACK_DIR", "RESEARCH_FEEDBACK_OUT",
            "RESEARCH_FEEDBACK_RUN_ID", "RESEARCH_FEEDBACK_ATTEMPT_ID", "FMP_API_KEY", "FMP_API_KEY_FILE"):
    env.pop(key, None)

with zipfile.ZipFile(wheel) as installed:
    names = installed.namelist()
    assert not any(item.startswith(("tests/", "tools/", "scripts/")) for item in names)
    assert any(item == "rf_forecast/jobs/rf_job_store.py" for item in names)
    proof["packaged_files"] = len(names)

def run(args, *, data=None, expected=0, timeout=60, host_installer=False):
    environment = env
    if host_installer:
        # Use the host's already installed pip only to populate the clean venv.
        environment = {key: value for key, value in env.items() if key != "PYTHONNOUSERSITE"}
    result = subprocess.run(
        list(map(str, args)), cwd=outside, env=environment,
        input=data if data is not None else None, stdin=subprocess.DEVNULL if data is None else None,
        capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )
    proof["operations"].append({"entry": Path(args[0]).name, "command": list(map(str, args[1:])),
                                "exit": result.returncode, "stderr": result.stderr})
    assert result.returncode == expected, (args, result.stdout, result.stderr)
    return result.stdout


def check_archived_attempt(python, stage, root):
    owner = root / "old-workspace"
    owner.mkdir()
    frozen_stage = root / "frozen-code/scripts/source_preparation.py"
    frozen_stage.parent.mkdir(parents=True)
    shutil.copyfile(stage.resolve(strict=True), frozen_stage)
    previous = archived.ROOT
    archived.ROOT = frozen_stage.parents[1]
    try:
        original = archived.fixture_run(owner)
    finally:
        archived.ROOT = previous
    before = {path: sha256(path.read_bytes()).hexdigest() for path in original.rglob("*") if path.is_file()}
    data = json.dumps({
        "workspace": str(owner), "run_id": original.name, "entity_id": archived.ENT,
        "listing_id": archived.LISTING, "identity": archived.identity(archived.ENT),
        "recorder_sha": archived.RECORDER_SHA,
    })
    program = """
from pathlib import Path
import json
import sys
from rf_forecast.catalog.report_catalog import ReportCatalog
from rf_forecast.catalog.report_catalog_research_attempt import import_research_attempt

spec = json.load(sys.stdin)
result = import_research_attempt(
    ReportCatalog(root=Path(spec["workspace"])),
    run_id=spec["run_id"], entity_id=spec["entity_id"], listing_id=spec["listing_id"],
    identity_resolver=lambda _: spec["identity"], recorder_sha256=spec["recorder_sha"],
)
print(json.dumps(result, ensure_ascii=True))
"""
    cmd = [python, "-I", "-B", "-c", program]
    first = json.loads(run(cmd, data=data))
    assert first["registered"]["reports"] == []
    assert json.loads(run(cmd, data=data)) == first
    fingerprint = sha256(frozen_stage.read_bytes()).hexdigest()
    frozen_stage.write_bytes(frozen_stage.read_bytes() + b"\n# changed artifact")
    assert run(cmd, data=data, expected=1) == ""
    assert "source-preparation code" in proof["operations"][-1]["stderr"]
    assert before == {path: sha256(path.read_bytes()).hexdigest() for path in original.rglob("*") if path.is_file()}
    proof["archived_attempt"] = {"same_receipt": True, "changed_code_refused": True, "stage_sha256": fingerprint}


def check_startup_failure(cli, venv, outbox):
    existing = {(row["run_id"], row["attempt_id"], row["step_id"]) for row in observations(outbox)}
    env["RESEARCH_FEEDBACK_RUN_ID"] = "rf-wheel-import-failure"
    env["RESEARCH_FEEDBACK_ATTEMPT_ID"] = "native-startup-attempt"
    [owner_dependency] = venv.rglob("forecast_application.py")
    held = owner_dependency.with_suffix(".hold")
    owner_dependency.rename(held)
    try:
        secret = "fixture_token_not_for_receipts_9031"
        assert cli("rf-forecast", str(outside / "missing-input.json"), "--output", secret, expected=1) == ""
        error = proof["operations"][-1]["stderr"]
        assert error.strip() == "error: ModuleNotFoundError" and secret not in error
        [event] = [row for row in observations(outbox)
                   if (row["run_id"], row["attempt_id"], row["step_id"]) not in existing]
        assert event["run_id"] == env["RESEARCH_FEEDBACK_RUN_ID"]
        assert event["attempt_id"] == env["RESEARCH_FEEDBACK_ATTEMPT_ID"]
        cold = cli("rf-feedback", "get-failure", event["evidence_ref"].split("/")[-1])
        assert secret not in cold
        original = json.loads(cold)
        assert (original["run_id"], original["attempt_id"]) == (event["run_id"], event["attempt_id"])
        assert original["native_code"] == "ModuleNotFoundError"
        assert original["stage"] == "startup-imports"
        assert original["side_effect_state"] == "not_started"
        assert original["code_version"] == event["version"]
        proof["startup_failure"] = {"same_run_attempt": True, "dispatches": 0, "secret_redacted": True}
    finally:
        held.rename(owner_dependency)

try:
    with TemporaryDirectory(prefix="wheel-isolated-", dir=receipt.parent) as temporary:
        proof_root = Path(temporary)
        outside = proof_root / "empty"
        outside.mkdir()
        owner = proof_root / "workspace"
        owner.mkdir()
        fixtures = proof_root / "fixtures"
        fixtures.mkdir()
        venv = proof_root / "venv"
        env["LOCALAPPDATA"] = env["XDG_STATE_HOME"] = str(proof_root / "state")
        env["RESEARCH_FEEDBACK_DIR"] = str(proof_root / "feedback")
        env["REVENUE_PUBLICATION_REGISTRY"] = str(proof_root / "registry.jsonl")
        run([sys.executable, "-I", "-B", "-m", "venv", "--without-pip", venv], timeout=90)
        bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
        exe = ".exe" if os.name == "nt" else ""
        python = bin_dir / ("python" + exe)
        run([sys.executable, "-B", "-m", "pip", "--python", python, "install",
             "--no-index", "--no-deps", wheel], timeout=90, host_installer=True)

        def cli(name, *args, **kwargs):
            return run([bin_dir / (name + exe), *args], **kwargs)

        commands = ("rf-forecast", "rf-prepare", "rf-job", "rf-catalog", "rf-feedback")
        for name in commands:
            assert "usage:" in cli(name, "--help").lower(), name
        assert "manifest_sha256=" in cli("rf-forecast", "--version")

        request = _request(idempotency_key="isolated-wheel-source-compute")
        forecast_path = fixtures / "forecast.json"
        forecast_path.write_text(json.dumps(request["forecast_input"]), encoding="utf-8")
        assert cli("rf-forecast", forecast_path, "--validate-only").strip() == "valid"

        deployment, _ = _deployment(fixtures)
        original = json.loads(deployment.read_text(encoding="utf-8"))
        original["python"] = str(python)
        original["stages"]["source"]["source_reader_command"][0] = str(python)
        deployment.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")

        job_args = ["--owner-root", owner, "--deployment-config", deployment]
        request_text = json.dumps(request, ensure_ascii=False)
        job = json.loads(cli("rf-job", *job_args, "submit", data=request_text, timeout=90))
        job_id = job["owner_job_id"]
        assert job["job_view"]["status"] == "succeeded", job
        assert job["job_view"]["cost"] == {"currency": "USD", "value": "0.00"}
        assert [stage["status"] for stage in job["job_view"]["stages"]] == ["completed"] * 3
        repeated = json.loads(cli("rf-job", *job_args, "submit", data=request_text))
        assert repeated["owner_job_id"] == job_id
        assert repeated["job_view"]["idempotent_replay"] is True
        assert (fixtures / "dispatches").read_bytes() == b"source\n"

        catalog = owner / "artifacts/report_catalog"
        catalog.mkdir(parents=True)
        (catalog / "catalog.jsonl").touch()
        history = json.loads(cli("rf-catalog", "--owner-root", owner, "list-runs",
                                 "--entity-id", "ENT-fixture"))
        assert history["items"] == []

        [usage] = [row for row in observations(Path(env["RESEARCH_FEEDBACK_DIR"]))
                   if row.get("check_id") == "job-usage"]
        read_back = json.loads(cli("rf-feedback", "reconcile", "--owner-root", owner,
                                   data=json.dumps(lookup_request(usage))))
        assert read_back["result"] == {
            "status": "known", "job_status": "succeeded", "cost_state": "known",
            "evidence_ref": f"rf-job/1/{job_id}/publication-1",
        }
        assert (fixtures / "dispatches").read_bytes() == b"source\n"
        if args.archived_stage is not None:
            check_archived_attempt(python, args.archived_stage, proof_root)
        check_startup_failure(cli, venv, Path(env["RESEARCH_FEEDBACK_DIR"]))
        assert list(outside.iterdir()) == []
        proof["job_id"] = job_id
        proof["cost_usd"] = "0.00"
        proof["original_source_dispatches"] = 1
        proof["passed"] = True
finally:
    receipt.write_text(json.dumps(proof, ensure_ascii=False, indent=2), encoding="utf-8")
