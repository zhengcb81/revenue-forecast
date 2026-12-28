"""Already recognized aggregate accounting must remain truthful and unchanged."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rf_forecast.engine.revenue_core import ForecastInputError
from rf_forecast.reporting.forecast_application import run_forecast
from test_recognition_bridge import forecast_document
from test_data_contract import finalize_contract


def mixed_document():
    data = forecast_document()
    data["segments"][0]["recognition"].update({
        "timing": "mixed", "presentation": "mixed",
        "modeled_presentation": "mixed",
        "aggregation_boundary": (
            "Annual recognized revenue includes deliveries and services; "
            "policy components cannot be split from published segment totals."
        ),
    })
    return finalize_contract(data)


def test_mixed_recognized_aggregate_preserves_exact_revenue_and_output_contract():
    baseline = run_forecast(forecast_document(), mode="draft")
    result = run_forecast(mixed_document(), mode="draft")
    assert result["consolidated_forecast"] == baseline["consolidated_forecast"]
    for scenario in ("low", "base", "high"):
        path = result["segments"][0]["scenarios"][scenario]
        assert path["recognized_revenue"] == path["modeled_activity"]
        assert path["progress_values"] is None
        assert path["unrecognized_tail_activity"] == []
    assert result["segments"][0]["recognition"]["timing"] == "mixed"
    assert result["segments"][0]["recognition"]["presentation"] == "mixed"


@pytest.mark.parametrize("field", ["timing", "presentation"])
def test_mixed_requires_explicit_aggregate_boundary(field):
    data = mixed_document()
    data["segments"][0]["recognition"].pop("aggregation_boundary")
    if field == "timing":
        data["segments"][0]["recognition"].update(presentation="gross", modeled_presentation="gross")
    else:
        data["segments"][0]["recognition"]["timing"] = "point_in_time"
    with pytest.raises(ForecastInputError, match="aggregation_boundary"):
        run_forecast(data, mode="draft")


def test_mixed_rejects_lagged_activity():
    data = mixed_document()
    data["segments"][0]["recognition"]["mode"] = "lagged_activity"
    with pytest.raises(ForecastInputError, match="already recognized"):
        run_forecast(data, mode="draft")


def test_mixed_allows_operating_driver_models_end_to_end():
    # FG-07: mixed timing/presentation allows operating-driver models (e.g.
    # usage_platform, asset_management) when mode is modeled_as_recognized,
    # aggregation_boundary is declared, and no recognition transforms exist.
    from rf_forecast.reporting.revenue_report import render_markdown, validate_forecast_output
    from test_recognition_bridge import add_parameter

    data = mixed_document()
    seg0 = data["segments"][0]
    seg1 = data["segments"][1]
    seg1["recognition"].update({
        "timing": "mixed", "presentation": "gross",
        "modeled_presentation": "gross",
        "aggregation_boundary": "Asset-linked index fees and data subscriptions aggregated.",
    })
    for scenario, mult in (("low", 1.0), ("base", 1.1), ("high", 1.2)):
        activity = [
            add_parameter(data, f"u_act_{scenario}_{year}", 1000.0 * mult ** (year - 2025), year, scenario, dimension="activity")
            for year in data["forecast_years"]
        ]
        rate = [
            add_parameter(data, f"u_rate_{scenario}_{year}", 0.1, year, scenario, dimension="revenue_per_activity")
            for year in data["forecast_years"]
        ]
        seg0["scenarios"][scenario] = {
            "model": "usage_platform",
            "driver_parameter_ids": {"eligible_activity": activity, "monetization_rate": rate},
            "rationale": f"{scenario} usage platform under mixed accounting",
        }
        aum = [
            add_parameter(data, f"am_aum_{scenario}_{year}", 10000.0 * mult ** (year - 2025), year, scenario, dimension="monetary_balance")
            for year in data["forecast_years"]
        ]
        fee = [
            add_parameter(data, f"am_fee_{scenario}_{year}", 0.005, year, scenario, dimension="ratio")
            for year in data["forecast_years"]
        ]
        seg1["scenarios"][scenario] = {
            "model": "asset_management",
            "driver_parameter_ids": {"average_aum": aum, "management_fee_rate": fee},
            "rationale": f"{scenario} asset management under mixed timing",
        }
    base_driver_ids = [
        pid
        for seg in data["segments"]
        for ids in seg["scenarios"]["base"]["driver_parameter_ids"].values()
        for pid in ids
    ]
    growth_record = next(item for item in data["research_coverage"] if item["dimension"] == "growth_curve")
    growth_record["parameter_ids"] = base_driver_ids
    finalize_contract(data)

    result = run_forecast(data)
    validate_forecast_output(result, data)
    markdown = render_markdown(result)
    assert "usage_platform" in markdown and "asset_management" in markdown
    for seg_result in result["segments"]:
        for scenario in ("low", "base", "high"):
            path = seg_result["scenarios"][scenario]
            assert path["recognized_revenue"] == path["modeled_activity"]
            assert path["progress_values"] is None
            assert path["unrecognized_tail_activity"] == []


@pytest.mark.parametrize("field,value", [
    ("progress_parameter_ids", {"low": [], "base": [], "high": []}),
    ("progress_measure", "fake progress=1"),
    ("lag_years", 1),
    ("carry_in_parameter_ids", {"low": [], "base": [], "high": []}),
])
def test_mixed_cannot_hide_extra_recognition_transforms(field, value):
    data = mixed_document()
    data["segments"][0]["recognition"][field] = value
    with pytest.raises(ForecastInputError, match="recognition transform"):
        run_forecast(data, mode="draft")
