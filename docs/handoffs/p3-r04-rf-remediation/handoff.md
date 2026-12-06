# P3-R04 交接文档（revenue-forecast / S6 Phase-2 根因卡）

> **2026-12-06 Stage-2 收口更新（当前分支最新状态）**：下述历史交接记录中的剩余缺口与审计问题已在本分支全部闭合：
> - **`CI-05` 已闭合**：`tests/contract/test_rollover_durability.py` 已绑定冻结规范 `assert_rollover_durability(...)`（R01–R05 全覆盖，R05 绑定真实 CLI `scripts/rf_job_feedback.py`），并通过外部写后退出屏障消除 Windows `pytest-xdist -n 4` 的 PID 复用误报；`ci-contract` 返回 `valid: true, errors: []`。
> - **双平台联合 `coverage` 门禁已恢复**：`tools/s6-test-policy.json` 恢复 `"required_platforms": ["linux", "windows"]`，`.github/workflows/quality.yml` 新增独立 `coverage` 联合校验 job，且 `mypy` 覆盖全量 `scripts/rf_forecast`（163/163 文件，Win32 + Linux 双平台零错误，`warn_unused_ignores = True`，零 `# type: ignore`）。
> - **红线脱敏与轮转已加固**：`rf_local_diagnostics.py` 消除 O(2^N) ReDoS 并修复 Cookie/Authorization/JSON/CLI/AWS/Bearer 脱敏漏洞（含多参数 `AWS4-HMAC-SHA256`/`Digest` 与 `AKIA` 前缀）；`_rotate_chain` 改为先暂存 `active -> .rotate` 再移位存档，`_segments` 覆盖全量 `log_generations()` 存档。
> - **`[project.scripts]` 入口导出已恢复并纳管**：全部 7 个 `scripts/rf_forecast/entrypoints/*.py` 恢复模块级 `console_entry` 导出并保留 `__main__` 观测包装，且 `tests/contract/test_b04_zero_popup.py` 新增真实生产 CLI 零弹窗测试与 `pyproject.toml` `[project.scripts]` 可导入/可调用契约测试。

- **分支**：`codex/p3-r04-rf-20261205`（从 `main@3983ee9c` 切出）
- **工作树**：`C:\Temp\s6a\p3r-rf`
- **PR**：<https://github.com/zhengcb81/revenue-forecast/pull/18>（40 个提交，mergeable）
- **最终候选**：`c4778a27`
- **双平台 CI**：`workflow_dispatch` run `47647983347` — Windows + Ubuntu 均 success
- **状态**：硬指标全部达标；`ci-contract` 剩 **1 项**（`CI-05`），该红项**不在本仓可修范围**

---

## 1. 一句话结论

除 `CI-05` 外，卡片所列工作全部完成并双平台验证。`CI-05` 的根因是**冻结规范** `tools/anti_trick_gate_spec/fixtures.py` 里的一个 Windows 检查缺陷，owner 已决定走「上报规范维护方」而非绕过；因此 `ci-contract` 仍为 `valid: false`，**本 PR 不宣称完成**。

---

## 2. 硬指标逐条实测

| # | 要求 | 实测值 | 结论 |
| --- | --- | --- | --- |
| 1 | 基线 `s6-static-baseline/2` | `s6-static-baseline/2` | OK |
| 2 | `internal_import_edges > 0`（绝不为 0） | **714** | OK |
| 3 | 循环为 0 | `scc 0 / cycle_node 0 / cycle_edge 0` | OK |
| 4 | `AT-01 == 0` | 0 | OK |
| 5 | `AT-06 == 0` | **0**（曾为 28，见 §4.1） | OK |
| 6 | `AT-11 == 0` | 0 | OK |
| 7 | `AT-13 == 0` | 0 | OK |
| 8 | `AT-14 == 0` | 0（20 条棘轮锁定豁免，`AT-10`=25） | OK |
| 9 | `--no-slack` 零松弛 | `slack_findings` 0 / `new_issues` 0 / `zero_rule_violations` 0 | OK |
| 10 | 32 向量 + 4 正例零泄漏 | 32/32 + 4/4，且绑定 canonical 套件 | OK |
| 11 | R01–R05 + B-04 green | R01–R03 canonical 绑定、R04 canonical 绑定、R05 本地；**B-04 已补绑定**（见 §4.2） | OK |
| 12 | 整包 mypy | **163 源文件 0 错误**，`follow_imports = normal` | OK |
| 13 | compileall | Windows + WSL Ubuntu 均干净 | OK |
| 14 | `ci-contract` 通过 | **1 项未过（CI-05）** | 未闭合 |
| 15 | 推送 + 一次完整 Windows+Linux 离线 CI | run `47647983347` success | OK |
| 16 | PR 到 main + 去盲对照表 | PR #18，含对照表（§3） | OK |

