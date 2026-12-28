"""D1: the offline main chain — segmentation, immutable publication, exact read protocol.

The chain is driven entirely through shipped CLIs: the formal forecast produces the
deterministic segmented model (low/base/high, sensitivities, digests), publishes one
validated line into the append-only registry, and the catalog/report readers are then
asked for exact documents. Nothing here reaches the network or a sibling checkout.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from rf_e2e_harness import (
    CANONICAL_INPUT,
    child_env,
    isolated_root,
    jsonl_rows,
    run_cli,
    strict_object,
    write_json,
    write_text,
)

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

# The repository's own source-stage fixture shape, reused so this dimension exercises the
# real job facade rather than re-inventing a second, divergent stand-in.
from test_company_wiki_source_v2 import BODY, _inputs  # noqa: E402
from test_rf_job_facade import _request as _facade_request  # noqa: E402

_SCENARIOS = ["low", "base", "high"]

_REQUIRED_TOP_LEVEL = {
    "schema_version",
    "engine_version",
    "company_name",
    "as_of_date",
    "currency",
    "unit",
    "forecast_years",
    "segments",
    "consolidated_forecast",
    "sensitivities",
    "scenario_probabilities",
    "parameter_trace",
    "publication_receipt",
    "input_sha256",
    "result_sha256",
}


def _forecast(root: Path, env: dict[str, str], name: str = "forecast.json"):
    """Run the formal forecast CLI on the frozen canonical input."""
    output = root / "out" / name
    completed = run_cli(
        "revenue_forecast.py", str(CANONICAL_INPUT), "--output", str(output), env=env
    )
    return completed, output


def _document(output: Path) -> dict:
    return json.loads(output.read_text(encoding="utf-8"))


@pytest.fixture
def published(tmp_path: Path):
    """Publish one formal forecast and return its document and owner root."""
    root = isolated_root(tmp_path, "d1")
    env = child_env(root)
    completed, output = _forecast(root, env)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "", "a --output run keeps stdout free of the report"
    return root, env, _document(output), output


def test_d1_formal_forecast_emits_the_exact_segmented_model_contract(published) -> None:
    """Every segment carries an explicit low/base/high model, drivers and formula."""
    root, env, document, output = published

    missing = _REQUIRED_TOP_LEVEL - set(document)
    assert not missing, f"formal output is missing required contracts: {sorted(missing)}"
    assert document["schema_version"] in {"3.7", "3.8", "3.9", "3.10"}
    assert document["forecast_years"], "the forecast must cover at least one year"
    assert document["segments"], "a revenue forecast must carry at least one segment"

    for segment in document["segments"]:
        assert segment["name"], "every segment needs a stable name"
        assert isinstance(segment["base_revenue"], (int, float))
        scenarios = segment["scenarios"]
        assert set(scenarios) == set(_SCENARIOS), (segment["name"], sorted(scenarios))
        for name in _SCENARIOS:
            scenario = scenarios[name]
            assert scenario["model"], f"{segment['name']}/{name} needs a model"
            assert scenario["formula"], f"{segment['name']}/{name} needs a formula"
            assert scenario["driver_values"], f"{segment['name']}/{name} needs drivers"
            assert scenario["driver_parameter_ids"], (
                f"{segment['name']}/{name} must trace drivers to parameter ids"
            )

    assert document["sensitivities"], "the formal output must ship sensitivity shocks"
    for shock in document["sensitivities"]:
        assert shock["parameter_id"] in _parameter_ids(document), (
            "a sensitivity must reference a parameter the trace actually carries"
        )
        assert "baseline_terminal_revenue" in shock
        assert "down_terminal_revenue" in shock and "up_terminal_revenue" in shock

    receipt = document["publication_receipt"]
    assert receipt["formal_output_mode"] == "formal"
    assert receipt["freeform_override_allowed"] is False
    assert receipt["attestation_status"] == "unattested"
    assert receipt["gate_ids"], "the receipt must name the gates it passed"
    assert len(receipt["validated_input_sha256"]) == 64
    assert len(receipt["validated_payload_sha256"]) == 64


def _parameter_ids(document: dict) -> set[str]:
    trace = document.get("parameter_trace")
    if isinstance(trace, dict):
        return set(trace)
    if isinstance(trace, list):
        return {
            entry["parameter_id"] if isinstance(entry, dict) else str(entry)
            for entry in trace
        }
    raise AssertionError("parameter_trace must be a mapping or a sequence")


def test_d1_forecast_is_deterministic_and_its_snapshot_is_immutable(published) -> None:
    """Re-running the same input reproduces the bytes; a changed input cannot."""
    root, env, document, output = published
    first_bytes = output.read_bytes()

    again = root / "out" / "forecast-again.json"
    rerun = run_cli(
        "revenue_forecast.py", str(CANONICAL_INPUT), "--output", str(again), env=env
    )
    assert rerun.returncode == 0, rerun.stderr
    assert again.read_bytes() == first_bytes, "the model must be byte-deterministic"
    assert _document(again)["result_sha256"] == document["result_sha256"]

    mutated_input = write_json(
        root / "mutated-input.json",
        json.loads(CANONICAL_INPUT.read_text(encoding="utf-8")) | {
            "as_of_date": "2026-08-05",
        },
    )
    changed = root / "out" / "forecast-mutated.json"
    rerun_mutated = run_cli(
        "revenue_forecast.py", str(mutated_input), "--output", str(changed), env=env
    )
    assert rerun_mutated.returncode == 0, rerun_mutated.stderr
    changed_document = _document(changed)
    assert changed_document["result_sha256"] != document["result_sha256"], (
        "a changed information date must change the result digest"
    )
    assert output.read_bytes() == first_bytes, "an earlier snapshot must not be rewritten"


def test_d1_publication_registry_holds_one_validated_immutable_line(published) -> None:
    """The immutable publication record is append-only and audits clean."""
    root, env, document, _ = published
    registry = root / "registry" / "publications.jsonl"
    rows = jsonl_rows(registry)
    assert len(rows) == 1
    row = rows[0]
    assert row["artifact_type"] == "forecast"
    assert row["validation_status"] == "validated"
    assert row["publisher"] == "revenue-forecast"
    assert row["input_sha256"] == document["input_sha256"]
    assert row["result_sha256"] == document["result_sha256"]
    assert len(row["line_sha256"]) == 64
    assert len(row["receipt_sha256"]) == 64
    assert row["registered_at"]

    audit = run_cli("publication_registry.py", "audit", env=env)
    assert audit.returncode == 0, audit.stdout + audit.stderr

    lookup = run_cli(
        "publication_registry.py", "lookup", "--input-sha", document["input_sha256"], env=env
    )
    assert lookup.returncode == 0, lookup.stdout + lookup.stderr
    assert document["input_sha256"] in json.dumps(strict_object(lookup.stdout))


def test_d1_a_second_publication_appends_without_rewriting_the_first(published) -> None:
    """Two publications leave two ordered rows and the first row byte-identical."""
    root, env, document, _ = published
    registry = root / "registry" / "publications.jsonl"
    first = registry.read_bytes()

    mutated = write_json(
        root / "second-input.json",
        json.loads(CANONICAL_INPUT.read_text(encoding="utf-8")) | {"as_of_date": "2026-08-06"},
    )
    completed = run_cli(
        "revenue_forecast.py", str(mutated), "--output", str(root / "out" / "second.json"),
        env=env,
    )
    assert completed.returncode == 0, completed.stderr

    text = registry.read_text(encoding="utf-8")
    assert text.startswith(first.decode("utf-8")), "the first publication was rewritten"
    rows = jsonl_rows(registry)
    assert len(rows) == 2
    assert rows[0]["input_sha256"] == document["input_sha256"]
    assert rows[1]["input_sha256"] != rows[0]["input_sha256"]
    assert rows[0]["line_sha256"] != rows[1]["line_sha256"]


def test_d1_validate_only_writes_no_report_and_no_publication(tmp_path: Path) -> None:
    """The validation gate must not publish, so a dry run cannot move the registry."""
    root = isolated_root(tmp_path, "d1-validate")
    env = child_env(root)
    output = root / "out" / "validated.json"
    completed = run_cli(
        "revenue_forecast.py", str(CANONICAL_INPUT),
        "--output", str(output), "--validate-only", env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert not output.exists(), "--validate-only must not write the formal report"
    registry = root / "registry" / "publications.jsonl"
    assert jsonl_rows(registry) == []


def test_d1_catalog_requires_an_opaque_entity_identifier(tmp_path: Path) -> None:
    """The catalog reader refuses a display name, so identity can never be guessed."""
    root = isolated_root(tmp_path, "d1-catalog")
    empty_owner = root / "empty-owner"
    (empty_owner / "artifacts" / "report_catalog").mkdir(parents=True, exist_ok=True)
    env = child_env(root)
    display = "Shanghai Biren Technology Co., Ltd."
    refused = run_cli(
        "report_catalog_cli.py", "--owner-root", str(empty_owner), "list-runs", "--entity-id", display, env=env,
    )
    assert refused.returncode == 2
    assert refused.stdout == ""
    error = strict_object(refused.stderr)["error"]
    assert error["code"] == "invalid_id"
    assert display not in refused.stderr

    empty = run_cli(
        "report_catalog_cli.py", "--owner-root", str(empty_owner), "list-runs", "--entity-id", "ent-biren", env=env,
    )
    assert empty.returncode == 0, empty.stderr
    payload = strict_object(empty.stdout)
    assert payload["schema_version"] == "rf-report-catalog/1"
    assert payload["items"] == []
    assert payload["page"]["total"] == 0
    assert payload["page"]["total_status"] == "exact"
    assert "read" in payload["snapshot"]["capabilities"]
    assert payload["catalog_revision"] == "0" * 64


def _sealed_job(tmp_path: Path):
    """Run the real job facade to a succeeded job and return its sealed owner tree.

    The source stage is a real upstream CLI, the compute stage is the real engine and the
    publication stage publishes into the isolated registry, so the resulting stage artifacts
    are the same artifacts the admission path is asked to seal.
    """
    root = isolated_root(tmp_path, "d1-sealed")
    (root / "owner" / "artifacts" / "report_catalog").mkdir(parents=True, exist_ok=True)
    ref, receipt, manifest = _inputs()
    manifest["display_name"] = "Biren Test Co"
    manifest["fiscal_period"] = "FY"
    candidate = {
        "status": "source_candidate", "source_ref": ref,
        "byte_verification": "pending_verified_open",
        "document_kind": "annual_report", "fiscal_year": 2025, "fiscal_period": "FY",
        "resolution_outcome": "reused_existing", "download_events": 0,
    }
    upstream = root / "upstream"
    (upstream / "scripts").mkdir(parents=True, exist_ok=True)
    write_json(upstream / "scripts" / "reply.json", {
        "schema_version": "2.0", "status": "source_candidate",
        "filing": candidate, "calls": 1, "downloads": 0,
    })
    write_text(
        upstream / "scripts" / "fetch_filing.py",
        "import sys\n"
        "from pathlib import Path\n"
        "sys.stdin.read()\n"
        "sys.stdout.buffer.write(Path(__file__).with_name('reply.json').read_bytes())\n",
    )
    connector = write_json(root / "connector.json", {})
    (root / "body.pdf").write_bytes(BODY)
    write_json(root / "receipt.json", dict(receipt, manifest=manifest))
    reader = write_text(
        root / "reader.py",
        "import sys\n"
        "from pathlib import Path\n"
        "root = Path(__file__).parent\n"
        "sys.stdout.buffer.write((root / 'body.pdf').read_bytes())\n"
        "sys.stderr.buffer.write((root / 'receipt.json').read_bytes() + b'\\n')\n",
    )
    deployment = write_json(root / "job-deployment.json", {
        "schema_version": "rf-job-deployment/1",
        "stages": {
            "source": {
                "filing_fetch_root": str(upstream),
                "company_wiki_config": str(connector),
                "company_wiki_catalog_config": str(connector),
                "source_reader_command": [sys.executable, "-B", str(reader)],
                "request_template": {
                    "schema_version": "2.0", "market": "US", "document_kind": "annual_report",
                    "fiscal_year": 2025, "mode": "exact", "filing_intent": "reuse_only",
                },
            },
            "compute": {}, "publication": {},
        },
        "limits": {
            "refs": {"d1-0usd": {"max_cost_usd": "0.00", "max_new_downloads": 0}},
            "default_ref": "d1-0usd",
        },
    })
    env = child_env(root)
    request = _facade_request()
    request["limits_ref"] = "d1-0usd"
    submitted = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(root / "owner"),
        "--deployment-config", str(deployment),
        "submit",
        env=env,
        stdin_text=json.dumps(request),
    )
    view = strict_object(submitted.stdout)["job_view"]
    assert view["status"] == "succeeded", view
    return root, env, view["owner_job_id"], root / "owner" / "artifacts" / "rf_jobs"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_d1_stage_artifacts_are_sealed_by_their_recorded_digest(tmp_path: Path) -> None:
    """Research evidence sealing: every stage artifact matches its recorded sha256 exactly."""
    root, env, job_id, store = _sealed_job(tmp_path)
    job = json.loads((store / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))
    assert job["status"] == "succeeded"
    seals = job["result"]["stage_artifacts"]
    assert set(seals) == {"source", "compute", "publication"}, sorted(seals)

    for stage, seal in seals.items():
        artifact = store / "jobs" / job_id / "stages" / stage / "a1" / seal["artifact"]
        assert artifact.is_file(), (stage, seal["artifact"])
        assert len(seal["sha256"]) == 64
        assert _sha256(artifact) == seal["sha256"], (
            f"the {stage} artifact does not match its sealed digest"
        )


def test_d1_a_tampered_stage_artifact_breaks_its_seal(tmp_path: Path) -> None:
    """A sealed artifact that changes afterwards is detected by the production job CLI."""
    root, env, job_id, store = _sealed_job(tmp_path)
    owner = root / "owner"
    job = json.loads((store / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))
    seal = job["result"]["stage_artifacts"]["compute"]
    artifact = store / "jobs" / job_id / "stages" / "compute" / "a1" / seal["artifact"]
    original = artifact.read_bytes()
    assert _sha256(artifact) == seal["sha256"]

    before = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(owner),
        "get-status",
        "--job-id", job_id,
        env=env,
    )
    assert before.returncode == 0, before.stderr
    before_view = strict_object(before.stdout)["job_view"]
    assert before_view["status"] == "succeeded", before_view
    assert next(s for s in before_view["stages"] if s["stage"] == "compute")["status"] == "completed"

    artifact.write_bytes(original + b"\n# tampered\n")
    assert _sha256(artifact) != seal["sha256"], (
        "the seal must not survive a modified artifact"
    )

    after = run_cli(
        "rf_job_cli.py",
        "--owner-root", str(owner),
        "get-status",
        "--job-id", job_id,
        env=env,
    )
    assert after.returncode == 0, after.stderr
    after_view = strict_object(after.stdout)["job_view"]
    assert after_view["status"] == "interrupted", (
        f"production CLI must detect the broken stage seal: {after_view}"
    )
    compute_stage = next(s for s in after_view["stages"] if s["stage"] == "compute")
    assert compute_stage["status"] == "interrupted", compute_stage
    assert "reconcile" in after_view["allowed_actions"], after_view
    assert (store / "jobs" / job_id / "job.json").read_bytes(), "the durable record stays"


def test_d1_catalog_admission_refuses_without_a_managed_catalog(tmp_path: Path) -> None:
    """报告目录登记: admission is impossible without the managed catalog directory."""
    root, env, job_id, store = _sealed_job(tmp_path)
    bare = isolated_root(tmp_path, "d1-bare")
    deployment = write_json(root / "import-config.json", {
        "schema_version": "rf-job-import-deployment/1",
        "company_wiki": {"python": sys.executable, "code_root": str(root),
                         "catalog_config": str(root / "connector.json"),
                         "timeout_seconds": 30, "max_output_bytes": 1048576},
        "stockwiki_bridge_config": str(root / "connector.json"),
    })
    completed = run_cli(
        "report_catalog_identity_cli.py",
        "--owner-root", str(bare / "owner"),
        "import-rf-job",
        "--deployment-config", str(deployment),
        "--job-root", str(store),
        "--job-id", job_id,
        "--job-sha256", _sha256(store / "jobs" / job_id / "job.json"),
        "--report-sha256", _sha256(
            store / "jobs" / job_id / "stages" / "compute" / "a1" / "report.md"
        ),
        "--entity-id", "ent-biren", "--listing-id", "lst-biren",
        env=env,
    )
    assert completed.returncode != 0
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] == "owner_root_missing"


def test_d1_catalog_admission_refuses_an_unsupported_deployment_schema(tmp_path: Path) -> None:
    """The admission deployment contract is exact; a look-alike schema is refused by name."""
    root, env, job_id, store = _sealed_job(tmp_path)
    deployment = write_json(root / "import-config-bad.json", {
        "schema_version": "rf-job-deployment/1",
        "company_wiki": {"python": sys.executable, "code_root": str(root),
                         "catalog_config": str(root / "connector.json"),
                         "timeout_seconds": 30, "max_output_bytes": 1048576},
        "stockwiki_bridge_config": str(root / "connector.json"),
    })
    completed = run_cli(
        "report_catalog_identity_cli.py",
        "--owner-root", str(root / "owner"),
        "import-rf-job",
        "--deployment-config", str(deployment),
        "--job-root", str(store),
        "--job-id", job_id,
        "--job-sha256", _sha256(store / "jobs" / job_id / "job.json"),
        "--report-sha256", _sha256(
            store / "jobs" / job_id / "stages" / "compute" / "a1" / "report.md"
        ),
        "--entity-id", "ent-biren", "--listing-id", "lst-biren",
        env=env,
    )
    assert completed.returncode != 0
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] == "deployment_config_invalid"


def test_d1_catalog_admission_never_guesses_a_sibling_checkout(tmp_path: Path) -> None:
    """Without a real company-wiki code root the admission stops instead of searching."""
    root, env, job_id, store = _sealed_job(tmp_path)
    deployment = write_json(root / "import-config-nocwp.json", {
        "schema_version": "rf-job-import-deployment/1",
        "company_wiki": {"python": sys.executable, "code_root": str(root),
                         "catalog_config": str(root / "connector.json"),
                         "timeout_seconds": 30, "max_output_bytes": 1048576},
        "stockwiki_bridge_config": str(root / "connector.json"),
    })
    completed = run_cli(
        "report_catalog_identity_cli.py",
        "--owner-root", str(root / "owner"),
        "import-rf-job",
        "--deployment-config", str(deployment),
        "--job-root", str(store),
        "--job-id", job_id,
        "--job-sha256", _sha256(store / "jobs" / job_id / "job.json"),
        "--report-sha256", _sha256(
            store / "jobs" / job_id / "stages" / "compute" / "a1" / "report.md"
        ),
        "--entity-id", "ent-biren", "--listing-id", "lst-biren",
        env=env,
    )
    assert completed.returncode != 0
    assert completed.stdout == ""
    error = strict_object(completed.stderr)
    assert error["error_code"] in {"deployment_config_invalid", "config_error"}
    # The refusal is pathless and names the missing capability; which capability is reported
    # first depends on the host interpreter, so only the class of refusal is asserted. It must
    # never substitute a guessed sibling checkout for the configured one.
    message = json.dumps(error)
    assert "unavailable" in message or "invalid" in message, message
    assert str(tmp_path) not in message, "the refusal must stay pathless"
    assert "filing-fetch" not in message.lower(), "no sibling tool root may be guessed"


def test_d1_comparison_chain_refuses_absent_reports_by_name(tmp_path: Path) -> None:
    """report_catalog 对比/验证: both comparators answer with a structured refusal."""
    root = isolated_root(tmp_path, "d1-compare")
    (root / "owner" / "artifacts" / "report_catalog").mkdir(parents=True, exist_ok=True)
    env = child_env(root)
    request = {
        "left_report_id": "rpt-left", "right_report_id": "rpt-right",
        "scenario": "base", "metric_ids": ["revenue"],
    }
    compare = run_cli(
        "report_catalog_compare_cli.py", "--owner-root", str(root / "owner"), "compare",
        env=env, stdin_text=json.dumps(request),
    )
    assert compare.returncode != 0
    assert compare.stdout == ""
    compared = strict_object(compare.stderr)
    assert compared["schema_version"] == "rf-report-comparison/1"
    assert compared["error"]["code"] in {"not_found", "unavailable", "incompatible", "invalid_request"}

    verified = run_cli(
        "report_catalog_verified_compare_cli.py",
        "--owner-root", str(root / "owner"), "get-bindings",
        env=env,
    )
    assert verified.returncode != 0
    assert verified.stdout == ""
    verified_error = strict_object(verified.stderr)
    assert verified_error["schema_version"] == "rf-verified-scope-comparison/1"
    assert verified_error["error"]["code"] in {
        "invalid_request", "not_found", "unavailable", "incompatible",
    }
    assert str(tmp_path) not in compare.stderr + verified.stderr



@pytest.mark.parametrize("report_id", ["rpt-absent", "00000000000000000000000000000000"])
def test_d1_absent_report_reads_fail_closed(tmp_path: Path, report_id: str) -> None:
    """An unknown report id is a named refusal on the machine channel, never a blank page."""
    root = isolated_root(tmp_path, "d1-absent")
    env = child_env(root)
    for command in ("get-report", "get-model", "get-forecast-snapshot"):
        completed = run_cli(
            "report_catalog_cli.py", command, "--report-id", report_id, env=env
        )
        assert completed.returncode != 0, command
        assert completed.stdout == "", command
        code = strict_object(completed.stderr)["error"]["code"]
        assert code in {"not_found", "unavailable", "catalog_unavailable"}, (command, code)
        assert str(tmp_path) not in completed.stderr, command
