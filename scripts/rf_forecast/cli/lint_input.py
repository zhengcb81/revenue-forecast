"""Collect-all pre-flight linter with full engine validation parity.

Runs collect-all structural / reference / hash / aggregate checks AND delegates
to the engine's canonical ``validate_document(collector=Collector())`` and
``validate_formal_candidate`` so ``lint_input.py`` cannot silently drift behind
``revenue_forecast.py --validate-only``.

Hash checks reuse ``fix_hashes.find_hash_drift`` (which itself reuses the
engine's ``canonical_sha256`` / ``text_sha256``), guaranteeing byte-for-byte
agreement with the engine.

CLI mirrors ``revenue_forecast.py``: positional input path (or bundle directory
containing ``input.json``), exit 0 when clean (or when only advisory heuristic
warnings are reported) / exit 2 when any blocking finding is reported.
"""

from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry
from rf_forecast.observability.rf_local_diagnostics import redact_text

import copy
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from rf_forecast.cli import fix_hashes
from rf_forecast.cli.input_io import read_json_bytes_text, resolve_input_json_path
from rf_forecast.contracts.constants import (
    DIRECTIONAL_EVIDENCE_ROLES,
    GROWTH_DRIVER_EVIDENCE_ROLES,
    GROWTH_DRIVER_PERSISTENCE,
    SOURCE_RANKS,
)
from rf_forecast.contracts.schema_fields import (  # ZR-702: single source of truth (REV-01/03)
    CAPTURE_KNOWN as CAPTURE_KNOWN,
    CAPTURE_REQUIRED,
    CLAIM_REQUIRED,
    PARAMETER_REQUIRED,
    TOP_LEVEL_REQUIRED,
)
from rf_forecast.contracts.evidence import Collector, ForecastInputError, MultiValidationError
from rf_forecast.contracts.document import validate_document
from rf_forecast.engine.forecast.calc import (
    referenced_parameter_ids,
    scenario_forecast_parameter_ids,
)
from rf_forecast.engine.research.revenue_basis import parse_revenue_basis
from rf_forecast.reporting.forecast_application import validate_formal_candidate

ADVISORY_CATEGORIES = frozenset(
    {"conclusion-facts", "sensitivity-propagation", "research-coverage-gaps"}
)


def _finding(category: str, path: str, message: str) -> dict[str, str]:
    severity = "advisory" if category in ADVISORY_CATEGORIES else "error"
    return {
        "category": category,
        "severity": severity,
        "path": path,
        "message": redact_text(message),
    }


def _check_top_level(data: dict[str, Any]) -> list[dict[str, str]]:
    return [
        _finding("top_level_shape", key, f"missing required top-level field: {key}")
        for key in TOP_LEVEL_REQUIRED
        if key not in data
    ]


