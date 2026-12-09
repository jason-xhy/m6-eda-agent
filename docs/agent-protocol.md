# Agent 工具协议

run 接收规范化工程、任务及 provider 回调。回调返回单个 {tool, arguments} 或 {final}。只允许 audit 与 plan；无 Shell、网络、文件写入、EDA 写入。最大步数 1–20。工具结果与模型文本分离，模型文本不作为验收证据。当前仅有模拟 provider 测试，尚无 OpenAI/xAI API 实测；正式模型适配及 CLI 验收待完成。
