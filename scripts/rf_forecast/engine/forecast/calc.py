"""Extracted from revenue_core.py during the R9 split (behavior-locked by tests/test_golden_behavior_lock.py)."""

from __future__ import annotations

import ast
from decimal import Decimal
import math
from collections import defaultdict
from typing import Any, Iterable

from rf_forecast.contracts.evidence import (
    ForecastInputError,
    finite_number,
    period_year,
    require,
)
from rf_forecast.engine.model_registry import MODEL_DRIVER_DIMENSIONS, driver_value_bounds
from rf_forecast.engine.model_extensions import EXTENSION_OPENING_BALANCES
from rf_forecast.engine.forecast.dependencies import effective_segment_dependencies, expand_derived_inputs, parameter_uses


class FormulaWorkBudget:
    """Optional arithmetic work account, shared across calls when requested.

    None means no caller-configured quota. Parsing reserves its actual input
    scan; the iterative interpreter charges each visited/evaluated node. This
    is resource accounting, not a formula-length or source-validity permit.
    """

    def __init__(self, *, max_work_units: int | None = None) -> None:
        if max_work_units is not None and (
            type(max_work_units) is not int or max_work_units < 0
        ):
            raise ForecastInputError("formula work budget must be a non-negative integer or None")
        self.max_work_units = max_work_units
        self.work_units = 0

    def charge(self, units: int) -> None:
        if type(units) is not int or units < 0:
            raise ForecastInputError("formula work charge must be a non-negative integer")
        self.work_units += units
        if self.max_work_units is not None and self.work_units > self.max_work_units:
            raise ForecastInputError("formula work budget exceeded")


def _evaluate_formula_node(
    node: ast.AST, variables: dict[str, float], *,
    work_budget: FormulaWorkBudget | None = None,
) -> float:
    """Interpret permitted arithmetic with an explicit stack, never eval()."""
    account = work_budget if work_budget is not None else FormulaWorkBudget()
    pending = [(node, False)]
    values: list[float] = []
    while pending:
        current, ready = pending.pop()
        account.charge(1)
        if isinstance(current, ast.Expression):
            pending.append((current.body, False))
        elif (
            isinstance(current, ast.Constant)
            and isinstance(current.value, (int, float))
            and not isinstance(current.value, bool)
        ):
            values.append(finite_number(current.value, "derived formula literal"))
        elif isinstance(current, ast.Name):
            if current.id not in variables:
                raise ForecastInputError(f"unsupported derived formula variable: {current.id}")
            values.append(variables[current.id])
        elif isinstance(current, ast.UnaryOp) and isinstance(current.op, (ast.UAdd, ast.USub)):
            if not ready:
                pending.extend(((current, True), (current.operand, False)))
            else:
                value = values.pop()
                values.append(value if isinstance(current.op, ast.UAdd) else -value)
        elif isinstance(current, ast.BinOp) and isinstance(
            current.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
        ):
            if not ready:
                pending.extend(((current, True), (current.right, False), (current.left, False)))
                continue
            right, left = values.pop(), values.pop()
            if isinstance(current.op, ast.Add):
                value = left + right
            elif isinstance(current.op, ast.Sub):
                value = left - right
            elif isinstance(current.op, ast.Mult):
                value = left * right
            elif isinstance(current.op, ast.Div):
                if math.isclose(right, 0.0):
                    raise ForecastInputError("derived formula division by zero")
                value = left / right
            else:
                value = left ** right
            values.append(value)
        else:
            raise ForecastInputError(f"unsupported derived formula node: {type(current).__name__}")
    return values[0]


def evaluate_derived_formula(
    formula: str, inputs: list[float], *,
    work_budget: FormulaWorkBudget | None = None,
) -> float:
    if not isinstance(formula, str) or not formula.strip():
        raise ForecastInputError("derived formula is required")
    account = work_budget if work_budget is not None else FormulaWorkBudget()
    account.charge(len(formula))
    try:
        parsed = ast.parse(formula, mode="eval")
    except SyntaxError as exc:
        raise ForecastInputError("derived formula is not valid arithmetic") from exc
    except (MemoryError, RecursionError, ValueError) as exc:
        raise ForecastInputError("derived formula parser capacity exceeded") from exc
    values = [
        finite_number(value, f"derived formula.inputs[{index}]")
        for index, value in enumerate(inputs)
    ]
    try:
        result = _evaluate_formula_node(
            parsed, {f"x{index}": value for index, value in enumerate(values)},
            work_budget=account,
        )
    except ArithmeticError as exc:
        raise ForecastInputError("derived formula arithmetic is invalid") from exc
    return finite_number(result, "derived formula result")


def parameter_values(
    parameter_index: dict[str, dict[str, Any]], parameter_ids: Iterable[str]
) -> list[float]:
    values: list[float] = []
    for parameter_id in parameter_ids:
        require(
            parameter_id in parameter_index, f"unknown parameter_id: {parameter_id}"
        )
        values.append(float(parameter_index[parameter_id]["value"]))
    return values