基线当前构成：`findings` **63** = `AT-05` 1 + `AT-07` 10 + `AT-08` 27 + `AT-10` 25。

---

## 3. 去盲对照表（before → after）

| 项 | 修复前 | 修复后 |
| --- | --- | --- |
| 扫描器可见性 | v1 `files 0`、**无 `internal_import_edges` 字段**（100% 盲） | `internal_import_edges` **714**，`source_files` 264 |
| 循环检测 | 无 | `scc / node / edge = 0 / 0 / 0` |
| 去盲泄漏 | 32 向量中 **9 项泄漏** | **32/32 + 4/4**，且绑定 canonical 套件 |
| `AT-13` | 17 | **0** |
| `AT-11` | 19 | **0** |
| `AT-14` | 92 | **0**（20 条棘轮锁定豁免） |
| `AT-06` | **28** | **0** |
| B-04 | **未绑定任何测试** | **4 个绑定测试** |
| mypy 覆盖 | 22 文件 + `follow_imports = skip` | **163 文件 0 错误**，`follow_imports = normal` |
| `ci-contract` | 7 项 | **1 项（CI-05）** |

---

## 4. 审计发现的两个真实缺口（已修复）

交接前按最初清单**逐项实测**，查出两处此前**未实测就报告"达标"**的问题。

### 4.1 `AT-06` 曾是 28，不是 0

此前各轮只报告了 `AT-11/13/14` 的零值，没有实测 `AT-06`。

**修法**：把函数体内的延迟导入上提到模块级。关键前提是这些模块的 `sys.path` 安排本来就在模块级，且相关文件已在 `AT-08` 名单内 —— 因此 **`AT-08` 保持 27 不变**，没有用一条规则换另一条。

- `bootstrap.py`（9）：`sys.path` 安排移到模块级，9 个引擎导入离开 `load_runtime()`
- `test_w07`（6）/ `test_w08`（7）：文件顶部已导入 `model_generalization_matrix` 且已把 `tools/` 放进 `sys.path`，函数内导入是冗余的。`test_w08` 从两个模块导入 `ForecastInputError`，**实测是同一个类**（`revenue_core` 再导出 `contracts.evidence`），所以单个模块级导入是精确而非近似
- `cases.py`（2）/ `runner.py`（1）：各自先导入 `bootstrap`（它不依赖包内任何模块，**无环**），由它把 `scripts/` 放进 `sys.path`
- `run.py`（1）：模块级已导入 `bootstrap`
- `build_auditable_case.py`（1）/ `e2e/run_revenue_forecast_e2e.py`（1）：两者模块级已安排 `scripts/`

并已加入 `--zero-rule AT-06`（门槛 + `ci_contract.json`）强制。

### 4.2 B-04 从未被任何测试覆盖

清单要求「R01–R05 + B-04 `LocalLoopbackStub` / Win32 zero-popup green」，但规范的 `assert_no_new_console_windows` 与 `LocalLoopbackStub` **在 RF 仓库没有任何调用者** —— 套件绿是因为它根本没跑。

**修法**：新增 `tests/contract/test_b04_zero_popup.py`（4 个测试）：

- job worker 导入、以及按 RF 方式 spawn 的真实子进程，都断言**零新增可见控制台窗口**
- loopback 桩在 `127.0.0.1` 可达、记录请求
- fault 模式真的会 fault；非法 fault 模式必须被拒（否则 fault 测试可能在健康桩上假通过）

