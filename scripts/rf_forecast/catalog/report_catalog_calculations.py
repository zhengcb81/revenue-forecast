"""Project numbers, provenance and calculation views from verified owner results."""


from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from rf_forecast.contracts.constants import MONETARY_DIMENSIONS
from rf_forecast.engine.model_registry import MODEL_REGISTRY
from rf_forecast.catalog.report_catalog_common import (
    SCHEMA_VERSION,
    SOURCE_REF_FIELDS,
    CatalogError,
    assert_pathless,
    clean_id,
)

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def source_references(result: dict) -> list[dict]:
    refs: list[dict] = []
    seen: set[tuple] = set()
    for source in result.get("sources", []):
        ref = source.get("company_wiki_trace", {}).get("source_ref")
        if not isinstance(ref, dict) or not (SOURCE_REF_FIELDS <= set(ref)):
            continue
        if ref.get("schema_version") != "2.0" or not HEX64.fullmatch(str(ref.get("content_sha256"))):
            continue
        key = (ref["document_id"], ref["source_id"], ref["content_sha256"])
        if key not in seen:
            refs.append({field: ref[field] for field in SOURCE_REF_FIELDS})
            seen.add(key)
    return refs


def record_provenance(record: dict, *, kind: str, source_refs: list[dict] | None = None,
                missing_reason: str | None = None) -> dict:
    return {"owner": "revenue-forecast", "artifact_id": record["report_id"],
            "run_id": record.get("run_id"), "observation_id": None,
            "source_refs": source_refs or [], "locator": None, "kind": kind,
            "quality": "owner_validated" if missing_reason is None else "partial",
            "source_as_of": record["information_as_of"], "missing_reason": missing_reason}


def decimal_metric_number(value: Any, record: dict, *, year: int | None, scenario: str | None,
             unit: str | None = "currency") -> dict:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        text = None
    else:
        text = format(Decimal(str(value)), "f")
    return {"value": text, "currency": record.get("reporting_currency") if unit == "currency" else None,
            "unit": unit, "scale": record.get("reporting_scale") if unit == "currency" else 0,
            "period_start": None, "period_end": None, "period_kind": "FY" if year else None,
            "fiscal_year": year, "basis": "consolidated", "scenario": scenario,
            "actual_or_forecast": "forecast", "analysis_subject_id":
            record["company"].get("analysis_subject_id")}


def metric_projection(record: dict, *, value: Any, year: int, scenario: str,
            segment_id: str | None = None) -> dict:
    return {"metric_id": "revenue", "definition_version": "rf-consolidated-revenue/1" if
            segment_id is None else "rf-segment-revenue/1", "segment_id": segment_id,
            "number": decimal_metric_number(value, record, year=year, scenario=scenario),
            "provenance": record_provenance(record, kind="calculation",
                                           missing_reason="line_level_source_binding_unavailable"),
            "quality": "verified" if record["status"] in {"validated", "published"} else "partial",
            "missing_reason": None if record["status"] in {"validated", "published"} else record["missing_reason"]}


def node_ids(result: dict) -> list[str]:
    ids: list[str] = []
    for scenario, forecast in result.get("consolidated_forecast", {}).items():
        for year in forecast.get("annual_revenue", {}):
            ids.append(f"consolidated:{scenario}:{year}")
    for index, segment in enumerate(result.get("segments", [])):
        for scenario, detail in segment.get("scenarios", {}).items():
            for year in detail.get("effective_revenue", detail.get("recognized_revenue", {})):
                ids.append(f"segment:{index}:{scenario}:{year}")
    return ids