def resolve_driver_series(
    parameter_index: dict[str, dict[str, Any]],
    parameter_ids: Any,
    years: list[int],
    driver: str,
    scenario: str,
    model: str,
) -> list[float]:
    require(
        isinstance(parameter_ids, list),
        f"driver {driver} must be a list of parameter_ids",
    )
    require(
        len(parameter_ids) == len(years),
        f"driver {driver} must contain one parameter_id per forecast year",
    )
    values: list[float] = []
    for year, parameter_id in zip(years, parameter_ids):
        require(
            parameter_id in parameter_index,
            f"unknown parameter_id {parameter_id} for driver {driver}",
        )
        parameter = parameter_index[parameter_id]
        parameter_scenario = parameter.get("scenario")
        require(
            parameter_scenario in (None, "all", scenario),
            f"scenario mismatch: {parameter_id} cannot be used in {scenario}",
        )
        require(
            period_year(parameter["period"], f"{parameter_id}.period") == year,
            f"period mismatch: {parameter_id} does not map to {year}",
        )
        expected_dimension = MODEL_DRIVER_DIMENSIONS[model][driver]
        require(
            parameter["dimension"] == expected_dimension,
            f"dimension mismatch: {parameter_id} must be {expected_dimension} for {model}.{driver}",
        )
        value = float(parameter["value"])
        lower, upper = driver_value_bounds(model, driver)
        require(lower <= value <= upper,
                f"driver {driver} outside permitted bounds "
                f"[{lower}, {upper}]: {parameter_id}")
        values.append(value)
    return values


def resolve_optional_series(
    driver_ids: dict[str, Any],
    driver: str,
    parameter_index: dict[str, dict[str, Any]],
    years: list[int],
    scenario: str,
    model: str,
    default: float = 0.0,
) -> list[float]:
    if driver not in driver_ids:
        return [default] * len(years)
    return resolve_driver_series(
        parameter_index, driver_ids[driver], years, driver, scenario, model
    )


def calculate_cagr(base: float, terminal: float, years: int) -> float | None:
    if base <= 0 or terminal < 0 or years <= 0:
        return None
    return (terminal / base) ** (1 / years) - 1


def referenced_parameter_ids(data: dict[str, Any], scenario: str) -> set[str]:
    return {use.parameter_id for use in parameter_uses(data, scenario)
            if use.kind != "constraint"}


def scenario_forecast_parameter_ids(
    data: dict[str, Any], scenario: str, parameter_index: dict[str, dict[str, Any]]
) -> set[str]:
    """Follow native inputs in one scenario without mixing constraint scenarios."""
    roots = {use.parameter_id for use in parameter_uses(data, scenario)}
    return _expand_derived_inputs(roots & parameter_index.keys(), parameter_index)


def sensitivity_domain_bounds(parameter: dict[str, Any]) -> tuple[float, float] | None:
    """Validate an optional authored domain without guessing a ratio's meaning."""
    if "sensitivity_domain" not in parameter:
        return None
    domain = parameter["sensitivity_domain"]
    field = f"{parameter.get('parameter_id')}.sensitivity_domain"
    require(isinstance(domain, dict) and set(domain) == {"lower", "upper", "basis"},
            f"{field} requires lower, upper and basis")
    require(isinstance(domain["basis"], str) and domain["basis"].strip(),
            f"{field}.basis must be non-empty")
    lower = -math.inf if domain["lower"] is None else finite_number(domain["lower"], f"{field}.lower")
    upper = math.inf if domain["upper"] is None else finite_number(domain["upper"], f"{field}.upper")
    require(lower <= upper, f"{field} requires lower <= upper")
    require(lower <= float(parameter["value"]) <= upper,
            f"{field} must include the original parameter value")
    return lower, upper


def refresh_derived_descendants(
    parameter_index: dict[str, dict[str, Any]], changed_id: str
) -> list[str]:
    """Refresh only descendants in the copied native DAG, in dependency order."""
    children: dict[str, set[str]] = defaultdict(set)
    for parameter_id, parameter in parameter_index.items():
        if parameter.get("kind") == "derived_fact":
            for input_id in parameter["input_parameter_ids"]:
                children[input_id].add(parameter_id)
    affected: set[str] = set()
    pending = [changed_id]
    while pending:
        for child in children[pending.pop()]:
            if child not in affected:
                affected.add(child)
                pending.append(child)
    resolved: set[str] = set()

    def resolve(parameter_id: str, visiting: set[str]) -> float:
        require(parameter_id in parameter_index, f"unknown derived input: {parameter_id}")
        parameter = parameter_index[parameter_id]
        if parameter_id not in affected or parameter_id in resolved:
            return float(parameter["value"])
        require(parameter_id not in visiting, f"derived_fact dependency cycle: {parameter_id}")
        inputs = [resolve(input_id, visiting | {parameter_id})
                  for input_id in parameter["input_parameter_ids"]]
        parameter["value"] = evaluate_derived_formula(parameter["formula"], inputs)
        resolved.add(parameter_id)
        return float(parameter["value"])

    for parameter_id in sorted(affected):
        resolve(parameter_id, set())
    return sorted(affected)


def decimal_number(value: float) -> Decimal:
    """Convert a finite JSON/float value to exact base-10 Decimal without binary ULP noise."""
    return Decimal(str(float(value)))


