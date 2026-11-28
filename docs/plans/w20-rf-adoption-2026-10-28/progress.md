# 实施进度

2026-10-28 ROOT只完成工区与施工文档准备，尚未实施本卡或运行测试。三个大节点均未开始；作者接手后按实际记录，交接前必须真实独立agent审查、修复和复审。

## 2026-10-28 作者A节完成

- 工区核验：HEAD=`0991e25d5dca667a3fdafb7bc5ebf0e546a2272b`（=冻结基线），分支=`codex/w20-rf-adoption-20261028`，status仅本plan目录4个untracked（ROOT预置施工文档，归A首批提交）。稀疏检出含scripts/tests/tools/docs，未复制`.planning`历史。
- 四路只读调查（RF输出合同/叙述证据链/既有工具与测试/W16交接与SKILL），结论与冻结设计写入findings.md A1/A2。核心判定：仓内无既有采用观察工具，新建`tools/narrative_adoption_audit/`。
- 基线绿色：`python -B -m pytest -q --tb=short -p no:cacheprovider tests/test_recognition_bridge.py tests/test_du11_narrative_citation_context.py tests/test_du11_narrative_citation_consumption.py tests/test_research_support_diagnostics.py` → **76 passed in 5.15s**。
- 主仓、company-wiki、其他工区零写入。

## 2026-10-28 作者B节完成

- RED证据：先写`tests/test_w20_narrative_adoption_audit.py`，运行报`ModuleNotFoundError: No module named 'tools.narrative_adoption_audit'`。
- 实现：`tools/narrative_adoption_audit/{__init__,audit,cli}.py`+`README.md`（纯核心+薄CLI；状态机/诊断/资源界按findings A2冻结设计）。
- 测试：单元15个（同源采用/display key不拼接/context不当支撑/summary无trace→not_observed/口径诊断/多节点去重/旧格式兼容/hash错配与宽松/未知字段/确定性/线性n/2n+资源界/闭包差分/CLI不覆盖/snapshot交叉/异常回执）+ e2e 2个（direct_revenue真实子进程全链[stub传输→真consume工具→真forecast CLI→真audit CLI→真snapshot]；direct_growth biren+unwired变体）。
- 转绿过程中修正的真实问题：`parameter_formula_refs`需dict参；快照身份哈希含完整存储结果→绑定经`snapshot.forecast_result.result_sha256`；publication registry追加后置只读→清理需先chmod；narrative多视图support需显式`citation_view`消歧（既有契约行为）。
- 验证：W20两文件**17 passed**；回归（recognition_bridge+DU11 wire/context/consumption+support_diagnostics+W20）**98 passed in 18.15s**；ruff clean。
- 提交：A=`c71b79e2`，B=`65af44b9`。暂不推远端（工区无remote配置，交接时核实记录）。

## 2026-10-28 作者C节完成（交接）

- 独立初审：S1（需求符合度/架构/边界语义）报2项P0（F1 /4能力位误聚合可被判used、F2 elimination约束漏出wired闭包）+F3/F4及P3备注；S2（测试真实性/错误路径/清理）无P0、5项P1（断言弱/错误路径未测）。初审原文落盘`delivery/w20-rf-adoption/review/initial.{md,json}`。
- 修复（8b221153）：`_span_support_use`按reader契约重写（仅support授予支撑、context/unresolved绑定被标记不服从、/4未分组=unresolved）；约束索引与引擎`_constraint_uses`逐类型同构（elimination/sum_cap/linked_ratio）；`receipt_formula_refs_missing`宽松记录；KNOWN_CONSUMPTION_FIELDS对齐/3；/3回退parent_source_refs；删除items_capped；--pretty独占创建；新增/4三态、约束三形状、formula_refs缺/错、CLI失败分支、wire拒绝链路、n/2n强化（t1>0.02下限）、BIREN字节级对比、offline_guard文档声明。
- 独立复审：全新agent逐条核销14项全FIXED+独立探针（含引擎`parameter_uses`交叉验证），新发现仅4项P3备注，**OPEN_findings=[]，verdict PASS**。落盘`delivery/w20-rf-adoption/review/final.{md,json}`。
- 最终实测：单元24 passed（1.80s）、e2e 2 passed（5.98s）、回归106 passed（6.25s）、ruff clean；e2e背靠背重跑无残留。
- 交付：`delivery/w20-rf-adoption/handoff.{md,json}`（tested_code_commit=reviewed_code_commit=8b221153）。
- 推送：分支`codex/w20-rf-adoption-20261028`推至origin。

## 2026-10-29 R1返工（ROOT验收CHANGES_REQUESTED → 修复）

- ROOT返工单三项：RF-R1/P1 receipt仅查键存在未验整链；RF-R2/P2 同span多路径只留首条；RF-R3/P2 gzip绕过字节上限。ROOT证据：rf-review.{md,json}+rf-evidence/probe.py（本机重放确认）。
- RED：10个新测试失败记录（链5例/聚合3例/gzip2例，含截断gzip未捕获EOFError崩溃）。
- 修复：(1) `_evaluate_dependency`重写为共享receipt-resolution：span材料→canonical parent经capture映射到RF本地source→提供source_id/locator/parser与运输span逐边核对→claim归属/材料/target边→param存在→run公式边；缺hash仍宽松unknown（链走span自身parent哈希）；新增命名码receipt_source_mismatch/receipt_span_hash_mismatch/receipt_locator_mismatch/receipt_parser_mismatch/receipt_claim_source_mismatch/receipt_claim_material_mismatch/receipt_claim_target_mismatch/span_material_not_provided。(2) span按canonical聚合全部intact路径cited_by并集+内容排序去重，invalid路径保留各自诊断（span_dependencies_aggregated info替换误导性的"several receipts"）；顺序/拆分回执不变性测试。(3) `_gunzip_bounded`流式解压最多limit+1即命名resource_limit，截断/损坏→input_decompress_failed，失败不留半输出。
- ROOT探针重放：foreign_span→unverifiable+receipt_span_hash_mismatch；wrong_explicit_source_id→unverifiable+receipt_source_mismatch；two_valid_bindings→used+slot_years[2026,2027]；gzip_bound→rejected resource_limit。
- 实测：单元34+e2e 2=36 passed（7.14s）；回归106 passed；ruff clean。
## 2026-10-29 R1返工收尾（复验PASS）

