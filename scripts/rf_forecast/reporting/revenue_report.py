"""Render readable Markdown from a validated revenue-only forecast."""

from __future__ import annotations

import math

from rf_forecast.contracts.constants import MANAGEMENT_COMMUNICATION_CATEGORIES, SCENARIOS
from rf_forecast.contracts.evidence import require
from rf_forecast.reporting.forecast_output_envelope import PROHIBITED_OUTPUT_KEYS as PROHIBITED_OUTPUT_KEYS
from rf_forecast.reporting.forecast_output_validation import (
    validate_draft_forecast,
    validate_forecast_output as validate_forecast_output,
    validate_legacy_output as validate_legacy_output,
    validate_published_forecast as validate_published_forecast,
)
from rf_forecast.engine.research.revenue_basis import OPERATIONS_LABELS, STATEMENT_LABELS, historical_basis_view
from rf_forecast.engine.research.target_comparison import guidance_disclosures, is_typed_target, target_band_position
from rf_forecast.engine.research.targets import current_management_communications
from typing import Any, cast


def _num(value: Any) -> str:
    if value is None:
        return "—"
    number = float(value)
    # FG-20 / FG-37: snap IEEE-754 floating-point subtraction dust (e.g.
    # 8.3266727e-15 or 3.6379788e-12 on $10B+ non-dyadic weights) to exact zero
    # while preserving genuine small coefficients (>= 1e-10).
    if abs(number) < 1e-10:
        number = 0.0
    # Preserve ordinary money-table formatting, but never erase a real
    # per-unit coefficient, ratio or small signed sensitivity as +/-0.00.
    if number != 0 and abs(number) < 0.005:
        return f"{number:.8g}"
    return f"{number:,.2f}"


def _pct(value: Any) -> str:
    if value is None:
        return "—"
    return f"{float(value) * 100:.1f}%"


def _param_num(value: Any, dimension: str | None = None) -> str:
    """Format a parameter value without truncating sub-1 ratios/rates (e.g. bps shocks)."""
    if value is None:
        return "—"
    number = float(value)
    if abs(number) < 1e-10:
        number = 0.0
    if (
        dimension in {"ratio", "revenue_per_activity", "revenue_per_unit"}
        and number != 0
        and abs(number) < 1.0
        and not math.isclose(number, round(number, 2), abs_tol=1e-9)
    ):
        return f"{number:.6g}"
    return _num(value)


def _driver_num(driver: str, value: Any, dimension: str | None = None) -> str:
    """Format a driver value without truncating real growth rates or fractional ratios."""
    if value is None:
        return "—"
    if driver == "growth_rate":
        return _pct(value)
    return _param_num(value, dimension)


def _target_attainment_label(values: dict[str, Any]) -> str:
    """Format scenario attainment, falling back to band position for range targets."""
    ratio = values.get("attainment_ratio")
    if ratio is not None:
        return _pct(ratio)
    if "target_low" in values and "target_high" in values:
        position = target_band_position(values)
        if position is not None:
            return position[0]
    return "—"


def _escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _result_history_years(result: dict[str, Any]) -> list[int]:
    """Ordered distinct years of the published historical sequence."""
    years: list[int] = []
    for record in result.get("historical_revenue", []):
        if isinstance(record, dict) and isinstance(record.get("year"), int):
            years.append(record["year"])
    return years


def _coverage_evidence_limit_lines(result: dict[str, Any]) -> list[str]:
    """RF-G09/G10：单年/跳年历史与来源覆盖缺口作为覆盖范围局限出现在报告中，
    只陈述事实与假设身份，不把外推写成已获披露。控制组（完整连续历史）不产出本段。"""
    coverage_gaps = result.get("coverage_gaps") or []
    history_years = _result_history_years(result)
    history_year_gaps = any(
        right - left != 1
        for left, right in zip(history_years, history_years[1:])
    )
    if not (coverage_gaps or len(history_years) == 1 or history_year_gaps):
        return []
    lines = ["", "### 覆盖范围与历史证据局限"]
    if len(history_years) == 1:
        lines.append(
            f"- 历史证据仅覆盖单一年份（FY{history_years[0]}）；"
            "没有可用的跨期同比基础，也未补造中间年份。"
        )
    elif history_year_gaps:
        lines.append(
            "- 历史观测年份不连续（"
            + ", ".join(f"FY{year}" for year in history_years)
            + "）；缺年期间没有补造值，跨期比较按实际年份间隔处理。"
        )
    for gap in coverage_gaps:
        lines.append(
            f"- 参数 {_escape(gap['parameter_id'])} 需要预测年 "
            f"FY{gap['forecast_year']}，但引用来源 {_escape(gap['source_id'])} "
            f"仅覆盖至 {_escape(gap['covers_until'])}；该年数值依赖超出"
            "已获披露范围的外推，属于假设而非已获披露。"
        )
    return lines