def _check_capture_shape(data: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for source in data.get("sources", []):
        if not isinstance(source, dict):
            continue
        sid = source.get("source_id", "<unknown>")
        source_type = source.get("source_type")
        if not isinstance(source_type, str) or source_type not in SOURCE_RANKS:
            findings.append(
                _finding(
                    "source_type",
                    f"sources.{sid}.source_type",
                    f"unsupported source_type for {sid}: {source_type!r} "
                    f"(allowed: {sorted(SOURCE_RANKS)})",
                )
            )
        rank = SOURCE_RANKS.get(source_type, 1) if isinstance(source_type, str) else 1
        capture = source.get("capture")
        if capture is None:
            if rank <= 1:
                findings.append(
                    _finding(
                        "capture_shape",
                        f"sources.{sid}.capture",
                        f"source {sid} is missing a capture object",
                    )
                )
            continue
        if not isinstance(capture, dict):
            findings.append(
                _finding(
                    "capture_shape",
                    f"sources.{sid}.capture",
                    f"source {sid} capture must be an object",
                )
            )
            continue
        missing = sorted(set(CAPTURE_REQUIRED) - set(capture))
        if missing:
            findings.append(
                _finding(
                    "capture_shape",
                    f"sources.{sid}.capture",
                    f"source {sid} capture missing required fields; "
                    f"missing={missing}",
                )
            )
    return findings


def _check_claim_shape(claims: list[Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        cid = claim.get("claim_id", "<unknown>")
        for key in CLAIM_REQUIRED:
            if key not in claim:
                findings.append(
                    _finding(
                        "claim_shape",
                        f"evidence_claims.{cid}",
                        f"claim {cid} is missing required field: {key}",
                    )
                )
    return findings


def _check_parameter_shape(parameters: list[Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for parameter in parameters:
        if not isinstance(parameter, dict):
            continue
        pid = parameter.get("parameter_id", "<unknown>")
        kind = parameter.get("kind")
        for key in PARAMETER_REQUIRED:
            # Align with contracts.document.validate_parameters: source_ids
            # defaults to [] on assumptions/derived_facts and is only required
            # on reported_fact / management_guidance.
            if key == "source_ids" and kind not in {"reported_fact", "management_guidance"}:
                continue
            if key not in parameter:
                findings.append(
                    _finding(
                        "parameter_shape",
                        f"parameters.{pid}",
                        f"parameter {pid} is missing required field: {key}",
                    )
                )
    return findings


def _check_references(
    data: dict[str, Any],
    source_ids: set[str],
    claim_index: dict[str, dict[str, Any]],
    parameter_index: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for parameter in data.get("parameters", []):
        if not isinstance(parameter, dict):
            continue
        pid = parameter.get("parameter_id", "<unknown>")
        seen_sources: set[str] = set()
        for sid in parameter.get("source_ids", []):
            if isinstance(sid, str) and sid in seen_sources:
                findings.append(
                    _finding(
                        "reference",
                        f"parameters.{pid}.source_ids",
                        f"duplicate source reference in {pid}: {sid}",
                    )
                )
            elif isinstance(sid, str):
                seen_sources.add(sid)
            if sid not in source_ids:
                findings.append(
                    _finding(
                        "reference",
                        f"parameters.{pid}.source_ids",
                        f"parameter {pid} references unknown source {sid}",
                    )
                )
        linked_param_claims: list[dict[str, Any]] = []
        for cid in parameter.get("claim_ids", []):
            if cid not in claim_index:
                findings.append(
                    _finding(
                        "reference",
                        f"parameters.{pid}.claim_ids",
                        f"parameter {pid} references unknown claim {cid}",
                    )
                )
            else:
                claim = claim_index[cid]
                if (
                    claim.get("target_type") != "parameter"
                    or claim.get("target_id") != pid
                ):
                    findings.append(
                        _finding(
                            "reference",
                            f"parameters.{pid}.claim_ids",
                            f"claim {cid} does not support parameter {pid}",
                        )
                    )
                elif claim.get("evidence_role") == "counterevidence":
                    findings.append(
                        _finding(
                            "claim_role",
                            f"parameters.{pid}.claim_ids",
                            f"parameter claim {cid} cannot use evidence_role='counterevidence'",
                        )
                    )
                else:
                    linked_param_claims.append(claim)
        if linked_param_claims:
            kind = parameter.get("kind")
            if kind in {"reported_fact", "management_guidance"} and not any(
                c.get("support_type") == "exact_value" for c in linked_param_claims
            ):
                findings.append(
                    _finding(
                        "claim_role",
                        f"parameters.{pid}.claim_ids",
                        f"{kind} {pid} requires an exact-value claim",
                    )
                )
            if kind in {"analyst_assumption", "scenario_stress"} and parameter.get("source_ids"):
                if not any(
                    c.get("support_type") == "rationale_support"
                    for c in linked_param_claims
                ):
                    findings.append(
                        _finding(
                            "claim_role",
                            f"parameters.{pid}.claim_ids",
                            f"source-linked assumption {pid} requires a rationale-support claim",
                        )
                    )
                roled = [c for c in linked_param_claims if c.get("evidence_role")]
                if roled and all(c.get("evidence_role") == "history_base" for c in roled):
                    findings.append(
                        _finding(
                            "claim_role",
                            f"parameters.{pid}.claim_ids",
                            f"history_base claims alone cannot support assumption {pid}",
                        )
                    )
    for record in data.get("historical_revenue", []):
        if not isinstance(record, dict):
            continue
        year = record.get("year")
        for cid in record.get("claim_ids", []):
            if cid not in claim_index:
                findings.append(
                    _finding(
                        "reference",
                        f"historical_revenue.{year}.claim_ids",
                        f"historical revenue {year} references unknown claim {cid}",
                    )
                )
            elif claim_index[cid].get("target_id") != f"historical_revenue:{year}":
                findings.append(
                    _finding(
                        "reference",
                        f"historical_revenue.{year}.claim_ids",
                        f"claim {cid} does not support historical_revenue:{year}",
                    )
                )
        # W16: the optional revenue_basis is structurally validated by the
        # shared owner (same parse rule as the engine's fail-fast path);
        # document-level checks (component bridge, claim alignment, base-year
        # basis) remain engine-owned. Undeclared (legacy) records produce no
        # finding.
        if "revenue_basis" in record:
            try:
                parse_revenue_basis(record)
            except ForecastInputError as exc:
                findings.append(
                    _finding(
                        "revenue_basis",
                        f"historical_revenue.{year}.revenue_basis",
                        str(exc),
                    )
                )
    for pid in data.get("base_adjustment_parameter_ids", []):
        if pid not in parameter_index:
            findings.append(
                _finding(
                    "reference",
                    "base_adjustment_parameter_ids",
                    f"unknown base adjustment parameter {pid}",
                )
            )
    for seg in data.get("segments", []):
        if not isinstance(seg, dict):
            continue
        seg_name = seg.get("name", "<unknown>")
        scenarios = seg.get("scenarios")
        if isinstance(scenarios, dict):
            for sc_name, sc_body in scenarios.items():
                if not isinstance(sc_body, dict):
                    continue
                if "drivers" in sc_body and "driver_parameter_ids" not in sc_body:
                    findings.append(
                        _finding(
                            "segment_shape",
                            f"segments.{seg_name}.scenarios.{sc_name}",
                            f"segment {seg_name} scenario {sc_name} uses 'drivers'; "
                            "expected 'driver_parameter_ids'",
                        )
                    )
                elif "driver_parameter_ids" in sc_body and not isinstance(
                    sc_body.get("driver_parameter_ids"), dict
                ):
                    findings.append(
                        _finding(
                            "segment_shape",
                            f"segments.{seg_name}.scenarios.{sc_name}.driver_parameter_ids",
                            f"segment {seg_name} scenario {sc_name} driver_parameter_ids must be an object",
                        )
                    )
                if sc_name in {"low", "base", "high"}:
                    rat = sc_body.get("rationale")
                    if not isinstance(rat, str) or not rat.strip():
                        findings.append(
                            _finding(
                                "segment_shape",
                                f"segments.{seg_name}.scenarios.{sc_name}.rationale",
                                f"{seg_name}/{sc_name} requires a non-empty rationale",
                            )
                        )
        recognition = seg.get("recognition")
        if isinstance(recognition, dict):
            if (
                recognition.get("timing") == "mixed"
                or recognition.get("presentation") == "mixed"
            ):
                boundary = recognition.get("aggregation_boundary")
                if not isinstance(boundary, str) or not boundary.strip():
                    findings.append(
                        _finding(
                            "recognition",
                            f"segments.{seg_name}.recognition.aggregation_boundary",
                            f"segment {seg_name} uses mixed timing/presentation and requires a non-empty aggregation_boundary",
                        )
                    )
            expected_target = f"recognition:{seg_name}"
            for cid in recognition.get("accounting_policy_claim_ids", []):
                if cid not in claim_index:
                    findings.append(
                        _finding(
                            "reference",
                            f"segments.{seg_name}.recognition.accounting_policy_claim_ids",
                            f"segment {seg_name} recognition references unknown claim {cid}",
                        )
                    )
                else:
                    claim = claim_index[cid]
                    if (
                        claim.get("target_type") != "recognition_policy"
                        or claim.get("target_id") != expected_target
                    ):
                        findings.append(
                            _finding(
                                "reference",
                                f"segments.{seg_name}.recognition.accounting_policy_claim_ids",
                                f"claim {cid} does not support {expected_target} "
                                f"(expected target_type='recognition_policy', "
                                f"target_id='{expected_target}')",
                            )
                        )
                    elif claim.get("support_type") != "policy_support":
                        findings.append(
                            _finding(
                                "recognition",
                                f"segments.{seg_name}.recognition.accounting_policy_claim_ids",
                                f"recognition policy claim {cid} has support_type={claim.get('support_type')!r}; "
                                "expected 'policy_support'",
                            )
                        )
    for idx, rc_item in enumerate(data.get("research_coverage", [])):
        if not isinstance(rc_item, dict):
            continue
        dim_name = rc_item.get("dimension", f"index_{idx}")
        conc = rc_item.get("conclusion")
        if not isinstance(conc, str) or not conc.strip():
            findings.append(
                _finding(
                    "research_shape",
                    f"research_coverage.{dim_name}.conclusion",
                    f"research_coverage entry for {dim_name} is missing a non-empty conclusion",
                )
            )
    range_target_ids: set[str] = set()
    for target in data.get("management_targets", []):
        if not isinstance(target, dict):
            continue
        tid = target.get("target_id", "<unknown>")
        raw_kind = target.get("raw_value_kind")
        if isinstance(tid, str) and raw_kind in {"numeric_range", "qualitative_range"}:
            range_target_ids.add(tid)
        if (
            target.get("measurement_basis") == "ambiguous"
            and target.get("treatment") != "unmodeled_data_gap"
        ):
            findings.append(
                _finding(
                    "target_basis",
                    f"management_targets.{tid}.treatment",
                    f"measurement-ambiguous target must remain an unmodeled data gap: {tid}",
                )
            )
        allowed_support = (
            {"exact_value", "rationale_support"}
            if raw_kind == "qualitative_range"
            else {"exact_value"}
        )
        for cid in target.get("claim_ids", []):
            if cid not in claim_index:
                findings.append(
                    _finding(
                        "reference",
                        f"management_targets.{tid}.claim_ids",
                        f"management target {tid} references unknown claim {cid}",
                    )
                )
            else:
                claim = claim_index[cid]
                if raw_kind in {"numeric", "numeric_range", "qualitative_range"}:
                    if claim.get("support_type") not in allowed_support:
                        findings.append(
                            _finding(
                                "target_claim",
                                f"management_targets.{tid}.claim_ids",
                                f"claim {cid} for target {tid} ({raw_kind}) has "
                                f"support_type={claim.get('support_type')!r}; "
                                f"expected one of {sorted(allowed_support)}",
                            )
                        )
                if (
                    raw_kind in {"numeric_range", "qualitative_range"}
                    and claim.get("extracted_value") is not None
                ):
                    findings.append(
                        _finding(
                            "target_claim",
                            f"management_targets.{tid}.claim_ids",
                            f"non-numeric management target claim cannot carry extracted_value: {tid} ({cid})",
                        )
                    )
    for cid, claim in claim_index.items():
        sid = claim.get("source_id")
        if isinstance(sid, str) and source_ids and sid not in source_ids:
            findings.append(
                _finding(
                    "reference",
                    f"evidence_claims.{cid}.source_id",
                    f"unknown claim source_id: {sid}",
                )
            )
        evidence_role = claim.get("evidence_role")
        if evidence_role is not None:
            if evidence_role not in GROWTH_DRIVER_EVIDENCE_ROLES:
                findings.append(
                    _finding(
                        "claim_role",
                        f"evidence_claims.{cid}.evidence_role",
                        f"unsupported evidence_role for {cid}: {evidence_role!r} "
                        f"(allowed: {sorted(GROWTH_DRIVER_EVIDENCE_ROLES)})",
                    )
                )
            else:
                target_type = claim.get("target_type")
                target_id = claim.get("target_id")
                target_param = (
                    parameter_index.get(target_id)
                    if target_type == "parameter" and isinstance(target_id, str)
                    else None
                )
                factual_history = (
                    evidence_role == "history_base"
                    and claim.get("support_type") == "exact_value"
                    and (
                        target_type == "historical_revenue"
                        or (
                            isinstance(target_param, dict)
                            and target_param.get("kind") == "reported_fact"
                        )
                    )
                )
                if (
                    evidence_role in DIRECTIONAL_EVIDENCE_ROLES
                    and not factual_history
                    and claim.get("extracted_value") is not None
                ):
                    findings.append(
                        _finding(
                            "claim_role",
                            f"evidence_claims.{cid}.extracted_value",
                            f"directional evidence_role {evidence_role} cannot carry extracted_value: {cid}",
                        )
                    )
        if claim.get("evidence_role") == "value_range":
            is_range_target = (
                claim.get("target_type") == "management_target"
                and claim.get("target_id") in range_target_ids
            )
            if not is_range_target and not (
                claim.get("support_type") == "exact_value"
                and claim.get("extracted_value") is not None
            ):
                findings.append(
                    _finding(
                        "claim_role",
                        f"evidence_claims.{cid}.evidence_role",
                        f"value_range evidence_role requires an exact value claim: {cid}",
                    )
                )
        if claim.get("target_type") == "parameter":
            target_id = claim.get("target_id")
            if isinstance(target_id, str):
                if target_id not in parameter_index:
                    findings.append(
                        _finding(
                            "reference",
                            f"evidence_claims.{cid}.target_id",
                            f"unknown claim parameter target: {target_id}",
                        )
                    )
                else:
                    target_param = parameter_index[target_id]
                    param_sources = target_param.get("source_ids")
                    if (
                        isinstance(sid, str)
                        and isinstance(param_sources, list)
                        and sid not in param_sources
                    ):
                        findings.append(
                            _finding(
                                "reference",
                                f"evidence_claims.{cid}.source_id",
                                f"claim source {sid} is not registered on parameter {target_id}",
                            )
                        )
                    if claim.get("support_type") == "exact_value":
                        extracted = claim.get("extracted_value")
                        pval = target_param.get("value")
                        if (
                            isinstance(extracted, (int, float))
                            and not isinstance(extracted, bool)
                            and isinstance(pval, (int, float))
                            and not isinstance(pval, bool)
                            and math.isfinite(float(extracted))
                            and math.isfinite(float(pval))
                            and not math.isclose(
                                float(extracted), float(pval), rel_tol=0.0, abs_tol=1e-9
                            )
                        ):
                            findings.append(
                                _finding(
                                    "reference",
                                    f"evidence_claims.{cid}.extracted_value",
                                    f"claim value mismatch for parameter {target_id}: "
                                    f"claim={extracted}, parameter={pval}",
                                )
                            )
                        if "unit" in target_param and claim.get("unit") != target_param["unit"]:
                            findings.append(
                                _finding(
                                    "reference",
                                    f"evidence_claims.{cid}.unit",
                                    f"claim unit mismatch for parameter {target_id}: "
                                    f"claim={claim.get('unit')!r}, parameter={target_param['unit']!r}",
                                )
                            )
                        if "period" in target_param and claim.get("period") != target_param["period"]:
                            findings.append(
                                _finding(
                                    "reference",
                                    f"evidence_claims.{cid}.period",
                                    f"claim period mismatch for parameter {target_id}: "
                                    f"claim={claim.get('period')!r}, parameter={target_param['period']!r}",
                                )
                            )
    base_direct: set[str] | None = None
    base_all: set[str] | None = None
    if isinstance(data.get("segments"), list) and data.get("segments"):
        try:
            base_direct = referenced_parameter_ids(data, "base")
            base_all = scenario_forecast_parameter_ids(data, "base", parameter_index)
            # Also include any driver_parameter_ids declared directly on base scenarios
            # (handles partial/toy fixtures whose scenario overrides segment.model).
            extra_direct: set[str] = set()
            for seg in data["segments"]:
                if not isinstance(seg, dict):
                    continue
                base_sc = (seg.get("scenarios") or {}).get("base")
                if not isinstance(base_sc, dict):
                    continue
                drv_map = base_sc.get("driver_parameter_ids")
                if isinstance(drv_map, dict):
                    for pids in drv_map.values():
                        if isinstance(pids, list):
                            extra_direct.update(p for p in pids if isinstance(p, str))
            if extra_direct:
                base_direct = base_direct | extra_direct
                # Expand derived inputs for any extra direct parameters
                stack = list(extra_direct & parameter_index.keys())
                expanded = set(base_all)
                while stack:
                    cur = stack.pop()
                    if cur in expanded:
                        continue
                    expanded.add(cur)
                    param = parameter_index.get(cur)
                    if isinstance(param, dict) and param.get("kind") == "derived_fact":
                        for inp_id in param.get("input_parameter_ids", []):
                            if isinstance(inp_id, str) and inp_id not in expanded:
                                stack.append(inp_id)
                base_all = expanded
        except Exception:  # noqa: BLE001 - lint contract: never raises
            base_direct = None
            base_all = None
    if base_direct is not None and base_all is not None:
        for idx, test in enumerate(data.get("sensitivity_tests", [])):
            if not isinstance(test, dict):
                continue
            pid = test.get("parameter_id")
            if not isinstance(pid, str) or pid not in parameter_index:
                continue
            param = parameter_index[pid]
            if (
                pid in base_all
                and pid not in base_direct
                and param.get("dimension") == "ratio"
                and "sensitivity_domain" not in param
            ):
                findings.append(
                    _finding(
                        "sensitivity",
                        f"sensitivity_tests[{idx}].parameter_id",
                        f"ancestor ratio sensitivity requires explicit sensitivity_domain: {pid}",
                    )
                )
    tree = data.get("growth_driver_tree")
    if isinstance(tree, dict):
        for driver in tree.get("drivers", []):
            if not isinstance(driver, dict):
                continue
            did = driver.get("driver_id", "<unknown>")
            persistence = driver.get("persistence")
            if persistence is not None and persistence not in GROWTH_DRIVER_PERSISTENCE:
                findings.append(
                    _finding(
                        "driver_enum",
                        f"growth_driver_tree.{did}.persistence",
                        f"unsupported growth driver persistence for {did}: {persistence!r} "
                        f"(allowed: {sorted(GROWTH_DRIVER_PERSISTENCE)})",
                    )
                )
            for pid in driver.get("parameter_ids", []):
                if not isinstance(pid, str) or pid not in parameter_index:
                    findings.append(
                        _finding(
                            "reference",
                            f"growth_driver_tree.{did}.parameter_ids",
                            f"unknown growth driver parameter_id: {pid}",
                        )
                    )
                elif base_all is not None and pid not in base_all:
                    findings.append(
                        _finding(
                            "reference",
                            f"growth_driver_tree.{did}.parameter_ids",
                            f"growth driver parameter_id is not used by the base forecast: {pid}",
                        )
                    )
            for node in driver.get("evidence_nodes", []):
                if not isinstance(node, dict):
                    continue
                eid = node.get("evidence_id", "<unknown>")
                for cid in node.get("claim_ids", []):
                    if cid not in claim_index:
                        findings.append(
                            _finding(
                                "reference",
                                f"growth_driver_tree.{did}.{eid}.claim_ids",
                                f"growth driver evidence {eid} references unknown claim {cid}",
                            )
                        )
                    else:
                        claim = claim_index[cid]
                        if (
                            claim.get("target_type") != "growth_driver"
                            or claim.get("target_id") not in {eid, did}
                        ):
                            findings.append(
                                _finding(
                                    "reference",
                                    f"growth_driver_tree.{did}.{eid}.claim_ids",
                                    f"claim {cid} does not support growth_driver:{eid} "
                                    f"(expected target_type='growth_driver' with "
                                    f"target_id='{eid}' (or '{did}'))",
                                )
                            )
    return findings


def _check_hashes(data: dict[str, Any]) -> list[dict[str, str]]:
    return [
        _finding(
            "hash",
            entry["path"],
            f"{entry['kind']} hash drift: expected {entry['expected']}",
        )
        for entry in fix_hashes.find_hash_drift(data)
    ]


_DIGIT_RE = re.compile(r"\d[\d,.]*")
_ISO_DATE_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")
_MONTH_NAME = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
)
_NON_FINANCIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Accounting / regulatory standards, rules, executive orders, and SEC/exchange forms
    re.compile(r"\b(?:ASC|ASU|FASB|IAS|IFRS|CAS|SAB|SFAS|FIN|EITF|Topic|EO)\s+\d[\d./-]*", re.IGNORECASE),
    re.compile(r"\bRule\s+\d+[A-Za-z]?\d*(?:-\d+)*\b", re.IGNORECASE),
    re.compile(r"\b(?:Article|Art\.?|Section|Sec\.?)\s+\d[\d.]*(?:\([A-Za-z0-9]+\))*", re.IGNORECASE),
    re.compile(
        r"\b(?:Form\s+)?(?:10-[KQ]|8-K|6-K|20-F|40-F|S-[1348]|F-[134]|DEF\s*14A|SC\s*13[DG]|13[DF])(?:/A)?\b",
        re.IGNORECASE,
    ),
    # Document locators (Item 1A, Item 7, Note 12, Exhibit 99.1, Ex. 99.2, p.52, pp.48-49)
    re.compile(
        r"\b(?:Item|Note|Exhibit|Ex\.|Schedule|Part|Table|Figure|Fig\.|Appendix|Annex)"
        r"\s+\d+(?:\.\d+)*[A-Za-z]?(?:\s*[-–—/]\s*\d+(?:\.\d+)*[A-Za-z]?)?",
        re.IGNORECASE,
    ),
    re.compile(r"\bpp?\.\s*\d+(?:\s*[-–—]\s*\d+)?\b", re.IGNORECASE),
    # Well-known index / product / research names
    re.compile(r"\b(?:S&P|FTSE|Russell|Nasdaq|MSCI|CSI|Nikkei|CAC|DAX|Euro\s*Stoxx|STOXX)\s*\d+\b", re.IGNORECASE),
    re.compile(r"\b451\s+Research\b", re.IGNORECASE),
    re.compile(r"\b\d+DTE\b", re.IGNORECASE),
    # Calendar dates & period shorthands
    _ISO_DATE_RE,
    re.compile(rf"\b{_MONTH_NAME}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[-–—/]\s*\d{{1,2}})?(?:,?\s*\d{{4}})?\b", re.IGNORECASE),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_NAME}(?:,?\s*\d{{4}})?\b", re.IGNORECASE),
    re.compile(r"\b(?:FY|CY|LTM|NTM|TTM)\s*['’]?\d{2,4}(?:\s*[-–—/]\s*(?:FY|CY)?['’]?\d{2,4})?\b", re.IGNORECASE),
    re.compile(r"\b[QH]\d(?:\s*[-–—/]\s*[QH]?\d)?(?:\s*['’]?\d{2,4})?\b", re.IGNORECASE),
    re.compile(r"\b(?:[1-4]Q|[12]H)(?:\s*[-–—/]\s*(?:[1-4]Q|[12]H))?(?:\s*\d{2,4})?\b", re.IGNORECASE),
    re.compile(r"(?<![$€£¥])\b(?:[1-9]|1[0-2])M\s+(?:FY)?\d{2,4}\b"),
    re.compile(r"(?<![$€£¥])\b\d{1,2}m\b"),
    re.compile(r"(?<![$€£¥])\b\d{1,2}[Yy]\b"),
)


def _conclusion_digit_tokens(text: str) -> list[str]:
    """Extract figure tokens from text, skipping non-financial standards, citations, dates, and identifiers.

    Heuristic-only exclusions: accounting/regulatory standards (ASC 606, IFRS 15,
    Rule 10b5-1, Article 11, Section 13, Form 10-K/8-K/20-F), document locators
    (Item 1A, Note 12, Exhibit 99.1, p.52, pp.48-49), index/product names
    (S&P 500, 451 Research, 0DTE), calendar dates and period shorthands
    (2026-10-27, Oct 27, 2026, Nov 17/18, 9M 2026, Q1-Q4, H1/H2, 3Y, 12m, FY2025),
    bare four-digit years, tokens glued to an ASCII letter (Qwen3.6, Model5),
    and Chinese date expressions (6月底 / 7月初 / 6月18日).

    Known trade-offs (advisory-only, false-negative direction is safe): a bare
    four-digit quantity (``用戶5000萬``) or a version number glued to a letter
    (``YoY9.5%``) is skipped and will not be reported.
    """
    for pattern in _NON_FINANCIAL_PATTERNS:
        text = pattern.sub(" ", text)
    tokens: list[str] = []
    for match in _DIGIT_RE.finditer(text):
        token = match.group(0).rstrip(".,")
        if not token:
            continue
        if re.fullmatch(r"\d{4}", token):
            continue  # bare four-digit year
        if text[max(0, match.start() - 2) : match.start()].upper() == "FY":
            continue  # FY-prefixed year
        if (
            match.start() > 0
            and text[match.start() - 1].isascii()
            and text[match.start() - 1].isalpha()
        ):
            continue  # identifier suffix (Qwen3.6, Model5)
        if match.end() < len(text) and text[match.end()] in "月日旬底初末中":
            continue  # date expression (6月底 / 7月初 / 6月18日)
        if (
            match.end() + 1 < len(text)
            and text[match.end()] == "-"
            and text[match.end() + 1].isascii()
            and text[match.end() + 1].isalpha()
        ):
            continue  # form / identifier number (SEC 6-K)
        tokens.append(token)
    return tokens


def _token_numeric_value(token: str) -> float | None:
    """Numeric value of a token, or None when it is not a plain number.

    Tokens like ``1.2.3`` or ``2026.06.18`` pass the digit regex but are not
    floats; the heuristics must never raise (lint contract: "never raises").
    """
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def _figure_values(text: str) -> set[float]:
    """Numeric values of the figure tokens in ``text`` (commas stripped)."""
    values: set[float] = set()
    for token in _conclusion_digit_tokens(text):
        value = _token_numeric_value(token)
        if value is not None:
            values.add(value)
    return values


def _bound_claim_ids(
    record: dict[str, Any],
    data: dict[str, Any],
    parameter_index: dict[str, dict[str, Any]],
    claim_index: dict[str, dict[str, Any]],
) -> set[str]:
    """Claims traceable from a coverage record (via parameters, sources, targets)."""
    bound: set[str] = set()
    pids = set(record.get("parameter_ids") or [])
    sids = set(record.get("source_ids") or [])
    for cid, claim in claim_index.items():
        if not isinstance(claim, dict):
            continue
        if claim.get("source_id") in sids:
            bound.add(cid)
        if claim.get("target_type") == "parameter" and claim.get("target_id") in pids:
            bound.add(cid)
    for pid in pids:
        bound.update(parameter_index.get(pid, {}).get("claim_ids") or [])
    for tid in record.get("material_revenue_target_ids") or []:
        for target in data.get("management_targets") or []:
            if isinstance(target, dict) and target.get("target_id") == tid:
                bound.update(target.get("claim_ids") or [])
    return bound


def _check_conclusion_facts(
    data: dict[str, Any],
    parameter_index: dict[str, dict[str, Any]],
    claim_index: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Heuristic: conclusion figures without claim backing.

    Every digit token in a coverage conclusion should be traceable to a claim whose
    excerpt contains it. Warns (never blocks) when a token has no backing, so an
    author can decide to downgrade the statement or add a sourced claim.

    Matching is exact numeric-value equality against bound claim excerpts; unit
    normalization (亿 vs billion) is intentionally out of scope — a conclusion
    citing ``3,800億`` next to an English excerpt ``RMB 380 billion`` is reported
    and the author reconciles it.
    """
    findings: list[dict[str, str]] = []
    records: list[tuple[dict[str, Any], str, str]] = []
    for record in data.get("research_coverage", []):
        if isinstance(record, dict):
            records.append(
                (record, "research_coverage", record.get("dimension", "<unknown>"))
            )
    for record in data.get("management_communication_coverage", []):
        if isinstance(record, dict):
            records.append(
                (
                    record,
                    "management_communication_coverage",
                    record.get("category", "<unknown>"),
                )
            )
    for record, section, name in records:
        conclusion = record.get("conclusion")
        if not isinstance(conclusion, str):
            continue
        tokens = _conclusion_digit_tokens(conclusion)
        if not tokens:
            continue
        bound = _bound_claim_ids(record, data, parameter_index, claim_index)
        backed_values: set[float] = set()
        for cid in bound:
            excerpt = (
                claim_index[cid].get("excerpt", "")
                if isinstance(claim_index[cid], dict)
                else ""
            )
            backed_values |= _figure_values(excerpt)
        uncovered = []
        for token in tokens:
            value = _token_numeric_value(token)
            if value is not None and value not in backed_values:
                uncovered.append(token)
        if uncovered:
            findings.append(
                _finding(
                    "conclusion-facts",
                    f"{section}.{name}",
                    f"結論含數字但無 claim 背書: {', '.join(uncovered)}",
                )
            )
    return findings


def _period_year(period: Any) -> int | None:
    """First four-digit year inside a period string (FY2028, FY2026-FY2028)."""
    if not isinstance(period, str):
        return None
    match = re.search(r"\d{4}", period)
    return int(match.group(0)) if match else None


def _collect_absolute_level_parameter_roles(
    data: dict[str, Any],
) -> dict[str, set[tuple[str, str]]]:
    """Map absolute-level driver parameter IDs to their ``(scope, driver)`` groups.

    usage_platform eligible_activity / monetization_rate, forecast adjustments
    and recognition progress parameters set a level per year; shocking an
    earlier year does not propagate to the terminal year. direct_growth
    growth_rate is compound (propagating) and therefore excluded.

    Scope note (warn-only, false-negative direction is safe): other rowwise
    models (direct_revenue, unit_sales, capacity_utilization, ...) are also
    non-propagating but are not collected here; a missed warning is harmless
    compared to a false one. recognition progress in ``lagged_activity`` with
    carry-in may still propagate — accepted imprecision of the heuristic.
    """
    roles: dict[str, set[tuple[str, str]]] = {}

    def _add(pid: Any, scope: str, driver: str) -> None:
        if isinstance(pid, str):
            roles.setdefault(pid, set()).add((scope, driver))

    for segment in data.get("segments", []):
        if not isinstance(segment, dict):
            continue
        seg_name = str(segment.get("name", "<segment>"))
        for scenario in segment.get("scenarios", {}).values():
            if (
                not isinstance(scenario, dict)
                or scenario.get("model") != "usage_platform"
            ):
                continue
            drivers = scenario.get("driver_parameter_ids") or {}
            for driver_key in ("eligible_activity", "monetization_rate"):
                for pid in drivers.get(driver_key) or []:
                    _add(pid, seg_name, driver_key)
        recognition = segment.get("recognition")
        if isinstance(recognition, dict):
            for ids_list in (recognition.get("progress_parameter_ids") or {}).values():
                for pid in ids_list or []:
                    _add(pid, seg_name, "progress")
    for adjustment in data.get("forecast_adjustments", []):
        if isinstance(adjustment, dict):
            adj_scope = f"adjustment:{adjustment.get('name', '<adjustment>')}"
            for ids_list in (adjustment.get("scenario_parameter_ids") or {}).values():
                for pid in ids_list or []:
                    _add(pid, adj_scope, "adjustment")
    return roles


def _collect_absolute_level_parameter_ids(data: dict[str, Any]) -> set[str]:
    """Parameter IDs that are absolute-level drivers (no propagation across years)."""
    return set(_collect_absolute_level_parameter_roles(data))


def _check_sensitivity_propagation(
    data: dict[str, Any],
    parameter_index: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Warn (never block) when a sensitivity shocks an absolute-level driver before the terminal year.

    The engine recomputes correctly — a zero terminal impact is the correct result —
    but such a sensitivity carries no information for the terminal year (A11 lesson).
    Suppresses noise when the document already includes a terminal-year sensitivity
    test on the same segment/driver. Opt-in advisory heuristic only.
    """
    forecast_years = data.get("forecast_years", [])
    if not forecast_years:
        return []
    terminal_year = max(forecast_years)
    absolute_roles = _collect_absolute_level_parameter_roles(data)
    tests = [t for t in data.get("sensitivity_tests", []) if isinstance(t, dict)]
    terminal_covered_roles: set[tuple[str, str]] = set()
    for test in tests:
        pid = test.get("parameter_id")
        if not isinstance(pid, str) or pid not in absolute_roles:
            continue
        parameter = parameter_index.get(pid)
        if not isinstance(parameter, dict):
            continue
        year = _period_year(parameter.get("period"))
        if year is not None and year >= terminal_year:
            terminal_covered_roles.update(absolute_roles[pid])

    findings: list[dict[str, str]] = []
    for test in tests:
        pid = test.get("parameter_id")
        if not isinstance(pid, str):
            continue
        parameter = parameter_index.get(pid)
        if not isinstance(parameter, dict):
            continue
        year = _period_year(parameter.get("period"))
        if year is None or year >= terminal_year:
            continue
        roles = absolute_roles.get(pid)
        if roles and not (roles & terminal_covered_roles):
            findings.append(
                _finding(
                    "sensitivity-propagation",
                    f"sensitivity_tests.{pid}",
                    f"絕對水平型參數 {pid}（{parameter.get('period')}）早於終期 {terminal_year}：終期影響可能為 0，建議選用終期參數",
                )
            )
    return findings


def _check_aggregates(data: dict[str, Any]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    tree = data.get("growth_driver_tree")
    if isinstance(tree, dict):
        weights: dict[Any, float] = {}
        for driver in tree.get("drivers", []):
            if not isinstance(driver, dict):
                continue
            did = driver.get("driver_id", "<unknown>")
            for attr in driver.get("segment_attribution", []):
                if not isinstance(attr, dict):
                    continue
                name = attr.get("segment_name")
                weight = attr.get("weight")
                if isinstance(weight, (int, float)) and not isinstance(weight, bool):
                    if weight == 0 or weight < -1 or weight > 1:
                        findings.append(
                            _finding(
                                "aggregate",
                                f"growth_driver_tree.{did}.{name}",
                                f"growth driver attribution weight must be in [-1, 1] excluding zero: {did}/{name} (got {weight})",
                            )
                        )
                    weights[name] = weights.get(name, 0.0) + weight
        for name, total in weights.items():
            if abs(total - 1.0) > 1e-9:
                findings.append(
                    _finding(
                        "aggregate",
                        f"growth_driver_tree.{name}",
                        f"attribution weights for segment {name} sum to {total}, expected 1.0",
                    )
                )
    coverage = data.get("research_coverage")
    if isinstance(coverage, list):
        dims = [
            record.get("dimension") for record in coverage if isinstance(record, dict)
        ]
        if len(dims) < 9:
            findings.append(
                _finding(
                    "research-coverage-gaps",
                    "research_coverage",
                    f"research_coverage has {len(dims)} dimensions; missing core dimensions "
                    "will be recorded as not_checked data gaps",
                )
            )
        if len(dims) != len(set(dims)):
            findings.append(
                _finding(
                    "aggregate",
                    "research_coverage",
                    "research_coverage has duplicate dimension names",
                )
            )
    return findings


def _check_engine_validation(
    data: dict[str, Any],
    existing_findings: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Run canonical engine validation so lint cannot drift behind --validate-only."""
    seen_messages = {f["message"] for f in existing_findings}
    has_hash_findings = any(f["category"] == "hash" for f in existing_findings)
    engine_findings: list[dict[str, str]] = []

    def _record(gate: str, message: str) -> None:
        redacted = redact_text(message)
        if redacted in seen_messages:
            return
        # Avoid noisy duplicate messages when static hash check already flagged the exact drift.
        if has_hash_findings and (
            "hash mismatch:" in message
            or "capture receipt mismatch:" in message
            or "snapshot mismatch:" in message
            or "receipt_sha256 mismatch" in message
        ):
            return
        seen_messages.add(redacted)
        engine_findings.append(_finding("engine_validation", gate, message))

    doc_valid = False
    try:
        validate_document(copy.deepcopy(data), collector=Collector())
        doc_valid = True
    except MultiValidationError as exc:
        for gate, message in exc.errors:
            _record(gate, message)
    except ForecastInputError as exc:
        _record("document", str(exc))
    except Exception:  # noqa: BLE001 - lint contract: never raises
        return engine_findings

    if doc_valid:
        try:
            validate_formal_candidate(copy.deepcopy(data))
        except ForecastInputError as exc:
            _record("formal_candidate", str(exc))
        except Exception:  # noqa: BLE001 - lint contract: never raises
            pass
    return engine_findings


def lint(
    data: dict[str, Any],
    check_conclusion_facts: bool = False,
    check_sensitivity_propagation: bool = False,
) -> list[dict[str, str]]:
    """Return all detectable pre-flight findings; never raises.

    ``check_conclusion_facts`` warns when a coverage conclusion contains digits
    without any claim backing; ``check_sensitivity_propagation`` warns when a
    sensitivity shocks an absolute-level driver before the terminal year. Both
    are opt-in heuristics, off by default so existing behavior is unchanged.
    """
    if not isinstance(data, dict):
        return [_finding("top_level_shape", "", "input document must be a JSON object")]
    source_ids = {
        source["source_id"]
        for source in data.get("sources", [])
        if isinstance(source, dict) and isinstance(source.get("source_id"), str)
    }
    claims = data.get("evidence_claims", [])
    claim_index = {
        claim["claim_id"]: claim
        for claim in claims
        if isinstance(claim, dict) and isinstance(claim.get("claim_id"), str)
    }
    parameters = data.get("parameters", [])
    parameter_index = {
        parameter["parameter_id"]: parameter
        for parameter in parameters
        if isinstance(parameter, dict) and isinstance(parameter.get("parameter_id"), str)
    }
    findings: list[dict[str, str]] = []
    findings += _check_top_level(data)
    findings += _check_capture_shape(data)
    findings += _check_claim_shape(claims)
    findings += _check_parameter_shape(parameters)
    findings += _check_references(data, source_ids, claim_index, parameter_index)
    findings += _check_hashes(data)
    findings += _check_aggregates(data)
    findings += _check_engine_validation(data, findings)
    if check_conclusion_facts:
        findings += _check_conclusion_facts(data, parameter_index, claim_index)
    if check_sensitivity_propagation:
        findings += _check_sensitivity_propagation(data, parameter_index)
    return findings


@observed_entry
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    parser = DiagnosticParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path, help="input JSON path or bundle directory containing input.json")
    parser.add_argument(
        "--check-conclusion-facts",
        action="store_true",
        help="warn when a coverage conclusion contains digits with no claim backing (heuristic, opt-in)",
    )
    parser.add_argument(
        "--check-sensitivity-propagation",
        action="store_true",
        help="warn when a sensitivity shocks an absolute-level driver before the terminal year (heuristic, opt-in)",
    )
    args = parser.parse_args(argv)

    try:
        input_path = resolve_input_json_path(args.input)
        data = json.loads(read_json_bytes_text(input_path))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ForecastInputError) as exc:
        runtime.note_native(type(exc).__name__, kind="refusal", effect="not_started", error=exc)
        print(redact_text(f"error: {exc}"), file=sys.stderr)
        return 2

    findings = lint(
        data,
        check_conclusion_facts=args.check_conclusion_facts,
        check_sensitivity_propagation=args.check_sensitivity_propagation,
    )
    blocking = [f for f in findings if f["category"] not in ADVISORY_CATEGORIES]
    advisory = [f for f in findings if f["category"] in ADVISORY_CATEGORIES]
    if not blocking and not advisory:
        print("ok: no findings")
        return 0
    for finding in blocking:
        print(f"[{finding['category']}] {finding['path']}: {finding['message']}")
    for finding in advisory:
        print(f"[advisory/{finding['category']}] {finding['path']}: {finding['message']}")
    if blocking:
        runtime.note_native("input_findings", kind="refusal", effect="not_started")
        return 2
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True):
        raise SystemExit(console_entry())
