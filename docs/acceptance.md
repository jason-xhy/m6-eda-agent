# 立项目标验收记录

| 案例 | 输入 | 预期结果 | 实测状态（2026-12-13） |
|---|---|---|---|
| 元器件审查 | 公开合成 `.eprj3` 工程 `examples/eprj3/case1_component_audit`（`manifest_sha256: e9487d6b...fe74`） | 定位空/占位阻值、缺失封装、PCB 缺件与封装不一致并给出依据 | **已通过**（`audit-eprj3` 检出全部 5 项异常；`LCEDA-Pro 4.1.128` `format validate` `error=0` 且无头专场回读 `schCount=3, pcbCount=2`；`agy-cli 1.5.30` Agent 闭环通过） |
| 原理图与 PCB 一致性 | 公开合成 `.eprj3` 工程 `examples/eprj3/case2_sch_pcb_consistency`（`manifest_sha256: 1b746b8f...1312`） | 报告缺件、封装不一致与网络差异，未连线引脚显式标为未观测 | **已通过**（`check-consistency-eprj3` 报告 `missing_on_schematic=["R4"]`、`footprint_mismatch` `R2` 及 4 条 `unobserved_schematic_pins`；`LCEDA-Pro 4.1.128` `format validate` `error=0` 且无头回读 `schCount=2, pcbCount=3`；`agy-cli 1.5.30` Agent 闭环通过） |
| 受控改版 | 公开合成 `.eprj3` 工程 `examples/eprj3/case3_controlled_revision`（`a2a33a8c...09d0`）及 `revision_spec.json` | 审批令牌校验、隔离副本执行、差异验证与失败逐字节恢复 | **已通过**（未审批/错令牌拒绝；`--simulate-failure` 返回 `rolled_back` 且 `result_sha256 == base_sha256`；持 `APPROVE:<plan_sha256>` 应用 3 项改版并使 `LCEDA-Pro` 无头回读网络从 `["FACTORY_OUT","FACTORY_IN"]` 收敛为 `["FACTORY_OUT"]`，源目录 SHA-256 不变） |

完整命令、CLI 版本、多模型对比（`agy-cli 1.5.30`、`mock`、`codex-cli`、`claude-cli`）与退出码见 [`.eprj3` 真实工程与多模型实测验收台账](eprj3-live-acceptance.md)。

## Alpha 离线验收（2026-12-09 历史基线）
代码基准 `4872310001411919f6753ad5a10c9c5352ee86b3`：GitHub Actions run `48275486592` 成功；独立 Python 3.13.5 环境验证 9 tests OK。现已在此基础上完成正式 `.eprj3` 适配器、`LCEDA-Pro 4.1.128` 实测与受治理持续集成闭环。
