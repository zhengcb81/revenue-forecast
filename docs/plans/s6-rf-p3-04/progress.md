# P3-04 本仓实施与测试

**当前状态** P3-04 已验收并入远端 main，正式源码为 a5d5444。当前入口为本文末尾的最终回执。此处以上状态为准，其余记录为执行历史。

2026-11-28 在 `C:/Temp/s6a/rf3` 基于已验证的 RF 提交开展工作。这次在 Windows 使用隐藏的 GUI Python、显式无窗的 CLI 子进程和独立临时状态。未启动调度任务，未调用真实数据服务，未部署到已安装技能。

- RED 来自正式安装器的临时安装。扫描实际安装的 `rf_job_facade.py` 报出两个 AT-08 测试替身。同期源树的真实作业链正向用例通过。收据为 `C:/Temp/s6a/rf-p3-doubles-proof/red-confirmed.xml`。
- GREEN 共 46 项，38.11 秒。源树和已安装的 `rf-job` 都正常执行三个公开阶段。首次提交只派发一次，重复提交返回同一作业、没有重复派发。输入来源变化，新作业在来源阶段正确失败。
- 真实强停覆盖阶段派发的前后两种情形。新进程按原作用域读回同一中断阶段和原费用未知事实，多次读回不产生新派发或修改日志。其余用例覆盖锁竞争、阶段恢复、费用和技能安装器。收据为 `C:/Temp/s6a/rf-p3-doubles-proof/final.xml`。
- 交接总控按本分支精确提交查阅。待合并部分是本轮阶段执行接口及测试隔离，文件拆分的后续步骤保留在本仓计划。

## 作业列表的中断恢复

以 `6a581b128b55eb97ae9effdc194de9ab140306fc` 为隔离起点。真实公开 CLI 使用本地来源夹具和原预测、发布审核入口。先提交一个作业，再追加模拟强停留下的索引尾部，然后提交第二个作业。原版本中，半行导致第二个已确认作业脱离列表，截断 UTF-8 和非对象行各使列表退出 3。三例均可从原号查询，重复提交仍不派发。

`rf_job_index.py` 统一拥有该顺序索引的二进制追加与逐行读取。追加使用既有普通文件端口，保留历史字节，缺少换行时补一个分隔符，再落盘完整新记录。读取跳过无法解析的行及无有效作业号的记录，对重复号保留首次出现顺序，不写回历史。文件 I/O 错误沿原 CLI 异常路径回告。幂等索引、原作业状态、成本及阶段调用继续由现有作业所有者负责。

原生 Linux 四进程定向 **57 项通过**，运行了旧作业恢复、真实强停、费用、安装包和架构测试。新增覆盖底层目录误作索引的真实 I/O 错误、历史 CRLF 重复条目、旧字节保留、追加一条有效新记录及双次冷读。证据为 `C:/Temp/s6a/rf-p3-index-proof/index-native-red.xml` 和 `index-native-green.xml`。正式并线、部署由总控根据同版证据处理。

## 2026-11-29　P3-04 续做

无窗 v2 确认实际远端主线，短路径独立克隆和检出通过。按 M05 与反伪解耦规则冻结四个工作面。首先验证计算内核、已发布输出和结果校验的依赖方向。

### 纯预测、正式发布和签名边界

新增 B01 在真实独立解释器中阻断报告、注册、子进程与网络，用现有卷量模型样本跑完整计算。原版会在导入内核时触及 subprocess。新版由纯内核计算和负责签名进程的传输协作者分别提供职责，正式发布由应用使用原有强校验、收据和目录所有者。内核产出独立的归一化输入副本，正式结果与回测引用这份实际计算过的文档。

在隔离证据根执行原生 Windows 160 项、15 个子项通过，覆盖发布、签名、回测、旧正式入口和纯计算。初轮 GUI Python 默认标准输入句柄触发 WinError 50，经隔离测试宿主显式 stdin 修复后复验。Ruff 检查通过。证据为 C:/Temp/s6a/rf-p304-proof/engine-boundary-red.xml 与 engine-pure-green.xml。后续继续拆输出校验、目录与作业。

### 正式输出校验与 Markdown 渲染分离

独立解释器拒绝加载发布应用、签名或 Markdown 实现时，正式输出校验可以核验同一例真实计算结果并拒绝已改写的营业收入。原候选缺少可执行独立入口而失败。原生 Windows 140 项和 15 个子项通过。收据在 C:/Temp/s6a/rf-p304-proof/output-validation-red.xml 与 output-validation-accept.xml。Ruff 通过。

### 作业持久认领与目录分层

