"""D3: mid-flight kill, cold recovery and idempotent zero-duplicate re-dispatch.

The dimension drives ``rf_job_cli`` as a real child process whose source stage blocks
inside a real upstream CLI, then kills the whole process tree the way an operator or an
OOM killer would. Recovery is then read back through ``get-status`` and the explicit
``act`` actions, and the upstream dispatch journal is the request counter: every line is
one real request the fleet actually made.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from rf_e2e_harness import (
    canonical_input_document,
    child_env,
    child_exited,
    child_failure,
    isolated_root,
    jsonl_rows,
    kill_process_tree,
    read_json,
    run_cli,
    spawn_cli,
    strict_object,
    tree_survivors,
    write_json,
    write_text,
    hanging_loopback,
    wait_for,
)

LIMITS_REF = "d3-offline-0usd"

_UPSTREAM = '''\
import sys
import urllib.error
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[2]
sys.stdin.buffer.read()
with (root / "dispatches").open("ab") as journal:
    journal.write(b"source\\n")
try:
    urllib.request.urlopen({url!r} + "/filing", timeout=600).read()
except (urllib.error.URLError, OSError):
    pass
sys.stdout.write(
    '{{"schema_version": "2.0", "status": "fatal", "error_code": "d3_stop",'
    ' "error": "d3 upstream stop", "retryable": false}}'
)
sys.exit(2)
'''


def _deployment(tmp_path: Path, root: Path, *, base_url: str, max_attempts: int = 1) -> Path:
    """Build a deployment whose source stage blocks on a real loopback HTTP request."""
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    write_text(upstream / "scripts" / "fetch_filing.py", _UPSTREAM.format(url=base_url))
    connector = write_json(root / "connector.json", {})
    reader = write_text(root / "reader.py", "import sys\nsys.stdin.buffer.read()\n")
    return write_json(
        root / "deployment.json",
        {
            "schema_version": "rf-job-deployment/1",
            "stages": {
                "source": {
                    "filing_fetch_root": str(upstream),
                    "company_wiki_config": str(connector),
                    "company_wiki_catalog_config": str(connector),
                    "source_reader_command": [sys.executable, "-B", str(reader)],
                    "request_template": {
                        "schema_version": "2.0",
                        "market": "US",
                        "document_kind": "annual_report",
                        "fiscal_year": 2025,
                        "mode": "exact",
                        "filing_intent": "reuse_only",
                    },
                },
                "compute": {"timeout_seconds": 120.0},
                "publication": {"timeout_seconds": 30.0},
            },
            "limits": {
                "refs": {
                    LIMITS_REF: {
                        "max_cost_usd": "0.00",
                        "max_new_downloads": 0,
                        "max_wall_seconds": 900,
                        "max_attempts_per_stage": max_attempts,
                    }
                },
                "default_ref": LIMITS_REF,
            },
        },
    )


def _request(idempotency_key: str = "d3-offline-key") -> dict[str, object]:
    document = canonical_input_document()
    return {
        "schema_version": "rf-job/1",
        "workflow": "full_research",
        "company_query": "Biren",
        "information_as_of": document["as_of_date"],
        "horizon_end_year": max(document["forecast_years"]),
        "scenario_set": ["low", "base", "high"],
        "source_snapshot_ids": [],
        "idempotency_key": idempotency_key,
        "limits_ref": LIMITS_REF,
        "forecast_input": document,
    }


def _owner_store(root: Path) -> Path:
    return root / "owner" / "artifacts" / "rf_jobs"


def _job_id(root: Path) -> str:
    jobs = sorted((_owner_store(root) / "jobs").iterdir())
    if len(jobs) != 1:
        raise AssertionError(f"expected exactly one owner job, found {[p.name for p in jobs]}")
    return jobs[0].name


def _dispatches(root: Path) -> int:
    journal = root / "dispatches"
    if not journal.is_file():
        return 0
    return len(journal.read_bytes().splitlines())


def _act(root: Path, env: dict[str, str], job_id: str, action: str) -> dict[str, object]:
    completed = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(root / "owner"),
        "--deployment-config", str(root / "deployment.json"),
        "act", "--job-id", job_id, "--action", action,
        env=env,
    )
    return strict_object(completed.stdout)["job_view"]


def _status(root: Path, env: dict[str, str], job_id: str) -> dict[str, object]:
    completed = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(root / "owner"),
        "get-status", "--job-id", job_id,
        env=env,
    )
    return strict_object(completed.stdout)["job_view"]


def _interrupt_midflight(
    tmp_path: Path, *, max_attempts: int = 1, name: str = "d3"
) -> tuple[Path, dict[str, str], str, list[int], int]:
    """Submit, wait until the upstream is blocked in a real loopback read, then kill the tree.

    The returned integer is the number of HTTP requests the loopback actually accepted, so
    a caller can prove the child was parked in a network read rather than in a local sleep.
    """
    root = isolated_root(tmp_path, name)
    survivors: list[int] = []
    accepted = 0
    with hanging_loopback() as loop:
        _deployment(tmp_path, root, base_url=loop.base_url, max_attempts=max_attempts)
        env = child_env(root)
        child = spawn_cli(
            "rf_job_cli.py",
            "--owner-root", str(root / "owner"),
            "--deployment-config", str(root / "deployment.json"),
            "submit",
            env=env,
            stdin_text=json.dumps(_request()),
        )
        try:
            if not wait_for(
                lambda: (loop.request_count >= 1 and _dispatches(root) == 1)
                or child_exited(child),
                timeout=180.0,
            ):
                child.kill()
                raise AssertionError(
                    f"the submit never blocked on the loopback: {child_failure(child)}"
                )
            if child_exited(child):
                raise AssertionError(
                    "the submit refused before reaching the loopback: " + child_failure(child)
                )
            accepted = loop.request_count
            # The child is parked inside the socket read: the server has the request but has
            # sent no response, so killing here is a genuine mid-transfer kill.
            assert accepted >= 1, "the loopback never saw the request"
            assert child.poll() is None, "the child must still be in flight at kill time"
            kill_process_tree(child.pid)
            child.communicate(timeout=120)
            survivors = tree_survivors(child.pid)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=60)
        assert child.returncode != 0, "a killed submit must not report success"
        loop.release()
    return root, env, _job_id(root), survivors, accepted


def test_d3_midflight_kill_leaves_no_grandchild_and_preserves_unknown_cost(tmp_path: Path) -> None:
    """The kill must reap the whole tree, and cold recovery must invent no money."""
    root, env, job_id, survivors, accepted = _interrupt_midflight(tmp_path)

    assert accepted >= 1, "the kill must interrupt a real in-flight loopback request"
    assert survivors == [], f"a strong kill left grandchildren alive: {survivors}"
    assert _dispatches(root) == 1

    durable = read_json(_owner_store(root) / "jobs" / job_id / "job.json")
    assert durable["status"] == "running"
    assert durable["result"] is None

    view = _status(root, env, job_id)
    assert view["owner_job_id"] == job_id
    assert view["status"] == "interrupted"
    assert view["cost_state"] == "unknown"
    assert view["cost"] is None
    assert "reconcile" in view["allowed_actions"]
    assert _dispatches(root) == 1, "reading cold state must not re-dispatch upstream"

    reconciled = _act(root, env, job_id, "reconcile")
    assert reconciled["status"] == "interrupted"
    assert reconciled["cost_state"] == "unknown"
    assert reconciled["cost"] is None
    assert _dispatches(root) == 1, "reconcile must never repeat the upstream request"


def test_d3_single_uncertain_attempt_is_never_redispatched(tmp_path: Path) -> None:
    """With one allowed attempt, an interrupted stage must not be re-sent, even by resume."""
    root, env, job_id, _, _ = _interrupt_midflight(tmp_path, max_attempts=1, name="d3-single")

    _status(root, env, job_id)
    _act(root, env, job_id, "reconcile")
    assert _dispatches(root) == 1

    resumed = _act(root, env, job_id, "resume")
    assert _dispatches(root) == 1, "a spent single attempt must never be re-dispatched"
    assert resumed["cost_state"] == "unknown"
    assert resumed["status"] in {"interrupted", "failed"}
    assert _dispatches(root) == 1


def test_d3_resume_redispatch_requires_a_remaining_stage_budget(tmp_path: Path) -> None:
    """Resume re-runs the stage only because the deployment granted a second attempt."""
    root, env, job_id, _, _ = _interrupt_midflight(tmp_path, max_attempts=2, name="d3-budget")

    _status(root, env, job_id)
    _act(root, env, job_id, "reconcile")
    assert _dispatches(root) == 1

    resumed = _act(root, env, job_id, "resume")
    assert _dispatches(root) == 2, "a granted second attempt is the only reason to re-dispatch"
    assert resumed["cost_state"] == "unknown"

    settled = _act(root, env, job_id, "reconcile")
    assert settled["status"] == "failed"
    assert _dispatches(root) == 2, "reconcile after a terminal state must stay free"


def test_d3_late_stale_child_write_is_isolated_from_recovered_state(tmp_path: Path) -> None:
    """A write that lands after the kill cannot rewrite the durable job record."""
    root, env, job_id, _, _ = _interrupt_midflight(tmp_path)
    store = _owner_store(root) / "jobs" / job_id
    before = (store / "job.json").read_bytes()

    attempt = store / "stages" / "source" / "a1"
    attempt.mkdir(parents=True, exist_ok=True)
    write_json(attempt / "result.json", {"status": "completed", "stale": True})
    write_json(attempt / "response.json", {"status": "succeeded", "cost": "0.00"})

    assert (store / "job.json").read_bytes() == before
    view = _status(root, env, job_id)
    assert view["status"] == "interrupted"
    assert view["cost_state"] == "unknown"
    assert view["cost"] is None
    assert _dispatches(root) == 1
    assert (store / "job.json").read_bytes() == before


def test_d3_recovery_journal_keeps_every_attempt_row(tmp_path: Path) -> None:
    """Cold recovery must append to the owner journal, never rewrite or drop a row."""
    root, env, job_id, _, _ = _interrupt_midflight(tmp_path)
    journal = _owner_store(root) / "index" / "jobs.jsonl"
    original = journal.read_bytes()
    rows_before = jsonl_rows(journal)

    _status(root, env, job_id)
    _act(root, env, job_id, "reconcile")
    _act(root, env, job_id, "resume")

    rows_after = jsonl_rows(journal)
    assert journal.read_bytes().startswith(original)
    assert [row["owner_job_id"] for row in rows_after[: len(rows_before)]] == [
        row["owner_job_id"] for row in rows_before
    ]
    assert {row["owner_job_id"] for row in rows_after} == {job_id}


@pytest.mark.parametrize("action", ["reconcile", "resume"])
def test_d3_unknown_job_is_reported_unknown_and_never_dispatches(
    tmp_path: Path, action: str
) -> None:
    """Cold recovery of a job this owner never admitted reports unknown, inventing nothing."""
    root = isolated_root(tmp_path, "d3-unknown")
    _deployment(tmp_path, root, base_url="http://127.0.0.1:1")
    env = child_env(root)
    completed = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(root / "owner"),
        "--deployment-config", str(root / "deployment.json"),
        "act", "--job-id", "rfjob-20260101-000000000000", "--action", action,
        env=env,
    )
    if action == "reconcile":
        view = strict_object(completed.stdout)["job_view"]
        assert completed.stderr == ""
        assert view["owner_job_id"] == "rfjob-20260101-000000000000"
        assert view["status"] == "unknown"
        assert view["status_known"] is False
        assert view["cost"] is None
    else:
        # resume is an owner-mutating action, so it must fail closed on an absent job.
        assert completed.returncode != 0
        assert completed.stdout == ""
        error = json.loads(completed.stderr)
        assert error["error"]["code"] == "owner_job_not_found"
        assert str(tmp_path) not in completed.stderr
    jobs = _owner_store(root) / "jobs"
    assert not jobs.exists() or not any(jobs.iterdir())
    assert _dispatches(root) == 0
    assert str(tmp_path) not in completed.stdout


def test_d3_filing_fetch_client_killed_while_parked_on_the_loopback(tmp_path: Path) -> None:
    """The filing client itself, killed mid-request, must leave no orphan and no output.

    This is the second half of the D3 requirement: not only the job facade, but the real
    ``filing_fetch_client`` process is killed while blocked in an HTTP read, and it must
    fail closed rather than emit a partial envelope or leave a grandchild behind.
    """
    root = isolated_root(tmp_path, "d3-client")
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    with hanging_loopback() as loop:
        write_text(
            upstream / "scripts" / "fetch_filing.py",
            _UPSTREAM.format(url=loop.base_url),
        )
        request = write_json(
            root / "request.json",
            {"company_query": "Biren", "filing_intent": "reuse_only",
             "document_kind": "annual_report", "fiscal_year": 2025},
        )
        env = child_env(root, overrides={"RF_FILING_FETCH_ROOT": str(upstream)})
        child = spawn_cli(
            "filing_fetch_client.py", "--request-file", str(request), env=env
        )
        survivors: list[int] = []
        try:
            if not wait_for(
                lambda: loop.request_count >= 1 or child_exited(child), timeout=180.0
            ):
                child.kill()
                raise AssertionError(
                    f"the client never blocked on the loopback: {child_failure(child)}"
                )
            if child_exited(child):
                raise AssertionError(
                    "the client refused before reaching the loopback: " + child_failure(child)
                )
            assert loop.request_count >= 1
            assert child.poll() is None, "the client must still be in flight at kill time"
            kill_process_tree(child.pid)
            stdout, _ = child.communicate(timeout=120)
            survivors = tree_survivors(child.pid)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=60)
            loop.release()

    assert child.returncode != 0, "a killed client must not report success"
    assert stdout == "", "a killed client must not emit a partial machine envelope"
    assert survivors == [], f"a strong kill left grandchildren alive: {survivors}"

