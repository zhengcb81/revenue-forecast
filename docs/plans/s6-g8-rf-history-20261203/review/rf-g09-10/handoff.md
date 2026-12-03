# Handoff · RF-G09/G10 → ROOT（2026-12-03）

## 交付坐标

- 分支 `codex/s6-g8-rf-hist`，基线 `main@01a710d0`，候选 `50c56863220d586dc238f78d630a06de432fac3d`，收据 `6d9bb865`（+ 本文件所在提交）。
- 台账：`company-wiki/docs/plans/ecosystem-quality-audit-2026-11-27/p3-runtime-gate-relaxation.md:160-161`（RF-G09 RELAX、RF-G10 RELAX）。
- 工作目录 `C:/Temp/s6a/g8-rf-hist`；仓内 PWF 包 `C:/Temp/s6a/g8-rf-hist/.planning/s6-g8-rf-history-20261203/`（task_plan/findings/progress + red_probe.py，未入库，随工区保留）。

## 一次性读完的 8 份收据

| 文件（同目录） | 内容 |
| --- | --- |
| `evidence_summary.json` | 双门禁台账映射、不变式清单、四场景 digest、CI 门直跑结果 |
| `green_run_receipt.json` | RED→GREEN 全表（digest/flag/局限文案/CLI exit/工程检查） |
| `red_run_receipt.json` | 基线硬拒位置（document.py:198/266/1174）与控制组基线数字 |
| `audit_verdict.md` | 独立 agent 三项 PASS（复算/前视/入口） |

## ROOT 需要知道的四件事

1. **控制组逐字不变**：完整历史输入的 `result_sha256 = 1c0c0dcb…33b0e19` 与基线一致，
   投影键（`coverage_gaps`/`single_year_history`/`non_consecutive_historical_years`）
   仅在发现存在时出现 → 已发布的在途工件与下游 invest-* 消费者不受影响。
2. **CI 门 900s 超时是本机现象**：`pre_push_gate --ci` 的 executed 阶段两次被门自身
   900s 上限强杀（本机与他仓会话并存负载；直跑同命令 860s/14:20）。
   第 4 次尝试（负载回落）executed 阶段**完整完成**：796s < 900s，executed.json 落盘，
   **4156 passed / 2 failed**——两失败均为 test_source_failure_observations 并行序 flaky
   （隔离复跑 28/28 通过），门 exit 1 仅由该 flaky 家族造成，lane 因果失败 0。
   命令全文见 `evidence_summary.json` 的 `ci_gate`。**Windows/Linux GitHub CI 已对 PR #11 复核：
   verify (windows-latest) 与 verify (ubuntu-latest) 均 success**（含 lane 控制组 digest 在 Linux 平台通过）。
3. **环境预存失败与本卡无关**：ca301 ×3（sibling `C:/Temp/s6a/filing-fetch` 已不存在）、
   narrative e2e ×11 errors（sibling company-wiki 夹具缺失）、zr907 ×2（CHANGELOG 2026-10-11
   Unreleased 条目 + repo-vs-install 同步漂移）——组合验收与安装同步归 ROOT/install owner。
4. **独审范围声明**：独立 agent 审计在 ratchet 重构**之前**的代码上执行三项 PASS；
   对最终提交 `6d9bb865` 的独立复核已由同一 agent 补做——**再验 PASS**：
   四场景 digest 与前次逐字一致（1c0c0dcb / 2c7a27db / 84048a0d / 345d198d），
   重构 diff 为纯助手抽取（同文案/同条件/同顺序，无 stored-echo），
   控制组仍无新键、无局限文案、报告无新段；
   allowlist 仅新增控制组 digest 一条（violations=16, new=0）；
   HEAD 五套件 69 passed 1 skipped。

## 交给 ROOT 的报告片段（可直接引用）

> RF-G09/G10 已按台账放宽：单年 `[2025]`、跳年 `[2022,2024,2025]` 历史与 `covers_until`
> 早于预测年的来源引用不再硬拒；改为 `result["coverage_gaps"]`（每行仅
> parameter_id/forecast_year/source_id/covers_until）、`single_year_history`/
> `non_consecutive_historical_years`、置信度局限与报告「覆盖范围与历史证据局限」段
> （外推标注为假设而非已获披露）。完整历史控制组 digest 逐字不变（1c0c0dcb…），
> 三场景预测数字与控制组一致（无补造中间值、无跨跳年年化）。独审三项 PASS；
> 门内直跑策略套件 4154/4158，lane 因果失败 0。候选 `50c56863`，PR 至 main。

## 剩余范围（仍归原 owner）

- 重复冲突观测、不可解释单位冲突、实际发布晚于既定信息日：原 owner 处理（本卡未触碰，负例照旧拒绝）。
- RF-G11 发行人/发布日期所属逻辑：未触碰。
- install 同步与版本纪律（zr907 两项）：install/版本 owner。
- 跨仓组合验收（ca301/narrative sibling 依赖）：ROOT。
