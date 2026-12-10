# Web Adapter 技术预研

官方依据：https://prodocs.lceda.cn/cn/api/guide/invoke-apis.html

只读探测脚本：scripts/web_probe.js。使用官方 SCH/PCB_PrimitiveComponent.getAll()，分别记录成功或失败；接口处于 BETA。原理图未加载页面不会自动加载，当前探测不能证明完整工程覆盖。位号缺失记录为 null，不推断封装或生成虚假审查结果。

当前状态：代码草案，未在真实在线编辑器运行。手机会话浏览器连接不可用，不能确认国内版版本或真实工程数据。后续在公开演示工程中验证，再实现到规范化数据模型的转换。不得使用私有工程作为公开证据。

桌面 CLI/MCP 路线保持不变。
