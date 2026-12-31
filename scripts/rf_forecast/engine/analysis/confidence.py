"""Extracted from revenue_core.py during the R9 split (behavior-locked by tests/test_golden_behavior_lock.py)."""

from __future__ import annotations

from rf_forecast.engine.research.evidence_roles import analyze_operating_research

import math
from datetime import date
from typing import Any

from collections import defaultdict
from collections.abc import Iterable

from rf_forecast.contracts.constants import FORECAST_SCHEMA_VERSION
from rf_forecast.contracts.schema_compatibility import BOUND_INPUT_SCHEMA_VERSIONS
from rf_forecast.contracts.evidence import (
    parse_iso_date,
    require,
)
from rf_forecast.contracts.document import (
    validate_historical_accuracy_records,
    validate_source_coverage,
)
from rf_forecast.engine.forecast.dependencies import segment_parameter_uses


LEGACY_CONFIDENCE_CALCULATION_VERSION = "stable-fsum/1"
SOURCE_EVIDENCE_V2_VERSION = "source-evidence/2"
CONFIDENCE_CALCULATION_VERSION = "source-evidence/3"
# Only unmarked legacy confidence may differ by final floating-point bits.
# 64 binary64 ULPs cover the observed positive-weight reductions; never use
# revenue reconciliation tolerance for dimensionless confidence scores.
LEGACY_CONFIDENCE_MAX_ULPS = 64



def _require_calculation_version(version: Any) -> str:
    require(
        isinstance(version, str)
        and version in (
            LEGACY_CONFIDENCE_CALCULATION_VERSION,
            SOURCE_EVIDENCE_V2_VERSION,
            CONFIDENCE_CALCULATION_VERSION,
        ),
        "unknown confidence calculation version",
    )
    return version


def confidence_calculation_version(observed: dict[str, Any]) -> str:
    """Dispatch immutable historical outputs; only an absent marker is legacy."""
    return _require_calculation_version(
        observed.get("calculation_version", LEGACY_CONFIDENCE_CALCULATION_VERSION)
    )


def _claim_quality(claim: dict[str, Any]) -> float:
    return (1.0 if claim["support_type"] == "exact_value" else
            0.8 if claim["support_type"] == "policy_support" else 0.7)


def _origin_key(source_id: str, source: dict[str, Any]) -> tuple[str, str]:
    """Use existing validated original bytes, with legacy source-ID fallback."""
    sha = source.get("capture", {}).get("snapshot_sha256")
    return ("sha256", sha) if sha else ("source_id", source_id)


def _freshness_credit(age: int) -> float:
    return 1.0 if age <= 180 else 0.8 if age <= 365 else 0.5 if age <= 730 else 0.2


def _source_evidence_metrics(
    parameter_claims: list[dict[str, Any]], sources: dict[str, Any], as_of: date,
) -> tuple[float, float, bool, bool]:
    """Score units, never mutate claims: origin/role quality, origin freshness.

    Multiple independent measurements and roles stay in the evidence contract.
    A repeat quote is not another score vote. Availability proves cutoff, not
    publication freshness; conflicting alias publication dates use the oldest
    known date, and an entirely unknown origin earns zero freshness credit.
    """
    origins: dict[tuple[str, str], set[date]] = defaultdict(set)
    quality_units: dict[tuple[tuple[str, str], str], float] = {}
    for claim in parameter_claims:
        source = sources[claim["source_id"]]
        origin = _origin_key(claim["source_id"], source)
        published = source.get("published_date")
        origins[origin]  # Retain an unknown-date origin in the denominator.
        if published is not None:
            origins[origin].add(parse_iso_date(published, "published_date"))
        quality_units[(origin, claim["support_type"])] = _claim_quality(claim)
    quality = math.fsum(quality_units[key] for key in sorted(quality_units)) / len(quality_units)
    freshness = math.fsum(
        _freshness_credit((as_of - min(origins[key])).days) if origins[key] else 0.0
        for key in sorted(origins)
    ) / len(origins)
    return quality, freshness, any(not dates for dates in origins.values()), any(
        len(dates) > 1 for dates in origins.values()
    )