def _historical_basis_view_for_result(result: dict[str, Any]) -> dict[str, Any]:
    """W16: additive basis diagnostics computed by the shared owner.

    Reads only fields the engine already published (the verbatim historical
    records and the embedded input document); it adds no new result key and
    never promotes an undeclared basis to verified.
    """
    document = result.get("input_document") or {}
    return historical_basis_view(
        result.get("historical_revenue", []),
        base_year=result["base_year"],
        reported_total_revenue_parameter_id=document.get(
            "reported_total_revenue_parameter_id", "—"
        ),
        reported_total_value=result["base_revenue"],
        reconciliation_tolerance=document.get("reconciliation_tolerance", 1e-6),
    )


def _basis_comparability_lines(view: dict[str, Any]) -> list[str]:
    lines = ["", "### 口径可比性", ""]
    if not view["comparability"]:
        lines.append("- 仅一条历史观测，不存在跨年比较。")
        return lines
    for pair in view["comparability"]:
        growth = pair["year_over_year_growth"]
        growth_cell = "同比未定义" if growth is None else f"同比 {_pct(growth)}"
        if pair["year_over_year_reason"]:
            growth_cell = f"{growth_cell}（{pair['year_over_year_reason']}）"
        if pair["status"] == "comparable":
            lines.append(
                f"- FY{pair['left_year']}→FY{pair['right_year']}：同口径可比；{growth_cell}。"
            )
        elif pair["status"] == "not_comparable":
            lines.append(
                f"- FY{pair['left_year']}→FY{pair['right_year']}：不可比"
                f"（{_escape(pair['reason'])}）；观测值保留，不得当作可比增长；"
                f"{growth_cell}仅按数值列示。"
            )
        else:
            lines.append(
                f"- FY{pair['left_year']}→FY{pair['right_year']}：口径未声明或可比依据不足"
                f"（{_escape(pair['reason'])}）；沿用既有数值比较，不视为已核实口径；"
                f"{growth_cell}。"
            )
    return lines


def _base_adoption_lines(
    view: dict[str, Any], result: dict[str, Any]
) -> list[str]:
    adoption = view["base_adoption"]
    lines = ["", "### 基数采用", ""]
    if not adoption.get("adopted"):
        lines.append(f"- 基期年 {adoption['year']} 无采用观测：{adoption['reason']}。")
        return lines
    if adoption["basis_declared"]:
        basis_cell = (
            f"{OPERATIONS_LABELS.get(adoption['operations'], adoption['operations'])}"
            f"/"
            f"{STATEMENT_LABELS.get(adoption['statement_status'], adoption['statement_status'])}"
        )
    else:
        basis_cell = "未声明"
    conversion_cell = (
        "附DU5换算记录（见上表换算列）"
        if adoption["conversion_applied"]
        else "未附原始值换算记录"
    )
    match_cell = (
        "与报告总额参数一致"
        if adoption["matches_reported_total"]
        else "与报告总额参数不一致（超出容差）"
    )
    sources = ", ".join(adoption.get("source_ids", [])) or "—"
    lines.append(
        f"- 实际采用 FY{adoption['year']} 历史观测"
        f"（{_num(adoption['value'])} {_escape(result['currency'])} "
        f"{_escape(result['unit'])}，口径 {basis_cell}，来源 {_escape(sources)}）"
        f"作为预测基数锚点；{match_cell}"
        f"（参数 {_escape(adoption['reported_total_revenue_parameter_id'])} = "
        f"{_num(adoption['reported_total_value'])}，容差 "
        f"{adoption['reconciliation_tolerance']:g}，差值 {_num(adoption['difference'])}）；"
        f"{conversion_cell}。"
    )
    return lines


