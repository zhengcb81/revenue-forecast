# RF-G04 发布验收 · 2026-12-02

- [PR #8](https://github.com/zhengcb81/revenue-forecast/pull/8) 在 `main` 合入 `4b9747b4419ccd825e861cbb59df11550da9c0d8`。精确源码 `5a2effadbdf1383303c2aa88d3c968b15dc4aa78` 与[原独审](review_receipt.md)一致。候选 `6fb5399f88c01be69bbfa5492704a0456fabdafc` 随后只增加 PWF 与收据。
- 三处读取层接力丢长内容的固定限制已撤销。索引保留非空唯一标识，原生定位保留所指位置，公开投影保留完整摘录。公开路径检查、来源字节和身份关联、页码语义、有效传输边界由原边界负责。
- ROOT 在独立检出经实际目录 CLI 验证 20,000 字符摘录、5,000 字符定位符、513 字符标识、重复/缺失和物理路径的正反例。`python -B -m pytest tests/b35_lineage/test_open_evidence_text.py` 10/10，退出 0，临时根恢复。两轮已有 153 项较宽离线验证直接引用[交接](handoff.md)。
- [精确发布候选的正式 CI](https://github.com/zhengcb81/revenue-forecast/actions/runs/46987809684) Windows 与 Ubuntu 都通过。本次变更仅 RF-G04，不是 G03 归档传输或整仓验收。
