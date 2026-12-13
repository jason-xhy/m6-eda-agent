# M6 EDA Agent：硬件审查与受控改版智能体

#嘉立创EDA AI生态热身赛

面向嘉立创 EDA 专业版（`JLCEDA Pro` / `.eprj3` 工程目录）的 AI 工程审查、原理图/PCB 一致性核查、审批受控改版与受治理自动化验证平台。独立参赛项目，全部示例与测试均基于公开合成 `.eprj3` 工程构建，严格隔离并排除任何私有 M6 Platform 业务数据。

---

## 核心能力与分层架构

1. **通用核心层 `factory_core/`（零第三方依赖独立包 `factory-core`）**：
   - 提供领域无关的任务生命周期、类型化执行计划（`typed_plan`）、工作流引擎（`run_workflow`）、确定性语义门（`semantic`）、F005 六维架构门禁（`architecture`）与 Ed25519 鉴证（`attestation`）。
   - 已通过 M6 EDA 与合成普通软件双域试点验证，`factory_core/` 保持跨领域零业务耦合。
2. **M6 EDA 适配器与工作流层 `m6eda/`**：
   - **原生 `.eprj3` 离线解析与审查（`m6eda/eprj3.py`）**：直接解析 `.eprj3` 工程清单及 `.esch2` / `.epcb2` 流记录，拒绝路径穿越与符号链接逃逸；执行元器件属性审查与原理图↔PCB 一致性核查（未连线引脚显式标为 `unobserved`）。
   - **审批受控改版与原子回退（`m6eda/eprj3_revision.py`）**：生成含 `base_sha256` 与 `plan_sha256` 的待审批计划；仅在 `APPROVE:<plan_sha256>` 令牌匹配且目标为隔离副本时执行改版；校验失败或模拟异常时逐字节自动回退并保持源目录零改动。
   - **嘉立创 EDA 专业版 CLI 只读专场桥接（`m6eda/lceda_cli.py`）**：校验运行模式为 `OFFLINE`/`HALF_OFFLINE`，调用 `LCEDA-Pro format validate` 校验格式，并在隔离临时副本上以 `--headless` 打开专用会话回读真实元件/引脚/焊盘/网络，结束后销毁临时会话且不触碰用户现有编辑器窗口。
   - **零 OpenAI API 扣费 CLI 模型适配器（`m6eda/cli_provider.py`）**：支持 `agy-cli`、`mock`、`stdio-json`、`claude-cli` 与 `codex-cli`（默认清除 `OPENAI_API_KEY` 环境变量，强制单步 JSON 动作协议）。
3. **F006 Control Tower 可观测层 `f006_export/` + `f006_tower/`**：
   - `f006_export/`：面向 F003/F002/Watchdog 的只读导出日志与校验信封。
   - `f006_tower/`：本地只读状态投影（支持事件幂等重放、冲突隔离、流级序列缺口检测、Watchdog epoch 重建校验、Builder/Evaluator 双列质量门与服务端脱敏过滤）及 `127.0.0.1` 回环移动端自适应只读 HTML 看板（零写接口、零浏览器密钥）。
4. **受治理验证与发布流水线（`mac_companion/` + `tools/release_steward/`）**：
   - 双 `TMPDIR` F004 黑盒/白盒与分支覆盖门、独立 Evaluator 只读复核、隔离托管 `UID 504` Release Steward Ed25519 鉴证及 GitHub App 受保护 `main` 自动合入。

---

## 环境与安装

- **Python**：`>= 3.11`（核心包 `factory_core/` 为纯标准库零三方依赖；运行全套门禁需安装 `requirements-test.txt`、`requirements-updater.txt`、`requirements-mcp.txt`）。
- **嘉立创 EDA 专业版（可选真机实测）**：macOS `/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro`（已实测 `4.1.128.eafc08c8`）。离线 `.eprj3` 解析、一致性检查、受控改版与回滚可在 Linux/macOS 无 GUI 环境下直接运行。

---

## 三个公开可运行 `.eprj3` 案例