def parameter_revenue_weights(
    data: dict[str, Any], result: dict[str, Any]
) -> dict[str, float]:
    contributions: dict[str, list[float]] = defaultdict(list)
    segment_inputs = {segment["name"]: segment for segment in data["segments"]}
    for segment_result in result["segments"]:
        segment = segment_inputs[segment_result["name"]]
        base_output = segment_result["scenarios"]["base"]
        terminal = abs(
            float(
                list(
                    base_output.get(
                        "effective_revenue", base_output["recognized_revenue"]
                    ).values()
                )[-1]
            )
        )
        refs = {use.parameter_id for use in segment_parameter_uses(data, segment, "base")}
        if refs:
            for parameter_id in sorted(refs):
                contributions[parameter_id].append(terminal / len(refs))
    for adjustment, bridge in zip(
        data.get("forecast_adjustments", []),
        result["consolidated_forecast"]["base"]["adjustment_bridge"],
    ):
        refs = adjustment["scenario_parameter_ids"]["base"]
        impact = abs(float(list(bridge["annual_adjustment"].values())[-1]))
        if refs:
            for parameter_id in refs:
                contributions[parameter_id].append(impact / len(refs))
    # Constraint parameters drive effective revenue when constraints are present;
    # include their absolute revenue impact so confidence weights stay aligned
    # with the growth-driver helper.
    for entry in result.get("constraint_audit", []):
        impact = math.fsum(sorted(abs(change["adjustment"]) for change in entry.get("changes", [])))
        param_ids = entry.get("parameter_ids", [])
        if param_ids and impact > 0:
            for parameter_id in param_ids:
                contributions[parameter_id].append(impact / len(param_ids))
    # Stable key order and compensated sums preserve small shared exposures.
    return {key: math.fsum(sorted(contributions[key])) for key in sorted(contributions)}


def _history_score(
    data: dict[str, Any], historical_wape: float | None,
    historical_observations: int,
) -> tuple[float, int]:
    history_score = (
        0.0
        if historical_wape is None
        else 15
        if historical_wape <= 0.05
        else 12
        if historical_wape <= 0.10
        else 8
        if historical_wape <= 0.20
        else 4
        if historical_wape <= 0.30
        else 0
    )
    records = data.get("historical_accuracy_records", [])
    usable_origins = sum(record.get("record_schema_version") == "1.1" for record in records)
    discounted = history_score * min(
        1.0, historical_observations / 5, usable_origins / 3,
    )
    return discounted, usable_origins


def _append_history_limitations(
    limitations: list[str], data: dict[str, Any],
    observations: int, usable_origins: int,
) -> None:
    limitations.append("Confidence is an evidence/workflow score, not a calibrated forecast probability")
    if usable_origins:
        limitations.append(
            "Historical accuracy summary hashes validate integrity, not source provenance; "
            "archived snapshot and evaluation artifacts require audit before treating the score as verified historical skill"
        )
    if observations and (observations < 5 or usable_origins < 3):
        limitations.append("Historical accuracy has fewer than five observations or three forecast origins; score is discounted")
    records = data.get("historical_accuracy_records", [])
    if any(record.get("record_schema_version") == "1.0" for record in records):
        limitations.append("Legacy accuracy records lack identity/date/denominator and are excluded from scoring")


def _history_evidence_years(data: dict[str, Any]) -> list[int]:
    """Sorted distinct years of the input historical sequence (empty if none)."""
    history = data.get("historical_revenue") or []
    return sorted({
        record["year"] for record in history
        if isinstance(record, dict) and isinstance(record.get("year"), int)
    })


def _append_history_interval_limitations(
    limitations: list[str], history_years: list[int],
) -> None:
    if len(history_years) == 1:
        limitations.append(
            f"Historical evidence covers a single year (FY{history_years[0]}); "
            "year-over-year comparisons have no cross-period basis"
        )
    elif any(right - left != 1 for left, right in zip(history_years, history_years[1:])):
        limitations.append(
            "Historical observations are not consecutive ("
            + ", ".join(f"FY{year}" for year in history_years)
            + "); missing-year gaps carry no interpolated values"
        )


def _append_source_horizon_limitations(
    limitations: list[str], data: dict[str, Any], validated: dict[str, Any],
) -> None:
    coverage_gaps = validate_source_coverage(
        data, validated.get("parameter_index") or {}, validated.get("source_index") or {},
    )
    if coverage_gaps:
        limitations.append(
            f"{len(coverage_gaps)} forecast-year parameter reference(s) rely on "
            "sources that stop before the forecast year: "
            + "; ".join(
                f"{gap['parameter_id']} requires FY{gap['forecast_year']} "
                f"but {gap['source_id']} covers until {gap['covers_until']}"
                for gap in coverage_gaps
            )
        )