def _append_management_targets(
    lines: list[str], targets: list[dict[str, Any]], disclosures: dict[str, str | None],
) -> None:
    lines.extend(
        [
            "",
            "| 目标 | 强度 | 原始目标 | 来源期间 | 测量口径/模型期间 | 业务口径 | 处理 | 映射情景 | 模型兑现度 |",
            "|---|---|---:|---|---|---|---|---|---|",
        ]
    )
    for target in targets:
        attainment = (
            ", ".join(
                f"{scenario}:{_target_attainment_label(values)}"
                for scenario, values in target["scenario_comparison"].items()
            )
            or "—"
        )
        raw_value = target.get("raw_target_value")
        if raw_value is None and target.get("raw_target_value_low") is not None:
            raw_value = target["raw_target_value_low"]
        raw_cell = (
            _escape(target["raw_label"])
            if target.get("raw_label")
            else _num(raw_value)
        )
        if target.get("raw_target_value_high") is not None:
            raw_cell = f"{raw_cell}–{_num(target['raw_target_value_high'])}"
        target_id = target["target_id"]
        disclosure = (
            f"<br>指引原始披露 {_escape(disclosures[target_id] or '日期未知')}"
            if target_id in disclosures else ""
        )
        basis_cell = _escape(target.get("measurement_basis", "legacy_unspecified"))
        basis_tags = [
            tag for tag in (
                target.get("target_quarter"),
                target.get("currency_basis"),
                target.get("presentation_basis"),
            ) if tag
        ]
        if basis_tags:
            basis_cell = f"{basis_cell} [{_escape(', '.join(basis_tags))}]"
        basis_cell = (
            f"{basis_cell}: {_escape(', '.join(target.get('measurement_periods', [])) or '—')}"
        )
        lines.append(
            f"| {_escape(target['target_id'])} | {_escape(target['commitment_strength'])} | "
            f"{raw_cell} {_escape(target['raw_unit'])}{disclosure} | {_escape(target['target_period'])} | "
            f"{basis_cell} | "
            f"{_escape(target['perimeter_status'])}: {_escape(target['perimeter_notes'])} | {_escape(target['treatment'])} | "
            f"{_escape(', '.join(target['mapped_scenarios']) or '—')} | {_escape(attainment)} |"
        )
    for target in targets:
        if is_typed_target(target):
            if target["scope"]["type"] == "segment_group":
                lines.extend(["", f"- {_escape(target['target_id'])} scope: {_escape(target['scope']['name'])} = {_escape(', '.join(target['scope']['segment_names']))}; base and forecast use the same native members, excluding company adjustments."])
            dates = ", ".join(f"{sid}:{published}" for sid, published in target.get("source_publication_dates", {}).items())
            lines.extend(["", f"- {_escape(target['target_id'])} 原文：{_escape(target['statement'])}；来源日期：{_escape(dates)}。",
                          "", "| Scenario | Metric / period | Modeled / unit | Target / range | Base / period | Difference / distance to band | Status / reason |",
                          "|---|---|---:|---:|---|---|---|"])
            if not target["scenario_comparison"]:
                lines.append(f"- {_escape(target['treatment'])}: {_escape(target['rationale'])}; {_escape(target.get('comparison_reason') or 'comparison dependencies unavailable')}.")
            for scenario, row in target["scenario_comparison"].items():
                is_yoy = row["metric_kind"] == "year_over_year_growth"
                difference = row.get("difference_percentage_points", row.get("difference"))
                difference_unit = "percentage_points" if is_yoy else row["unit"]
                position = target_band_position(row)
                difference_display = f"{_num(difference)} {_escape(difference_unit)}"
                if position is not None:
                    relation, distance = position
                    if distance is not None and is_yoy:
                        distance *= 100
                    sign = "+" if distance is not None and distance > 0 else ""
                    difference_display = f"{relation} / {sign}{_num(distance)} {_escape(difference_unit)}"
                if is_yoy:
                    modeled_display = _pct(row["modeled_value"])
                    range_display = (
                        _pct(row["target_low"])
                        if row["target_low"] == row["target_high"]
                        else f"{_pct(row['target_low'])}–{_pct(row['target_high'])}"
                    )
                else:
                    modeled_display = f"{_num(row['modeled_value'])} {_escape(row['unit'])}"
                    range_display = f"{_num(row['target_low'])}–{_num(row['target_high'])}"
                status = f"{_escape(row['comparison_status'])} / {_escape(row.get('reason') or '—')}"
                lines.append(
                    f"| {_escape(scenario)} | {_escape(row['metric_kind'])} / {_escape(row['period'])} | "
                    f"{modeled_display} | "
                    f"{range_display} ({_escape(row['comparison'])}) | "
                    f"{_num(row.get('base_value'))} / {_escape(row.get('base_period') or '—')} | "
                    f"{difference_display} | {status} |"
                )
                derived = row.get("derived_revenue_benchmark")
                if derived is not None:
                    lines.append(f"- {_escape(scenario)} analyst_derived revenue benchmark: {_num(derived['value'])} {_escape(derived['unit'])}; difference {_num(derived['difference'])}. Formula: {_escape(derived['formula'])}.")
        if target["treatment"] == "independent_benchmark":
            lines.extend(["", f"- {_escape(target['target_id'])} 独立判断：{_escape(target['benchmark_rationale'])}；证据：{_escape(', '.join(target['benchmark_claim_ids']))}。"])
        if target.get("normalization_formula"):
            lines.extend(["", f"- {_escape(target['target_id'])} 年化运行率转换：{_escape(target['normalization_formula'])}；x0 为原始目标，其余输入依次为 {_escape(', '.join(target['normalization_parameter_ids']))}；比较收入 {_num(target['comparison_value'])}；{_escape(target['normalization_rationale'])}。"])


