# Agent 工具协议

- `m6eda/agent.py` 与 `m6eda/runtime.py`（`run_eprj3_agent`）接收工程目录、任务描述、受控工具白名单与 provider 回调。
- 回调每次仅允许返回单个 `{"tool": str, "arguments": dict}` 或 `{"final": str}`；最大步数限制为 `1..20`。
- 工具执行结果与模型最终文本严格分离，确定性审查结论均以结构化工具输出与摘要为准，模型文本不替代校验器裁决。
- 已完成 `agy-cli`（`gemini-4-neon-medium` 全 3 案例 exit `0`）及 `mock` 基线的真实 `.eprj3` 三案例闭环验证，并如实记录 `claude-sonnet-5-5-medium`（429）/ `codex-cli` / `claude-cli` / `gemini-cli` 的配额与认证边界，详见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)。