- 独立复审第一轮（a1edda18）：三项ROOT返工全FIXED，但新发现[P2] F1——/3多父投影parent_sha固定取refs[0]，span实际父在refs[1]时合法回执被误判unverifiable（三条假诊断）。OPEN=[F1]。
- 修复（e4657377）：span_material按每个span自身source_id在(source_ref+parent_source_refs)解析实际父；span展示字段同源。新增RED→GREEN测试test_projected_multi_parent_context_resolves_actual_span_parent（真实validate_narrative_response+consume+run_forecast链）。
- 独立复审第二轮（e4657377）：F1 FIXED、全部探针无回归、F2裁定不阻塞，OPEN_findings=[]，verdict PASS。记录落盘delivery/w20-rf-adoption/review/rework-review.md；原initial/final审查保留。
- 最终实测（复审agent）：W20全量37 passed（5.81s）；回归106 passed（3.44s）；ruff clean；工区clean。
- handoff.md/json刷新：tested/reviewed_code_commit=e4657377，文件SHA按e4657377字节更新（README与e2e未改动保留原SHA），补rework节与RF-R1/R2/R3逐项PASS。
## 2026-10-29 R2定点补完（ROOT第二轮返工）

- ROOT返工单两项：RF-R2-01/P1 claim实际材料边缺失（同源两次consume、同claim_id/param、不同span材料，A forecast配B receipt仍判used）；RF-R2-02/P2 19B坏DEFLATE抛zlib.error逃逸为exit 1。
- RED：3个测试失败记录（材料交换/矛盾、坏DEFLATE；多证据正例先绿作守护）。
- 修复：(1) `_evaluate_dependency` claim材料边——receipt引用的claim按consume合同（一次绑定新建唯一claim：locator=span定位[投影为source_locator]、excerpt=raw_text、excerpt_sha=text_sha256(raw_text)）核对locator与excerpt_sha256；矛盾→receipt_claim_material_mismatch unverifiable；claim缺locator/excerpt_sha→material_field_missing_unknown info宽松；/3投影按structured_value.source_locator解析。(2) `_gunzip_bounded` except加zlib.error（不捕全部异常）→input_decompress_failed，exit 2无半输出。
- ROOT探针重放：material_swap→unverifiable+receipt_claim_material_mismatch；same_material_positive→used；bad_deflate→rejected input_decompress_failed。
- 测试：矛盾用例改为直接改最终产物内嵌input_document（引擎会拒绝自相矛盾claim，观察者面对任意产物+回执组合）；不变量测试覆盖同capture两种span两次真实consume交换、locator/excerptSHA矛盾、合法多证据/多路径（同参数两span两claim均used）、缺可选字段unknown。
- 实测：W20全量41 passed（5.50s）；回归106 passed；ruff clean。
## 2026-10-29 R2定点补完收尾（复审PASS）

- 独立复审（956b51d4）：RF-R2-01/RF-R2-02 均 FIXED（9组独立探针：material_swap unverifiable、同材料 used、/3多父与多证据正例无误伤、19B坏DEFLATE exit2命名、strip语义与引擎恒等）；新发现[P3] /1伪投影键误报边界。OPEN=[P3]。
- P3收敛（f75c9fe2）：span_material按context schema判projectedness（与consume适配器同规则），键存在判断移除；守护测试就位。同复审agent复验：P3 FIXED、全部探针零回归、OPEN=[]、verdict PASS。
- 复审指出的先在墙钟flake（scaling的t1>0.02下限快机器偶发击穿）收敛为恒执行的比例+绝对余量断言；W20套件5次连跑稳定42 passed。
- 记录落盘delivery/w20-rf-adoption/review/rework-r2-review.md；此前各轮审查保留。
- handoff.md/json刷新：tested/reviewed_code_commit=f75c9fe2；audit/cli/单测SHA按新字节更新；requirements补RF-R1/R2/R3（ROOT确认关闭）与RF-R2-01/02（PASS）。
- 推送：分支codex/w20-rf-adoption-20261028推至收尾commit。STOP等ROOT接收。

## 2026-11-28 修正 CI 中的复杂度测量

- RF `c03e9480` 的 Linux Hosted CI 在 W20 墙钟比值断言失败。耗时约 0.024 秒与 0.163 秒；断言把宿主调度时间计入算法成本。隔离复验的原审计实现对 2,400 到 4,800 组输入，证据记录读取为 14,400 到 28,800，参数 9,600 到 19,200，来源 12,000 到 24,000。
- 对原审计路径统计每种输入记录的字段访问次数。保留输入规模、输出规模、超出最大条数时的 `resource_limit` 和正常结果的限额信息。无生产代码改动。
- 负向复验把来源到声明的索引查询临时换成逐来源扫描全部声明。在 128 组输入上，两种实现的规范报告字节相同。规模翻倍使声明读取由 5,774,400 次增至 23,068,800 次，新增回归按预期失败。恢复原代码后，原生 Linux 的 W20 单元加端到端共 42 项通过。
