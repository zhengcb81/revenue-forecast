# RF Planning Canonical 状态入口

> 本文件是 revenue-forecast 仓唯一 canonical planning 状态入口（由 RF-PLAN-WORKTREE-CLOSEOUT 卡固定，2026-11-14）。
> 根 `task_plan.md` / `progress.md` / `findings.md`、`docs/plans/mb11-rf-2026-11-11/`、`docs/plans/w20-rf-adoption-2026-10-28/`
> 等一律视为历史或子计划；状态冲突按本节登记的提交与 handoff 绑定 ref 对齐。
> 状态词统一使用：PLANNED / IN_PROGRESS / BLOCKED / REVIEWED / MERGED / CLOSED。

## 2026-12-28 IQS v4.2.0 85 家最优与次优标的 Revenue-Forecast 逐家精研队列（主线）

> 状态：`PLANNED`（2026-12-28 立项，源自 `invest-quick-scan@cf5faea` 85 家真实外部 LLM 补测审计 `reports/2026-12-28_v420_top85_live_retest/`，覆盖 **最优 48 家 + 次优 37 家 = 85 家**，有效评分覆盖率 97.0%、2,729 条核验 URL、`StockWiki` 压缩告警 `false`）。
> **单家执行 SOP**：按 `P0 -> P1 -> P2 -> P3` 顺序逐家领取 → 先由 `filing-fetch` / `company-wiki` 补齐官方年报/季报/业绩会原件 → 运行 `revenue-forecast` 产出可审计分部收入模型与不可变快照 → 如需全流程验收则跑 `revenue-forecast-audit` → 完成后在本表勾选 `[x]` 并填写快照日期与核心结论。
> **队列总览**：共 **85 家**（最优 48 · 次优 37）｜P0 高确信强验证 **31 家**（全员已入 StockWiki Batch 1/2）｜P1 基本验证/维持观察 **33 家**｜P2 回落/偏弱待复核 **12 家**｜P3 排雷/封顶先核查 **9 家**。当前进度：**`0 / 85`**（注：`603259.SH` 药明康德曾有 W12 历史模型，本队列统一按 2026 财年新口径重跑）。

### P0 — 第一梯队：高确信强验证（31 家 = 20 家最优强确认 + 11 家次优逆袭黑马，全部已提交 StockWiki Batch 1/2，优先逐家建模）

| 序 | 状态 | 实测排名 | 代码 | 公司 | 市场 | 原层级 | 实测质量 | 实测吸引 | AI冲击 | 审计判定 | StockWiki | RF 进度/备注 |
|---:|:---:|---:|---|---|---|---|---:|---:|---:|---|---|---|
| 1 | [ ] | #1 | `SPGI` | 标普全球(S&P Global) | 美股 | 次优 | 7.80 | 7.34 | 7.33 | 次优逆袭·建议提级 | 已建档 | FY25 10-K已入CWP，可直跑RF |
| 2 | [ ] | #2 | `ISRG` | Intuitive Surgical | 美股 | 次优 | 7.59 | 6.12 | 7.67 | 次优逆袭·建议提级 | 已建档 | FY25 10-K已入CWP，可直跑RF |
| 3 | [ ] | #3 | `03606.HK` | 福耀玻璃(H) | 港股 | 次优 | 7.58 | 6.93 | 7.50 | 次优逆袭·建议提级 | 已建档 | FY25 HKEX年报已入CWP，可直跑RF |
| 4 | [ ] | #4 | `ICE` | 洲际交易所(ICE) | 美股 | 最优 | 7.57 | 6.75 | 7.17 | 最优确认·强证据 | 已建档 | FY25 10-K已入CWP，可直跑RF |
| 5 | [ ] | #5 | `000333.SZ` | 美的集团(A) | A股 | 最优 | 7.54 | 6.66 | 7.67 | 最优确认·强证据 | 已建档 | FY25年报已入CWP，可直跑RF |
| 6 | [ ] | #7 | `MSFT` | 微软(MSFT) | 美股 | 最优 | 7.34 | 6.26 | 7.17 | 最优确认·强证据 | 已建档 | FY26 10-K已入CWP，可直跑RF |
| 7 | [ ] | #8 | `EUZ.DE` | Eckert & Ziegler | 欧亚全球 | 最优 | 7.34 | 5.21 | 7.83 | 最优确认·强证据 | 已提交(needs_input) |  |
| 8 | [ ] | #9 | `688188.SH` | 柏楚电子 | A股 | 次优 | 7.33 | 6.56 | 7.50 | 次优逆袭·建议提级 | 已建档 | FY25年报已入CWP，可直跑RF |
| 9 | [ ] | #10 | `01681.HK` | 康臣药业 | 港股 | 次优 | 7.27 | 7.04 | 6.83 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 10 | [ ] | #11 | `09987.HK` | 百胜中国 | 港股 | 次优 | 7.21 | 7.14 | 6.83 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 11 | [ ] | #12 | `VRT` | Vertiv | 美股 | 次优 | 7.18 | 6.51 | 8.67 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 12 | [ ] | #13 | `002415.SZ` | 海康威视 | A股 | 次优 | 7.09 | 6.14 | 7.17 | 次优逆袭·建议提级 | 已建档 | FY25年报已入CWP，可直跑RF |
| 13 | [ ] | #14 | `LSEG.L` | 伦交所集团(LSEG) | 欧亚全球 | 最优 | 7.07 | 7.03 | 7.67 | 最优确认·强证据 | 已提交(needs_input) |  |
| 14 | [ ] | #15 | `601965.SH` | 中国汽研 | A股 | 最优 | 7.07 | 6.83 | 7.83 | 最优确认·强证据 | 已建档 | FY25年报已入CWP，可直跑RF |
| 15 | [ ] | #16 | `00005.HK` | 汇丰控股 | 港股 | 次优 | 7.06 | 7.00 | 6.67 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 16 | [ ] | #17 | `CHKP` | Check Point Software | 美股 | 最优 | 7.02 | 4.04 | 7.50 | 最优确认·强证据 | 已提交(needs_input) |  |
| 17 | [ ] | #18 | `RPRX` | Royalty Pharma | 美股 | 次优 | 6.99 | 6.25 | 7.67 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 18 | [ ] | #19 | `DSY.PA` | 达索系统(Dassault Systèmes) | 欧亚全球 | 最优 | 6.95 | 5.38 | 7.00 | 最优确认·强证据 | 已提交(needs_input) |  |
| 19 | [ ] | #20 | `00270.HK` | 粤海投资 | 港股 | 次优 | 6.94 | 6.87 | 8.17 | 次优逆袭·建议提级 | 已提交(needs_input) |  |
| 20 | [ ] | #21 | `V` | Visa | 美股 | 最优 | 6.93 | 7.14 | 7.83 | 最优确认·强证据 | 已提交(needs_input) |  |
| 21 | [ ] | #24 | `600989.SH` | 宝丰能源 | A股 | 最优 | 6.91 | 5.46 | 7.00 | 最优确认·强证据 | 已提交(needs_input) |  |
| 22 | [ ] | #25 | `002901.SZ` | 大博医疗 | A股 | 最优 | 6.91 | 5.81 | 7.00 | 最优确认·强证据 | 已提交(needs_input) |  |
| 23 | [ ] | #26 | `01651.HK` | 津上机床中国 | 港股 | 最优 | 6.90 | 6.92 | 8.33 | 最优确认·强证据 | 已提交(needs_input) |  |
| 24 | [ ] | #28 | `02268.HK` | 药明合联 | 港股 | 最优 | 6.90 | 6.32 | 7.67 | 最优确认·强证据 | 已提交(needs_input) |  |
| 25 | [ ] | #29 | `WISE.L` | Wise | 欧亚全球 | 最优 | 6.88 | 6.60 | 6.60 | 最优确认·强证据 | 已提交(needs_input) |  |
| 26 | [ ] | #31 | `ADYEN.AS` | Adyen | 欧亚全球 | 最优 | 6.86 | 6.20 | 8.00 | 最优确认·强证据 | 已提交(needs_input) |  |
| 27 | [ ] | #32 | `SNPS` | 新思科技(Synopsys) | 美股 | 最优 | 6.85 | 6.75 | 8.17 | 最优确认·强证据 | 已提交(needs_input) |  |
| 28 | [ ] | #33 | `002003.SZ` | 伟星股份 | A股 | 最优 | 6.81 | 6.34 | 7.17 | 最优确认·强证据 | 已建档 | FY25年报已入CWP，可直跑RF |
| 29 | [ ] | #36 | `300573.SZ` | 兴齐眼药 | A股 | 最优 | 6.75 | 5.72 | 6.67 | 最优确认·强证据 | 已提交(needs_input) |  |
| 30 | [ ] | #41 | `603871.SH` | 嘉友国际 | A股 | 最优 | 6.64 | 6.81 | 7.83 | 最优确认·强证据 | 已提交(needs_input) |  |
| 31 | [ ] | #42 | `002028.SZ` | 思源电气 | A股 | 最优 | 6.64 | 5.94 | 7.50 | 最优确认·强证据 | 已建档 | FY25年报已入CWP，可直跑RF |