def opening_base_bridge(
    data: dict[str, Any], parameter_index: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Describe the signed opening reconciliation; it never changes forecast revenue."""
    total_id = data["reported_total_revenue_parameter_id"]
    adjustment_ids = data.get("base_adjustment_parameter_ids", [])
    reported = float(parameter_index[total_id]["value"])
    segment_values = [
        float(parameter_index[s["base_revenue_parameter_id"]]["value"])
        for s in data["segments"]
    ]
    adjustment_values = list(parameter_values(parameter_index, adjustment_ids))
    raw_segment_total = sum(segment_values)
    raw_adjustment_total = sum(adjustment_values)
    raw_difference = raw_segment_total + raw_adjustment_total - reported

    reported_dec = decimal_number(reported)
    segment_dec = sum((decimal_number(value) for value in segment_values), Decimal("0"))
    adjustment_dec = sum((decimal_number(value) for value in adjustment_values), Decimal("0"))
    dec_difference = segment_dec + adjustment_dec - reported_dec

    if raw_difference == 0.0:
        segment_total = raw_segment_total
        adjustment_total = raw_adjustment_total
        difference = 0.0
    elif dec_difference == 0:
        segment_total = 0.0 if segment_dec == 0 else float(segment_dec)
        adjustment_total = 0.0 if adjustment_dec == 0 else float(adjustment_dec)
        difference = 0.0
    else:
        segment_total = raw_segment_total
        adjustment_total = raw_adjustment_total
        difference = raw_difference

    tolerance = finite_number(data.get("reconciliation_tolerance", 1e-6), "reconciliation_tolerance")
    require(tolerance >= 0 and abs(difference) <= max(1.0, abs(reported)) * tolerance,
            "opening base bridge does not reconcile within input tolerance")
    return {"reported_total_revenue_parameter_id": total_id,
            "base_adjustment_parameter_ids": list(adjustment_ids),
            "segment_base_total": segment_total, "base_adjustment_total": adjustment_total,
            "reported_base_revenue": reported, "reconciliation_tolerance": tolerance,
            "reconciliation_difference": difference}


def parameter_driver_roles(
    data: dict[str, Any], scenario: str
) -> dict[str, set[tuple[str, str]]]:
    roles: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for segment in data["segments"]:
        scenario_input = segment["scenarios"][scenario]
        model = scenario_input["model"]
        for driver, ids in scenario_input["driver_parameter_ids"].items():
            for parameter_id in ids:
                roles[parameter_id].add((model, driver))
    return roles


def _listed_parameter_ids(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {item for item in value if isinstance(item, str)}


def _expand_derived_inputs(
    parameter_ids: set[str], parameter_index: dict[str, dict[str, Any]]
) -> set[str]:
    """Compatibility alias for the shared iterative native ancestry visitor."""
    return expand_derived_inputs(parameter_ids, parameter_index)


def _collect_segment_foundation(
    segment: dict[str, Any], foundation: set[str],
) -> None:
    base_id = segment.get("base_revenue_parameter_id")
    if isinstance(base_id, str):
        foundation.add(base_id)
    fields = (
        "base_backlog_parameter_id", "base_orders_parameter_id",
        *(entry[0] for entry in EXTENSION_OPENING_BALANCES.values()),
    )
    for field in fields:
        value = segment.get(field)
        if isinstance(value, str):
            foundation.add(value)


def collect_parameter_roles(
    data: dict[str, Any], parameter_index: dict[str, dict[str, Any]]
) -> dict[str, set[str]]:
    """Collect parameters that actually enter the base or forecast calculation graph."""
    foundation: set[str] = set()
    forecast: set[str] = set()

    total_id = data.get("reported_total_revenue_parameter_id")
    if isinstance(total_id, str):
        foundation.add(total_id)
    foundation.update(
        _listed_parameter_ids(data.get("base_adjustment_parameter_ids", []))
    )
    for segment in data.get("segments", []):
        if isinstance(segment, dict):
            _collect_segment_foundation(segment, foundation)
    forecast.update(use.parameter_id for use in parameter_uses(data))
    foundation = _expand_derived_inputs(foundation, parameter_index)
    forecast = _expand_derived_inputs(forecast, parameter_index)
    return {
        "foundation": foundation,
        "forecast": forecast,
        "used": foundation | forecast,
    }


def base_forecast_parameter_ids(
    data: dict[str, Any], parameter_index: dict[str, dict[str, Any]]
) -> set[str]:
    """Return the expanded parameter set that actually enters the base forecast path."""
    return scenario_forecast_parameter_ids(data, "base", parameter_index)


def base_segment_parameter_ids(
    data: dict[str, Any], parameter_index: dict[str, dict[str, Any]]
) -> dict[str, set[str]]:
    """Map final Base-path value dependencies to affected segment outputs."""
    roots = {name: set().union(*(cell.value_parameter_ids for cell in cells.values()))
             if cells else set()
             for name, cells in effective_segment_dependencies(data, "base").items()}
    return {name: _expand_derived_inputs(ids, parameter_index) for name, ids in roots.items()}
