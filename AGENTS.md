# Revenue Forecast（公司分部收入预测引擎）— Schema（维护规范）

> 本文件定义维护 `revenue-forecast` 的行为规范与职责边界，与 `STATUS.md`、`docs/ACTIVE_PLAN.md` 共同构成最小三文件 PWF。
> 当前 **2026-12-28 IQS v4.2.0 85 家最优与次优标的逐家精研主线队列** 保留在根目录 [PLANNING_STATUS.md](PLANNING_STATUS.md)（由 `StockWiki/task_plan.md` 与 `invest-quick-scan/STATUS.md` 跨仓引用）。

## 职责边界（最高优先级）

`revenue-forecast` 是独立可用、同时服务 `StockWiki` / `investment-dashboard` / `invest-*` / `revenue-forecast-audit` 的**公司分部收入预测引擎与不可变报告目录**，负责：

- 基于官方财报、公告、电话会及可验证外部证据构建分部级可审计收入预测模型（Low / Base / High 情景、因果驱动树、确认时点桥、管理层目标对比、敏感性与历史回测）；
- 严格执行 `as_of_date` PIT（Point-in-Time）反未来函数防泄漏与财务恒等式/分部加总校验；
- 产出不可变快照（SHA-256 绑定输入与结果）、发布登记与只读 `ReportCatalogClient` 目录查询/对比界面；
- 提供稳定的 CLI 与程序化入口（`rf-forecast`、`rf-prepare`、`rf-job`、`rf-catalog`、`rf-feedback`、`rf_forecast.public_read.ReportCatalogClient`）。

`revenue-forecast` **不**负责：
- 原始文档下载/存储/解析/全文检索与来源质检（归上游 `company-wiki` 与 `filing-fetch`）；
- 目标价、买入/卖出评级、估值/SOTP、仓位建议或正式投资结论（归下游 `invest-*` 技能与 `StockWiki`）；
- 直接打开上游私有数据库或跨仓写入其他仓库目录。

## 不可妥协的四条底线

1. **财务恒等式与分部加总**：分部确认收入、抵消项、合并口径、跨币种/量纲换算严格保持数学闭环，不得静默补零或跨口径混算。
2. **`as_of_date` PIT 反未来函数**：信息截止日之后的事件、公告或已实现数据不得泄漏入预测输入与校验上下文。
3. **不可变快照与 SHA-256 验真**：输入、结果、快照、目录登记与证据引用保持 SHA-256 不可变绑定，篡改必拒。
4. **零凭据泄漏与窗口隔离**：32 向量脱敏契约（`rf_local_diagnostics.redact_text`）、R01..R05 日志轮转耐久性和 B-04 Windows 无弹窗子进程隔离必须持续生效。

## 表示与诊断不得成为许可（R7）

收据、报告、日志、可选研究诊断的固定大小或覆盖率指标不构成业务许可门；完整结果落盘，真实编码/I/O 失败与业务结果分开记录。不再维护 `tools/anti_trick_gate_spec/`、历史 `.planning/` / `delivery/` / `assurance/unified_completion/` / `audit_review/` 堆叠目录或一次性治理门禁脚本。

## 目录规范

- `scripts/rf_forecast/` — 核心生产代码（`engine/`、`catalog/`、`contracts/`、`jobs/`、`observability/`、`reporting/`、`sources/`、`cli/`、`entrypoints/`、`public_read.py`）
- `scripts/migrations/` — 历史固定包迁移适配（如 `w09_import.py`）
- `config/`、`references/`、`agents/`、`SKILL.md` — 技能运行时清单、参考手册与配置
- `tests/`、`tools/tests/`、`e2e/` — 离线测试套件、B-04/脱敏/轮转支持夹具（`tests/support/`）与隔离夹具（`tests/fixtures/`）
- `tools/` — 现役质量门（`pre_push_gate.py`）、安装同步（`sync_installations.py`）、SLO 探针（`slo_probe.py`）、模型泛化矩阵与日常健康检查脚本
- `AGENTS.md`、`STATUS.md`、`docs/ACTIVE_PLAN.md` — 最小三文件 PWF
- `PLANNING_STATUS.md` — **2026-12-28 85 家公司 `revenue-forecast` 精研队列主入口**

## CI 卫生与推送前预检

- 本地预检：`python tools/pre_push_gate.py`（`ruff` + `mypy` + 12 项核心烟雾 + 32 向量脱敏），已由 `.githooks/pre-push` 自动触发。
- 完整 CI 门禁：`python tools/pre_push_gate.py --ci --workers 4`（与 `.github/workflows/quality.yml` 完全一致）。
- 删除或重命名模块、脚本或夹具时，必须在同一提交同步清理 `tests/`、`.github/workflows/quality.yml` 与引用。
