"""Validate forecast representation, bound inputs and final receipts."""

from __future__ import annotations

from rf_forecast.contracts.constants import ENGINE_VERSION, SUPPORTED_FORECAST_SCHEMA_VERSIONS
from rf_forecast.contracts.evidence import ForecastInputError, canonical_sha256, require
from rf_forecast.contracts.workflow_receipt import build_workflow_compliance_receipt
from rf_forecast.reporting.revenue_publication import build_draft_receipt, validate_publication_receipt
from rf_forecast.contracts.schema_compatibility import (
    require_validating_engine,
    requires_bound_input_schema,
    validating_engine_allowed,
)
from rf_forecast.reporting.trust_anchor import verify_input_binding
from typing import Any


PROHIBITED_OUTPUT_KEYS = {
    "stock_price",
    "share_price",
    "target_price",
    "valuation",
    "pe",
    "ps",
    "dcf",
    "profit",
    "profit_margin",
    "gross_margin",
    "net_margin",
    "cash_flow",
    "free_cash_flow",
    "investment_rating",
    "investment_recommendation",
    "expected_return",
    "position_size",
    "portfolio_weight",
}


# Top-level forecast sections scanned directly for prohibited non-revenue keys.
# Evidence/metadata sections (sources, evidence_claims, parameter_trace,
# research_coverage, input_document, receipts) are excluded from deep recursive
# key scans so legitimate source/evidence metadata is never false-positived.
TOP_LEVEL_FORECAST_SECTIONS = frozenset({
    "consolidated_forecast",
    "probability_weighted_forecast",
    "segments",
    "sensitivities",
    "growth_driver_analysis",
    "theme_analysis",
    "management_target_coverage",
})


def _check_section_keys(value: Any, path: str) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = str(key).strip().lower()
            if normalized in PROHIBITED_OUTPUT_KEYS and not isinstance(child, str):
                raise ForecastInputError(
                    f"prohibited non-revenue output key: {path}.{key}"
                )
    elif isinstance(value, list):
        for index, child in enumerate(value):
            if isinstance(child, dict):
                for key, subchild in child.items():
                    normalized = str(key).strip().lower()
                    if normalized in PROHIBITED_OUTPUT_KEYS and not isinstance(subchild, str):
                        raise ForecastInputError(
                            f"prohibited non-revenue output key: {path}[{index}].{key}"
                        )


def validate_output_receipts(
    result: Any, hash_payload: Any, *, draft: bool = False, legacy_draft: bool = False,
) -> None:
    """Recompute optional workflow/publication receipts + required result hash."""
    if not draft:
        require(
            "draft_limitations" not in result,
            "draft_limitations are forbidden in formal forecast outputs",
        )
    if requires_bound_input_schema(result["schema_version"]):
        if result.get("workflow_compliance_receipt") is not None:
            expected_receipt = build_workflow_compliance_receipt(
                result["input_sha256"],
                result["sources"],
                result["evidence_claims"],
                result["parameter_trace"],
                result.get("data_gaps", []),
                draft=draft and not legacy_draft,
            )
            require(
                result["workflow_compliance_receipt"] == expected_receipt,
                "workflow compliance receipt mismatch",
            )
        if result.get("publication_receipt") is not None:
            if draft:
                receipt = result["publication_receipt"]
                schema_version = result["schema_version"]
                raw_draft_engine = receipt.get("engine_version") if isinstance(receipt, dict) else None
                draft_engine: str = (
                    raw_draft_engine
                    if isinstance(raw_draft_engine, str)
                    and raw_draft_engine == result.get("engine_version")
                    and validating_engine_allowed(schema_version, raw_draft_engine, "output")
                    else ENGINE_VERSION
                )
                raw_draft_validator = receipt.get("validator_version") if isinstance(receipt, dict) else None
                draft_validator: str = (
                    raw_draft_validator
                    if isinstance(raw_draft_validator, str)
                    and validating_engine_allowed(schema_version, raw_draft_validator, "output")
                    else ENGINE_VERSION
                )
                require(
                    receipt == build_draft_receipt(
                        result,
                        engine_version=draft_engine,
                        validator_version=draft_validator,
                    ),
                    "draft publication receipt does not match its payload",
                )
            else:
                validate_publication_receipt(result)
    if "result_sha256" in result:
        require(
            result["result_sha256"] == canonical_sha256(hash_payload),
            "forecast result hash mismatch",
        )


def _history_years(history: list[Any]) -> list[int]:
    """Declared historical years, ignoring records that are not year-tagged."""
    return [
        record["year"] for record in history
        if isinstance(record, dict) and isinstance(record.get("year"), int)
    ]


