# 四层解耦

- **能力（Capability）**：`m6eda/capabilities.py` 与 `factory_core/` 固定工具白名单、路径隔离与只读/受控写边界。
- **数据（Data）**：`m6eda/model.py`、`m6eda/eprj3.py` 与 `examples/eprj3/case1..case3` 独立于运行配置与模型通道。
- **策略（Policy）**：`m6eda/policy.py` 与 `config/review-only.json`、`config/revision-rehearsal.json` 限制工具白名单、审批令牌与最大步数。
- **配置（Configuration）**：`m6eda/config.py` 与 `config/runtime-demo.json` 选择 provider/model/adapter/policy；不含密钥，禁止动态导入任意代码。

## 已验证运行入口

- 离线演示：`python -m scripts.run_demo --config config/runtime-demo.json --data examples/synthetic-demo.json`（严格按配置执行，不静默回退）。
- 真实 `.eprj3` + 零计费 CLI Agent：`python -m m6eda agent-run examples/eprj3/case1_component_audit --provider agy-cli --model gemini-4-neon-medium --task "..."`（见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)）。
- 真实受控副本改版与回退：`python -m m6eda plan-revision-eprj3` → `python -m m6eda apply-revision-eprj3`（`APPROVE:<plan_sha256>` 令牌绑定 `base_sha256` 与隔离副本，失败逐字节恢复）。