实际 rf-job CLI 在作业文件写入及列表写入分别失败。证据 C:/Temp/s6a/rf-p304-proof/job-boundary-red.xml 同时记录无写侧的 F4 冷读 RED。已有真实报告运行完全独立目录替身时，旧代码触及私有 `_node_ids`，见 catalog-port-red.xml。现已落保留原作业认领、读写解环和真实只读谱系接口。独立主流程仍使用原作业 repo、零费复用来源测试材料。

Ruff 已通过。带 pythonw 名称的初次宽套件遇到原发布和身份合同要求可信解释器名 python，另有测试捆绑已迁移的旧模块。先把这些测试接到各自实际 owner，使用私有控制台中的原生 python.exe 复验同版。仅在原 XML 及范围确认后生成可接收版本。P3-04 继续 OPEN。

原生 Windows 定向 13 项全通过。准确证据为 C:/Temp/s6a/rf-p304-proof/owners-native-focused.xml；同名 JSON 保留私有控制台证据。覆盖两种认领故障、实际强停、F4 冷读、目录薄协议、锁与原发布校验。宽套件达到 480 秒本机限制，Linux 复验分组及 wheel 验收继续独立推进。

### 独立运行包验证

- cfb7e734 定向 Windows 13 项通过。固定提交通过 `git archive` 在 Linux 本地文件系统复验，12 项通过，1 个 Windows 专属项跳过。Windows 和 Linux XML 分别为 C:/Temp/s6a/rf-p304-proof/owners-native-focused.xml 与 owners-linux-ext4.xml。原生产 Git 钩子均通过。
- 盘点表明该提交真实脚本 SCC 为 0，生产测试替身为 0。包搬迁在 C:/Temp/s6a/rf-p304-pkg 的独立分支进行，原候选保持洁净。源码起点无标准 wheel，证据 `wheel-red.json`。
- 初版标准 wheel 在独立原生 Windows venv 验证通过，`native-wheel.json` 记录 5 个命令和 13 次实际调用。正式预测校验、来源复用、三阶段原号、冷读及算费输出均通过。真实本地来源入口只派发一次，费用 0。最终版需结合后续改动重建并绑当前版本。
- 在包结构完成后，附件止血复验 `package-final-focus.xml` 记录 25 项通过，包括旧技能安装、F4 原作业、原子写和 B01/B02。

准确存储冷读及原反伪解耦和复杂度断言 9 项全绿，证据 C:/Temp/s6a/rf-p304-proof/final-rf-source-cold-fixed.xml。原生 Windows 全收集成功，4180 项，文件 package-collection-final.txt。已确认 ROOT 还需独审和托管 CI。

### 发布候选复现与双宿主同版验收

- `wheel-installed-b34-red.json` 用实际安装的 104a6f9d 包及正式 B34 保留回执，复现 wheel 找不到原源码路径。 `wheel-startup-red.json` 在同包内临时撤走真正 forecast_application.py，复现真实 console script 的启动失败未进入 F4。
- `wheel-final-windows.json` 和 `wheel-final-linux.json` 在与源树无关的空工作目录各执行 18 次实际原生入口。五个 CLI、原作业全阶段、0 美元、重复提交共用原号且只派发一次受控本地来源均通过。旧 B34 回执稳定重复，改动原阶段副本即拒且原回执不变。已安装 CLI 缺少真实依赖可以读回原 run/attempt、ModuleNotFoundError、startup-imports、同一版本，0 派发，秘密未进入输出或冷读。wheel SHA-256 为 `be31d9460a4a8a915be15cd79ea8017bca160d876d12e0c7537b220a9690aafd`。
- 图清点观测 169 个实际模块、0 导入环、0 跨 owner 私有导入、0 本地动态导入、0 搜索路径改写、0 生产测试替身。原阈值按真实路径迁移后的 184 个文件，0 复杂度增长，1 条原有聚合器记录。完整 Ruff 检查通过。
- 活跃交接候选保持总控独立复核及正式 CI 待定。受控证据根为 C:/Temp/s6a/rf-p304-proof。未调用供应商、修改已安装副本或调整实际调度。

### 原有行为保护与验收边界

- `wheel-final-byte-match.json` 将两份平台收据和正式候选树 7227d1ecf72531016a0997a68a278ac2b57e6dc3 绑定。164 个 Python 与来源身份数据文件逐字节一致。构建及安装均离线，旧来源实字节使用已经核验的旧发布提交。
- 原 B35 夹具以前覆盖 facade 私有索引。现在写临时真实 hash-chain 日志，再原样验证故障前拒绝读、成功读回相同捕获正文、链接拒绝、篡改及缺失来源。受影响组原生 Windows 99 项、Linux 102 项，Linux 包括原技能复制与接口核验。证据 `rf-package-review-real-ports.xml` 及 `rf-package-review-real-ports-linux.xml`。
- Windows 使用现有 Audit 原生公开录制入口通过旧版本 v1/v2 发布组合及两进程真实撤销复验。原取用的工作区和费用保持隔离。Linux 无该安装，传播范围收据将其留给组合宿主。源头、中断、重复与费用保持另在同版 wheel 与作业独立证据核验。
- 同环境完整脚本 mypy 对比落在 `mypy-review/mypy-104a6f9d-normalized-difference.json`。当前仍是 194 个继承诊断、0 个新诊断。原公开范围 22 源文件零诊断。原钩子 Ruff、公开 mypy、宿主假设都已通过。
- 归档和验收临时目录与用户实际技能分离。两份已用测试归档共 958,320,640 字节回收，保留小型可复查收据。