def validate_output_envelope(result: dict[str, Any], data: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if isinstance(result.get("input_document"), dict):
        # R1.1 (N-01): an embedded input document must hash to the claimed
        # anchor — it can never be silently swapped for a different input.
        verify_input_binding(result)
    if data is not None:
        # R6.2 (mutation patrol): parameter_trace order is semantic (consumers
        # index it); it must match the validated input's parameters exactly.
        require(
            result.get("parameter_trace") == data.get("parameters"),
            "parameter_trace must match the validated input parameters",
        )
    for key in result:
        if key == "input_document":
            continue
        require(
            str(key).strip().lower() not in PROHIBITED_OUTPUT_KEYS,
            f"prohibited non-revenue output key: root.{key}",
        )
    for key in TOP_LEVEL_FORECAST_SECTIONS:
        if key in result:
            _check_section_keys(result[key], f"root.{key}")
    required = (
        "company_name",
        "as_of_date",
        "currency",
        "unit",
        "fiscal_year_end",
        "base_year",
        "forecast_years",
        "historical_revenue",
        "base_revenue",
        "segments",
        "consolidated_forecast",
        "confidence",
        "research_coverage",
        "parameter_trace",
        "sources",
        "evidence_claims",
        "schema_version",
        "engine_version",
        "input_sha256",
    )
    for key in required:
        require(key in result, f"forecast output missing field: {key}")
    require(
        result["schema_version"] in SUPPORTED_FORECAST_SCHEMA_VERSIONS,
        "forecast output schema_version mismatch",
    )
    # R6.2 (mutation patrol): the historical sequence is ordered and semantic —
    # a shuffled year list must be rejected, matching the input-side contract.
    history = result["historical_revenue"]
    require(isinstance(history, list), "historical_revenue must be a list")
    history_years = _history_years(history)
    require(
        history_years == sorted(history_years),
        "historical_revenue must be ordered by year",
    )
    require_validating_engine(
        result["schema_version"], result["engine_version"], "output"
    )
    if data is not None and requires_bound_input_schema(result["schema_version"]):
        # W05 (mutation patrol): against a frozen bound input the identity and
        # denotation fields cannot drift — a rehashed output with a rewritten
        # currency, unit, fiscal calendar or period label still fails here.
        for _field in (
            "company_name",
            "as_of_date",
            "currency",
            "unit",
            "fiscal_year_end",
            "base_year",
            "forecast_years",
            "schema_version",
        ):
            require(
                result.get(_field) == data.get(_field),
                f"forecast output {_field} does not match the bound input",
            )
        # W16 (mutation patrol): the historical observations — including any
        # declared revenue_basis metadata — are part of the bound input; a
        # rehashed output with a rewritten basis (operations, statement
        # status, components, conversion) must fail instead of silently
        # re-anchoring the forecast on a different measurement basis.
        require(
            result.get("historical_revenue") == data.get("historical_revenue"),
            "forecast output historical_revenue does not match the bound "
            "input (year, value, sources, claims or revenue_basis drifted)",
        )
    if requires_bound_input_schema(result["schema_version"]):
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
        require(
            "growth_driver_analysis" in result,
            "forecast output missing field: growth_driver_analysis",
        )
        # R6.2 (mutation patrol): every engine-produced key is part of the
        # artifact contract — deleting any of them must be rejected.
        for _engine_key in (
            "data_gaps",
            "disconfirming_indicators",
            "forecast_version",
            "historical_accuracy_records",
            "probability_weighted_forecast",
            "scenario_probabilities",
            "sensitivities",
            "theme_analysis",
        ):
            require(
                _engine_key in result,
                f"forecast output missing field: {_engine_key}",
            )
    elif result["schema_version"] == "3.4":
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
        require(
            "growth_driver_analysis" in result,
            "forecast output missing field: growth_driver_analysis",
        )
    elif result["schema_version"] == "3.5":
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
        require(
            "growth_driver_analysis" in result,
            "forecast output missing field: growth_driver_analysis",
        )
    elif result["schema_version"] == "3.3":
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
        require(
            "growth_driver_analysis" in result,
            "forecast output missing field: growth_driver_analysis",
        )
    elif result["schema_version"] == "3.2":
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
    elif result["schema_version"] == "3.1":
        require(
            "management_target_coverage" in result,
            "forecast output missing field: management_target_coverage",
        )
    hash_payload = {
        key: value for key, value in result.items() if key != "result_sha256"
    }
    return data, hash_payload