def project_calculation(record: dict, result: dict, revision: str, node_id: str) -> dict:
    report_id = record["report_id"]
    clean_id(node_id, "node_id")
    empty: dict[str, Any] = {"report_id": report_id, "node_id": node_id, "expression": None,
             "inputs": [], "output": None, "constraint_adjustments": [],
             "trace_state": "unavailable", "missing_reason": None}
    if record["status"] not in {"validated", "published"}:
        empty["missing_reason"] = record.get("missing_reason") or "legacy_model_unavailable"
        return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                "calculation": empty}
    if node_id not in node_ids(result):
        raise CatalogError("node_not_found", "node ID is absent from this exact report")
    parts = node_id.split(":")
    if parts[0] == "consolidated" and len(parts) == 3:
        _, scenario, year_text = parts
        year = int(year_text)
        forecast = result["consolidated_forecast"][scenario]
        inputs = []
        for bridge in forecast.get("segment_bridge", []):
            inputs.append({"name": bridge["name"],
                           "number": decimal_metric_number(bridge["annual_revenue"][year_text], record,
                                                   year=year, scenario=scenario),
                           "provenance": record_provenance(record, kind="calculation",
                                                          missing_reason="segment_lineage_in_child_node")})
        for bridge in forecast.get("adjustment_bridge", []):
            if year_text in bridge.get("annual_adjustment", {}):
                inputs.append({"name": bridge.get("name", "adjustment"),
                               "number": decimal_metric_number(bridge["annual_adjustment"][year_text], record,
                                                       year=year, scenario=scenario),
                               "provenance": record_provenance(record, kind="calculation",
                                                              missing_reason="adjustment_lineage_not_projected")})
        empty.update({"expression": "sum(segment effective revenue) + signed adjustments",
                      "inputs": inputs,
                      "output": metric_projection(record, value=forecast["annual_revenue"][year_text],
                                             year=year, scenario=scenario),
                      "trace_state": "partial", "missing_reason": "line_level_source_binding_unavailable"})
    elif parts[0] == "segment" and len(parts) == 4:
        _, index_text, scenario, year_text = parts
        segment = result["segments"][int(index_text)]
        detail = segment["scenarios"][scenario]
        year = int(year_text)
        inputs = []
        spec = MODEL_REGISTRY.get(detail.get("model"))
        if spec is None:
            empty["missing_reason"] = "emitting_model_dimensions_unavailable"
            return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
                    "calculation": empty}
        gaps = {"parameter_source_binding_not_projected"}
        for name, annual in detail.get("driver_values", {}).items():
            if isinstance(annual, dict) and year_text in annual:
                dimension = spec.dimensions.get(name)
                if dimension in MONETARY_DIMENSIONS:
                    number = decimal_metric_number(annual[year_text], record, year=year,
                                           scenario=scenario)
                    if dimension != "revenue":
                        number["unit"] = dimension
                elif dimension == "ratio":
                    number = decimal_metric_number(annual[year_text], record, year=year,
                                           scenario=scenario, unit="ratio")
                else:
                    # Model dimensions identify quantity/activity, but not
                    # the physical denominator or multiplier. Keep it unknown.
                    number = decimal_metric_number(annual[year_text], record, year=year,
                                           scenario=scenario, unit=dimension)
                    number["scale"] = None
                    gaps.add("driver_physical_unit_not_projected")
                inputs.append({"name": name, "number": number,
                               "provenance": record_provenance(
                                   record, kind="assumption",
                                   missing_reason="parameter_source_binding_not_projected")})
        if spec.consumes_base_revenue:
            years = sorted(int(value) for value in result["forecast_years"])
            position = years.index(year)
            previous_year = years[position - 1] if position else result.get("base_year")
            previous_value = (detail.get("modeled_activity", {}).get(str(previous_year))
                              if position else segment.get("base_revenue"))
            number = decimal_metric_number(previous_value, record, year=previous_year,
                                   scenario=scenario)
            if not position:
                number["actual_or_forecast"] = "actual"
            if previous_value is None:
                gaps.add("previous_revenue_not_recorded")
            inputs.append({"name": "previous_revenue", "number": number,
                           "provenance": record_provenance(
                               record, kind="calculation" if position else "fact",
                               missing_reason="previous_revenue_source_binding_not_projected")})
        value = detail.get("effective_revenue", detail.get("recognized_revenue", {}))[year_text]
        if value != detail.get("modeled_activity", {}).get(year_text):
            # Recognition/constraints are a separate owner transform. Do
            # not label its effective result as the model formula output.
            empty["missing_reason"] = "recognition_or_constraint_transform_not_projected"
        else:
            empty.update({"expression": detail.get("formula"), "inputs": inputs,
                          "output": metric_projection(record, value=value, year=year, scenario=scenario,
                                                 segment_id=index_text),
                          "trace_state": "partial", "missing_reason": ";".join(sorted(gaps))})
    assert_pathless(empty)
    return {"schema_version": SCHEMA_VERSION, "catalog_revision": revision,
            "calculation": empty}