### 真实账目录冷读与全量检出差异

- `wheel-final-real-b34-windows.json` 使用已正式入册的真实 B34 公司报告、来源快照及原作业。旧绝对入口和最终 wheel 相同公开读操作均成功。计算和原文快照响应逐字节相同，作业/报告业务 JSON 相同，仅本次读取时间按协议变化。实际 7 份归档证明字节完全保留，无访问供应商和重复派发。该报告之前的失败草案曾明确撤回，保留正式成功事实。
- 本机现有矩阵在 43dc8869 按原 Windows 策略收集 4,131 项。首轮发现 48 个失败，4,088 项和 726 个子用例通过。保留原证据 `rf-package-full-windows/collected.json`、`executed.json` 和同根 `rf-package-full-windows.log`。
- 失败归因覆盖旧动态导入、旧源码位置、实际 owner 绑定已经改为静态导入、将迁移后的内部模块误当公开脚本，以及隔离稀疏检出未展开已追踪的 DU11 资料。实际源码修正已冻结在 5eba044d。恢复原调用路径、验证和负例，按正式失败集合定向复验。正常前推时原 smoke 识别了四条红例，未发布该草稿。

定向逐条对照首轮全量的 48 个失败。Windows 159 项及 183 个子用例通过，Linux 适用各项均通过。机器回执 rf-full-48-failures-recertified.json 列出两个平台无遗漏。DU11 复用 tests/fixtures/shared_reading_wire 原六份已追踪材料，与 PWF 冻结材料 SHA 一致。新位置下六例重新通过，不依赖按计划目录展开历史。代码相对 5eba044d 字节未变。最后的完整离线候选由干净检出的双平台托管矩阵验收。

### 总控发布验收

