# P3-04a 架构调查与决定

- `rf_job_cli.py` 负责公开作业参数和输出，`JobFacade` 默认通过 `SubprocessStageRunner` 调用真实的阶段入口。`runner_factory` 是 Python 组合点，CLIs 和已配置日周调度使用现有公开命令及部署描述。
- `installation_manifest.installable_files` 将运行代码随技能分发，仓库的 `tests/` 与 `tools/` 留在工程侧。源码中的两个测试替身因此被安装器带进正式副本，虽然实际作业不使用它们。
- `FakeStageRunner` 与 `SimulatedProcessDeath` 的代码引用只在四组作业单元测试。测试适配器移到 `tests/doubles/rf_job_runner.py`，用现有作业存储与原子文件写入函数。真实执行器与测试执行器按同一个 `StageRunner` 结构接口提供单阶段执行和日志路径。
- 现有 AT-08 规则的两个对应基线记录已删除。已安装实际文件的回归复用同一扫描器。公开离线流程仍可使用可信部署描述连接已提供的本地来源接口。
- 这次没有更改作业 JSON、阶段结果、费用含义或机器输出协议。原有强停确认继续使用真实子进程，本地来源夹具显式限制为仅复用。
