# RF-G04 交接（handoff）— 完整读回预测计算所引用的长证据

## 卡片与门禁

| 项 | 值 |
|---|---|
| 门禁 ID | `RF-G04`（REMOVE 类；台账：company-wiki 仓 `docs/plans/ecosystem-quality-audit-2026-11-27/p3-runtime-gate-relaxation.md` M05 第 4 行："拒超 512 字符 ID / 4096 定位符 / 8192 摘录 → 长分部收入表原文摘录直接崩溃；删 512/4096/8192 字符上限，仅校验非空字符串，完整保留原文表摘录"） |
| 所属整卡 | P3-R04 revenue-forecast 第一梯队返工卡（`p3-r04-rf-remediation.md`，跨仓无法相对链接） |
| harness 卡 | `harness_lanes/g8-rf-lineage-text.md`（company-wiki 仓） |
| 基线 SHA（旧版） | `f7bf8b62cfbbfbbcbec0e3615ecef02289ec2aff`（origin/main 冻结起点） |
| 最终源码 SHA（候选） | `5a2effadbdf1383303c2aa88d3c968b15dc4aa78`（工作树 `C:/Temp/s6a/rf-r04`，分支 `codex/s6-p3-r04-rf-remediation`，父提交即基线） |
| 分支 / 并线 | 候选分支待 ROOT 签收并线；PR 由 ROOT 协调合并时开，未入主线 |
| 独审 | **PASS**（0 P1 / 0 P2 / 2 P3 备注；独立 agent 从冻结提交冷复跑，报告原文：[review_receipt.md](review_receipt.md)） |

## 变更内容

1. `scripts/rf_forecast/catalog/report_catalog_lineage.py` 三个检查点，只涉及 ID、原生定位符、摘录三类字段：
   - `index()`：删 `len<=512`，保留非空 + 唯一字符串契约；消息改为 "lineage identifier is absent or duplicate"（错误码 `lineage_evidence_mismatch` 不变）。
   - `locator()`：删 `<=4096`（定位符）与 `<=8192`（摘录），保留非空字符串契约；消息改为 "claim locator or excerpt is missing"；物理页判定正则块逐字节未动（无依据不得把普通数字推断成可跳转物理页）。
   - `public_pathless()`：`text_limits` 删 `parameter_id/claim_id/source_id/target_id`（512）与 `native_locator`（4096）、`excerpt`（8192）六项；`value` 的限长改为仅对**非 locator 结构**（无 `page_kind` 键）保留 160，locator 结构的 `value`（原生定位符原文或页号）不再有第二次投影限长。
   - 未触碰：`LIMITS` 计数、`MAX_DEPTH`、`MAX_BODY`（本仓 filesystem 层 256 KiB 捕获体上限属 RF-G03 卡）、`definition` 8192、非 locator `value` 160、`report_id`/`node_id` 192、URL 校验、`assert_pathless` 路径防线、所有其他卡的上限。
2. 新增 `tests/b35_lineage/test_open_evidence_text.py`（本卡独占文件，10 用例）：首尾不同哨兵全等 + SHA 等值校验完整 20,000 字符摘录及顺序；5,000 字符原生定位符 `native_locator` 与 `locator.value` 双路回读；513 字符 `parameter_id/claim_id/target_id/source_id` 长标识与关联（claim_ids/target/输入依赖/source_ids 双副本同步）；公开 ReportCatalog 读 trace + 快照原文回读；CLI 子进程 `get-calculation-trace` 真实注册报告根回归（覆盖单元替身绕过的原生发布校验）；`_file_set` 前后相等证临时报告根只读；既有语义反例（重复/空标识、缺 locator/excerpt、摘录与 locator `value` 中的明文件路径 `path_leak`、本卡外字段仍限长的对照、显式单物理页仍判定）。

## 旧版观察（RED，基线 f7bf8b62）

总控实测由作者独立复现并冻结（隔离基线工区，独审亦冷复跑逐字一致，含失败位图 `FFFFF.F..F`）：

| 输入 | 旧版实际 | 阶段 |
|---|---|---|
| 短定位符（基线旧套件 67 用例） | 全部通过（exit 0，`67 passed`） | [red_baseline_suite_receipt.json](red_baseline_suite_receipt.json) |
| 513 字符 ID（parameter/claim/source） | `lineage_evidence_mismatch`："lineage identifier is absent, duplicate or too long" | `index()` 索引 |
| 5,000 字符定位符 | `lineage_evidence_mismatch`："claim locator or excerpt exceeds its bound" | `locator()` 组装 |
| 20,000 字符摘录 | 同上 | `locator()` 组装 |
| 只走最终纯投影 `public_pathless` | `lineage_limit_exceeded`："lineage text exceeds its parameter_id bound" | 投影 `text_limits` |
| CLI `get-calculation-trace` | exit 2，stderr 错误码 `lineage_evidence_mismatch` | 公开入口 |

收据：[red_run_receipt.json](red_run_receipt.json)（新用例对旧版：exit 1，7 failed / 3 passed in 32.41s）。

## 新版观察（GREEN，候选 5a2effad）