def _validated_draft_notice(result: dict[str, Any]) -> list[str]:
    is_draft = (
        (result.get("publication_receipt") or {}).get("formal_output_mode") == "draft"
        or "draft_limitations" in result
    )
    if not is_draft:
        validate_forecast_output(result)
        return []
    require(
        isinstance(result.get("input_document"), dict),
        "draft forecast requires embedded input_document",
    )
    notes = result.get("draft_limitations")
    validate_draft_forecast(result, result["input_document"])
    return [
        "", "预测草稿，仅供研究，未正式发布。", "",
        *(f"- {_escape(note)}" for note in cast("list[Any]", notes)),
    ]


def render_markdown(result: dict[str, Any]) -> str:
    draft_notice = _validated_draft_notice(result)
    years = list(map(str, result["forecast_years"]))
    lines: list[str] = [
        f"# {_escape(result['company_name'])}营收预测",
        *draft_notice,
        "",
        f"- 信息截止日：{result['as_of_date']}",
        f"- 财年截止日：{result['fiscal_year_end']}",
        f"- 币种与单位：{result['currency']} {result['unit']}",
        f"- 基期营收：{_num(result['base_revenue'])}",
        f"- 预测版本：{_escape(result.get('forecast_version', '—'))}",
        "",
        "## 核心营收结论",
        "",
        "| 情景 | 终值营收 | CAGR | 营收增量 |",
        "|---|---:|---:|---:|",
    ]
    for scenario in SCENARIOS:
        forecast = result["consolidated_forecast"][scenario]
        lines.append(
            f"| {scenario} | {_num(forecast['terminal_revenue'])} | {_pct(forecast['cagr'])} | {_num(forecast['incremental_revenue'])} |"
        )
    if result.get("probability_weighted_forecast") is not None:
        weighted = result["probability_weighted_forecast"]
        lines.extend(
            [
                "",
                "### 概率加权路径",
                "",
                f"- 概率：Low {_pct(result['scenario_probabilities']['low'])}；Base {_pct(result['scenario_probabilities']['base'])}；High {_pct(result['scenario_probabilities']['high'])}。",
                f"- 加权终值：{_num(weighted['terminal_revenue'])}；隐含CAGR：{_pct(weighted['expected_terminal_implied_cagr'])}。",
                f"- 校准理由：{_escape(weighted['probability_rationale'])}",
            ]
        )

    driver_analysis = result.get("growth_driver_analysis")
    if driver_analysis is not None:
        lines.extend(["", "## 未来收入主要驱动力", ""])
        if driver_analysis["status"] == "data_gap":
            lines.append(
                f"- 尚未形成可审计驱动树：{_escape(driver_analysis['rationale'])}"
            )
        elif driver_analysis["top_drivers"]:
            for driver in driver_analysis["top_drivers"]:
                lines.append(
                    f"{driver['rank']}. **{_escape(driver['title'])}** — {_escape(driver['thesis'])} "
                    f"（Base终年增量 {_num(driver['estimated_base_terminal_increment'])}；"
                    f"占正向驱动 {_pct(driver['share_of_positive_driver_increment'])}；"
                    f"证据 {_escape(driver['evidence_status'])}）"
                )
        else:
            lines.append("- Base情景未识别出正向终年营收增量；详见下方驱动树与逆风项。")
        if driver_analysis.get("headwinds"):
            lines.extend(["", "### 主要收入逆风", ""])
            for driver in driver_analysis["headwinds"]:
                lines.append(
                    f"- **{_escape(driver['title'])}** — {_escape(driver['thesis'])} "
                    f"（Base终年影响 {_num(driver['estimated_base_terminal_increment'])}）"
                )

    lines.extend(
        [
            "",
            "## 历史营收",
            "",
            "| 年度 | 营收 | 口径 | 换算 | 来源ID |",
            "|---:|---:|---|---|---|",
        ]
    )
    basis_view = _historical_basis_view_for_result(result)
    for record, row in zip(result["historical_revenue"], basis_view["records"]):
        basis_cell = "未声明"
        if row["declared"]:
            basis_cell = (
                f"{OPERATIONS_LABELS[row['operations']]}"
                f"/{STATEMENT_LABELS[row['statement_status']]}"
            )
        conversion_cell = "—"
        if row["conversion"] is not None:
            conversion_cell = _escape(row["conversion"]["conversion"])
        lines.append(
            f"| {record['year']} | {_num(record['value'])} | {basis_cell} | "
            f"{conversion_cell} | {_escape(', '.join(record['source_ids']))} |"
        )
    lines.extend(_basis_comparability_lines(basis_view))
    lines.extend(_base_adoption_lines(basis_view, result))

    coverage = result["research_coverage"]
    counts = coverage["counts"]
    lines.extend(
        [
            "",
            "## 九维研究覆盖",
            "",
            f"- 进入模型：{counts['modeled_driver']}；数据缺口：{counts['data_gap']}；当前不重要：{counts['immaterial']}。",
            "- 本表用于防止研究漏项，不直接给CAGR或置信度加分。",
            "",
            "| 维度 | 状态 | 结论 | 营收传导 | 参数ID | 来源ID | 理由 |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for record in coverage["dimensions"]:
        lines.append(
            f"| {_escape(record['dimension'])} | {_escape(record['status'])} | {_escape(record['conclusion'])} | "
            f"{_escape(record['revenue_mechanism'])} | {_escape(', '.join(record['parameter_ids']) or '—')} | "
            f"{_escape(', '.join(record['source_ids']) or '—')} | {_escape(record.get('rationale', '—'))} |"
        )

    if result.get("management_target_coverage") is not None:
        target_coverage = result["management_target_coverage"]
        target_counts = target_coverage["counts"]
        communications = current_management_communications(result)
        checked_count = sum(record["status"] == "checked" for record in communications)
        lines.extend(
            [
                "",
                "## 管理层沟通与营收目标覆盖",
                "",
                f"- 已检查官方沟通类别：{checked_count}/{len(MANAGEMENT_COMMUNICATION_CATEGORIES)}；重大/相关目标：{target_counts['targets_total']}；已进入情景：{target_counts['targets_modeled']}；独立基准比较：{target_counts.get('targets_independent_benchmarks', 0)}；未建模：{target_counts['targets_unmodeled']}。",
                "",
                "| 沟通类别 | 状态 | 结论 | 目标ID | 来源ID |",
                "|---|---|---|---|---|",
            ]
        )
        for record in communications:
            lines.append(
                f"| {_escape(record['category'])} | {_escape(record['status'])} | {_escape(record['conclusion'])} | "
                f"{_escape(', '.join(record['material_revenue_target_ids']) or '—')} | {_escape(', '.join(record['source_ids']) or '—')} |"
            )
        for record in communications:
            diagnostic = record.get("coverage_diagnostic")
            if diagnostic is not None:
                lines.extend(["", f"- {_escape(record['category'])} coverage: {_escape(diagnostic['status'])}; {_escape(diagnostic.get('start_date') or 'unknown')}–{_escape(diagnostic.get('end_date') or 'unknown')}; {_escape(diagnostic.get('reason') or 'complete')}."])
        if communications != target_coverage["communications"]:
            lines.extend(["", "- 此处采用按原始来源与实际区间重算的覆盖诊断。历史快照可查发布时状态。"])
        targets = target_coverage["targets"]
        disclosures, historical_ids = guidance_disclosures(result, targets)
        if disclosures:
            lines.extend(["", "市场一致预期未知。"])
        if historical_ids:
            lines.extend(["", "### 最新可比披露及其他目标"])
        current = [target for target in targets if target["target_id"] not in historical_ids]
        _append_management_targets(lines, current, disclosures)
        if historical_ids:
            lines.extend(["", "### 历史可比披露"])
            historical = [target for target in targets if target["target_id"] in historical_ids]
            historical.sort(
                key=lambda target: disclosures[target["target_id"]] or "", reverse=True)
            _append_management_targets(lines, historical, disclosures)

    lines.extend(
        [
            "",
            "## 年度情景路径",
            "",
            "| 年度 | Low | Base | High | Base同比 |",
            "|---:|---:|---:|---:|---:|",
        ]
    )
    for year in years:
        lines.append(
            f"| {year} | {_num(result['consolidated_forecast']['low']['annual_revenue'][year])} | "
            f"{_num(result['consolidated_forecast']['base']['annual_revenue'][year])} | "
            f"{_num(result['consolidated_forecast']['high']['annual_revenue'][year])} | "
            f"{_pct(result['consolidated_forecast']['base']['annual_growth'][year])} |"
        )

    lines.extend(
        [
            "",
            "## 三情景经营驱动",
            "",
            "| 分部 | 情景 | 驱动 | 年度 | 参数ID | 数值 |",
            "|---|---|---|---:|---|---:|",
        ]
    )
    parameter_by_id = {
        parameter["parameter_id"]: parameter
        for parameter in result.get("parameter_trace", [])
        if isinstance(parameter, dict) and isinstance(parameter.get("parameter_id"), str)
    }
    for segment in result["segments"]:
        for scenario in SCENARIOS:
            output = segment["scenarios"][scenario]
            for driver, values in output["driver_values"].items():
                ids = output["driver_parameter_ids"].get(driver, [])
                for index, year in enumerate(years):
                    parameter_id = ids[index] if index < len(ids) else "default"
                    dimension = parameter_by_id.get(parameter_id, {}).get("dimension")
                    lines.append(
                        f"| {_escape(segment['name'])} | {scenario} | {_escape(driver)} | {year} | {_escape(parameter_id)} | {_driver_num(driver, values[year], dimension)} |"
                    )

    lines.extend(
        [
            "",
            "## 分部驱动与收入确认",
            "",
            "| 分部 | 模型 | 基期营收 | 确认时点 | 触发条件 | 列报 |",
            "|---|---|---:|---|---|---|",
        ]
    )
    for segment in result["segments"]:
        recognition = segment["recognition"]
        model = segment["scenarios"]["base"]["model"]
        lines.append(
            f"| {_escape(segment['name'])} | {_escape(model)} | {_num(segment['base_revenue'])} | "
            f"{_escape(recognition['timing'])} | {_escape(recognition['trigger'])} | {_escape(recognition['presentation'])} |"
        )

    lines.extend(
        ["", "## Base情景增量归因", "", "| 项目 | 终值营收增量 |", "|---|---:|"]
    )
    contribution = result["consolidated_forecast"]["base"]["incremental_contribution"]
    for item in contribution["segments"]:
        lines.append(
            f"| {_escape(item['name'])} | {_num(item['terminal_incremental_revenue'])} |"
        )
    lines.append(f"| 公司级调整 | {_num(contribution['adjustments'])} |")
    lines.append(f"| 合计 | {_num(contribution['total'])} |")

    if driver_analysis is not None:
        lines.extend(["", "## 收入增长驱动树", ""])
        if driver_analysis["status"] == "data_gap":
            lines.append(f"- 数据缺口：{_escape(driver_analysis['rationale'])}")
        else:
            for driver in driver_analysis["drivers"]:
                lines.extend(
                    [
                        f"### {_escape(driver['title'])}",
                        "",
                        f"- 结论：{_escape(driver['thesis'])}",
                        f"- 因果链：{_escape(' → '.join(driver['causal_chain']))}",
                        f"- Base终年增量：{_num(driver['estimated_base_terminal_increment'])}；正向增量占比：{_pct(driver['share_of_positive_driver_increment'])}",
                        f"- 归因分部：{_escape(', '.join(item['segment_name'] + '=' + _pct(item['weight']) for item in driver['segment_attribution']))}",
                        f"- 模型参数：{_escape(', '.join(driver['parameter_ids']))}",
                        f"- 持续性：{_escape(driver['persistence'])}；{_escape(driver['persistence_rationale'])}",
                        f"- 领先指标：{_escape('；'.join(driver['leading_indicators']))}",
                        f"- 可证伪条件：{_escape('；'.join(driver['falsifiers']))}",
                        f"- 反证检索：{_escape(driver['counterevidence_status'])}；{_escape(driver['counterevidence_rationale'])}",
                        f"- 证据状态：{_escape(driver['evidence_status'])}",
                        "- 支撑证据：",
                    ]
                )
                for node in driver["evidence_nodes"]:
                    lines.append(
                        f"  - [{_escape(node['evidence_type'])}/{_escape(node['inference_distance'])}] "
                        f"{_escape(node['conclusion'])}（Claim: {_escape(', '.join(node['claim_ids']))}；"
                        f"来源: {_escape(', '.join(node['source_ids']))}）"
                    )
                lines.append("")
            reconciliation = driver_analysis["reconciliation"]
            lines.extend(
                [
                    "### 驱动归因对账",
                    "",
                    f"- 驱动归因的分部增量：{_num(reconciliation['driver_attributed_segment_increment'])}",
                    f"- 分部增量合计：{_num(reconciliation['segment_increment_total'])}",
                    f"- 未归入经营驱动排名的公司级调整：{_num(reconciliation['unattributed_company_adjustments'])}",
                    f"- 与公司总增量差额：{_num(reconciliation['difference'])}",
                ]
            )

    param_dimensions = {
        parameter["parameter_id"]: parameter.get("dimension")
        for parameter in result.get("parameter_trace", [])
        if isinstance(parameter, dict) and "parameter_id" in parameter
    }
    lines.extend(["", "## 敏感性", ""])
    if result["sensitivities"]:
        lines.extend(
            [
                "| 参数 | 冲击类型 | 请求值(下/上) | 有效值(下/上) | 截断 | 下行终值 | 基准终值 | 上行终值 | 最大相对影响 |",
                "|---|---|---|---|---|---:|---:|---:|---:|",
            ]
        )
        for item in result["sensitivities"]:
            dim = param_dimensions.get(item["parameter_id"])
            lines.append(
                f"| {_escape(item['parameter_id'])} | {_escape(item['shock_type'])} | {_param_num(item['requested_values']['down'], dim)}/{_param_num(item['requested_values']['up'], dim)} | "
                f"{_param_num(item['effective_values']['down'], dim)}/{_param_num(item['effective_values']['up'], dim)} | {_escape(item['clamped'])} | {_num(item['down_terminal_revenue'])} | "
                f"{_num(item['baseline_terminal_revenue'])} | {_num(item['up_terminal_revenue'])} | {_pct(item['max_relative_terminal_impact'])} |"
            )
    else:
        lines.append("未配置确定性敏感性测试。")

    confidence = result["confidence"]
    lines.extend(
        [
            "",
            "## 预测置信度",
            "",
            f"- 等级：{confidence['rating']}",
            f"- 分数：{confidence['score']:.1f}/100",
            f"- 驱动证据覆盖率：{_pct(confidence['driver_evidence_coverage'])}",
            "",
            "| 组成 | 得分 |",
            "|---|---:|",
        ]
    )
    for name, score in confidence["components"].items():
        lines.append(f"| {_escape(name)} | {score:.1f} |")
    adequacy = confidence.get("research_adequacy")
    if adequacy is not None:
        lines.extend(["", "### 经营内容与证据充分性", "",
                      "旧置信度总分衡量证据与流程；方向和量级按以下独立诊断披露。",
                      f"- Documentary presence: {adequacy['documentary_presence']['checked_claim_count']} checked claims",
                      f"- Mechanism direction: {', '.join(adequacy['mechanism_adequacy']['supported_parameter_ids']) or 'unknown'}",
                      f"- 量级支持: {adequacy['magnitude_adequacy']['status']}", "",
                      "| 内容 | 主题 | 处理 | 包含于 | 收入确认与缺口 |", "|---|---|---|---|---|"])
        for item in adequacy["inventory"]:
            lines.append(f"| {_escape(item['item_id'])} | {_escape(item['topic'])} | {_escape(item['disposition'])} | {_escape(item['included_in'])} | {_escape(item['recognition_note'])}; {_escape(item['rationale'])} |")
        for calibration in adequacy["calibrations"]:
            lines.extend(["", f"- 校准 {_escape(calibration['calibration_id'])}: {_escape(calibration['adequacy_status'])}; {_escape(calibration['scope'])}, {_escape(calibration['observed_period'])}; observed_range={_escape(calibration['observed_range'])}; formula={_escape(calibration['conversion_formula'])}"])
            for scenario, row in calibration["scenario_conversion"].items():
                lines.append(f"  - {scenario}: {_escape(row['input_parameter_ids'])} → {_escape(row['output_parameter_id'])} = {_num(row['formula_value'])} {_escape(row['output_unit'])}; native={_num(row['native_value'])}")
            lines.append(f"  - 限制: {_escape(calibration['reasons'] + calibration['limitations'])}")
        lines.extend(f"- {_escape(item)}" for item in adequacy["limitations"])
    lines.extend(["", "### 质量硬门", ""])
    lines.extend(
        [
            f"- {_escape(name)}：{'通过' if passed else '失败'}"
            for name, passed in confidence["quality_gates"].items()
        ]
    )

    if result.get("theme_analysis") is not None:
        lines.extend(
            [
                "",
                "## 主题反事实",
                "",
                "| 情景 | 主题终值 | 反事实终值 | 主题增量 | 占公司终值 |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for scenario in SCENARIOS:
            item = result["theme_analysis"]["scenarios"][scenario]
            lines.append(
                f"| {scenario} | {_num(item['theme_terminal_revenue'])} | {_num(item['counterfactual_terminal_revenue'])} | {_num(item['theme_incremental_revenue'])} | {_pct(item['theme_share_of_company_terminal'])} |"
            )

    lines.extend(["", "## 反证指标与数据缺口", ""])
    indicators = result.get("disconfirming_indicators", [])
    gaps = result.get("data_gaps", [])
    lines.append("### 全局反证指标（独立于分部驱动条件）")
    has_driver_falsifiers = any(
        driver.get("falsifiers")
        for driver in (driver_analysis or {}).get("drivers", [])
    )
    if indicators:
        lines.extend(f"- {_escape(item)}" for item in indicators)
    elif has_driver_falsifiers:
        lines.append(
            "- 未单独提供；分部驱动可证伪条件见“收入增长驱动树”。"
        )
    else:
        lines.append("- 未单独提供。")
    lines.extend(["", "### 数据缺口"])
    lines.extend([f"- {_escape(item)}" for item in gaps] or ["- 未记录数据缺口。"])
    lines.extend(_coverage_evidence_limit_lines(result))

    lines.extend(
        [
            "",
            "## 参数—证据claim映射",
            "",
            "| 参数ID | 身份 | 数值 | 单位 | 期间 | 维度 | Claim ID | 来源ID | 支持类型 | 定位 | 短摘录 |",
            "|---|---|---:|---|---|---|---|---|---|---|---|",
        ]
    )
    claims = {claim["claim_id"]: claim for claim in result["evidence_claims"]}
    unverified = set((result.get("workflow_compliance_receipt") or {}).get("unverified_claim_ids", []))
    for parameter in result["parameter_trace"]:
        claim_ids = parameter.get("claim_ids", [])
        displayed_period = parameter["period"]
        if parameter.get("time_basis") == "period_flow":
            displayed_period = (
                f"{displayed_period} / period_flow "
                f"{parameter['period_start']}..{parameter['period_end']}"
            )
        pval = _param_num(parameter["value"], parameter.get("dimension"))
        if not claim_ids:
            lines.append(
                f"| {_escape(parameter['parameter_id'])} | {_escape(parameter['kind'])} | {pval} | {_escape(parameter['unit'])} | {_escape(displayed_period)} | {_escape(parameter['dimension'])} | — | — | — | — | — |"
            )
        for claim_id in claim_ids:
            claim = claims[claim_id]
            displayed_claim = claim_id + "（草稿未验原件）" if claim_id in unverified else claim_id
            lines.append(
                f"| {_escape(parameter['parameter_id'])} | {_escape(parameter['kind'])} | {pval} | {_escape(parameter['unit'])} | {_escape(displayed_period)} | {_escape(parameter['dimension'])} | {_escape(displayed_claim)} | {_escape(claim['source_id'])} | {_escape(claim['support_type'])} | {_escape(claim['locator'])} | {_escape(claim['excerpt'])} |"
            )

    adopted = [c for c in result["evidence_claims"] if "narrative_summary_use" in c]
    if adopted:
        lines.extend(["", "## 资料摘要的实际采用", ""])
        for claim in adopted:
            proof = claim["narrative_summary_use"]
            entry, summary = proof["entry"], proof["summary_claim"]
            lines.extend([
                f"### {_escape(entry['parameter_id'])} / {_escape(summary['claim_id'])}", "",
                f"- Artifact SHA：`{proof['narrative_ref']['artifact_sha256']}`",
                f"- 原文 SHA：`{proof['source_ref']['content_sha256']}`",
                f"- 来源质量：{_escape(proof['quality_status'])}；摘要语义：{_escape(proof['semantic_status'] or 'not_evaluated')}。资料引用不表示投资结论通过。",
                f"- 采用理由（分析者）：{_escape(entry['research_reason'])}",
                f"- 实际公式依赖：{_escape(entry['formula_refs'])}", "",
                "摘要内容（保留原不确定性；事实短摘录仅为定位锚）：", "",
                "> " + _escape(summary['text']), "",
                "| 分区 | Span ID | 原文定位 | 原文 |", "|---|---|---|---|",
            ])
            support = set(entry["support_evidence_ids"])
            for span in proof["evidence_spans"]:
                role = "事实支持" if span["span_id"] in support else "上下文"
                lines.append(f"| {role} | {_escape(span['span_id'])} | {_escape(span['locator'])} | {_escape(span['raw_text'])} |")

    lines.extend(
        [
            "",
            "## 参数来源",
            "",
            "| ID | 等级 | 类型 | 发布方 | 日期 | 定位 | 标题 |",
            "|---|---:|---|---|---|---|---|",
        ]
    )
    for source in result["sources"]:
        source_label = _escape(source["source_id"])
        if source["url"] is not None:
            source_label = f"[{source_label}]({_escape(source['url'])})"
        published_label = "未知" if source["published_date"] is None else _escape(source["published_date"])
        lines.append(
            f"| {source_label} | {_escape(source.get('source_rank', '—'))} | "
            f"{_escape(source['source_type'])} | {_escape(source['publisher'])} | {published_label} | "
            f"{_escape(source['page_or_section'])} | {_escape(source['title'])} |"
        )
    lines.append("")
    return "\n".join(lines)