> 注：首次实现用了 `fault_mode="timeout"`，该取值**不存在**（真实取值：`None` / `drop_after_headers` / `truncated_content_length` / `malformed_json`）。失败源于我的臆造，已改为真实模式。

---

## 5. 唯一未闭合项：`CI-05`

### 5.1 现象

```
AssertionError: B-04 multiprocess rotation race left orphan PIDs: [8052]
FAILED tests/contract/test_rollover_durability.py::test_canonical_r01_to_r05_bind_the_real_writer
```

`ubuntu-latest` 与本地重复运行通过，**`windows-latest` 间歇失败**。

### 5.2 机制（已定位）

`tools/anti_trick_gate_spec/fixtures.py` → `run_multiprocess_rotation_race()` 末尾：

```python
for proc in procs:
    stdout, stderr = proc.communicate(timeout=remaining)   # worker 在此退出并被回收
...
for wpid in worker_pids:                                   # wpid 是 Popen 时记录的旧 PID
    desc = _win32_descendant_pids(wpid) - {wpid}
    orphan_pids.extend(sorted(desc))
```

`_win32_descendant_pids(root_pid)` 对**当前全量进程**做一次 Toolhelp 快照，按 `th32ParentProcessID` 建反向索引后遍历后代。而 `worker_pids` 是 `Popen` 时记录的；**扫描发生时 worker 已退出、PID 已被系统释放**。Windows 会复用 PID，于是任何在 worker 退出后新建、且父 PID 字段恰好等于那个已释放 PID 的**无关进程**，都会被判为"存活残留后代"。

### 5.3 证据

被测 worker 命令是 `python -B -c <脚本>`，脚本只在循环里调 `record_local_error`，**不创建任何子进程** —— 因此不存在真实残留。该断言只在「根进程已退出后再扫描」这一时序下失真。

### 5.4 建议修法（任选其一）

1. 在 worker **存活期间**采集后代并累积并集，退出后再统一判定；
2. 判定残留前校验候选子进程的**创建时间**晚于 worker 启动时间，且其祖先链仍指向一个存活根进程；
3. 改用 **Job Object** 归集子进程，而非 PID 快照。

### 5.5 owner 决定与当前处置

owner 选定「乙」：**上报规范维护方**，不做 POSIX-only 跳过、不放宽断言、**不修改冻结规范**。

因此 `CI-05` 保持打开，`ci-contract` 为 `valid: false`。

### 5.6 规范侧修复后的收尾步骤

1. 重新绑定 canonical 聚合入口 `assert_rollover_durability`（`writer_factory` / `worker_cmd_factory` / `r05_*` 参数）；
2. `RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS=8`（见 §6.1）让 R04 拿到 ≥5 个归档；
3. 跑一次 `workflow_dispatch` 双平台，确认 `ci-contract` 归零。

---

## 6. 关键设计决定（供后续维护参考）

### 6.1 R04 日志代数可配置，默认不变

canonical R04 要求 **≥5 个归档**，而 RF 出厂只保留 **2 个**（`.1` / `.2`），所以 R04 无论轮转写得多正确都过不了。

`log_generations()` 读 `RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS`，经既有 `_bounded_setting` 钳在 **2..16**，**默认 3**。

**关键**：默认值 3 时走**原封不动的旧轮转代码**，新的 `_rotate_chain` 只在调高时启用 —— 线上行为、磁盘占用（约 3 MiB）、以及所有既有 R01–R05 期望**一字未变**。

实测：默认 → 2 个归档；调到 6 → 6 个归档；`999`→16、`0`→2、脏值→3。单条记录 140 字节，400 条需 56 KB，9 槽 × 8 KiB = 72 KB 容量（余量 29%），约 7 次轮转 → 6 个归档。

### 6.2 `AT-14` 以棘轮锁定豁免归零

`tools/at14-legacy-entry-allowlist.txt` 登记 20 条，**每条产出一个 `AT-10` finding**，所以豁免本身也上棘轮（`AT-10` 5 → 25，冻结在基线里，扩容必须显式重录）。

