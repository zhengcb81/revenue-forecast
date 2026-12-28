"""RF public CLI through the actual RF stages and controlled public source ports."""

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from test_company_wiki_source_v2 import BODY, _inputs
from test_rf_job_facade import _request

from tools.sync_installations import SKILL_NAME, sync_installation

ROOT = Path(__file__).resolve().parents[1]


def _run(*args, request=None, runtime_root=ROOT):
    return subprocess.run(
        [sys.executable, "-B", str(runtime_root / "scripts/rf_job_cli.py"), *args],
        input=None if request is None else json.dumps(request, ensure_ascii=False),
        stdin=subprocess.DEVNULL if request is None else None,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env=dict(os.environ, PYTHONUTF8="1", PYTHON_DOTENV_DISABLED="1"),
        cwd=runtime_root, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
    )


def _write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _deployment(tmp_path):
    ref, receipt, manifest = _inputs()
    manifest["display_name"] = "Test Co"
    manifest["fiscal_period"] = "FY"
    candidate = {"status": "source_candidate", "source_ref": ref,
                 "byte_verification": "pending_verified_open",
                 "document_kind": "annual_report", "fiscal_year": 2025, "fiscal_period": "FY",
                 "resolution_outcome": "reused_existing", "download_events": 0}

    ff = tmp_path / "ff"
    (ff / "scripts").mkdir(parents=True)
    _write_json(ff / "scripts/reply.json", {"schema_version": "2.0", "status": "source_candidate",
                                           "filing": candidate, "calls": 1, "downloads": 0})
    (ff / "scripts/fetch_filing.py").write_text(
        'from pathlib import Path\nimport json,sys\n'
        'request=json.load(sys.stdin)\n'
        'assert request["company_query"]=="Test Co" and request["filing_intent"]=="reuse_only"\n'
        'assert "--allow-download" not in sys.argv\n'
        'with (Path(__file__).parents[2] / "dispatches").open("ab") as out: out.write(b"source\\n")\n'
        'sys.stdout.buffer.write(Path(__file__).with_name("reply.json").read_bytes())\n',
        encoding="utf-8",
    )
    config = tmp_path / "connector.json"
    config.write_text("{}", encoding="utf-8")
    body = tmp_path / "body.pdf"
    body.write_bytes(BODY)
    _write_json(tmp_path / "receipt.json", dict(receipt, manifest=manifest))
    reader = tmp_path / "reader.py"
    reader.write_text(
        'from pathlib import Path\nimport sys\n'
        'args=sys.argv[1:]\n'
        'assert args[args.index("--purpose")+1]=="filing_reuse"\n'
        'root=Path(__file__).parent\n'
        'sys.stdout.buffer.write((root/"body.pdf").read_bytes())\n'
        'sys.stderr.buffer.write((root/"receipt.json").read_bytes()+b"\\n")\n',
        encoding="utf-8",
    )
    deployment = tmp_path / "deployment.json"
    _write_json(deployment, {
        "schema_version": "rf-job-deployment/1",
        "stages": {
            "source": {"filing_fetch_root": str(ff), "company_wiki_config": str(config),
                       "company_wiki_catalog_config": str(config),
                       "source_reader_command": [sys.executable, "-B", str(reader)],
                       "request_template": {"schema_version": "2.0", "market": "US",
                                            "document_kind": "annual_report", "fiscal_year": 2025,
                                            "mode": "exact", "filing_intent": "reuse_only"}},
            "compute": {}, "publication": {},
        },
        "limits": {"refs": {"unit-drill-0usd": {"max_cost_usd": "0.00", "max_new_downloads": 0}}},
    })
    return deployment, body


@pytest.fixture(params=("source-tree", "installed"))
def hosted_runtime(request, tmp_path):
    if request.param == "source-tree":
        return ROOT
    destination = tmp_path / "installed-skills"
    sync_installation(ROOT, destination)
    installed = destination / SKILL_NAME
    assert not (installed / "tests").exists()
    return installed


