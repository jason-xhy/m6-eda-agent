# Mac 交接与实机验收清单（已完成）

报名审核已于 2026-12-09 通过。本文件记录的 Mac 本地实机验收清单已全部执行并归档于 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)：

1. **官方 CLI 版本与模式核验**：已核实本机 `JLCEDA Pro 4.1.128.eafc08c8`（`HALF_OFFLINE`）与 `LCEDA-Pro format validate` / `--headless` 专场回读接口（`m6eda/lceda_cli.py`）。
2. **公开 `.eprj3` 演示工程与副本隔离**：已建立 `examples/eprj3/case1..case3` 公开合成工程，无头专场全程在临时副本上运行且 `finally` 销毁临时会话，测试前后宿主会话列表保持 `28 == 28`。
3. **元器件审查与原理图↔PCB 一致性**：`audit-eprj3` 与 `check-consistency-eprj3` 在 Case 1 / Case 2 上检出全部预置异常并显式标出 `unobserved_schematic_pins`。
4. **跨厂商模型调用实测**：已完成 `agy-cli`（`gemini-4-neon-medium` 3/3 PASS）及 `mock` 基线在 Case 1–3 上的同版实测，并记录 `claude-sonnet-5-5-medium`（429）、`codex-cli`、`claude-cli` 与 `gemini-cli` 的零付费配额/认证边界。
5. **受控副本改版与失败回退**：已在 Case 3 验证未审批拒绝、`--simulate-failure` 逐字节回退、`APPROVE:<plan_sha256>` 副本改版及改版前后 `LCEDA-Pro` 无头网表对比（源目录 SHA-256 不变）。
6. **Web 辅助路线边界**：`scripts/web_probe.js` 保留为官方 BETA Web API 辅助只读探针（见 [docs/web-adapter.md](web-adapter.md)），最终验收以 CLI 与 `.eprj3` 实测为准。