| 命令 | 退出码 | 结果 |
|---|---|---|
| `python -B -m pytest -q tests/b35_lineage tests/test_report_catalog.py tests/test_report_catalog_deployment.py`（各自 tmp 临时根） | 0 | **153 passed**（[green_run_receipt.json](green_run_receipt.json)，94.19s；独审独立复跑 217.44s 同数） |
| 无窗收据：`test_open_evidence_text.py + test_projection.py` | 0 | **77 passed**（独审收据 [review_green_receipt.json](review_green_receipt.json)，67.98s） |
| `ruff check` / `compileall` / `mypy`（改动文件） | 0 | 全过（提交钩子 ruff+mypy 亦过） |
| `git grep -n -E "claim locator or excerpt exceeds its bound" -- scripts/` | 1（零命中） | RF-G04 残留机检 0 命中（独审复核） |

实际回读记录：摘录 **20,000 字符全等**（首尾哨兵 + 全串 `==` + SHA-256 等值，快照 base64url 解码字节含原文）；定位符 **5,000 字符** `native_locator` 与 `locator.value` 双路原值；长标识 **513 字符** 在参数/claim/source 行及绑定关联中原值往返。

## 公开接口与命令

- 公开入口不变：`get-calculation-trace`、`get-calculation-trace-page`、`get-source-snapshot`、`get-report` 等（`scripts/rf_forecast/cli/report_catalog_cli.py`）；分页命令经同一 facade（`_trace_page` 先调 `get_calculation_trace`）继承本修复。
- CLI 用例命令样例（独审已核子进程机制）：`python -B -X utf8 scripts/report_catalog_cli.py --owner-root <临时报告根> get-calculation-trace --report-id rf-deploy --node-id segment:0:base:2026` → exit 0，stdout JSON 中摘录/定位符原值往返；只读（`_file_set(workspace)` 前后相等）。

## 独审（PASS）

- 版本：独立审查 agent（与作者不同会话），2026-12-02，报告原文见 [review_receipt.md](review_receipt.md)。
- 意见：RED/GREEN 与冻结观察逐字一致；diff 审计仅三检查点；范围清查无残留同类上限（filesystem `MAX_BODY`/行数、`clean_id`、`validate_summary_excerpt_bound`、identity_resolver 等均核实为其他卡/其他面）；全部旧语义有活体测试且绿；facade/CLI/分页三读取路径核实继承修复；无 P1/P2。
- P3 备注（已记录，无需改码）：
  1. 两处 CatalogError 消息文案随上限移除而变更（错误码不变）；全仓无消费者匹配旧消息字符串（作者已 grep 核实，独审复核）。
  2. 独审期间作者会话并行落盘了三份收据文件（时间线与 `workdir` 字段可归因；内容与独审独立复跑数字互证）。本 handoff 提交后即为卡片交付物。

## 范围与边界

- 未触碰：预测模型、收费采集、来源归档容量（RF-G03）、Dashboard 传输层、RF-G05..G14、其他仓；既有 fixture 与公开目录命令原样使用；历史投影测试只读复用。
- 环境备注：卡片指定无窗入口 `C:/Temp/s6a/p3-win-private-tree-v2.ps1` 依赖 pwsh 7（`Kill($true)` 进程树重载仅 pwsh 7/.NET Core 3+ 存在），本机未装 pwsh（`where.exe pwsh` exit 1，Windows PowerShell 5.1 在位）；本 lane 沿用同批 IR-G02 lane 已确立的语义等价无窗收据脚本 `C:/Temp/s6a/ir-g02-receipt.ps1`（`CreateNoWindow` + 持久 JSON 收据，5.1 实测可用）。独审已验证该替代声明。独审另注：其第 7 条命令首试 `-File` 传参折叠数组，改 `-Command` + `@()` 数组绑定后成功——复跑者注意。
- 隔离验证：全部用例合成材料、零网络、零下载、零转录、零付费；不写同伴仓、总控文档或生产数据。

## 临时根恢复

- pytest `tmp_path` 自动清理（未传 `--basetemp`，独审确认无工区污染）。
- CLI 用例临时报告根在 `tmp_path` 内，且 `_file_set(workspace)` 前后相等证明只读。
- 独审与作者的 RED 临时工区（`rf-g04-red`、`rf-g04-red-author`、`rf-g04-red-suite`）均 `worktree remove --force` 删除，`worktree list` 零残留（双方各自核实）。

## PWF 回填

- 本卡交接链接：`docs/plans/s6-p3-04-rf/review/p3-r04/rf-g04/handoff.md`（本文件）。
- 已在本仓 PWF 追加子项：`progress.md` 2026-12-02 RF-G04 条目。

## 状态

- [x] 旧版复现（RED 依据，含短定位成功旧套件收据）
- [x] 新测试 + 实现修复（GREEN 153/153，独审独立复跑同数）
- [x] 零残留机检（banned 字符串 0 命中）
- [x] 临时报告根只读 + 恢复
- [x] 独审 PASS（0 P1/P2，2 P3 已记录）
- [x] 候选提交并推送（分支 `codex/s6-p3-r04-rf-remediation`，SHA `5a2effad`）
- [ ] ROOT 复核并并线（新标准整仓验收时直接引用本卡测试与收据）
