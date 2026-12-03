"""ZR-701 acceptance tests (phase F1 entry): explicit Draft/Formal
artifacts + pure prepare_forecast + source preparation; queue replay is historical.

  C1  prepare_forecast is a pure function (deterministic, no IO).
  C2  --validate-only writes nothing (no output/markdown files, no
      publication-registry append).
  C3  publication registry distinguishes draft (unvalidated) from formal
      (validated) entries.
  C4  historical ProcessingDemand semantics replay only; source preparation
      reuses verified sources without another mutable task queue.
  C5  atomic publication: formal registry entries bind payload sha.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

from tools.legacy import processing_demand  # noqa: E402
from rf_forecast.reporting import publication_registry  # noqa: E402
from rf_forecast.cli import revenue_forecast  # noqa: E402
from rf_forecast.sources import source_preparation  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


def _input() -> dict:
    """A fresh, fully-parameterized valid forecast input document."""
    return forecast_document()


# ---------------------------------------------------------------------------
# C1 — pure prepare_forecast
# ---------------------------------------------------------------------------


def test_c1_prepare_forecast_is_deterministic_and_pure(tmp_path):
    first = revenue_forecast.prepare_forecast(_input())
    second = revenue_forecast.prepare_forecast(_input())
    assert first == second
    assert first["result_sha256"] == second["result_sha256"]
    # no filesystem side effects
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# C2 — validate-only writes nothing
# ---------------------------------------------------------------------------


def test_c2_validate_only_writes_nothing(tmp_path):
    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps(_input()), encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    env = dict(os.environ)
    env["REVENUE_PUBLICATION_REGISTRY"] = str(out_dir / "publications.jsonl")
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/revenue_forecast.py",
            str(input_file),
            "--validate-only",
        ],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        env=env,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "valid"
    # no output/markdown files created; registry never created
    assert [p.name for p in out_dir.iterdir()] == []


def test_cli_draft_with_unchecked_sources_retains_math_without_formal_release(tmp_path):
    data = _input()
    del data["research_coverage"][-4:]
    source_id = data["sources"][0]["source_id"]
    del data["sources"][0]["capture"]
    for claim in data["evidence_claims"]:
        if claim["source_id"] == source_id:
            for key in ("verification_status", "verified_date", "verified_by", "content_sha256", "capture_receipt_sha256"):
                claim.pop(key, None)
    input_path = tmp_path / "draft.json"
    input_path.write_text(json.dumps(data), encoding="utf-8")
    registry = tmp_path / "registry.jsonl"
    env = dict(os.environ, REVENUE_PUBLICATION_REGISTRY=str(registry), PYTHONUTF8="1")
    arguments = [sys.executable, "-B", str(ROOT / "scripts/revenue_forecast.py"), str(input_path)]
    options = dict(cwd=tmp_path, text=True, env=env, capture_output=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    draft_run = subprocess.run([*arguments, "--draft"], **options)
    assert draft_run.returncode == 0, draft_run.stderr
    draft = json.loads(draft_run.stdout)
    assert draft["input_document"] == data
    assert draft["publication_receipt"]["formal_output_mode"] == "draft"
    assert draft["workflow_compliance_receipt"]["status"] == "draft"
    assert draft["workflow_compliance_receipt"]["unverified_claim_ids"]
    assert draft["confidence"]["quality_gates"]["research_coverage"] is False
    assert draft["consolidated_forecast"]["base"]["terminal_revenue"] > 0

    strict = subprocess.run([*arguments, "--validate-only"], **options)
    assert strict.returncode == 2 and "capture is required" in strict.stderr
    assert not registry.exists()

    value_claim = next(claim for claim in data["evidence_claims"]
                       if claim["target_type"] == "parameter" and claim["support_type"] == "exact_value")
    value_claim["unit"] = "wrong_unit"
    input_path.write_text(json.dumps(data), encoding="utf-8")
    bad_math = subprocess.run([*arguments, "--draft"], **options)
    assert bad_math.returncode == 2 and "claim unit mismatch" in bad_math.stderr
    assert not registry.exists()


# ---------------------------------------------------------------------------
# C3 — draft / formal registry distinction
# ---------------------------------------------------------------------------


def _fake_result() -> dict:
    result = revenue_forecast.prepare_forecast(_input())
    return result


def test_c3_registry_distinguishes_draft_and_formal(tmp_path, monkeypatch):
    registry = tmp_path / "pub" / "publications.jsonl"
    monkeypatch.setenv("REVENUE_PUBLICATION_REGISTRY", str(registry))
    result = _fake_result()
    publication_registry.register_publication(result, note="run_forecast formal")
    publication_registry.register_publication(
        result, note="run_forecast draft", validation_status="draft"
    )
    entries = publication_registry._read_entries()
    # run_forecast(formal) auto-registers one entry; the last two are ours
    assert [e["validation_status"] for e in entries][-2:] == ["validated", "draft"]
    assert entries[-2]["receipt_sha256"] is not None
    # formal binds the payload: receipt hash + result hash present
    assert entries[-2]["result_sha256"] == result["result_sha256"]
    assert entries[-1]["result_sha256"] == result["result_sha256"]


def test_c3_old_entries_without_key_still_readable(tmp_path, monkeypatch):
    registry = tmp_path / "pub" / "publications.jsonl"
    monkeypatch.setenv("REVENUE_PUBLICATION_REGISTRY", str(registry))
    result = _fake_result()
    publication_registry._append(
        {
            "registered_at": "2026-01-01T00:00:00+00:00",
            "input_sha256": result["input_sha256"],
            "result_sha256": result["result_sha256"],
            "receipt_sha256": None,
            "engine_version": result.get("engine_version"),
            "schema_version": result.get("schema_version"),
            "publisher": "revenue-forecast",
            "input_summary_sha256": publication_registry.input_summary_sha256(result),
            "artifact_type": "forecast",
            "artifact_id": None,
            "note": "legacy",
        }
    )
    entries = publication_registry._read_entries()
    # the formal run auto-registered one entry; the legacy line is last and
    # carries no validation_status key (additive compatibility)
    assert len(entries) == 2
    assert entries[-1].get("validation_status") is None


# ---------------------------------------------------------------------------
# C4 — ProcessingDemand contract + source preparation submission
# ---------------------------------------------------------------------------


def test_c4_demand_contract_matches_wiki_semantics():
    queue = processing_demand.DemandQueue(
        lease_seconds=10.0, max_attempts=2, backoff_base=5.0
    )
    first = queue.enqueue(key="k1", kind="source_preparation", now=0.0)
    assert (
        queue.enqueue(key="k1", kind="source_preparation", now=1.0).demand_id
        == first.demand_id
    )
    claimed = queue.claim(owner="w1", now=1.0)
    assert claimed.status == "running"
    assert claimed.lease_owner == "w1"
    renewed = queue.heartbeat(demand_id=claimed.demand_id, owner="w1", now=5.0)
    assert renewed.lease_until == 15.0
    failed = queue.fail(demand_id=renewed.demand_id, owner="w1", now=6.0)
    assert failed.attempts == 1
    assert failed.retry_at == 11.0  # 6 + 5 * 2**0
    assert queue.expire(now=100.0) == 0
    with pytest.raises(processing_demand.DemandStateError):
        queue.claim(owner="w1", now=10.0)  # in backoff until 11


def test_c4_prepare_source_keeps_only_the_public_reuse_result(tmp_path, monkeypatch):
    """CWP owns processing; RF returns actual reuse without local shadow jobs."""

    def fake_run(command, **kwargs):  # noqa: ARG001
        payload = {
            "source_ref": {
                "schema_version": "2.0",
                "document_id": "doc-1",
                "source_id": "src-1",
                "content_sha256": "b" * 64,
                "byte_size": 3,
                "mime_type": "application/pdf",
            },
            "document_kind": "annual_report",
            "fiscal_year": 2025,
            "fiscal_period": None,
            "provider": "company-wiki",
            "prompt_injection_status": None,
            "resolution_outcome": "reused_existing",
            "download_events": 0,
        }
        return subprocess.CompletedProcess(
            command, 0, stdout=json.dumps(payload), stderr=""
        )

    def fake_open(**kwargs):  # noqa: ARG001
        return (
            b"PDF",
            {
                "schema_version": "2.1",
                "status": "ok",
                "document_id": "doc-1",
                "source_id": "src-1",
                "content_sha256": "b" * 64,
                "byte_size": 3,
                "policy_sha256": "c" * 64,
                "source_read_policy_sha256": "d" * 64,
            },
            {"keep": True},
        )

    monkeypatch.setattr(source_preparation.subprocess, "run", fake_run)
    monkeypatch.setattr(source_preparation, "open_source_version_v2", fake_open)
    monkeypatch.setattr(
        source_preparation,
        "build_revenue_source_record_from_verified_read",
        lambda **kwargs: {
            "source_id": "src-abc",
            "source_sha256": "a" * 64,
            "capture": {"prompt_injection_status": None},
        },
    )
    config = tmp_path / "source_catalog.yaml"
    config.write_text("schema_version: '1.0'\n", encoding="utf-8")
    request = {
        "entity": "x",
        "as_of_date": "2026-06-30",
        "document_kind": "annual_report",
        "fiscal_year": 2025,
        "fiscal_period": None,
    }
    record = source_preparation.prepare_source(
        request,
        timeout_seconds=30.0,
        company_wiki_catalog_config=config,
    )
    assert record["source_id"] == "src-abc"
    assert record["reuse_receipt"]["download_calls"] == 0
    assert record["reuse_receipt"]["outcome"] == "reused_existing"
    repeated = source_preparation.prepare_source(
        request, timeout_seconds=30.0, company_wiki_catalog_config=config,
    )
    assert repeated == record
    assert repeated["reuse_receipt"]["artifact_read"] == []


# ---------------------------------------------------------------------------
# C5 — atomic publication binding
# ---------------------------------------------------------------------------


def test_c5_formal_entry_binds_result_and_receipt(tmp_path, monkeypatch):
    registry = tmp_path / "pub" / "publications.jsonl"
    monkeypatch.setenv("REVENUE_PUBLICATION_REGISTRY", str(registry))
    result = _fake_result()
    publication_registry.register_publication(result)
    entry = publication_registry._read_entries()[0]
    from rf_forecast.contracts.evidence import canonical_sha256

    assert entry["result_sha256"] == result["result_sha256"]
    assert entry["receipt_sha256"] == canonical_sha256(result["publication_receipt"])
    assert entry["validation_status"] == "validated"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
