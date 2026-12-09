# 模型适配草案

m6eda.provider.make_provider 接受调用者注入的 Chat Completions 兼容客户端及模型名，不创建客户端或读取密钥。每轮将任务和既往工具事件作为 JSON 数据传入，单次仅接受一个函数调用或最终文本。该简化协议不是原生多轮 tool-message 历史；厂商实际兼容性、模型名、parallel_tool_calls 参数支持及网络错误处理待实测。当前测试使用假客户端，不构成 OpenAI/xAI 验收。

三个合成案例可用 `python -c 'import json; from m6eda.cases import rehearse; print(json.dumps(rehearse(), indent=2))'` 预演。正式案例须使用独立真实 EDA 工程、CLI 及真实模型，记录原始证据。