| 案例 | 工程目录 | 运行命令 | 预期与实测结果 |
|---|---|---|---|
| **Case 1：元器件审查** | `examples/eprj3/case1_component_audit` | `python -m m6eda audit-eprj3 examples/eprj3/case1_component_audit` | 检出 `R2` 占位阻值 `"TBD"`、`R3` 占位阻值 `"?"`、`R2` PCB 缺阻值、`R3` PCB 缺件、`R2` 封装不一致；`LCEDA-Pro format validate` `error=0`。 |
| **Case 2：原理图与 PCB 一致性** | `examples/eprj3/case2_sch_pcb_consistency` | `python -m m6eda check-consistency-eprj3 examples/eprj3/case2_sch_pcb_consistency` | 报告 `status="inconsistent"`：`missing_on_schematic=["R4"]`、`footprint_mismatch` `R2`（`FactoryPads` vs `AltPads`）及 4 条 `unobserved_schematic_pins`。 |
| **Case 3：受控改版与失败回退** | `examples/eprj3/case3_controlled_revision` | `python -m m6eda plan-revision-eprj3 ...` → `apply-revision-eprj3 ...` | 未审批拒绝；`--simulate-failure` 返回 `rolled_back` 且副本逐字节还原；审批执行后 `R1` 阻值与 `R1.1` 网络生效、`audit-eprj3` 与 `check-consistency-eprj3` 全绿、源目录 SHA-256 不变。 |

### 真实 `LCEDA-Pro` 与多模型 Agent 命令示例

```bash
# 1. 调用嘉立创 EDA 专业版校验 .eprj3 格式并做无头专场只读回读
python -m m6eda lceda-inspect examples/eprj3/case1_component_audit --validate-only
python -m m6eda lceda-inspect examples/eprj3/case1_component_audit

# 2. 通过零付费 CLI 模型代理执行审查工作流（已实测 agy-cli 1.5.30 与 mock 基线）
python -m m6eda agent-run examples/eprj3/case1_component_audit \
  --provider agy-cli \
  --task "Audit Case 1 .eprj3 components using eprj3_audit and summarize findings."

# 3. 启动本地 127.0.0.1 只读 F006 Control Tower 看板（按需本地查看，无外网暴露）
python -m f006_tower render-html --out /tmp/f006-tower-preview.html
python -m f006_tower serve --host 127.0.0.1 --port 8765
```

详细真机实测与多模型对比数据见 [`.eprj3` 真实工程与多模型实测验收台账](docs/eprj3-live-acceptance.md) 与 [立项目标验收记录](docs/acceptance.md)。

---

## 全量测试与验收运行

```bash
python -m unittest discover -s tests -v
python scripts/run_iteration_suite.py --suite blackbox --output /tmp/bb.json
python scripts/run_iteration_suite.py --suite whitebox --output /tmp/wb.json
```

---

## 当前边界与待办说明

- 本仓库已通过全部离线单测、黑白盒契约测试、`LCEDA-Pro 4.1.128` 实测、零付费 `agy-cli 1.5.30` Agent 实测与 `f006_tower` 本地只读看板实测。
- **仍保留的授权/账号边界**（详见 `docs/project-obligations.json`）：
  1. **F006.3 公网/云端部署**（按 `docs/f006-observability.md` §14 未授权云主机/公网暴露，当前严格限于本地回环只读运行）；
  2. **私有 M6 Platform 数据**（按《产品章程》§7 永久排除于公开仓库与测试之外）；
  3. **多模型外部配额边界**：`agy-cli`（`gemini-4-neon-medium`）与 `mock` 已跑通 3/3 案例；`agy-cli`（`claude-sonnet-5-5-medium` 429 第三方配额耗尽）、`codex-cli 0.174.0`（12/19 限额）、`claude-cli 2.1.333`（402 余额不足）与 `gemini-cli 0.72.0`（未登录 OAuth）已按零付费原则如实记录，未绕过或调用付费 API。
- **演示视频复现**：`python scripts/record_contest_demo.py --output m6-eda-agent-contest-demo.mp4`（详见 [演示视频说明](docs/contest-demo-video.md) 与 Release `v1.0.0`）。