[PR #5](https://github.com/zhengcb81/revenue-forecast/pull/5) 的正式候选 `a97c7f5a54eaa859d93a0944d0e70c427804b9e1` 已通过[原生 Windows 与 Ubuntu 的完整质量和离线矩阵](https://github.com/zhengcb81/revenue-forecast/actions/runs/46270168795)。正常快进和推送前检查通过，远端 main 已读回精确版本。实施源仍为 `5eba044d83fd72a6d5e2b5290c4c234c6cdba358`，其后只补原有测试证据与公开入口适配。独立轮包、计算入口、原目录谱系、历史 B34 和同作业恢复有对应证据。正式调度和安装版本未切换。

当前验收范围为已并入的包、作业与读写所有权切片，以及 B-01、B-02、B-03 的本轮验证。P3-04 整卡继续开放，报告校验已拆到五个事实校验模块。剩余的端到端日志组合验证和全量 mypy 存量清理按后续阶段验收。公开 22 文件 mypy 范围绿色与全源码无新增诊断均不能代替整仓清零。

### P3-04g 目录只读进程的导入隔离

独立复审发现，目录谱系虽然接受两方法只读接口，导入计算谱系时仍通过发布登记模块取哈希。发布登记同时加载正式输出校验、日志和状态路径，普通端口替换测试未阻断这些导入。

真实 Windows 子进程以空目录启动，阻断发布、可变存储、日志、CLI、网络和子进程模块后，旧版在导入发布登记模块时失败。调整后直接从既有哈希所有者读取同一个函数。子进程用两方法端口读回原计算链，与正常目录结果相等；原输入内容改动时仍拒绝，隔离工作目录无新增文件。既有 B35、B37、目录和边界套件合计 134 项通过，无跳过。收据为 C:/Temp/s6a/rf-p304-proof/p3-lineage-pure-red.xml 和 p3-lineage-pure-green.xml。候选待总控独审及同版托管验证。

### 目录只读调用组合复验

[PR #6](https://github.com/zhengcb81/revenue-forecast/pull/6) 的 `7d1ee89e9ca24079f614ebbae2fda71a1e3b5dee` 通过[Windows 与 Linux 正式 CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/46272284479)。合并前使用 CWP `5c1c37a8b`、本 RF 候选、FF `a2c2fc5c` 与 ET `f4edcb85` 在独立 Linux 文件树跑同一公开来源套件，32 项全部实际执行并通过，源码及原件不改，隔离的业务临时根已回收。验收记录在 C:/Temp/s6a/cwp-pdf-evidence/rf-next-ext4-current-14。随后按原钩子正常快进 main，正式调度和技能安装未切换。

### P3-04h 作业门面的存储封装

在已发布基线 `764ce491404ab4ff0097b5ce52dc422847a1a40a` 的真实 Python 作业门面上，从公开的 `store` 属性直接写出未经登记的 `job.json`。隔离复现确认文件存在，登记索引不存在。调用方可以绕过提交时的身份、预算与幂等登记流程。

门面现私有持有本仓作业仓储；公开提交、状态、列表和恢复方法不变。业务 CLI 已走这些公开方法。需要故障注入的本仓测试直接构造自己的隔离仓储，仍核对原数据、原锁和恢复语义。阶段执行替身留在测试中，受信的阶段组合入口继续由作业 owner 控制。

原生 Windows 定向 83 项通过，其中源码入口和独立技能副本的真实 CLI 作业均执行。5 项既有 POSIX 链接和 FIFO 案例在 Windows 不适用，保留后续原生 Linux 验证。RED、真实写入和 GREEN 收据在 C:/Temp/s6a/rf-p304-proof/p3-764-facade-red.xml、p3-764-facade-red-state.json 和 p3-764-facade-green.xml。同版托管与最终 wheel 验收待结合本次提交绑定。

### P3-04 已验收并入远端 main

正式源码为 `a5d5444124252895cd157f848adbbf90e55ea5dd`。从已发布的 `764ce49` 正常快进，原推送前 Ruff 和 12 项烟雾检查通过。独立审查核对正式门面与调用方。公开作业提交、原作业恢复、预算和登记语义保留。

- B01、B02 在独立解释器通过。计算内核不导入发布、持久化、子进程或网络。目录投影以两方法只读端口复算同一档案，输入改动仍能查明。
- 精确源码 Windows 定向 83 项通过。5 项平台专属链接与 FIFO 案例在原生 Linux 与 B01/B02 独立进程一起实际运行，合计 8 项。生产 184 个模块的架构扫描无运行环、跨模块私有引用或同包延迟导入。
- B03 在无源码目录实装精确源码的 wheel，18 个真实命令路径通过。旧 B34 文件与已付账保持，篡改时拒绝。离线夹具仅一次本地回环来源派发，费用为零。Windows 同时原生复验旧脚本与独立技能布局。
- [PR #7](https://github.com/zhengcb81/revenue-forecast/pull/7) 的 [同版 Windows 与 Ubuntu CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/46279600192) 已通过。与本提交有关的跨仓原文和摘要命令单测实跑通过。上一源码版完整跨仓 32 项已通过，新版整组首跑到墙钟限额前未产出完整计数，记录为未完成。正式跨仓全链路和部署复验按 Phase 5 继续。
- 全树类型存量、SLO 和全入口 F4 留痕等继续按 Phase 4 验收。生产定时任务和全局技能版本本次未切换。

## 本地来源准备计量回执

[PR #9](https://github.com/zhengcb81/revenue-forecast/pull/9) 已并入 `afd19f08`。冻结 `cdb750a0` 通过[正式双平台 CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/47031156759)，本地 101 个测试覆盖公开日志及初次 CI 的复杂度失败。基础行为独审 61 项，CWP→FF→RF 隔离公开路径两项保留实际失败与零下载。CWP 的最终正式验收由总控记录。

## 2026-12-04 · RF-G09/G10 已验收并线

同口径单年和跳年历史可正常出具结果，保留实际观测年份。只覆盖基准期的披露用于预测时，结构化局限和正式报告标出外推假设。完整历史控制组的预测数字和摘要不变。来源、单位、信息日及真实证据边界仍由原合同校验。 [施工交接与独审](../s6-g8-rf-history-20261203/review/rf-g09-10/handoff.md)

冻结候选 `378ea192701b13177b60320aeb40d6abad031269` 的正式验证 Windows 4,158 项、Ubuntu 4,161 项，各另 731 个子用例通过。对照最新主线，差异集中在 CI 调度及 PWF，正式 `verify` 执行主体、依赖、Python、平台和受测业务源码及测试一致。合并后继续引用既有双平台成功回执。 [双平台验证](https://github.com/zhengcb81/revenue-forecast/actions/runs/47224059539) · [发布 PR #11](https://github.com/zhengcb81/revenue-forecast/pull/11)

正式合并提交 `3c222548f45ff7f6eaf4c2b366858c9d1c3fd555`。验收计入 RF-G09/G10；RF-G11 按发行人和信息日所属边界另行实施。
