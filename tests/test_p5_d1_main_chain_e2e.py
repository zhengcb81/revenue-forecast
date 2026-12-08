"""D1: the offline main chain — segmentation, immutable publication, exact read protocol.

The chain is driven entirely through shipped CLIs: the formal forecast produces the
deterministic segmented model (low/base/high, sensitivities, digests), publishes one
validated line into the append-only registry, and the catalog/report readers are then
asked for exact documents. Nothing here reaches the network or a sibling checkout.
"""

from __future__ import annotations

import json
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
)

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
    env = child_env(root)
    display = "Shanghai Biren Technology Co., Ltd."
    refused = run_cli("report_catalog_cli.py", "list-runs", "--entity-id", display, env=env)
    assert refused.returncode == 2
    assert refused.stdout == ""
    error = strict_object(refused.stderr)["error"]
    assert error["code"] == "invalid_id"
    assert display not in refused.stderr

    empty = run_cli("report_catalog_cli.py", "list-runs", "--entity-id", "ent-biren", env=env)
    assert empty.returncode == 0, empty.stderr
    payload = strict_object(empty.stdout)
    assert payload["schema_version"] == "rf-report-catalog/1"
    assert payload["items"] == []
    assert payload["page"]["total"] == 0
    assert payload["page"]["total_status"] == "exact"
    assert "read" in payload["snapshot"]["capabilities"]
    assert payload["catalog_revision"] == "0" * 64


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