### P1 — 第二梯队：最优基本验证 & 次优维持观察（33 家 = 17 家最优 + 16 家次优，按实测质量顺位逐家建模）

| 序 | 状态 | 实测排名 | 代码 | 公司 | 市场 | 原层级 | 实测质量 | 实测吸引 | AI冲击 | 审计判定 | StockWiki | RF 进度/备注 |
|---:|:---:|---:|---|---|---|---|---:|---:|---:|---|---|---|
| 32 | [ ] | #6 | `CSU.TO` | Constellation Software | 欧亚全球 | 最优 | 7.43 | 5.45 | 5.50 | 最优基本验证 | 待入池 |  |
| 33 | [ ] | #22 | `03978.HK` | 卓越教育集团 | 港股 | 次优 | 6.93 | 6.62 | 5.50 | 次优维持观察 | 待入池 |  |
| 34 | [ ] | #23 | `207940.KS` | 三星生物 | 欧亚全球 | 次优 | 6.92 | 6.61 | 8.33 | 次优维持观察 | 待入池 |  |
| 35 | [ ] | #27 | `02888.HK` | 渣打集团 | 港股 | 最优 | 6.90 | 7.63 | 6.33 | 最优基本验证 | 已提交(needs_input) |  |
| 36 | [ ] | #30 | `02378.HK` | 保诚 | 港股 | 最优 | 6.87 | 7.25 | 6.00 | 最优基本验证 | 待入池 |  |
| 37 | [ ] | #34 | `00945.HK` | 宏利金融-S | 港股 | 次优 | 6.75 | 6.43 | 6.67 | 次优维持观察 | 待入池 |  |
| 38 | [ ] | #35 | `02057.HK` | 中通快递-W | 港股 | 次优 | 6.75 | 7.01 | 7.17 | 次优维持观察 | 待入池 |  |
| 39 | [ ] | #37 | `WSP.TO` | WSP Global | 欧亚全球 | 次优 | 6.74 | 5.65 | 7.00 | 次优维持观察 | 待入池 |  |
| 40 | [ ] | #38 | `600690.SH` | 海尔智家(A) | A股 | 最优 | 6.74 | 5.43 | 6.17 | 最优基本验证 | 待入池 |  |
| 41 | [ ] | #39 | `01789.HK` | 爱康医疗 | 港股 | 次优 | 6.73 | 7.13 | 7.67 | 次优维持观察 | 待入池 |  |
| 42 | [ ] | #40 | `GOOGL` | Alphabet | 美股 | 次优 | 6.68 | 6.55 | 7.17 | 次优维持观察 | 待入池 |  |
| 43 | [ ] | #43 | `300750.SZ` | 宁德时代(A) | A股 | 最优 | 6.63 | 6.24 | 7.33 | 最优基本验证 | 已提交(needs_input) |  |
| 44 | [ ] | #44 | `ALNY` | Alnylam | 美股 | 最优 | 6.61 | 6.86 | 8.00 | 最优基本验证 | 已提交(needs_input) |  |
| 45 | [ ] | #45 | `IQV` | 艾昆纬(IQVIA) | 美股 | 次优 | 6.56 | 6.91 | 6.67 | 次优维持观察 | 待入池 |  |
| 46 | [ ] | #46 | `06936.HK` | 顺丰控股(H) | 港股 | 次优 | 6.55 | 6.24 | 6.83 | 次优维持观察 | 待入池 |  |
| 47 | [ ] | #47 | `600309.SH` | 万华化学 | A股 | 次优 | 6.54 | 6.33 | 7.67 | 次优维持观察 | 待入池 |  |
| 48 | [ ] | #48 | `AMZN` | Amazon | 美股 | 最优 | 6.52 | 5.82 | 7.83 | 最优基本验证 | 待入池 |  |
| 49 | [ ] | #49 | `NOW` | ServiceNow | 美股 | 次优 | 6.49 | 6.33 | 6.33 | 次优维持观察 | 待入池 |  |
| 50 | [ ] | #50 | `UBER` | 优步(Uber) | 美股 | 最优 | 6.49 | 7.13 | 5.40 | 最优基本验证 | 待入池 |  |
| 51 | [ ] | #51 | `002372.SZ` | 伟星新材 | A股 | 次优 | 6.47 | 4.28 | 6.83 | 次优维持观察 | 待入池 |  |
| 52 | [ ] | #52 | `603259.SH` | 药明康德 | A股 | 最优 | 6.41 | 6.81 | 7.50 | 最优基本验证 | 已建档 | 有W12历史快照，待2026重跑 |
| 53 | [ ] | #53 | `TOST` | Toast | 美股 | 最优 | 6.40 | 6.42 | 6.83 | 最优基本验证 | 待入池 |  |
| 54 | [ ] | #54 | `SLB` | SLB (斯伦贝谢) | 美股 | 最优 | 6.40 | 5.46 | 6.50 | 最优基本验证 | 待入池 |  |
| 55 | [ ] | #55 | `GEV` | GE Vernova | 美股 | 次优 | 6.38 | 7.11 | 8.67 | 次优维持观察 | 待入池 |  |
| 56 | [ ] | #56 | `BANB.SW` | 巴亨控股(Bachem) | 欧亚全球 | 次优 | 6.37 | 4.08 | 7.00 | 次优维持观察 | 待入池 |  |
| 57 | [ ] | #57 | `02111.HK` | 超盈国际控股 | 港股 | 最优 | 6.34 | 6.62 | 6.33 | 最优基本验证 | 待入池 |  |
| 58 | [ ] | #58 | `600987.SH` | 航民股份 | A股 | 次优 | 6.33 | 6.23 | 6.50 | 次优维持观察 | 待入池 |  |
| 59 | [ ] | #59 | `09985.HK` | 卫龙美味 | 港股 | 最优 | 6.29 | 5.65 | 7.33 | 最优基本验证 | 已提交(needs_input) |  |
| 60 | [ ] | #60 | `00667.HK` | 中国东方教育 | 港股 | 最优 | 6.26 | 5.72 | 5.50 | 最优基本验证 | 待入池 |  |
| 61 | [ ] | #61 | `600566.SH` | 济川药业 | A股 | 次优 | 6.18 | 5.92 | 6.17 | 次优维持观察 | 待入池 |  |
| 62 | [ ] | #62 | `2360.TW` | 致茂电子(Chroma ATE) | 欧亚全球 | 最优 | 6.17 | 5.71 | 8.50 | 最优基本验证 | 待入池 |  |
| 63 | [ ] | #63 | `002322.SZ` | 理工能科 | A股 | 最优 | 6.09 | 6.36 | 7.17 | 最优基本验证 | 待入池 |  |
| 64 | [ ] | #64 | `300037.SZ` | 新宙邦 | A股 | 最优 | 6.08 | 6.55 | 8.50 | 最优基本验证 | 待入池 |  |

