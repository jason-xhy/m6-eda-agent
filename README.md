# M6 EDA Agent：硬件审查与改版智能体

#嘉立创EDA AI生态热身赛

面向嘉立创EDA专业版的 AI 工程审查、受控改版与自动化验证工作流。独立参赛项目，当前处于初始化及技术预研阶段，报名审核已通过。

## 目标

- 读取真实 EDA 工程，结合确定性规则与模型推理发现异常。
- 检查原理图、PCB、网表及元器件信息的一致性。
- 在人工确认后对工程副本进行受控修改，并验证差异、支持失败恢复。
- 优先验证 OpenAI/Codex，计划适配 xAI（取决于授权及额度）。

## 文档

- [AI Engineering Factory 通用核心产品章程](docs/factory-core-charter.md)
- [F006 Factory Control Tower：任务状态可观测平台](docs/f006-observability.md)
- [开发约定](AGENTS.md)
- [路线图](ROADMAP.md)
- [验收草案](docs/acceptance.md)
- [Skill 草案](skills/m6-eda-agent/SKILL.md)
- [开发记录](docs/development-log.md)
- [H001 真实 EDA 只读接入](docs/h001-readonly-integration.md)
- [Mac Companion 守护进程安全设计](docs/mac-companion-daemon-design.md)
- [可靠消息与任务交付 F002](docs/reliable-messaging.md)
- [自主研发调度器 F003](docs/autonomous-development-supervisor.md)
- [Daemon A 私有 Inbox 轮询器](docs/mac-companion-daemon.md)
- [Mac Companion 本地 MCP 服务](docs/mac-companion-mcp.md)
- [Mac Companion 自更新协议 D003](docs/mac-companion-self-update.md)
- [多会话任务编排器 D004（守护进程 B）](docs/mac-companion-orchestrator-b.md)

## 当前限制

尚未实现可运行的 EDA 适配器，尚未执行真实工程或模型兼容性测试。基础离线审查代码已实现，其余功能仍为计划目标。参赛实现及公开演示工程独立开发，不复制已有 M6 Platform 私有源码或工程数据。

## 离线验证

报名审核已通过（2026-12-09，用户提供通知）。运行 `python -m unittest discover -s tests -v`；Mac 上运行 `python scripts/mac_probe.py` 检查 CLI 帮助。当前仅支持规范化数据的基础审查，不支持真实工程解析或改版。

## 离线演示（合成数据，不是 EDA 工程）

```bash
python -m m6eda audit examples/synthetic-demo.json
python -m m6eda plan examples/synthetic-demo.json --side schematic --ref R1 --footprint 0805
python -m unittest discover -s tests -v
```
审查输出 JSON；退出码 0 表示命令执行成功，不表示无发现。输入错误返回 2。改版计划仅供审批，simulate 模块只修改内存副本，不执行 EDA 写入。真实 CLI 接入仍待验证。

## 扩展离线预演

`python -m scripts.rehearse` 执行三个合成案例。`m6eda.connectivity.compare_nets` 比较规范化网络分组；`m6eda.report.render` 返回经过 HTML 转义的离线审查报告。均不代表真实 EDA 验收。
