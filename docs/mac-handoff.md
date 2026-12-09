# Mac 交接

报名审核已通过（用户提供通知，2026-12-09）。同步 main，运行 `python3 -m unittest discover -s tests -v`。检查本地 EDA 版本及 `lceda-pro --help`，依据实际帮助和 https://prodocs.easyeda.com/cn/api/guide/cli.html 验证只读接口与 MCP。独立创建公开测试工程，记录实际命令、退出码、版本及脱敏导出；实现真实数据转换器，再验证三个验收案例。禁止使用私有项目数据。OpenAI/xAI 同任务验证记录模型、输入、输出、结果；未获得 xAI 权限则标记阻塞。不要把模拟测试标为真实工程通过。