### P2 — 第三梯队：实测显著回落 & 次优偏弱待复核（12 家 = 5 家最优 + 7 家次优，建模前先核原件变动原因）

| 序 | 状态 | 实测排名 | 代码 | 公司 | 市场 | 原层级 | 实测质量 | 实测吸引 | AI冲击 | 审计判定 | StockWiki | RF 进度/备注 |
|---:|:---:|---:|---|---|---|---|---:|---:|---:|---|---|---|
| 65 | [ ] | #65 | `00315.HK` | 数码通电讯 | 港股 | 次优 | 5.96 | 5.93 | 7.00 | 次优偏弱·继续观望 | 待入池 |  |
| 66 | [ ] | #66 | `00522.HK` | ASMPT | 港股 | 最优 | 5.95 | 6.99 | 7.83 | 实测显著回落·复核 | 待入池 |  |
| 67 | [ ] | #67 | `603558.SH` | 健盛集团 | A股 | 次优 | 5.94 | 5.61 | 6.67 | 次优偏弱·继续观望 | 待入池 |  |
| 68 | [ ] | #68 | `03998.HK` | 波司登 | 港股 | 次优 | 5.92 | 5.75 | 6.33 | 次优偏弱·继续观望 | 待入池 |  |
| 69 | [ ] | #69 | `06601.HK` | 朝云集团 | 港股 | 次优 | 5.89 | 5.98 | 6.83 | 次优偏弱·继续观望 | 待入池 |  |
| 70 | [ ] | #70 | `UMG.AS` | 环球音乐(Universal Music) | 欧亚全球 | 最优 | 5.78 | 6.50 | 6.33 | 实测显著回落·复核 | 待入池 |  |
| 71 | [ ] | #71 | `03339.HK` | 中国龙工 | 港股 | 最优 | 5.64 | 6.60 | 7.50 | 实测显著回落·复核 | 待入池 |  |
| 72 | [ ] | #72 | `VST` | Vistra Corp | 美股 | 最优 | 5.63 | 7.05 | 8.83 | 实测显著回落·复核 | 待入池 |  |
| 73 | [ ] | #73 | `01763.HK` | 中国同辐 | 港股 | 次优 | 5.48 | 5.86 | 7.33 | 次优偏弱·继续观望 | 待入池 |  |
| 74 | [ ] | #74 | `SFZN.SW` | Siegfried | 欧亚全球 | 次优 | 5.43 | 4.90 | 7.33 | 次优偏弱·继续观望 | 待入池 |  |
| 75 | [ ] | #75 | `600267.SH` | 海正药业 | A股 | 次优 | 5.36 | 6.35 | 6.17 | 次优偏弱·继续观望 | 待入池 |  |
| 76 | [ ] | #76 | `600872.SH` | 中炬高新 | A股 | 最优 | 5.05 | 6.22 | 6.83 | 实测显著回落·复核 | 待入池 |  |

### P3 — 第四梯队：触发核心否决或透镜封顶（9 家 = 6 家最优 + 3 家次优，暂缓直接建模，须先走一手财报/法务排雷）

| 序 | 状态 | 实测排名 | 代码 | 公司 | 市场 | 原层级 | 实测质量 | 实测吸引 | AI冲击 | 审计判定 | StockWiki | RF 进度/备注 |
|---:|:---:|---:|---|---|---|---|---:|---:|---:|---|---|---|
| 77 | [ ] | #77 | `NEM.DE` | Nemetschek | 欧亚全球 | 最优 | 5.00 | 6.04 | 6.17 | 触发排雷/否决封顶 | 待入池 | 2026-12-28裁决:维持观察/限仓(AISCI_01，非CN/HK/US待人工核德股年报) |
| 78 | [ ] | #78 | `DE` | John Deere (迪尔) | 美股 | 次优 | 5.00 | 5.06 | 7.00 | 触发排雷/否决封顶 | 待入池 | 先排雷:AISCI_02 |
| 79 | [ ] | #79 | `00700.HK` | 腾讯控股 | 港股 | 最优 | 5.00 | 5.54 | 5.00 | 触发排雷/否决封顶 | 已提交(needs_input) | 2026-12-28一手26Q3核验:剔除预付算力FCF=+169亿/投资组合9026亿，改重分类降权非清仓 |
| 80 | [ ] | #80 | `01698.HK` | 腾讯音乐-SW | 港股 | 最优 | 5.00 | 6.14 | 4.17 | 触发排雷/否决封顶 | 待入池 | 2026-12-28一手20-F核验:15倍B类表决权属实，建议减仓至<=4-5% |
| 81 | [ ] | #81 | `237690.KQ` | ST Pharm | 欧亚全球 | 最优 | 4.78 | 6.00 | 7.50 | 触发排雷/否决封顶 | 已提交(needs_input) | 2026-12-28裁决:待补韩股DART一手年报核查(AIDDENAB_04_V4) |
| 82 | [ ] | #82 | `RDDT` | Reddit | 美股 | 最优 | 4.50 | 5.92 | 6.83 | 触发排雷/否决封顶 | 待入池 | 2026-12-28一手FY25 10-K核验:盈利转正+529.7M/OCF+690.9M，保留为限仓<=5-8% |
| 83 | [ ] | #83 | `TLX.AX` | Telix Pharma | 欧亚全球 | 最优 | 4.50 | 5.86 | 7.33 | 触发排雷/否决封顶 | 待入池 | 2026-12-28一手FY25 20-F核验:SEC传票属实+毛利跌12pt+现金骤降68%，确认剔除/降至0-2% |
| 84 | [ ] | #84 | `00855.HK` | 中国水务 | 港股 | 次优 | 4.50 | 5.21 | 8.17 | 触发排雷/否决封顶 | 待入池 | 先排雷:IQS_16 |
| 85 | [ ] | #85 | `META` | Meta Platforms | 美股 | 次优 | 4.50 | 4.24 | 7.00 | 触发排雷/否决封顶 | 待入池 | 先排雷:IQS_13/GOVFLAG_03 |

## 2026-11-25 F4 S3 / S4 来源与作业边界

当前切片 MERGED（9042f6e0，[CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/45573177121)）。包含 CWP 公开状态接线、已退休 canary 关闭执行、运行器尝试编号改为显式传递。真实本地组合与先红后绿证据见 [F4 S3 / S4 计划](docs/plans/f4-s3-rf-2026-11-25/task_plan.md)。目录纯投影反向加载切片也已 MERGED（c3396e96，[CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/45574901776)）。本提交交付日审计公开接口改造。定向回归、真实隔离组合和独审已通过。实际 Windows 任务的查询由系统拒绝访问，部署由宿主另核。周跑公开收据迁移 MERGED（43961a73，[CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/45596205549)），离线组合和独审通过，详见 [周跑公开接口交接](docs/plans/f4-s3-rf-2026-11-25/weekly-owner-boundary.md)。旧月检直接读 CWP 私库，且依赖已退役的派生。旧执行入口退役已 MERGED（4b9a4783，[CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/45598302331)），历史归档回读通过。EX05 旧执行与 baseline 私有目录访问已收口 MERGED（deb59f70，[CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/45599725734)）。

## 2026-11-20 W12 W01 共同确认压力

独立 RF 工区按发布 `f06534bc` 开工。新增对实际消费的已定期预测收入执行共同延期和取消的作者入口。共同参数进入现有增长率 DAG。未改旧确认规则、原输出格式或历史快照。旧季度入口继续可用。

