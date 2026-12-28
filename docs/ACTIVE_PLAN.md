# revenue-forecast 架构瘦身与精研主线计划

> 归档基线 Tag：`archive/pre-simplification-2026-12-28`（commit `30546570`）
> 当前状态见根目录 [STATUS.md](../STATUS.md)；**85 家公司精研执行队列** 见根目录 [PLANNING_STATUS.md](../PLANNING_STATUS.md)。

## 一、架构瘦身与去过度门禁（Wave 0–1，已完成）

### 目标与原则
1. **100% 保留业务内核与对外契约**：财务恒等式与分部加总、`as_of_date` PIT 反未来函数、不可变快照 SHA-256 验真、32 向量脱敏 + R01..R05 日志轮转 + B-04 无弹窗隔离、`rf_forecast.public_read.ReportCatalogClient` 与全部 CLI 入口（`rf_job_cli`、`report_catalog`、`revenue_forecast`、`source_preparation`、`rf_job_feedback`）保持 100% 向后兼容。
2. **清除历史堆叠噪音与一次性治理门禁**：遵循 R7 与三文件 PWF 规范，将 `tools/anti_trick_gate_spec/` 缩减迁移为 `tests/support/` 纯测试辅助，清理 ~855 MB 历史归档与一次性审查脚本，保留全部真实业务功能与测试夹具。
3. **零环依赖**：消除 `scripts/` 中全部静态/运行时模块循环依赖（Tarjan SCC = 0）。

### 分波实施内容
- **基线归档**：在 `30546570` 创建并推送注解标签 `archive/pre-simplification-2026-12-28`。
- **Wave 0（历史噪音清理 + 迁移 `anti_trick_gate_spec` + 建立三文件 PWF）**：
  - 将 `compliance_redaction.py`、`compliance_rollover.py`、`fixtures.py`（补齐 Win32 进程创建时间 PID 复用过滤）迁入 `tests/support/`，更新全部引用测试并删除 `tools/anti_trick_gate_spec/`。
  - 将冻结 W09 核心 11 文件压缩归档至 `tests/fixtures/w09_package.tar.gz`（~690 KB，取代 23.95 MB `delivery/`）、W14 回放收据迁入 `tests/fixtures/w14_chain/replay-receipts.json`，确保目录/别名/血缘测试完全离线隔离通过。
  - 清理已跟踪历史目录与冗余产物：`.planning/`（47,429 文件 / 811.19 MB）、`delivery/`（649 文件 / 23.95 MB）、`assurance/`（1,399 文件 / 12.47 MB；`assurance/runs/` 纳入 `.gitignore` 以保留宿主机定时任务运行态）、`audit_review/`（226 文件 / 7.03 MB）、`review_audit/`、`docs/plans/`、`docs/handoffs/`、`docs/implementation/`、`docs/proposals/`、`docs/templates/` 及根目录历史 PWF/审计文件。未跟踪用户资料（`output/`、`.mimosa/`、历史未跟踪目录）原封不动保留。
  - 清理 `tools/` 中一次性治理脚本（`final_ratchet.py`、`verify_plan_claims.py`、`audit_baseline.py`、`audit_dashboard.py`、`drift_patrol.py`、`mutation_patrol.py`、`ex05_chain_replay.py`、`release_checklist.py`、`release_gate.py`、`release_readiness.py`、`run_coverage_gates.py`、`scenario_runner.py`、`ci_checkout_siblings.py`、`verify_installed_wheel.py`、`tools/legacy/`、`tools/host_signer/`）及对应历史治理自测；完整保留 `pre_push_gate.py`、`check_unique_test_symbols.py`、`rf_owner_runtime.py`、`slo_probe.py`、`sync_installations.py`、`cwp_catalog_status.py`、`host_assumption_guard.py`、模型泛化矩阵与现役调度工具。
  - 同步更新 `.github/workflows/quality.yml`（`f6b5d05a` 移除 `sparse-checkout` 并全量钉扎依赖版本）与 `.github/scripts/ci_scope.py`，清理 `mypy.ini` 退役路径与 `.codegraph/` 追踪残留。
  - 建立三文件 PWF（`AGENTS.md`、`STATUS.md`、`docs/ACTIVE_PLAN.md`），同时完整保留 `PLANNING_STATUS.md` 中的 85 家公司精研队列。
- **Wave 1（零环依赖与生产代码核查）**：
  - 在 `rf_forecast.catalog.report_catalog_common` 抽出 `W09ImportCatalog` Protocol，打破 `migrations.w09_import` ↔ `rf_forecast.catalog.report_catalog` 的 2 文件 Tarjan 循环依赖（`scripts/` Tarjan SCC 降至 **0**）。
  - 核查 `scripts/` 全部模块，确认其余 192 个文件均为现役领域与入口代码，核心预测/目录/血缘/对比/快照/`public_read` 完整保留。

## 二、当前业务主线：2026-12-28 85 家公司 Revenue-Forecast 逐家精研队列

- **权威队列入口**：[PLANNING_STATUS.md](../PLANNING_STATUS.md)（P0 31 家 [首批 11 家已建档可直跑 RF] / P1 33 家 / P2 12 家 / P3 9 家 [6 家已完成一手财报裁决]，当前建模进度 `0 / 85`）。
- **执行节奏**：按 `P0 -> P1 -> P2 -> P3` 顺序逐家补齐官方财报/业绩会原件（经由 `filing-fetch` / `company-wiki`），运行 `revenue-forecast` 产出可审计分部收入模型与不可变快照，完成后在 `PLANNING_STATUS.md` 勾选并记录快照与核心结论。