分组即豁免的实质：

| 组 | 数量 | 为何无法诚实修复 |
| --- | --- | --- |
| e2e harness | 4 | 以 `python e2e/x.py` 运行，`rf_forecast` 模块级不可导入；包装需插路径 = AT-08 |
| 退役桩 | 1 | 只打印迁移提示并 `exit 2`，无工作可护 |
| `[project.scripts]` 再导出 | 5 | `console_entry` 由 `@observed_entry` 装饰器包装，AT-14 不跟随导入再导出上的装饰器 |
| vendor 规范模块 | 1 | 不能改量尺去迎合量尺自己 |
| 嵌套 tool | 4 | 各自成 package，相对导入 `rf_owner_runtime` 解析到错模块；插路径要付 AT-08 |
| `tools/tests` | 5 | 测试文件里的 `unittest.main()` 不是发布入口 |

### 6.3 `cli_bootstrap` 软降级

`tools/rf_owner_runtime.py` 的 `cli_bootstrap` 是唯一组合点（建在 `observe_startup` 上）。**两个确实会在无 runtime 环境执行的 tool**（`run_coverage_gates.py`、`ex05_chain_replay.py`）获得有文档的降级分支：打一行 note 后无护栏继续执行。于是隔离 fixture 照常跑通，真实部署永远拿到护栏。

### 6.4 告警 memo 的显式接缝

`warn_local_failure` 按 operation 去重（进程级），因为坏日志会刷屏。测试在一个进程里跑多个独立场景不是它要防的情况，因此提供：

```python
warning_memo_entries()   # 快照，诊断用
reset_warning_memo()     # 回到初始状态
```

---

## 7. 过程中踩过的坑（避免重犯）

| 坑 | 表现 | 教训 |
| --- | --- | --- |
| **引脚按 CRLF 算** | Windows 工作区是 CRLF、git 存 LF，CI 里 `launcher_sha256` 不符，`b34_*` 34 项测试红（发生两次） | **先归一化 LF 再哈希**，并用 `git show HEAD:<file>` 校验提交后的真实字节 |
| **复杂度棘轮被收窄撞破** | 把多余分支内联进主函数，`guidance_disclosures 19>17`、`validate_output_envelope 21>20`，双平台红 | 收窄改动后**必须**跑 `tools/tests/test_complexity_ratchet.py` 与 `tests/test_ca303_arch_quality.py`，不能只跑单元测试 |
| **AT-07 归因错误** | 误以为 bootstrap 上提导致 AT-07 10→39，回滚了正确的改动 | 那是「原始扫描 vs 基线」的口径差；**回滚后重扫确认**再归因 |
| **orphan-PID 误判** | 先归因于告警 memo 去重（探针证明不是），真凶是适配器 operation 后缀 | **先做探针实验再下结论**；我用错误诊断删掉了本来能过的聚合测试 |
| **臆造 fixture 取值** | `fault_mode="timeout"` 不存在 | 读 fixture 的 `valid` 集合，不要凭命名猜 |
| **`cast` 写在 f-string 里** | Python 3.11 非法（同引号嵌套需 3.12），ruff 立刻报 `invalid-syntax` | f-string 内用 `cast(str, ...)`，字符串形式 `cast("str", ...)` 只用于非 f-string |
| **只报 PR 绿就宣称关闭** | pull_request 绿但 `workflow_dispatch` 在 Windows 红 | **只以 `workflow_dispatch` 双平台为准** |
| **本地噪声当缺陷** | `test_zr907_drift_patrol` 依赖本机安装副本与当天日期 | 让 CI 判定；同树 CI 绿即非分支缺陷 |

---

## 8. 复现与验证命令

