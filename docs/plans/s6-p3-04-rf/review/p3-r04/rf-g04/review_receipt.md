# RF-G04 独立审查收据（review receipt）

- 审查人：独立审查 agent（与作者不同的会话，未共享作者上下文；从冻结提交冷复跑）
- 审查对象：作者候选提交 `5a2effad`（父 `f7bf8b62cfbbfbbcbec0e3615ecef02289ec2aff`，工区 `C:/Temp/s6a/rf-r04`，分支 `codex/s6-p3-r04-rf-remediation`）
- 结论：**PASS — 无阻断发现（P1: 0，P2: 0）**；2 条 P3 备注（见下）
- 独审持久 GREEN 收据：[review_green_receipt.json](review_green_receipt.json)（`tests/b35_lineage/test_open_evidence_text.py + test_projection.py`，exit 0，`77 passed in 67.98s`）

以下为审查报告原文（2026-12-02 收到，未改动）：

---

# RF-G04 Independent Review Report

**Verdict: PASS — no blocking findings.** All frozen RED observations reproduced exactly; GREEN matches; scope guard respected; no omissions found. Two P3 notes.

## (a) Commands, exit codes, receipts

| # | Command (cwd) | Exit | Result |
|---|---|---|---|
| 1 | `git -C C:/Temp/s6a/rf-r04 rev-parse HEAD HEAD~1; git status --porcelain` | 0 | HEAD `5a2effad`, parent `f7bf8b62cfbbfbbcbec0e3615ecef02289ec2aff`, branch `codex/s6-p3-r04-rf-remediation`, clean at review start |
| 2 | `git grep -n -E "claim locator or excerpt exceeds its bound" -- scripts/` | 1 | 0 hits (banned marker absent) |
| 3 | `git worktree add C:/Temp/s6a/rf-g04-red f7bf8b62` | 0 | RED worktree created |
| 4 | `C:\Miniconda\python.exe -B -m pytest -q --tb=short -rf tests/b35_lineage/test_open_evidence_text.py` (in rf-g04-red, test file copied in) | 1 | **7 failed / 3 passed in 33.18s** |
| 5 | `git worktree remove --force C:/Temp/s6a/rf-g04-red; git worktree list \| grep -c rf-g04-red` | 0/1 | removed; 0 matches (cleanup evidence) |
| 6 | `C:\Miniconda\python.exe -B -m pytest -q tests/b35_lineage tests/test_report_catalog.py tests/test_report_catalog_deployment.py` (in rf-r04) | 0 | **153 passed in 217.44s** |
| 7 | Windowless wrapper: `powershell -NoProfile -Command "& C:/Temp/s6a/ir-g02-receipt.ps1 -Executable C:\Miniconda\python.exe -Arguments @('-B','-m','pytest','-q','tests/b35_lineage/test_open_evidence_text.py','tests/b35_lineage/test_projection.py') -WorkDir C:\Temp\s6a\rf-r04 -Receipt C:\Temp\s6a\rf-g04-probe\review-green.json -TimeoutSeconds 420"` | 0 | **exit_code: 0, "77 passed in 67.98s"** in `C:/Temp/s6a/rf-g04-probe/review-green.json` (first wrapper attempt with `-File` collapsed the array; re-run with `@()` array binding) |
| 8 | `git status --porcelain` (final) | 0 | no tracked diffs; untracked only `?? docs/plans/s6-p3-04-rf/` (see P3-2) |

## (b) RED/GREEN vs frozen observations — exact match

