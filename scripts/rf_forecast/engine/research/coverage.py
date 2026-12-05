"""Extracted from revenue_core.py during the R9 split (behavior-locked by tests/test_golden_behavior_lock.py)."""

from __future__ import annotations

from typing import Any, cast

from rf_forecast.contracts.constants import RESEARCH_COVERAGE_STATUSES, RESEARCH_DIMENSIONS
from rf_forecast.contracts.evidence import (
    require,
)
from rf_forecast.engine.forecast.calc import collect_parameter_roles


def _validate_research_disposition(
    dimension: str, status: str, parameter_ids: list[str], source_ids: list[str],
    rationale: object, roles: dict[str, Any],
) -> None:
    """Check how each research disposition may connect to the revenue model."""
    if status == "modeled_driver":
        require(
            bool(parameter_ids),
            f"{dimension} modeled_driver requires parameter_ids",
        )
        require(bool(source_ids), f"{dimension} modeled_driver requires source_ids")
        if dimension == "company_foundation":
            require(
                bool(set(parameter_ids) & roles["foundation"]),
                "company_foundation must map to a base or reported revenue parameter",
            )
        if dimension == "growth_curve":
            require(
                bool(set(parameter_ids) & roles["forecast"]),
                "growth_curve must map to a forecast driver, carry-in, or adjustment parameter",
            )
    elif status == "data_gap":
        require(
            isinstance(rationale, str) and rationale.strip(),
            f"{dimension} data_gap requires rationale",
        )
    else:
        require(
            not parameter_ids,
            f"{dimension} immaterial cannot map to model parameters",
        )
        require(
            isinstance(rationale, str) and rationale.strip(),
            f"{dimension} immaterial requires rationale",
        )


def validate_research_coverage(
    data: dict[str, Any],
    source_index: dict[str, dict[str, Any]],
    parameter_index: dict[str, dict[str, Any]],
    *,
    allow_incomplete: bool = False,
) -> dict[str, Any]:
    """Validate actual research records; unfilled dimensions stay honest gaps."""
    raw_coverage = data.get("research_coverage")
    require(isinstance(raw_coverage, list), "research_coverage must be a list")
    coverage = cast(list[Any], raw_coverage)
    roles = collect_parameter_roles(data, parameter_index)
    normalized: dict[str, dict[str, Any]] = {}
    unmodeled_parameter_ids: list[str] = []

    for position, record in enumerate(coverage):
        prefix = f"research_coverage[{position}]"
        require(isinstance(record, dict), f"{prefix} must be an object")
        dimension = record.get("dimension")
        require(
            dimension in RESEARCH_DIMENSIONS or dimension not in normalized,
            f"duplicate or unsupported research dimension: {dimension}",
        )
        require(
            dimension not in normalized, f"duplicate research dimension: {dimension}"
        )
        status = record.get("status")
        require(
            status in RESEARCH_COVERAGE_STATUSES,
            f"unsupported research coverage status for {dimension}: {status}",
        )
        for field in ("conclusion", "revenue_mechanism"):
            require(
                isinstance(record.get(field), str) and record[field].strip(),
                f"{dimension}.{field} is required",
            )

        parameter_ids = record.get("parameter_ids", [])
        source_ids = record.get("source_ids", [])
        require(
            isinstance(parameter_ids, list), f"{dimension}.parameter_ids must be a list"
        )
        require(isinstance(source_ids, list), f"{dimension}.source_ids must be a list")
        require(
            len(parameter_ids) == len(set(parameter_ids)),
            f"{dimension}.parameter_ids contains duplicates",
        )
        require(
            len(source_ids) == len(set(source_ids)),
            f"{dimension}.source_ids contains duplicates",
        )
        for parameter_id in parameter_ids:
            require(
                parameter_id in parameter_index,
                f"unknown research parameter_id {parameter_id} for {dimension}",
            )
            if parameter_id not in roles["used"]:
                # RF-G13: research context that is not a formula input is a
                # documented limitation, not an admission failure.
                unmodeled_parameter_ids.append(parameter_id)
        for source_id in source_ids:
            require(
                source_id in source_index,
                f"unknown research source_id {source_id} for {dimension}",
            )

        rationale = record.get("rationale")
        _validate_research_disposition(dimension, status, parameter_ids, source_ids, rationale, roles)

        item = {
            "dimension": dimension,
            "status": status,
            "conclusion": record["conclusion"].strip(),
            "revenue_mechanism": record["revenue_mechanism"].strip(),
            "parameter_ids": list(parameter_ids),
            "source_ids": list(source_ids),
        }
        if isinstance(rationale, str) and rationale.strip():
            item["rationale"] = rationale.strip()
        normalized[dimension] = item

    missing = [dimension for dimension in RESEARCH_DIMENSIONS if dimension not in normalized]
    if not allow_incomplete:
        for dimension in missing:
            # RF-G13: record the absence in the existing gap ledger instead of
            # refusing the forecast. The honest marker stays "not_checked" while
            # the status uses the existing enum so frozen artifacts stay valid
            # and confidence keeps its zero-credit penalty. Draft mode keeps its
            # RF-G08 contract: only the submitted dimensions are published.
            normalized[dimension] = {
                "dimension": dimension,
                "status": "data_gap",
                "conclusion": "not_checked",
                "revenue_mechanism": "not_checked",
                "parameter_ids": [],
                "source_ids": [],
                "rationale": "not_checked",
            }
    records = [normalized[dimension] for dimension in RESEARCH_DIMENSIONS if dimension in normalized]
    for dimension in normalized:
        if dimension not in RESEARCH_DIMENSIONS:
            records.append(normalized[dimension])
    return {
        "records": records,
        "counts": {
            status: sum(record["status"] == status for record in records)
            for status in sorted(RESEARCH_COVERAGE_STATUSES)
        },
        "gap_messages": [
            f"{record['dimension']}: {record['conclusion']}"
            for record in records
            if record["status"] == "data_gap"
        ],
        "parameter_roles": roles,
        "unmodeled_parameter_ids": sorted(dict.fromkeys(unmodeled_parameter_ids)),
        "missing_dimensions": missing,
    }