def test_public_job_runs_actual_engine_then_replays_and_refuses_changed_source(tmp_path, hosted_runtime):
    if hosted_runtime != ROOT:
        facade_tree = ast.parse(
            (hosted_runtime / "scripts/rf_forecast/jobs/rf_job_facade.py").read_text(encoding="utf-8")
        )
        test_double_classes = [
            node.name
            for node in ast.walk(facade_tree)
            if isinstance(node, ast.ClassDef) and re.match(r"(?:Fake|Simulated|Stub)[A-Z_]", node.name)
        ]
        assert test_double_classes == []
    deployment, body = _deployment(tmp_path)

    def run(*args, request=None):
        return _run(*args, request=request, runtime_root=hosted_runtime)

    owner = tmp_path / "owner"
    owner.mkdir()
    argv = ("--owner-root", str(owner), "--deployment-config", str(deployment))
    request = _request()
    first = run(*argv, "submit", request=request)
    assert first.returncode == 0, first.stderr
    job = json.loads(first.stdout)
    view = job["job_view"]
    assert view["status"] == "succeeded", view
    assert view["cost"] == {"currency": "USD", "value": "0.00"}
    assert [stage["status"] for stage in view["stages"]] == ["completed"] * 3
    assert str(owner) not in first.stdout
    job_id = job["owner_job_id"]
    get_status = run("--owner-root", str(owner), "get-status", "--job-id", job_id)
    assert json.loads(get_status.stdout)["job_view"]["status"] == "succeeded"
    assert job_id in {item["owner_job_id"] for item in json.loads(run(*argv, "list-jobs").stdout)["jobs"]}
    dispatches = tmp_path / "dispatches"
    assert dispatches.read_bytes() == b"source\n"

    body.write_bytes(b"x" * len(BODY))
    replay = json.loads(run(*argv, "submit", request=request).stdout)
    assert replay["owner_job_id"] == job_id
    assert replay["job_view"]["idempotent_replay"] is True
    assert dispatches.read_bytes() == b"source\n"
    failure = run(*argv, "submit", request=dict(request, idempotency_key="changed-source"))
    assert failure.returncode == 0, failure.stderr
    stages = json.loads(failure.stdout)["job_view"]["stages"]
    assert [stage["status"] for stage in stages] == ["failed", "pending", "pending"]
    assert dispatches.read_bytes() == b"source\nsource\n"


@pytest.mark.parametrize(
    "interrupted_tail",
    [b'{"owner_job_id":"rfjob-unfinished', b'{"owner_job_id":"rfjob-unfinished\xc3', b"false\n", None],
    ids=["partial-row", "partial-utf8", "non-object-row", "duplicate-crlf"],
)
def test_public_job_listing_retains_old_and_new_jobs_after_index_damage(tmp_path, interrupted_tail):
    deployment, _ = _deployment(tmp_path)
    owner = tmp_path / "owner"
    owner.mkdir()
    args = ("--owner-root", str(owner), "--deployment-config", str(deployment))

    def submit(key):
        result = _run(*args, "submit", request=_request(idempotency_key=key))
        assert result.returncode == 0, result.stderr
        payload = json.loads(result.stdout)
        assert payload["job_view"]["status"] == "succeeded"
        return payload["owner_job_id"], payload["job_view"]["cost_state"]

    first, _ = submit("before-index-interruption")
    journal = owner / "artifacts/rf_jobs/index/jobs.jsonl"
    before = journal.read_bytes()
    tail = before.rstrip(b"\r\n") + b"\r\n" if interrupted_tail is None else interrupted_tail
    with journal.open("ab") as retained:
        retained.write(tail)

    second, cost = submit("after-index-interruption")
    assert second != first
    frozen_journal = journal.read_bytes()
    prefix = before + tail + (b"" if tail.endswith(b"\n") else b"\n")
    assert frozen_journal.startswith(prefix)
    appended = frozen_journal[len(prefix):].splitlines()
    assert len(appended) == 1 and json.loads(appended[0])["owner_job_id"] == second
    dispatch = tmp_path / "dispatches"
    assert dispatch.read_bytes() == b"source\nsource\n"

    status = _run("--owner-root", str(owner), "get-status", "--job-id", second)
    assert status.returncode == 0, status.stderr
    assert json.loads(status.stdout)["job_view"]["cost_state"] == cost
    assert submit("after-index-interruption") == (second, cost)
    assert dispatch.read_bytes() == b"source\nsource\n"

    listed = _run("--owner-root", str(owner), "list-jobs")
    assert listed.returncode == 0, listed.stderr
    assert [view["owner_job_id"] for view in json.loads(listed.stdout)["jobs"]] == [first, second]
    assert journal.read_bytes() == frozen_journal