合成业务的初版回归 3 红 1 绿。最终组合 99 项通过。置信度测试在发布基线单例复现旧版本常量失效，已改为验证可选研究诊断前后的分数、组件和版本一致。另有历史代际对照保留。

实际 W12 封存输入的隔离改编走既有组装 CLI 和三段原生验证、计算报告、快照命令。17 项已报告参数原样，3 个原敏感性试验继续执行，本期减少、下期一次回补、后续基准回归均已复算。原冻结输入 SHA `4659da60…59b10`，新压力报告 JSON SHA `0068d4e0…f78c7`。两个冲击比例是可复查试算条件。资料采集及模型请求为零。

初次独审复现两类错扣。由 H1 已报与 H2 待确认组成的全年流在 110 的基数上曾被扣至 5.5。另一个业务的收入只用于增长率协变量时曾被误当作本业务收入，从 110.154 扣至 105.514。

返修从原生增长率和实际上一期确认金额的参数身份推导年度金额加项，按现有财年、日期、带符号流来源证明所选金额确实计入本业务。已报金额、未知或已关闭窗口以及同一原始流的重复暴露均会在可选压力作者入口拒绝。加权计划先作为实际计入的独立净额参数入模。真实 W12 的 H2 截至日仍处在明确的预测窗口，按原申请保留。共同约束、旧季度入口和压力公式沿用各自原生实现。

新增两个独审反例在 `b0461a026` 上均红，返修后的 179 条定向测试与 160 个子测试通过。同一独审探针复验非首年、零比例和两类拒绝。用封存 W12 输入、原 H1 准备收据和原目录观测在独立目录跑过实际组装、验证、JSON/Markdown 和快照。七项封存 SHA 一致，17 项已报参数和 3 项原敏感性保留。两业务六组有效金额绑定及产物 SHA 见 [W12 复验收据](docs/plans/r4-owner-closure-20261102/w12-recognition-exposure-replay.json)。新增外部请求、原件下载、模型及费用为零。

总控独审通过候选 c03b9e47 的共同压力算式、源期和业务绑定。审查另记录两种含字面 1 的数学等价式在普通预测可用、可选压力证明误拒，留独立候选处理。药明康德 2027–2028 年的量价、业务份额和收入确认时点仍需同口径证据。远期量级审查和按原截止日的真实复验继续开放。

可选压力证明的等价式补修已做完本仓验证。只在原有证明的局部语法树剥除字面乘数 1，参数恰好取值 1 时仍按可变输入处理。四个原本普通预测合法、却被可选证明拒绝的等价式由红转绿。独审原探针 SHA `fce6eda6…41253` 复验后，两类等价式和源加项证明均通过，重复敞口、已结束窗口、未定量及可变系数仍保留原拒绝。184 个定向测试与 160 个子测试通过。实际 W12 原生组装、验证、报告、快照复验通过，已报 17 项、原生敏感性 3 项及原 H2 压力金额一致。已有 W01 封存收据维持原版本。新复验的压力报告 SHA `c64608207b2444472cf58573ba6994b78666f383f329c3c41d69a0b9d502a68f`，隔离输出清理，外部请求、下载、模型及追加费用均为零。最终独审复核等价式及可变系数反例，通过后随 `cbb523a` 发布。

## 2026-11-20 W12 W02 业务范围、发行人时间锚与指引读面

状态 `MERGED`。`cbb523a` 已独审、快进远端 `main`，固定推送快测 12 项通过，源码提交的精确 CI 成功。 [CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/44750115722)

原生 F4 拒绝先留证，审视结论均为收窄。分部参数只在原生注册驱动和实际公式操作数能证明单一业务时分组。共享或无法归属的参数继续沿用原冲突检查。同一业务不同数值仍要求明确处理且最多采纳一项。

财报后的公告覆盖窗口使用本模型合并基期的精确引证绑定发行人。规范实体可关联不同挂牌。旧来源使用完整市场和证券代号。同行报告可以作为研究证据。早起点允许，晚起点或只有同行的公告证据时标记覆盖不完整。已读内容、来源时点与截止日仍由原有合同核对。

正式 Markdown 用原始声明的合格发布日期区分最新与历史的可比指引。范围、币种、财年或口径不一致的指标保持各自记录。区间外按同单位展示到最近边界的有符号距离，区间内及端点为零。药明康德集团 585–605 亿元指引的低、基准、高情景距离为 −30.55、0、+29.78 亿元。持续经营采用同口径的 434.208237 亿元基期，以百分点呈现距离。市场一致预期未知。已有 JSON 比较值及 `meets_target` 的语义与字段保持原样。

221 项定向测试及 242 个子测试通过，1 项跳过。真实封存 V4、加入同行原件、恢复 42 个 V1 通用定义、提前覆盖起点、推迟覆盖起点五组，通过正式原生校验、报告与快照共 15 步。V1 的误拒消失，反证被错误当支持材料及增长率携带币种的其他 27 项既有错误仍可复现。17 项已报事实和 3 个敏感性保持一致。11 份封存文件的 SHA 一致，独立运行目录已清理。新增下载、模型请求和费用均为零。 [W02 复验收据](docs/plans/r4-owner-closure-20261102/w12-scope-guidance-replay.json)

### W02 独审补修与正式历史结果复验

总控原审计 `audit-capture/1/w02-independent/executor/39e58e1dfd024462a21fb1765c8de2e7` 记录五类沟通错用同行、已如实声明的短尾被拒、真实交叉使用的隐式期初基数被误分组。主体绑定复用到各个发行人专属用途。同一覆盖窗口允许真实早止并标记不完整，实际超出所报区间或 as-of 的原件仍拒绝。冲突分区沿用原生实际金额依赖来纳入隐式期初和共享金额，已验证的直接消费继续用来证明独立范围。

另外用精确 Git archive 在同一输入上复现旧报告可发布、现版整对象比较拒绝旧报告。原始条款、日期、已读原件、目标、值和可验内容照常核对。报告读面从原始证据重算覆盖诊断，保留已发布快照的原始状态和字节。旧签收模型从现版公开入口读回通过，显示现行主体缺口，旧报告 SHA 复验一致。 [原命令、门禁审视和复验](docs/plans/r4-owner-closure-20261102/w12-communication-diagnostic-compatibility-red.json)

231 项定向测试和 249 个子测试通过，1 项跳过。原独审完整探针按同一 SHA 复跑通过。实际 W12 五组各完成原生校验、报告和快照，并核对 11 份封存文件、17 项已报事实、3 项原敏感性与原始预测金额一致。隔离输出回收，新增采集、模型和费用为零。最终独审原样重跑 12 项封存检查，重建同 SHA 的旧正式结果，当前公开读取成功且四个核心伪改反例仍拒绝。独立机器收据 SHA-256 `dc00bf099a60dffebb34dd709d230b8019d485a1ce33fa5039ddc2bf7f40d5f3`。原 RF 本地主工区有别的运行记录，发布从本次隔离工区完成。

## 2026-11-20 F4 发布入口复验

