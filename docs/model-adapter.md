# 模型适配与多厂商对比规范

- **通用接口 `m6eda/provider.py`**：接受调用者注入的 Chat Completions 兼容客户端及模型名，默认不读取或持久化私有密钥。
- **零计费 CLI 适配器 `m6eda/cli_provider.py`**：支持 `agy-cli`（支持 `--model` 切换不同厂商模型）、`mock`、`stdio-json`、`gemini-cli`、`claude-cli` 与 `codex-cli`，执行前显式剥离 `OPENAI_API_KEY`、`GEMINI_API_KEY`、`GOOGLE_API_KEY` 环境变量，强制单步 JSON 动作协议（`{"tool": ..., "arguments": ...}` 或 `{"final": ...}`）。
- **多厂商实测记录**：已在同一代码与 `examples/eprj3/case1..case3` 上完成 **Google Gemini**（`agy-cli --model gemini-4-neon-medium`）与 `mock` 基线全案例实测（全部 exit `0`），并如实记录 `agy-cli --model claude-sonnet-5-5-medium`（429 第三方配额耗尽）、`codex-cli 0.174.0`（12/19 配额上限）、`claude-cli 2.1.333`（402 余额不足）与 `gemini-cli 0.72.0`（未登录 OAuth）的零付费边界，详见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)。
- **离线快速预演**：`python -c 'import json; from m6eda.cases import rehearse; print(json.dumps(rehearse(), indent=2))'` 可用于纯离线合成案例自检。