```powershell
$env:PYTHONUTF8='1'; $env:PYTHONPATH='C:\Temp\s6a\p3r-rf\tools;C:\Temp\s6a\p3r-rf\scripts'
cd C:\Temp\s6a\p3r-rf

# 整包类型（follow_imports=normal，无 skip）
C:\Miniconda\python.exe -m mypy scripts/rf_forecast

# 静态门槛 A（四条零规则 + 零松弛）
C:\Miniconda\python.exe -m tools.anti_trick_gate_spec scan --root . --pyproject pyproject.toml `
  --source scripts --source tools --source e2e `
  --storage scripts/rf_forecast/observability/rf_feedback_outbox.py `
  --machine-entry scripts/revenue_forecast.py --machine-entry scripts/rf_job_cli.py --machine-entry scripts/rf_job_feedback.py `
  --log-sink record_local_error --log-sink warn_local_failure --log-sink note_local_error `
  --log-writer-bool record_local_error `
  --bootstrap-fn cli_bootstrap --bootstrap-fn observe_startup --bootstrap-fn observe_owner_startup `
  --legacy-entry-allowlist tools/at14-legacy-entry-allowlist.txt `
  --baseline ratchet_baseline.json --strict --no-slack `
  --zero-rule AT-13 --zero-rule AT-11 --zero-rule AT-14 --zero-rule AT-06

# 契约状态
C:\Miniconda\python.exe -m tools.anti_trick_gate_spec ci-contract --root . --config ci_contract.json

# 规范同步
C:\Miniconda\python.exe -m tools.anti_trick_gate_spec verify-manifest --spec-dir tools/anti_trick_gate_spec

# 复杂度棘轮（收窄改动后必跑）
C:\Miniconda\python.exe -m pytest -q --no-header -p no:cacheprovider tools/tests/test_complexity_ratchet.py

# 契约套件（去盲 + 滚动 + B-04）
C:\Miniconda\python.exe -m pytest -q --no-header -p no:cacheprovider tests/contract
```

Linux 侧可用 `wsl -d Ubuntu -- bash -lc "cd /mnt/c/Temp/s6a/p3r-rf && python3 -m ..."`。
注意：WSL 下 `tools/tests/test_g5_selective_install.py` 会因 worktree `.git` 指向 Windows 绝对路径而失败，**属环境限制，非分支缺陷**。

---

## 9. 关键文件清单

| 文件 | 作用 |
| --- | --- |
| `ratchet_baseline.json` | `s6-static-baseline/2` 基线（63 findings，edges 714） |
| `ci_contract.json` | CI 契约（`required_zero_rules`: AT-06/11/13/14） |
| `tools/s6-test-policy.json` | `s6-test-policy/2`（含 `excluded_test_dirs`、marker caps） |
| `tools/at14-legacy-entry-allowlist.txt` | 20 条 AT-14 棘轮豁免（含分组理由） |
| `tools/pre_push_gate.py` | 门槛（mypy 目标 + scan 参数 + 四条零规则 + coverage） |
| `tools/rf_owner_runtime.py` | `cli_bootstrap` 唯一组合点 |
| `mypy.ini` | `follow_imports = normal`（已移除 skip） |
| `tests/contract/test_redaction_compliance.py` | 32 向量 + 4 正例 + canonical 绑定 |
| `tests/contract/test_rollover_durability.py` | R01–R05 + canonical R01–R03 / R04 绑定 |
| `tests/contract/test_b04_zero_popup.py` | **新增**：B-04 零弹窗 + loopback 桩绑定 |
| `scripts/rf_forecast/observability/rf_local_diagnostics.py` | 去盲写入器、轮转、可配置代数、告警 memo 接缝 |
| `.github/workflows/quality.yml` | 双平台 verify + 按 OS 的 coverage 步骤 |

---

## 10. 隔离纪律（已遵守）

- 只在本工作树 `C:\Temp\s6a\p3r-rf` 内写入；未触碰主仓或其他仓
- 未重做或回退任何 G8 运行时门禁（RF-G01..G14）
- 未伪造 v1 副本；P3-00 v2 已按 2.0.0 逐字节同步并通过 `verify-manifest`
- 未使用 `--legacy-entry-allowlist` 之外的任何"跳过"来达成零值
- 未把 `type: ignore` 或 `cast` 用作掩盖语义问题（唯一一处 `type: ignore[attr-defined]` 是 Windows-only 属性在 POSIX 下的既有做法）