RF 原作业查询、版本回告和按原动作读回使用已发布 70165f99，实际宿主端口已配。现有 RF 作业索引为空，缺事件时维持 unknown。独立复验含原阶段范围、失联费用和版本回告，准备条件与边界见 [F4 已发布入口](docs/plans/mb11-rf-2026-11-11/feedback-20261117.md#2026-11-20-f4-已发布入口独立复验)。

## 2026-11-15 跨仓周跑收据

- `20261115T084227Z` 为 `not-ok`，`ok=false`，退出码 1，告警时间 2026-11-15 08:43:15 UTC。T3 的 CN、HK、US 年报初次下载和损坏件重试共 4 项失败，用时 31.63 秒。下载失败返回 `company-wiki ensure exited 1`、`downloads=0`。损坏件重试返回 `fatal`，用例预期 `upstream_error`。
- 该次执行的版本为 filing-fetch `1dfd81836794ec3bf73b41014a98714e97299ae8`、revenue-forecast `f2215959d33abc76778342a95d39a8e38191da75`、company-wiki `0e741063f510d5bc1c5921aa192b90fab94b6064`。绑定本机 `assurance/runs/weekly_manifest.json` 的观察快照（SHA-256 `253121c9f53de2136ded496461b743c426d83ad6dfaa56e0d7f788dc0bc7f362`）及原始日志 `assurance/runs/weekly-run-20261115T084227Z.log`（SHA-256 `5f1a2872243502b78985c464c21598c3b724e2758c672322aaa5b812add477f2`）。周跑运行文件由 assurance 维护，PWF 记录本次观察与版本。
- 该版本的 FF 下载型测试请求漏传 `acquisition_limits`，CWP 在启动 provider 前拒绝缺少字节、时间和费用上限的请求。FF 在本仓补齐四个用例和重复调用辅助路径的有限请求预算，以当前主线复跑真实 T3；复验采用独立结果和版本。RF 保留该次历史失败。 [根因与可复现证据](https://github.com/zhengcb81/company-wiki/blob/f5d41d9f471a5ea9ed8dd6dc72abf477da743f7a/docs/plans/module-boundaries-2026-11-11/review/ff-weekly-budget-root-cause-20261115.md)

## 快照（2026-11-14 实测；本节为当前状态）

- 收尾起点：`main` @ `1ea5008290ab302bcfe6d935f3703244139c774f` = 当时观察到的 `origin/main`（https://github.com/zhengcb81/revenue-forecast.git）。本轮将 PWF/分支证据收尾和一条真实 2026-11-14 `not-ok` 日运行记录纳入主线；产品代码未改。另有 6 组未跟踪证据/用户资料按 EVIDENCE_KEEP 保留（见 dirty exceptions）；当前远端同步状态以收尾后的正常 push 核对为准。
- 注册 worktree **20**（含主仓；本轮仅移除 2 个已归档、其 HEAD 均为 main 祖先的 Temp worktree）；本地分支 82，其中 **19 个分支 tip 仍非 main 祖先**，逐项归属和状态仍待各 owner 收口；`revenue-forecast-audit*` 目录 9 个属 RFAudit owner，本卡未清理。

## 关闭收据（历史状态冲突已对齐）

| Lane | 状态 | 对齐依据 |
|---|---|---|
| MB-RF（docs/plans/mb11-rf-2026-11-11） | MERGED | `codex/mb11-rf` bf314bfb 是 main 祖先；handoff.md §9 记录 ROOT 并线后 origin/main=6b045b76（在 main 历史）；§7「main 未合并」为过时段落，以 §9 为准 |
| W20（docs/plans/w20-rf-adoption-2026-10-28） | MERGED | `codex/w20-rf-adoption-20261028` 3e8fbc55 是 main 祖先；收据 delivery/w20-rf-adoption/handoff.json；其 task_plan「待ROOT接收」被并入事实取代 |
| DU11 root reception | CLOSED | d578da58 是 main 祖先；task_plan 第 4 点「IN PROGRESS」是当时 push 收尾，已被后续 main 推进取代 |
| du6/du8/du67/du11/r1-targets/r1-availability/r1-local/r1-w09/w14/w16 | MERGED | 各分支 tip 均为 main 祖先（逐项 merge-base 复核） |
| du5 | MERGED（内容吸收） | 唯一残差 e2f6afd0 为 docs 收尾；handoff.json 与 registry 收据同 main 字节等价，main 的 progress/root-acceptance 记录更超前 |
| rf-job-facade-01 | REVIEWED（能力已重落地；原分支未整支并线） | 原分支 `e4b38459` 的 job façade 能力由 main `ff1c69e0` 重落地、`cd24976a` 增补并发恢复；旧支线实现与当前 main 有实质差异，未整支合并，原分支保留。旧 handoff/review 证据在 `.planning/rf-job-facade-01/` 且绑定旧版本，见 `MAINLINE_RECONCILIATION.md` |
| rf-input-prep-01 | REVIEWED（部分交付；PWF/主要证据纳入 main） | MongoDB FY2025 一份输入/作业/报告已交付；Alibaba 与 catalog 均 `NOT_RUN`，不能称完整；旧支线 `main...branch`=73/83、827 路径有差异，未整支合并。重复提取全文未复制进 RF（归 CWP 来源层）；完整原档与原文留在该分支，见 `MAINLINE_RECONCILIATION.md` |
| dashboard-rf-* 等 13 本地分支 | REVIEWED→待外部接收 | 本地分支无 origin；lane 收据在分支树内 `docs/handoffs/dashboard-*/`，状态均为「D00/ROOT 接收未执行」；涉及 Dashboard 合同的接收由双方协调，RF 不跨仓结案 |
| revenue-source-reader | ABSORBED | 3b00b938 为 2026-09 原型，已被并入 main 的 P5-RF source-v2 取代（w14 收据 pin 其失败行为） |

## 活动计划

| # | 计划 | 状态 | 入口 |
|---|---|---|---|
| 1 | RF-PLAN-WORKTREE-CLOSEOUT | CLOSED（2026-11-14 审查通过并推送至 `ef146344`） | 卡：company-wiki `docs/plans/module-pwf-reconciliation-2026-11-14/owner_cards/rf_closeout.md`；交付：同仓 `review/rf-closeout-handoff.md`、`rf-closeout-handoff.json`、`rf-closeout-review.md` |
| 2 | RF 未来主线职责 | PLANNED | 见下方「未来主线计划」（第 1 项已完成；第 2 项起为当前待办） |
| 3 | **IQS v4.2.0 85 家最优/次优标的逐家 RF 精研队列** | PLANNED | 本页顶部「2026-12-28 IQS v4.2.0 85 家最优与次优标的 Revenue-Forecast 逐家精研队列（主线）」（P0 31 / P1 33 / P2 12 / P3 9，0/85） |

## 依赖其他 owner 的公开接口等待项

| 等待项 | Owner | RF 侧动作 |
|---|---|---|
| D4-06 ROOT 组合验收 | CLOSED | CWP D4 receipt 2026-11-04 记录 27/27、0 skip、独审 PASS；已不再阻塞 RF。由于 RF 两支线基线与 main 分叉且源码快照过时，本次按路径选择性接收 PWF/证据，不覆盖主线代码 |
| 生产 owner 根受管 catalog 登记 | ROOT | owner-root 部署接缝与 catalog CLI 沿 b37 线（codex/dashboard-rf-b37-release 28d646d3 为施工包基线）；登记前按名拒绝，零行≠生产无数据 |
| Dashboard 系分支「ROOT 接收」 | ROOT + Dashboard owner | RF 侧分支与收据保持原样；Wuxi 交付收据包 pin 28cdf12e / 9cbc32c9 / c1e27877 |

## 未来主线计划（按依赖排序）

1. **收尾卡交付**：handoff 三件套 + 独立 review + 推送（本卡唯一大节点）。
2. **main 已知基线失败修复（✅ 已于 2026-12-28 复验转绿）**：`tests/test_single_owner_guard.py`、`tests/b34_publication/test_native_cli.py` 与 `tests/test_d4_narrative_consumption_port.py` 实跑 **`22 passed, 182 subtests passed, 0 failed`**，旧基线失败已清除。
3. **RF 历史分支与审计归档（✅ 已于 2026-12-28 盘点核对）**：当前共 20 条非 main 祖先历史本地分支（`backup/pre-sync-20261205-main`、`codex/rf-job-facade-01`、`codex/rf-input-prep-01`、`codex/dashboard-rf-*` 等），均按策略保留作只读审计档案，不强行整支并入主线，不阻塞 P0–P3 85 家逐家 RF 主线执行。
4. **owner-root 接缝生产登记核对**：ROOT 登记受管 catalog 后做一次端到端公开接口核对。
5. **模型/报告/来源职责续项**：以当前 main 的公开接口和 D4/D5 验收为基线；D4-02 narrative 端口已随 D4-06 组合验收关闭，不再要求以旧 b37 分支作为新包基线。
6. **未跟踪证据资料**：`.mimosa/`、`.planning/m8-native-adoption-20261031/`、`.planning/source-quote-adoption-20261030/`、`delivery/dashboard-b34-wuxi-20261101/`、`delivery/dashboard-b37-wuxi-20261102/`、`output/` 保持原样，不并入主线，不删除。

## dirty exceptions（主工作区，EVIDENCE_KEEP）

- `.mimosa/`（安全扫描历史）、`.planning/m8-native-adoption-20261031/`、`.planning/source-quote-adoption-20261030/`（执行证据）、`delivery/dashboard-b34-wuxi-20261101/`、`delivery/dashboard-b37-wuxi-20261102/`（交付收据包）、`output/`（用户资料）。
- `.planning/rf-job-facade-01/` 与 `.planning/rf-input-prep-01/` 的包交接/审查记录已由原支线选择性纳入 main；input-prep 的 470806-byte 提取全文按来源层边界不复制，完整原件仍由原支线留档。历史 `revenue_report.py`、`test_output_report.py`、`input-schema.md` dirty 已由此前 main 收尾提交吸收。

## 2026-11-14 本轮清理/并线收据

- 两个 registered Temp worktree `rf-period-evidence-20261010` 与 `rf-source-ref-v2-integration-20261003` 已确认对应 HEAD 都是 main 祖先；各自唯一 untracked publication ledger 已按原字节归档在 [`assurance/runs/repo-closeout-2026-11-14/temp-worktree-ledgers/`](assurance/runs/repo-closeout-2026-11-14/temp-worktree-ledgers/)，SHA/字节清单见其 README。随后精确移除了两目录及对应两个已合入 main 的本地分支，worktree 数 22→20、branch refs 84→82；没有删业务分支。
- RF facade 与 input-prep 的分支交付文件已按选择范围纳入 main（facade 24 个 PWF/审查文件、input-prep 120 个 PWF/证据文件；共约 2.15 MB，不含重复 CWP 提取全文）；源码按当前 main `ff1c69e0`/`cd24976a` 验收，不将旧分支源码覆盖主线。
- 遗留 Temp `C:\Users\郑曾波\AppData\Local\Temp\rf-merge-review-20260927` 只剩 `.pytest_cache` 子目录；此前测量约 33 MB。本轮枚举该子目录时 Windows 返回 Access Denied，无法确认当前内容/精确体积；未改 ACL、接管权限或绕过拒绝，保留并记录为阻塞。
- RF 当前主线代码验收：6 个 job façade/并发模块 **37 passed / 16.54s**；boundary regression + report catalog deployment **45 passed / 15.24s**。曾运行 `pytest tests/ -q -k rf_job`，收集阶段被两个无关用例阻断（`test_ca204_monthly_generalization.py` 和 `test_zr1008_new_chain_cutover.py` 均无法导入 `test_zr709_zijin_journey`）；该次未计为通过，改用明确文件列表后两组责任测试均绿。没有运行全量CI。
- 只读 credential-pattern scan 未发现匹配；导入包中 `.gitignore` 的尾空格与 `findings.md` / `progress.md` 的多余末尾空行已清理，当前 `git diff --check` 通过。
- 当前 19 个非 main 祖先分支仍包括 Dashboard owner 待 ROOT 接收线、`rf-job-facade-01`、`rf-input-prep-01` 等；不强行整支合并。6 组 EVIDENCE_KEEP 未跟踪资料保持原样。

## 历史区（以下内容不再驱动执行）

# Planning 当前状态与历史路由

> **2026-09-11 夜最新覆盖（22:00 运行后实测；本仓 R4 阶段 A 首轮 A.DR）**：
> **① FC-705 窗口修复验证通过**：`run_id=20260911T210001Z`、`ok=true`、`problems=[]`、`legacy_hits=[]`；权威账本关 **period 10 = 2026-09-10T21:00:13Z → 2026-09-11T21:00:18Z = 24:00:05（首个 ≥24h 的真实窗口）**，hits=0；开 period 11。**门仍 false，唯一原因只剩 P9 = 23:59:52**（历史窗口，不可补救）→ **预计 2026-09-12 22:00 后确定性转 true**（last-two = P10+P11，均 ≥24h 且零 hit；不按日历放行，仍以账本判定）。修复见本仓 `41117ce`（runner 在调用观测器前补足缺口；本次实际等待约 5 s）；门逻辑 `company-wiki/src/company_wiki/source_catalog/legacy_close_gate.py:31-73`。
> **② R4 阶段 A**：A01–A04 草案 v0.1 → **A.DR 首轮 rejected（8×P1/5×P2/3×P3）** → 16 项**逐条就地更正**为 v0.2（含 `symlink_policy` 假保证、`reusable_for_filing` fail-open、两套 root 准入分叉、`identify --refresh` 网络+写、漏 7 个叶子命令、子进程面 7 模块/12 点、R4 目标化、边界 `-shm` 观察）。运行目录 `assurance/runs/2026-09-11_r4-phase-a/`（含 `inputs.json`、`boundary-audit.md`、`reviews/A.DR.json`）；**待 A.DR rev2 + 6 项 owner 裁定**；R4 整体仍 `NOT_IMPLEMENTATION_AUTHORIZED`。
> **③ GP-009**：Daily **6/7**（09-06~09-11 连续 ok=true）、Weekly 0/2（下次 09-13 04:30）、Monthly 1/1、drill 1/1。
> **④ 本轮边界**：owner 批准 A 阶段精确 DEV/数据读取许可 + `--help`-only manifest + VR 指派；设计动作仅 52×`--help` 探针 + 只读核对。**未**改产品代码/配置/DB/任务/worker，未下载/LLM/删除；`--dry-run`/数据命令仍未批准。**边界更正（重要）**：生产库 `catalog.sqlite3-shm` 的三处前移**已归因**——两处 = 本会话**推送前强制 gate** 的 real-data 套件（该 gate 对生产 catalog 跑 pytest，属**只读**；GitHub Actions #139 21:19:16、#140 21:27:44 时间戳吻合），一处 = 22:00 每日任务；主库与 `-wal` 全程未变（**无逻辑写入证据**）。据此"本会话未运行任何会打开 catalog 的代码路径"的更强说法**已撤回**：push 协议本身就会只读打开它。详见 `assurance/runs/2026-09-11_r4-phase-a/boundary-audit.md`。下方 09-09 段落保留为当时观测。

> **2026-09-09 深夜最新覆盖（22:00 运行后，只读核对）**：daily 触发成功——`run_id=20260909T210001Z`、`ok=true`、`problems=[]`、`legacy_hits=[]`；权威账本 `company-wiki/.source_catalog/legacy_periods.json` 开 **period 9**（`started_at 2026-09-09T21:00:21Z`、hits=0、sample 62 文档）。**FC-705 门仍 `close_allowed=false`**：last-two = P7（23:59:41 ✗）+ P8（24:00:11 ✓）；预计 **2026-09-10 22:00 运行后**（P8+P9 两个连续 ≥24h 零 hit）转 true。**R9 批 3 范围修正**：09-02 的「无生产读者 backfill/promoter」已过时——`backfill_v2`（`dropbox_governance.py:22` 生产导入）、`portfolio_promoter`（`cli.py:27` CLI 导入）、`_scan_root_v1`（`scanner.py:1401` 生产分派 + parity）、`legacy_bridge_enabled`（`resolver.py:322`/`architecture_gate.py`）均有活跃调用者，仅 `artifact_backfill.py` 零生产读者；批 3 需技术门 + owner 政策门双重满足并重新拆分，清单见 [r9_batch3_checklist.md](assurance/runs/2026-09-02_remaining-gap-closure/r9_batch3_checklist.md)。**Worker v5 独立轨道全部完成**：V5-0/R/1/2/3 completed，正式冻结 51 项 + 三轴独立审查 `accepted`（SQL/性能、生命周期/安全、测试/DAG），四轮整改关闭 14 P1 + 3 P2；仍 PLAN_ONLY。GP-009 累积 Daily **4/7**、Weekly 0/2（下次 09-13 04:30）、Monthly 1/1、drill 1/1。本轮仅文档 + 只读核对，未删除/未实施/未恢复 worker。

> **2026-09-08 当前规划覆盖：R4**。按用户要求，整改的唯一活动编排现为[虚拟数据湖收敛计划](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/simplified-execution-plan.md)，配套[真实测试/审计矩阵](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/simplified-test-matrix.md)与[旧WP迁移表](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/r4-transition.md)。四个增量A/B/C/D及独立收入M取代旧15包/95门执行顺序；原117项、GP和原始负例保留。下方较早“15包/旧总计划为准”仅指当时交付，不再驱动执行。v5继续独占worker正式合同，仅约束对应后台能力，不阻普通本地读取。本次仅文档，没有复验源码/运行状态或授权实施；下方HEAD和daily均为历史观测，未来实施重新锁定输入。

> **2026-09-07最新覆盖**：其他任务继续推进，wiki HEAD=d92f8bf、revenue=6682ecf、filing=89c8bdb。最新daily为20260906T210001Z、ok=false/空triplet；默认观察账本已改到wiki路径，revenue旧ledger的green不可替代。revenue旧closure工具/测试及CI step已实际删除，wiki批3延后，不能再按下方旧快照重复删除或称“只等时间”。详见[并发状态差异与未验证边界](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/current-delta-2026-09-07.md)；下方9/6事实保留为当时观测，相关原反证在新HEAD须独立重验。本轮仅同步文档，没有执行这些代码/删除/运行。

> 最新核对2026-09-06，观测HEAD为2ff20d9；本页是非执行性状态覆盖层，不修改冻结证据，不授权下载、生产处理、任务注册或legacy删除。用户本次批准文档同步与步骤细化。原痛点效果及下一步唯一整改编排见[新审计及15包计划](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/README.md)，全部整改仍未实施；旧GP组保留为历史工作/批准记录。

> **2026-09-08 观测快照（历史，已被上方 09-09/09-10 段覆盖）**：调度已连续触发成功——09-06 22:00（P2 关闭 25.3h、P3 开启）、09-07 22:00（P6 关闭 25 天零 hit、P7 开启）；最新 daily=`20260907T210001Z`、period=7。本仓 `2ff20d9` 修复 `--run-daily` 参数（已由真实触发验证）；`56ba0eb` 补 manifest `cat-file` 的 `safe.directory`（SYSTEM 上下文 triplet 检查）。**FC-705 门仍 close_allowed=false**（权威账本在 wiki `.source_catalog/legacy_periods.json`；last-two = P5 历史 hits=6 短窗 + P6 合格，待 P7 于 09-08 22:00 完成后满足）。上方 9/07 段的 HEAD/daily 为当时快照。**保留原文以便追溯；当前状态与门判定以本页顶部 09-09/09-10 段为准。**

## 活动计划全量索引（2026-09-08，防遗漏路由）

> 本表是**全部活动计划与审计入口的唯一路由**：任何新计划必须先登记在此，再进入执行讨论。当前**全部整改均为 NOT_IMPLEMENTATION_AUTHORIZED**。

| # | 计划/文档 | 入口 | 状态 | 边界 |
|---|---|---|---|---|
| 1 | **R4 虚拟数据湖收敛计划**（唯一活动编排，44 步：A8/B10/C10/D10/M6+） | [simplified-execution-plan.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/simplified-execution-plan.md) | PLAN_ONLY / NOT_IMPLEMENTATION_AUTHORIZED | 每步需精确授权；DR/VR/AR 独立审查；1→3→7 批次 |
| 2 | R4 真实测试矩阵（36 组：L/P/O/M） | [simplified-test-matrix.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/simplified-test-matrix.md) | 全 pending | 继承原反例；mock 只可诊断 |
| 3 | R4 旧 WP 迁移表（WP00-14） | [r4-transition.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/r4-transition.md) | PLANNING_ONLY | 只调归属 |
| 4 | **架构减法诊断**（R4 依据） | [data-lake-simplification/README.md](../company-wiki/docs/plans/data-lake-simplification-2026-09-07/README.md) | 只读诊断已交付 | 未运行真实业务/性能 |
| 5 | R4 接班手册 | [execution-handbook.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/execution-handbook.md) | 待授权 | 15 包/逐步检查点 |
| 6-8 | 分面手册（控制面 WP00/11/12/14、数据面 WP01-07、模型面 WP08-10/13） | [control](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/execution-control-plane.md) / [data](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/execution-data-plane.md) / [model](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/execution-model-plane.md) | 待授权 | G0–G5 独立审查；真实动作各自批准 |
| 9 | R2/R3 总计划（15 包，被 R4 取代） | [remediation-plan.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/remediation-plan.md) | 历史领域细节 | 不作执行编排 |
| 10 | R4 计划独立审查 | [r4-independent-review.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/r4-independent-review.md) | accepted_for_planning_delta | 不授实施 |
| 11 | R4 文档验证 | [r4-document-validation.json](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/r4-document-validation.json) | 文档核验通过 | 非产品测试 |
| 12 | 原目标索引 117 项 | [unit-ledger.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/unit-ledger.md) | 53 CONTRADICTED + 58 PARTIAL + 6 HISTORICAL_ONLY | 非生产重跑 |
| 13 | 机器门展开 95 门 | [gate-dag.json](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/gate-dag.json) | 全 pending | 只验计划结构 |
| 14 | 审计报告群 | [revenue-audit](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/revenue-audit.md) / [assurance-audit](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/assurance-audit.md) / [gp-audit](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/gp-audit.md) / [upstream-asset-audit](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/upstream-asset-audit.md) / [legacy-inheritance](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/legacy-inheritance.md) | 只读审计已交付 | 需独立复核 |
| 15 | 独立审查群 | [assurance](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/assurance-independent-review.md) / [retention](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/retention-independent-review.md) / [plan](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/remediation-plan-independent-review.md) / [consistency](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/document-consistency-review.md) | 历史/计划级 | 不绑定 R4 当前版本 |
| 16 | 并发差异覆盖（9/7） | [current-delta-2026-09-07.md](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/current-delta-2026-09-07.md) | 覆盖 9/6 观测 | 旧反证须新 HEAD 复验 |
| 17 | **Worker v5 独立计划**（V5-0/R/1/2/3 **全部 completed**，2026-09-09；交接双审 2026-09-10） | [v5 README](../company-wiki/docs/plans/source-catalog-worker-recovery-v5-2026-09-03/README.md) / [task_plan](../company-wiki/docs/plans/source-catalog-worker-recovery-v5-2026-09-03/task_plan.md) | V5_3_COMPLETED / PLAN_ONLY / NOT_IMPLEMENTATION_AUTHORIZED | 与主线不合并；H01 为恢复前置；冻结 51 项 + 三轴审查 accepted |
| 18 | GP 组（本仓历史执行/批准 + 部署尾项） | [remaining-gap-closure](assurance/runs/2026-09-02_remaining-gap-closure/task_plan.md) | 历史 + 部署尾项 | 不并行领取；旧批准不扩为新许可 |
| 19 | 文档同步（9/4，历史） | [planning-sync-2026-09-04](../company-wiki/docs/plans/planning-sync-2026-09-04/task_plan.md) | 历史交付 | 历史 hash 库存非当前合同 |

**登记纪律**：新增计划/审计目录必须先在上表登记入口与边界，再进入任何执行讨论；未登记的计划视为未授权。

## 当前事实

> **2026-09-06 快照 + 2026-09-10 状态标注**：下列 9/6 判断保留原文；已变化的部分就地标注，不删除历史判断。当前状态以本页顶部 09-09/09-10 段与 [gp_tail_closure_2026-09-08.md](assurance/runs/2026-09-02_remaining-gap-closure/gp_tail_closure_2026-09-08.md) 为准。

- 原CA/ZR DAG机器登记accepted 117/117，state为completed/J_terminal；旧FC/WU/ZR的pending、current_next和首卡提示不再是活动队列。历史accepted只表示当时范围，不证明目前所有生产能力持续健康。
- [remaining-gap-closure](assurance/runs/2026-09-02_remaining-gap-closure/task_plan.md)保留历史执行/批准，新整改不从旧勾选领取。GP-006只完成临时sibling roots非阻断CI子集，真实roots门未完。GP-008参数已在2ff20d9改为`run-daily`，但重注册后的实际Action及自然触发仍缺独立证据。 → **2026-09-10 标注：两项均已关闭**（GP-006 real-roots job 改为阻断且绿；GP-008 自 09-06 22:00 起自然触发连续成功、09-08 起 daily 连续 ok=true；见 gp_tail §1/§2）
- GP-009保留owner重注册daily/weekly历史记录；latest观测daily manifest为20260905T194055Z、period2、ok=true但绑定旧2cbd585；一个ended_at完整窗口，第二个未完、close_allowed=false。两个实际completed且各≥24h/hits=0及真实7/2/1/1尚不能宣称完成，未来时间/重复run/skip等门仍需修复，不按日历放行。 → **2026-09-10 标注：机制缺陷已修且已自然累积**——Daily 4/7（09-06~09-09）、Weekly 0/2（首次 09-13）、Monthly 1/1、drill 1/1；`close_allowed` 仍按真实窗口判（不按日历放行），见 gp_tail §3
- GP-010已授权并部分执行：normalized7/7、receipt7/7、summary6/7；1份安全拒绝为预期fail-closed；9/4规则分节后七份目标研报sections=5/7，另2份列表式文档仍缺。registry197/197 passed不等于生产语义7/7闭环。 → **2026-09-10 标注：sections 已 7/7**（wiki `623e831` 列表式标题识别 + 09-08 欠抽取刷新 5 份）；summary 6/7 的 1 份为国联民生 `_FORBIDDEN_OUTPUT` 正确拒绝，**不是待办缺陷**；§"机器T1不代真实语义闭环"的判断仍成立
- N-1/R9已有A+B批准历史，但未执行删除；GP-008及真实观察证据仍阻塞。revenue批1+2同一commit、随后wiki批3独立commit是当前批次口径；本页不触发执行。 → **2026-09-10 标注：批 1+2 已于 09-06 执行**（revenue `289fb6b`，legacy-gate 复扫 findings=0）；**批 3 未执行**，现卡在技术门（FC-705，预计 09-10 22:00 后满足）+ owner 政策门（09-06 延后至 v2 迁移稳定），且范围需重拆（见 [r9_batch3_checklist.md](assurance/runs/2026-09-02_remaining-gap-closure/r9_batch3_checklist.md)）

## 各组处置

9/6逐项效果审计覆盖117项，发现证据范围缩减及当前模型/发布/资料链反例，不能把“历史accepted”解释为原完整目标已解决。矿业单位/期间权属/真实模型消费/事务发布/历史回测分别纳入WP08–10；完成证明/CI/调度/真实旅程/退出纳入WP00/11–14。详见[revenue效果审计](../company-wiki/docs/plans/painpoint-outcome-audit-2026-09-05/revenue-audit.md)。本表历史文件处置保持，不破坏plan_inputs或终局收据hash。

| 文档组 | 今日处置及权威关系 |
|---|---|
| 根task_plan/findings/progress | 根TERMINAL_NOTICE覆盖的历史；原ZR408停点已被后续state接管，正文保留 |
| IMPLEMENTATION_PLAN.md | R1～R9历史实施记录；旧FCAP路由由本页覆盖，pending不重开 |
| review_audit四文档 | 历史审查/roadmap/实施日志；旧R/FC状态均不作为领取指令 |
| audit_review根README及三件套 | README是hash绑定的旧控制页；state终局优先，正文“只能领取CA001”不可照跑；三件套已归档 |
| audit_review/2026-08-08_adversarial_plan | 审查完成、旧WU规范被取代；整个包只读 |
| audit_review/2026-08-09_data_lake_refactor_plan | 74WU与旧观察日志为历史；旧72/84场景和period序列不能继承为当前证据 |
| audit_review/2026-08-09_full_completion_assurance_plan | FCAP r2/71FC/95场景冻结输入；旧FC150x和R9被CA继承，不重开 |
| audit_review/2026-08-12_zijin_skill_run_audit | 固定真实运行审计包；只证明当时run，不是继续下载/处理授权 |
| audit_review/2026-08-13_three_repo_completion_rebaseline_plan | 25CA总计划/manifest只读；当时“实施全pending/首卡CA001”由state终局覆盖 |
| audit_review/2026-08-13_zijin_data_lake_remediation_plan | 92ZR与102场景、架构/迁移规范冻结附录；不独立领取 |
| assurance/runs/session-2026-08-13四文档 | CA/ZR实施工作记忆；末尾已交接9/2GP，首页旧ZR206不是当前停点 |
| assurance/runs/2026-09-02_remaining-gap-closure六文档 | 活动续接记录；当前覆盖声明优先于9/2/9/3快照，保留批准原文与历史日志 |
| .review-zr407-20260818内company-wiki/filing-fetch planning | 历史独立review克隆；包含根、四docs/plans组和归档计划副本，不是新增活动队列，不修改/删除 |
| .tmp*测试目录 | 非活动计划；可读ZR408三组未找到planning副本，13个拒绝访问tmp内是否有副本未知 |

`assurance/unified_completion/manifests/plan_inputs.json`的44项hash本次逐项重算全匹配。六个日期audit包均由TERMINAL_NOTICE关闭；CA306契约仅允许包内TERMINAL_NOTICE这个新文件，不在六包内增加CURRENT_STATUS，也不重算manifest来隐藏文档漂移。

## 阅读覆盖与局限

本轮按canonical planning-with-files边界全文覆盖93/93份、25,163行；新增本页后为94份。范围包含根4件、review_audit4件、audit_review根4件、六个日期计划包递归71件、session4件与活动GP6件。46份冻结输入的当前SHA-256重算46/46匹配。逐文件证据见[范围复核](../company-wiki/docs/plans/planning-sync-2026-09-04/revenue-scope-inventory.md)及[主审计记录](../company-wiki/docs/plans/planning-sync-2026-09-04/revenue-forecast-audit.md)。

明确排除：`assurance/fc` 16份与`unified_completion/receipts` 194份是执行/审查证据，不是planning-with-files计划正文；由state/manifest/receipt链解释。13个拒绝访问的`.tmp-*`目录属于临时review/fixture范围，其内部是否另有Markdown保持UNKNOWN；因此结论是canonical范围完整，不扩张为整个文件系统绝对无遗漏。`.review-zr407-20260818`不含revenue自身planning克隆。

本轮仅做本地只读证据核对及planning文档建议；没有重跑生产审核、外部provider/LLM、任务注册或legacy删除。下一步修复/部署核验必须另按活动计划的允许范围与独立review要求进行。


## 2026-11-17 模块自反馈接入

[FB-RF 预测输入、来源采用与模型质量反馈](docs/plans/mb11-rf-2026-11-11/feedback-20261117.md) 的 F4 原作业恢复和回告已通过定向测试、真实宿主及独审。版本和公开命令见本仓反馈计划。
