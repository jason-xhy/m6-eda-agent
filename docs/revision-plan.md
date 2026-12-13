# 受控改版与回滚机制

- **规范化封装计划（`m6eda/plan.py`）**：`plan.propose_footprint` 生成单对象封装变更建议及摘要，保持纯只读不改写源工程。
- **真实 `.eprj3` 受控改版（`m6eda/eprj3_revision.py`）**：
  1. `propose_eprj3_revision` 对源工程计算 `manifest_sha256` 与 `plan_sha256`，生成待审批计划；
  2. `apply_eprj3_revision` 校验 `APPROVE:<plan_sha256>` 审批令牌、将源工程完整复制至独立目标副本、执行改版并复跑一致性和格式校验；
  3. 当 `--simulate-failure` 或校验失败时，自动将目标副本逐字节恢复至 `base_sha256`（`status="rolled_back"`），且源目录全程零改动（`source_unchanged=True`）。
- **实机验证记录**：已在 `examples/eprj3/case3_controlled_revision` 上通过 `JLCEDA Pro 4.1.128` 改版前后无头回读验证，见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)。
