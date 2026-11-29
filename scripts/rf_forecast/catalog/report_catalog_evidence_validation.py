"""Validate catalog evidence invariants with the owning publication and forecast contracts."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from rf_forecast.reporting.publication_registry import RegistryError, validate_registry_text
from rf_forecast.catalog.report_catalog_artifacts import bounded_artifact_bytes
from rf_forecast.catalog.report_catalog_common import CatalogError
from rf_forecast.catalog.report_catalog_common import require as _require
from rf_forecast.engine.research.input_quantities import money_scale_factor
from rf_forecast.reporting.revenue_backtest import validate_snapshot


def frozen_reporting_scale(result: dict[str, Any]) -> int:
    """Resolve only the owner's supported scale spellings, without FX."""
    factor = money_scale_factor(result.get("unit"))
    _require(factor is not None, "artifact_unit_incompatible",
             "frozen report monetary unit has no supported owner scale")
    exponent = Decimal(str(factor)).normalize().as_tuple()
    _require(exponent.sign == 0 and exponent.digits == (1,) and
             isinstance(exponent.exponent, int), "artifact_unit_incompatible",
             "frozen report monetary unit is not an exact decimal scale")
    assert isinstance(exponent.exponent, int)
    return exponent.exponent


def verify_bound_forecast_snapshot(snapshot: dict, forecast: dict) -> None:
    result = snapshot.get("forecast_result")
    _require(isinstance(result, dict) and snapshot.get("input_sha256") == forecast.get("input_sha256")
             and result.get("result_sha256") == forecast.get("result_sha256"),
             "artifact_identity_mismatch", "snapshot does not bind this report's input and result")
    try:
        validate_snapshot(snapshot)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        raise CatalogError("snapshot_validation_failed", "frozen snapshot validation failed") from exc


def read_retained_registry(path: Path) -> list[dict]:
    """Verify retained registry rows with the existing publication owner."""
    try:
        return validate_registry_text(bounded_artifact_bytes(path).decode("utf-8"))
    except (RegistryError, UnicodeError, ValueError) as exc:
        raise CatalogError("publication_registry_corrupt", "publication registry evidence is invalid") from exc