**RED (my independent run at `f7bf8b62` + copied test file), 7F/3P, identical to the card:**
- `test_excerpt_reads_back_complete_at_twenty_thousand_chars` → CatalogError(`lineage_evidence_mismatch`): "claim locator or excerpt exceeds its bound" at `locator()`
- `test_native_locator_reads_back_complete_at_five_thousand_chars` → same
- `test_long_locator_keeps_explicit_single_physical_page_detection` → same
- `test_long_identifiers_and_bindings_read_back` + `test_identifier_indexing_keeps_nonempty_and_unique_contract` → CatalogError(`lineage_evidence_mismatch`): "lineage identifier is absent, duplicate or too long" at `index()`
- `test_projection_carries_the_three_fields_without_text_caps` → CatalogError(`lineage_limit_exceeded`): "lineage text exceeds its parameter_id bound"
- `test_cli_get_calculation_trace_reads_back_long_evidence` → returncode 2, stderr `{"error":{"code":"lineage_evidence_mismatch","message":"claim locator or excerpt exceeds its bound"}}`
- 3 passes: `test_missing_locator_or_excerpt_stays_rejected`, `test_projection_still_bounds_fields_outside_this_gate`, `test_obvious_filesystem_locator_in_long_fields_stays_rejected` (also matches the author's receipt bit-pattern `FFFFF.F..F`)

**GREEN:** 153 passed exit 0 (== author's claim); durable receipt 77 passed exit 0 (10 new + 67 baseline b35 tests).

**Diff audit:** only 3 checkpoints changed in `scripts/rf_forecast/catalog/report_catalog_lineage.py`: `index()` (512 gate dropped, duplicate+non-empty kept), `locator()` (4096/8192 gates dropped, non-empty kept, page-detection regex block byte-untouched), `public_pathless()` (6 keys removed from `text_limits`: parameter_id/claim_id/source_id/target_id/native_locator/excerpt; non-page_kind `value` stays 160). Only the new test file added (10 tests). `LIMITS`/`MAX_DEPTH`/`MAX_BODY` untouched; all other caps intact (definition 8192, rationale 16384, title 4096, url 8192, report_id/node_id 192...).

## (c) Findings

- **P1: none. P2: none.**
- **P3-1 — error message wording changed on two CatalogErrors** (`index()` → "lineage identifier is absent or duplicate"; `locator()` → "claim locator or excerpt is missing"). Codes unchanged (`lineage_evidence_mismatch`); message change is forced by removing the length reason and the banned-marker requirement. Only affects consumers matching exact message strings.
- **P3-2 — author's session concurrently wrote review receipts into the worktree during my review**: `C:/Temp/s6a/rf-r04/docs/plans/s6-p3-04-rf/review/p3-r04/rf-g04/{green_run_receipt.json (22:19:15), red_run_receipt.json (22:19:15), red_baseline_suite_receipt.json (22:26:56)}` — untracked, not present at review start. Attribution: their `workdir` fields point at the author's own lanes (`rf-g04-red-author`, `rf-g04-red-suite`, own rf-r04 green run 94.19s vs my 217.44s), and several author python processes were live throughout. Content independently corroborates (RED 7F/3P, GREEN 153 passed, baseline 67 passed). Not touched by me; no business source files added. Final worktree state is clean for tracked files.
- **Substitute-lane claim VERIFIED**: `p3-win-private-tree-v2.ps1` lines 56/81 use `Kill($true)` (the process-tree overload that exists only in pwsh 7 / .NET Core 3+); `where.exe pwsh` exit 1 (not installed), Windows PowerShell 5.1.26100.10068 present. `ir-g02-receipt.ps1` uses `ProcessStartInfo` with `CreateNoWindow=$true`, no Kill, and produces the JSON receipt — proven working on 5.1 by my receipt run.

## (d) Boundary/omission sweep — clean

- All legacy semantics have live, passing tests: duplicate/empty identifier and missing locator/excerpt (new file); path_leak via excerpt text and via locator `value` (new file, `path_leak` code asserted); foreign report/snapshot token binding (`test_snapshot_token_is_bound_to_report_not_just_body`), snapshot path/foreign token never opens source, seal misbinding (`test_source_seal_misbinding_does_not_fall_back_to_legacy`) — all in `tests/b35_lineage/test_projection.py`; anti-inference `test_unconfirmed_physical_page_is_never_guessed` parametrized over 11 range/list forms. All green in my 153-run.
- Sentinels: distinct head/tail with `head not in body and tail not in body`; full 20,000-char equality + sha256 equality (test 1) and `excerpt_sha256 == text_sha256` in the CLI test; CLI test asserts `len(row["locator"]["excerpt"]) == 20_000`, both `native_locator` and `locator.value` == 5,000-char locator, and `_file_set(workspace) == before`.
- Read paths: facade `get_calculation_trace`/`get_source_snapshot` (report_catalog.py:595/601) both end in lineage `public_pathless` (lineage lines 702/365); CLI `get-calculation-trace` → facade; `get-calculation-trace-page` → `_trace_page` calls `catalog.get_calculation_trace` first (cli module line 49), so pagination inherits the fix. CLI test really spawns `scripts/report_catalog_cli.py` via `subprocess.run` against a temp owner root (test lines 272-291).
- Omission sweep found no leftover caps on the three categories: remaining numeric bounds are the intended ones (non-locator `value` 160, `url` 8192), plus out-of-scope items verified unrelated: `MAX_BODY` 262144 and `<=4096` row/observation counts (filesystem, different card), `clean_id` 192 (run/attempt/entity/report ids only), `validate_summary_excerpt_bound` (only for `narrative_summary_use` claims, registration side), retained-source `_relative` 200 (research artifact path shape), identity_resolver config bound (excluded).

## Verified vs trusted

**Verified myself:** HEAD/parent/branch/status; full diff; banned-marker grep; independent RED run in my own detached worktree (with exact error codes/messages) and its cleanup; independent GREEN run (153) + receipted run (77); CLI subprocess test mechanics from source; facade/CLI/pagination flow; all legacy-semantics test locations and their pass status; cap inventory across `scripts/rf_forecast/`; pwsh absence and both wrapper scripts' contents; final worktree cleanliness. **Trusted (corroborated, not re-derived):** nothing material — the only trusted items are the author's concurrent receipts as a secondary cross-check of the same numbers I already reproduced independently, and `pytest`'s default tmp auto-cleanup (no `--basetemp` passed; no worktree pollution observed from my runs).

Key files: `C:/Temp/s6a/rf-r04/scripts/rf_forecast/catalog/report_catalog_lineage.py`, `C:/Temp/s6a/rf-r04/tests/b35_lineage/test_open_evidence_text.py`, `C:/Temp/s6a/rf-g04-probe/review-green.json`, `C:/Temp/s6a/ir-g02-receipt.ps1`, `C:/Temp/s6a/p3-win-private-tree-v2.ps1`.