def _append_history_evidence_limitations(
    limitations: list[str], data: dict[str, Any], validated: dict[str, Any],
) -> None:
    """RF-G09/G10: surface single-year, skip-year and source-horizon limits.

    Flags derive from the input history (the full bound input is present in
    every formal and draft validation path) and gaps recompute from the
    validated indexes, so the recompute path reproduces them without trusting
    stored summaries. Legacy artifacts without a bound input never see the new
    keys and keep their original limitations.
    """
    _append_history_interval_limitations(limitations, _history_evidence_years(data))
    _append_source_horizon_limitations(limitations, data, validated)


def _transitive_derived_parameter_ids(
    parameter_id: str, parameters: dict[str, dict[str, Any]]
) -> list[str]:
    """Return parameter_id plus all transitive derived_fact input_parameter_ids (DFS, cycle-safe)."""
    ordered: list[str] = []
    seen: set[str] = set()
    stack: list[str] = [parameter_id]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        ordered.append(current)
        param = parameters.get(current)
        if isinstance(param, dict) and param.get("kind") == "derived_fact":
            for dep in reversed(param.get("input_parameter_ids", [])):
                if isinstance(dep, str) and dep not in seen:
                    stack.append(dep)
    return ordered


def _driver_evidence(
    validated: dict[str, Any], parameter_ids: Iterable[str], *, draft: bool,
    traverse_derived: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Return the claims that can contribute to weighted driver evidence."""
    parameters = validated["parameter_index"]
    claims = validated["claim_index"]
    sources = validated["source_index"]

    def _claims_for(parameter_id: str) -> list[dict[str, Any]]:
        direct = [
            claims[claim_id]
            for claim_id in parameters[parameter_id].get("claim_ids", [])
            if not draft or sources[claims[claim_id]["source_id"]].get("capture") is not None
        ]
        if direct or not traverse_derived or parameters[parameter_id].get("kind") != "derived_fact":
            return direct
        inherited: list[dict[str, Any]] = []
        seen_claims: set[str] = set()
        for ancestor_id in _transitive_derived_parameter_ids(parameter_id, parameters)[1:]:
            ancestor = parameters.get(ancestor_id)
            if not isinstance(ancestor, dict):
                continue
            for claim_id in ancestor.get("claim_ids", []):
                if claim_id in seen_claims or claim_id not in claims:
                    continue
                claim = claims[claim_id]
                if draft and sources[claim["source_id"]].get("capture") is None:
                    continue
                seen_claims.add(claim_id)
                inherited.append(claim)
        return inherited

    return {parameter_id: _claims_for(parameter_id) for parameter_id in parameter_ids}


def calculate_confidence(
    data: dict[str, Any],
    validated: dict[str, Any],
    result: dict[str, Any],
    sensitivities: list[dict[str, Any]],
    *,
    calculation_version: str = CONFIDENCE_CALCULATION_VERSION,
    draft: bool = False,
) -> dict[str, Any]:
    _require_calculation_version(calculation_version)
    traverse_derived = calculation_version == CONFIDENCE_CALCULATION_VERSION
    weights = parameter_revenue_weights(data, result)
    supported_driver_claims = _driver_evidence(
        validated, weights, draft=draft, traverse_derived=traverse_derived,
    )
    total_weight = math.fsum(weights.values())
    covered_weight = math.fsum(
        weight
        for parameter_id, weight in weights.items()
        if supported_driver_claims[parameter_id]
    )
    driver_coverage = 0 if total_weight == 0 else covered_weight / total_weight
    quality_terms: list[float] = []
    freshness_terms: list[float] = []
    as_of = validated["as_of_date"]
    unknown_publication = False
    conflicting_publication = False
    for parameter_id, weight in weights.items():
        parameter_claims = supported_driver_claims[parameter_id]
        if not parameter_claims:
            continue
        if calculation_version in (SOURCE_EVIDENCE_V2_VERSION, CONFIDENCE_CALCULATION_VERSION):
            quality, freshness, unknown, conflicting = _source_evidence_metrics(
                parameter_claims, validated["source_index"], as_of,
            )
            unknown_publication |= unknown
            conflicting_publication |= conflicting
        else:
            quality = math.fsum(
                1.0
                if claim["support_type"] == "exact_value"
                else 0.8
                if claim["support_type"] == "policy_support"
                else 0.7
                for claim in parameter_claims
            ) / len(parameter_claims)
            ages = [
                (
                    as_of
                    - parse_iso_date(
                        validated["source_index"][claim["source_id"]]["published_date"],
                        "published_date",
                    )
                ).days
                for claim in parameter_claims
            ]
            freshness = math.fsum(
                1.0 if age <= 180 else 0.8 if age <= 365 else 0.5 if age <= 730 else 0.2
                for age in ages
            ) / len(ages)
        quality_terms.append(weight * quality)
        freshness_terms.append(weight * freshness)
    quality_numerator = math.fsum(quality_terms)
    freshness_numerator = math.fsum(freshness_terms)
    source_quality = 0 if covered_weight == 0 else quality_numerator / covered_weight
    freshness = 0 if covered_weight == 0 else freshness_numerator / covered_weight

    segment_total = math.fsum(
        abs(
            float(
                list(
                    segment["scenarios"]["base"]
                    .get(
                        "effective_revenue",
                        segment["scenarios"]["base"]["recognized_revenue"],
                    )
                    .values()
                )[-1]
            )
        )
        for segment in result["segments"]
    )
    explicit_total = math.fsum(
        abs(
            float(
                list(
                    segment["scenarios"]["base"]
                    .get(
                        "effective_revenue",
                        segment["scenarios"]["base"]["recognized_revenue"],
                    )
                    .values()
                )[-1]
            )
        )
        for segment in result["segments"]
        if segment["scenarios"]["base"]["model"]
        not in {"direct_growth", "direct_revenue"}
    )
    explicit_model_share = 0 if segment_total == 0 else explicit_total / segment_total

    historical_wape, historical_observations = validate_historical_accuracy_records(
        data
    )
    history_score, usable_origins = _history_score(
        data, historical_wape, historical_observations,
    )

    sensitivity_coverage = 0.0
    concentration = None
    if sensitivities:
        impacts = [item["max_absolute_terminal_impact"] for item in sensitivities]
        total_impact = math.fsum(sorted(impacts))
        concentration = 0 if total_impact == 0 else max(impacts) / total_impact
        tested = {item["parameter_id"] for item in sensitivities}
        parameters = validated["parameter_index"]

        def _is_tested(parameter_id: str) -> bool:
            if parameter_id in tested:
                return True
            if not traverse_derived:
                return False
            return any(
                ancestor_id in tested
                for ancestor_id in _transitive_derived_parameter_ids(parameter_id, parameters)[1:]
            )

        sensitivity_coverage = (
            0
            if total_weight == 0
            else math.fsum(
                weight
                for parameter_id, weight in weights.items()
                if _is_tested(parameter_id)
            )
            / total_weight
        )

    components = {
        "verified_claim_quality": 20 * source_quality,
        "verified_claim_coverage": 25 * driver_coverage,
        "source_freshness": 10 * freshness,
        "revenue_weighted_explicit_models": 15 * explicit_model_share,
        "historical_accuracy": history_score,
        "revenue_weighted_sensitivity_coverage": 15 * sensitivity_coverage,
    }
    score = math.fsum(components.values())
    rating = "high" if score >= 80 else "medium" if score >= 55 else "low"
    missing_research = validated["research_coverage"].get("missing_dimensions", [])
    quality_gates = {
        "base_reconciliation": True,
        "recognition_contract": True,
        "scenario_consistency": True,
        "research_coverage": not missing_research,
    }
    if data.get("schema_version") in ({"3.1", "3.2", "3.3", FORECAST_SCHEMA_VERSION} | BOUND_INPUT_SCHEMA_VERSIONS):
        quality_gates["management_target_coverage"] = True
    if data.get("schema_version") in ({"3.3", FORECAST_SCHEMA_VERSION} | BOUND_INPUT_SCHEMA_VERSIONS):
        quality_gates["growth_driver_tree"] = True
    limitations = [
        item
        for condition, item in (
            (
                covered_weight == 0,
                "No verified claims for revenue-weighted base drivers",
            ),
            (historical_wape is None, "No immutable historical backtest record"),
            (not sensitivities, "No deterministic sensitivity tests"),
            (
                explicit_model_share < 1,
                "One or more segments use a direct fallback model",
            ),
            (
                validated["research_coverage"]["counts"]["data_gap"] > 0,
                f"Research coverage contains {validated['research_coverage']['counts']['data_gap']} material data gap(s)",
            ),
        )
        if condition
    ]
    if missing_research:
        limitations.append(f"Research coverage has {len(missing_research)} unreported dimension(s)")
    if unknown_publication:
        limitations.append("Evidence origin has unknown publication date; no publication freshness credit")
    if conflicting_publication:
        limitations.append("Evidence origin has conflicting publication dates; oldest known date used for freshness")
    _append_history_limitations(
        limitations, data, historical_observations, usable_origins,
    )
    _append_history_evidence_limitations(limitations, data, validated)
    target_coverage = validated.get("management_target_coverage")
    if target_coverage and target_coverage["counts"]["targets_unmodeled"] > 0:
        limitations.append(
            f"Management target coverage contains {target_coverage['counts']['targets_unmodeled']} unmodeled material/contextual target(s)"
        )
    limitations.extend(validated.get("growth_driver_tree", {}).get("limitations", []))
    growth_analysis = result.get("growth_driver_analysis")
    if growth_analysis and not math.isclose(
        float(growth_analysis.get("unattributed_company_adjustments", 0)),
        0.0,
        rel_tol=0,
        abs_tol=1e-9,
    ):
        limitations.append(
            "Company-level forecast adjustments are disclosed separately from operating growth-driver ranking"
        )
    output = {
        "calculation_version": calculation_version,
        "score": score,
        "rating": rating,
        "components": components,
        "driver_evidence_coverage": driver_coverage,
        "sensitivity_concentration": concentration,
        "historical_accuracy": {
            "wape": historical_wape,
            "observations": historical_observations,
        },
        "quality_gates": quality_gates,
        "limitations": limitations,
    }
    if data.get("operating_research") is not None:
        output["research_adequacy"] = analyze_operating_research(data, validated)
    return output


def _numeric_match(expected: Any, observed: Any, *, legacy: bool) -> bool:
    if expected is None or observed is None:
        return expected is observed
    if type(expected) not in (int, float) or type(observed) not in (int, float):
        return False
    if not math.isfinite(expected) or not math.isfinite(observed):
        return False
    if expected == observed:
        return True
    return legacy and abs(expected - observed) <= LEGACY_CONFIDENCE_MAX_ULPS * max(
        math.ulp(float(expected)), math.ulp(float(observed))
    )


def validate_confidence_recomputation(
    expected: dict[str, Any], observed: dict[str, Any]
) -> None:
    """Exact stable revision; bounded legacy roundoff, never semantic slack.

    Old signed/hashed bytes stay untouched. Unknown or null revision markers
    are rejected. Counts/history and categorical values remain exact; only
    the named dimensionless reducers admit legacy ULP noise. New emissions
    always carry a revision marker and are checked bit-for-bit.
    """
    legacy = "calculation_version" not in observed
    require(
        confidence_calculation_version(observed) == confidence_calculation_version(expected),
        "confidence calculation version recomputation mismatch",
    )
    components = observed.get("components")
    require(
        isinstance(components, dict) and components.keys() == expected["components"].keys()
        and all(_numeric_match(value, components[key], legacy=legacy)
                for key, value in expected["components"].items()),
        "confidence components recomputation mismatch",
    )
    for key in ("driver_evidence_coverage", "sensitivity_concentration", "score"):
        require(_numeric_match(expected.get(key), observed.get(key), legacy=legacy),
                f"confidence {key} recomputation mismatch")
    history = observed.get("historical_accuracy")
    require(
        isinstance(history, dict)
        and type(history.get("observations")) is int
        and (history.get("wape") is None or type(history.get("wape")) in (int, float))
        and expected.get("historical_accuracy") == history,
        "confidence historical_accuracy recomputation mismatch",
    )
    require(expected.get("research_adequacy") == observed.get("research_adequacy"),
            "confidence research adequacy recomputation mismatch")
    require(expected.get("rating") == observed.get("rating"),
            "confidence rating recomputation mismatch")
