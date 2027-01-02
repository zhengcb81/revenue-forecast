# revenue-forecast 当前状态（PWF）

> 最后更新：2027-01-02
> 归档基线 Tag：`archive/pre-simplification-2026-12-28`（commit `30546570`）
> 本文件与 `AGENTS.md`、`docs/ACTIVE_PLAN.md` 共同构成最小三文件 PWF；**2026-12-28 85 家最优与次优标的逐家精研队列**完整保留于根目录 [PLANNING_STATUS.md](PLANNING_STATUS.md)。

## 1. 架构瘦身与去过度门禁结果（Wave 0–1）

- **审查基线（`30546570`）**：全仓追踪 **`51,034` 文件 / `867.50 MB`**；`tools/` `75` 文件（`0.83 MB`，含 `anti_trick_gate_spec/`）；生产代码 `scripts/` `192` 文件 `43,606` LOC；Tarjan 静态/运行时环依赖 **`1`**（`migrations.w09_import` ↔ `rf_forecast.catalog.report_catalog`）。
- **瘦身后结果（2026-12-28）**：全仓追踪 **`619` 文件（`-98.8%`）/ `7.24 MB`（`-99.2%`，净减 `-860.26 MB`）**；`tools/` `41` 文件（`0.46 MB`）；生产代码 `scripts/` `192` 文件 `43,620` LOC（全为现役领域与入口代码，含新增 `W09ImportCatalog` Protocol 与 2 项 PIT `availability_evidence` 防护）；Tarjan 全部导入环依赖 **`0`**。
- **CI 与卫生收口（2026-12-28）**：`f6b5d05a` 移除 `quality.yml` 中的 `sparse-checkout` 以适配全量运行；本次进一步钉扎 `quality.yml` 全部测试依赖版本、清理 `mypy.ini` 退役路径与 `.codegraph/` 追踪残留，并裁剪 `PLANNING_STATUS.md` 过时历史区（保留于归档 Tag `archive/pre-simplification-2026-12-28`）。

| Wave | 内容 | 状态 |
|---|---|---|
| 基线归档 | 创建并推送注解标签 `archive/pre-simplification-2026-12-28`（`30546570`） | 已完成 |
| Wave 0 | 迁移 `anti_trick_gate_spec` 核心 3 模块至 `tests/support/`（补齐 Win32 创建时间 PID 复用过滤）；将冻结 W09 11 文件打包至 `tests/fixtures/w09_package.tar.gz`（690 KB）；清理 `.planning/`、`delivery/`、`assurance/`、`audit_review/`、`review_audit/`、`docs/plans|handoffs|implementation|proposals|templates/` 及 15 个死治理工具/27 个死历史治理自测；同步更新 `.github/workflows/quality.yml`、`.gitignore` 与三文件 PWF | 已完成 |
| Wave 1 | 通过 `report_catalog_common.W09ImportCatalog` Protocol 打破 `migrations.w09_import` ↔ `rf_forecast.catalog.report_catalog` 循环依赖（Tarjan SCC → `0`）；核查 `scripts/` 生产模块并恢复 `availability_evidence` 两条 PIT 边界防护 | 已完成 |

### 全量离线 CI 验收快照（2026-12-28）
- `python tools/pre_push_gate.py --ci --workers 4`：
  - `ruff check scripts tests tools e2e`：**All checks passed!**
  - `mypy scripts tools e2e`：**Success: no issues found in 231 source files**
  - `pytest` 全量离线套件（含 32 向量脱敏、R01..R05 日志轮转、B-04 Windows 无弹窗隔离）：**`4,272 passed, 738 subtests passed, 0 failed`**
- Tarjan 全部导入（含 `TYPE_CHECKING` 与延迟导入）SCC 环数：**`0`**
- `python .github/scripts/test_policy.py`：**4/4 OK**；`python tools/check_unique_test_symbols.py`：**234 test files, 0 duplicates**
- 未跟踪用户资料与保留目录（`output/`、`.mimosa/`、未跟踪 `.planning/*` 与 `delivery/dashboard-*`、`PLANNING_STATUS.md` 85 家队列）均 **100% 原样保留**。

## 2. 不可妥协的四条底线

1. **财务恒等式与分部加总**：分部确认收入、抵消项、合并口径、跨币种/量纲换算严格数学闭环。
2. **`as_of_date` PIT 反未来函数**：截止日后事件/公告及单源 `availability_evidence` 越界复用均拒绝。
3. **不可变快照与 SHA-256 验真**：输入/输出/快照/目录登记全链路 SHA-256 绑定。
4. **零凭据泄漏与无弹窗隔离**：32 向量脱敏 + R01..R05 轮转耐久性 + B-04 Windows 无弹窗隔离全绿。

## 3. 保留的对外接口与下游兼容

- **`rf_forecast.public_read.ReportCatalogClient`**：供 `investment-dashboard` `inproc` 只读消费，100% 向后兼容。
- **Console / CLI 入口**：`rf-forecast`、`rf-prepare`、`rf-job`、`rf-catalog`、`rf-feedback` 及 `scripts/` 下全部原生 CLI（`revenue_forecast.py`、`revenue_backtest.py`、`report_catalog_cli.py`、`rf_job_cli.py`、`source_preparation.py`、`narrative_source_preparation.py`、`financial_statement_source.py` 等）。
- **现役运维与安装工具**：`tools/pre_push_gate.py`、`tools/sync_installations.py`、`tools/slo_probe.py`、`tools/check_unique_test_symbols.py`、`tools/rf_owner_runtime.py`、`tools/cwp_catalog_status.py`、`tools/host_assumption_guard.py`、`tools/model_generalization_matrix/` 及日/周/月只读调度脚本（运行输出写入 `.gitignore` 覆盖的 `assurance/runs/`）。

## 4. 当前业务主线：2026-12-28 85 家公司逐家精研队列

- 完整 85 家标的（最优 48 + 次优 37：P0 31 / P1 33 / P2 12 / P3 9，当前建模进度 **`85 / 85` 已于 2027-01-02 全量完成并通过独立验收**，Dashboard `/forecasts` 自动发现 90 份可审计报告）及逐家状态与核心结论见根目录 [PLANNING_STATUS.md](PLANNING_STATUS.md)。
