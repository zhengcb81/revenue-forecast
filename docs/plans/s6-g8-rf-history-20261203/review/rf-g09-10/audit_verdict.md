# 独立审计结论 · RF-G09/G10（2026-12-03）

独立 agent（非实施会话）在 `C:/Temp/s6a/g8-rf-hist`（HEAD 01a710d0 + 工作树改动）执行三项审查。
审计脚本与产物在 `C:/Temp/s6a/audit_tmp/`，未改动仓内任何文件。

## 1. 复算 — PASS

- control：`result_sha256` 与预期逐字一致（1c0c0dcb…33b0e19）；
  base_2026=165.00000000000003、cagr=0.10000000000000009、2027=181.50000000000003；
  三个新键全部缺省；`data_gaps == []`；报告无「覆盖范围与历史证据局限」段。
- 单年 [2025]：发布成功（formal），`single_year_history=true`，摘要
  `2c7a27db4f761276dccd6c9c8c75968f0a4e735858a1a1b25fc12e915ce55ed4`；
  预测数字与 control 逐字一致（含全分部情景快照逐字节相等——无内插）。
- 跳年 [2022,2024,2025]：发布成功，`non_consecutive_historical_years=true`，
  摘要 `84048a0dbb7d8f9f11740ed06ef5cfa0390a8784ed1cc2a67144f624406b42eb`，数字与 control 一致。
- covers_until=FY2025：发布成功，`coverage_gaps` 13 行、每行仅
  `parameter_id/forecast_year/source_id/covers_until` 四键；首行恰为
  `a_growth_2026_base / 2026 / filing / FY2025`（含 0_/1_ 两分部 2026/2027 行）；
  摘要 `345d198da67fdec31268b055565251922de26cea53918d26ed35d8c34c6b1c1f`，数字与 control 一致。
- `validate_document` fast 与 Collector 双路径返回一致的 13 行缺口与历史摘要；
  Collector 路径仅对真实违规抛 MultiValidationError。

## 2. 前视审查 — PASS

- 缺口行只含四元元数据，无任何数值/内插；
- 报告表述为「该年数值依赖超出已获披露范围的外推，属于假设而非已获披露」
  及「未补造中间年份」；报告年份重算自 `result["historical_revenue"]`（envelope 已核等于绑定输入）；
- 置信度局限由 `data["historical_revenue"]` + validated 索引重算，非 stored 回显；
  `result["coverage_gaps"]` 被 `forecast_output_confidence.py:131-140` 严格等值复验。
- 无放行副作用：负例（基准不匹配、重复年、年>base_year、claim 值不符、乱序、
  空 history）全部照旧拒绝。改动仅删除两条放宽 require 与两处缺口硬拒。

审计备注（非本次引入）：`validate_confidence_recomputation` 本就不比对 limitations 列表；
legacy 只读路径遇假设性旧缺口工件会新报 stored-gaps 差异——实际不可达（旧门禁下不可能发布含缺口工件）；
pre_revenue 且恰好一条历史记录现在会带 `single_year_history=true`（预期语义，键存在性消费者须知）。

## 3. 全链入口 — PASS

五个 `validate_document` 调用方（cli/revenue_forecast.py:66、jobs/rf_job_request.py:96、
engine/forecast/segments.py:530、engine/revenue_core.py:156、cli/research_support_diagnostics.py:51）
均容忍新返回键；`MultiValidationError` 是 `ForecastInputError` 子类，原 except 链不变；
entrypoints/ 无直接使用；全仓无对已删错误文案的陈旧依赖（仅有意复用诊断文案）。

## 审计自跑测试

lane 4 件 + 置信度/金锁/买方精度 4 件 + 语义/引用/登记 3 件：156 passed, 1 skipped（审计环境）。

**总判定：三项全部 PASS。放宽是诚实的：缺口与历史局限以结构化、可复验的诊断出现；
没有任何预测/假设值写进披露形字段；其余全部门禁保持强制。**
