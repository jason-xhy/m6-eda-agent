# Mac 交接

报名审核已通过（用户提供通知，2026-12-09）。同步 main，运行 `python3 -m unittest discover -s tests -v`。检查本地 EDA 版本及 `lceda-pro --help`，依据实际帮助和 https://prodocs.easyeda.com/cn/api/guide/cli.html 验证只读接口与 MCP。独立创建公开测试工程，记录实际命令、退出码、版本及脱敏导出；实现真实数据转换器，再验证三个验收案例。禁止使用私有项目数据。OpenAI/xAI 同任务验证记录模型、输入、输出、结果；未获得 xAI 权限则标记阻塞。不要把模拟测试标为真实工程通过。

## Alpha 验收更新
离线 9 项测试已通过（代码基准 4872310，CI 48275486592）。明日先同步 main，再运行单元测试及 `python3 scripts/mac_probe.py`；探测成功不等于真实工程读取成功。记录真实导出格式并实现转换器。发布说明见 docs/release-alpha.md。

## Web → CLI 交接
复用 Web 预演的规则、案例与规范化数据模型；在同一公开演示工程版本上通过 CLI 重新执行并记录差异。CLI 结果作为最终验收依据，Web 结果单独标记。当前 Web 尚未实测。

## Agent 层
m6eda.agent.run 已提供有限步数、工具白名单、审查结果及模型文本分离的回调协议。先接入真实 CLI 转换器，再使用官方 SDK 实现 provider 回调，记录模型版本及实际调用。不得将模拟 provider 当作真实模型验证。三案例依次验证属性异常、位号差异、审批后副本改版与恢复。

## 模型适配与案例预演
provider.make_provider 接受注入的兼容客户端及模型名；真实 SDK/模型调用待验证。cases.rehearse 提供三个合成案例的机器可读结果，不代表真实工程验收。详见 docs/model-adapter.md。

## 审批与证据
新增 approval 与 evidence 模块，仅用于离线模拟。真实审批身份认证、文件备份、CLI 执行及恢复尚未实现；不可复用模拟审批作为真实写入授权。详见 docs/evidence-approval.md。
