# 工程架构（已落地基线）

当前已实现并经 F004 / F005 / Ed25519 独立验收合入 `main`：

- **通用核心层 `factory_core/`**：零三方依赖独立包 `factory-core`，包含任务契约、类型化执行计划（`typed_plan.py`）、工作流引擎（`workflow.py`）、确定性语义门（`semantic.py`）、F005 六维架构门禁（`architecture.py`）与 Ed25519 鉴证（`attestation.py`）。
- **M6 EDA 适配器层 `m6eda/`**：
  - 原生 `.eprj3` 离线解析、元器件审查（`audit_eprj3`）与原理图↔PCB 一致性核查（`check_eprj3_consistency`）；
  - 审批令牌（`APPROVE:<plan_sha256>`）受控改版与失败逐字节回滚（`m6eda/eprj3_revision.py`）；
  - `LCEDA-Pro 4.1.128` 实机格式校验与 `--headless` 专场只读回读桥接（`m6eda/lceda_cli.py`）；
  - 零 API 计费 CLI 模型适配器（`m6eda/cli_provider.py`）。
- **F006 可观测层 `f006_export/` + `f006_tower/`**：Mac 本地只读导出、状态投影与 `127.0.0.1` 回环移动端自适应看板。

## 双阶段接入边界

- **CLI / `.eprj3` 主验收路线**：`m6eda/lceda_cli.py` 与 `m6eda/eprj3.py` 已完成真实 `JLCEDA Pro 4.1.128.eafc08c8`（`HALF_OFFLINE`）3 案例实测，见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)。
- **Web API 预演脚本（`scripts/web_probe.js`）**：按 2026-12-09 路线决策保留为辅助只读探测脚本，最终验收以 CLI 与 `.eprj3` 实测为准（见 [docs/web-adapter.md](web-adapter.md)）。