def test_public_job_listing_reports_index_io_failure(tmp_path):
    owner = tmp_path / "owner"
    index = owner / "artifacts/rf_jobs/index/jobs.jsonl"
    index.mkdir(parents=True)

    result = _run("--owner-root", str(owner), "list-jobs")

    assert result.returncode == 3 and not result.stdout
    assert json.loads(result.stderr)["error"]["code"] == "internal"
    assert list(index.iterdir()) == []


def test_malformed_deployment_arguments_return_pathless_named_error():
    result = _run("--owner-root", "get-status", "--owner-root", "--job-id", "rfjob-test")
    assert result.returncode == 2 and result.stdout == ""
    assert json.loads(result.stderr)["error"]["code"] == "owner_root_invalid"


def test_public_job_id_never_becomes_an_owner_path(tmp_path):
    for args in (("get-status", "--job-id", "../other"),
                 ("act", "--job-id", "../other", "--action", "reconcile")):
        result = _run("--owner-root", str(tmp_path), *args)
        assert result.returncode == 2 and result.stdout == ""
        assert json.loads(result.stderr)["error"]["code"] == "owner_job_id_invalid"
        assert str(tmp_path) not in result.stderr
    assert not (tmp_path / "artifacts").exists()


@pytest.mark.parametrize("blocked_path", ("jobs", "index/jobs.jsonl"))
def test_submit_recovers_original_admission_after_write_failure(tmp_path, blocked_path):
    deployment, _ = _deployment(tmp_path)
    owner = tmp_path / "owner"
    store = owner / "artifacts/rf_jobs"
    blocked = store / blocked_path
    if blocked_path == "jobs":
        blocked.parent.mkdir(parents=True)
        blocked.touch()
    else:
        blocked.mkdir(parents=True)
    args = ("--owner-root", str(owner), "--deployment-config", str(deployment))
    request = _request(idempotency_key="interrupted-admission")

    failed = _run(*args, "submit", request=request)
    assert failed.returncode == 3 and not failed.stdout
    error = json.loads(failed.stderr)["error"]
    assert error["code"] == "internal"
    claims = json.loads((store / "index/idempotency.json").read_text(encoding="utf-8"))
    original_id, = (claim["owner_job_id"] for claim in claims.values())
    dispatches = tmp_path / "dispatches"
    assert not dispatches.exists()
    if blocked.is_dir():
        blocked.rmdir()
    else:
        blocked.unlink()

    duplicate = _run(*args, "submit", request=request)
    assert duplicate.returncode == 0, duplicate.stderr
    repeated = json.loads(duplicate.stdout)
    assert repeated["owner_job_id"] == original_id
    assert repeated["job_view"]["idempotent_replay"] is True
    assert not dispatches.exists()
    listed = _run(*args, "list-jobs")
    assert listed.returncode == 0, listed.stderr
    assert [view["owner_job_id"] for view in json.loads(listed.stdout)["jobs"]] == [original_id]

    resumed = _run(*args, "act", "--job-id", original_id, "--action", "resume")
    assert resumed.returncode == 0, resumed.stderr
    view = json.loads(resumed.stdout)["job_view"]
    assert view["status"] == "succeeded"
    assert view["cost"] == {"currency": "USD", "value": "0.00"}
    assert dispatches.read_bytes() == b"source\n"
    assert json.loads(_run(*args, "submit", request=request).stdout)["owner_job_id"] == original_id
    assert dispatches.read_bytes() == b"source\n"
