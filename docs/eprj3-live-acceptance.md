# `.eprj3` 真实工程与多模型实测验收台账

**测试日期**：2026-12-13  
**工程格式与工具版本**：
- 嘉立创 EDA 专业版 CLI：`JLCEDA Pro 4.1.128.eafc08c8`（运行模式：`HALF_OFFLINE`）
- Python 运行环境：`Python 3.11.16`
- 隔离原则：所有无头专场（`--headless`）仅在临时目录的公开合成工程副本上执行，`finally` 显式执行 `session close --destroy true` 与 `session abort`；测试前后宿主会话列表长度均为 `28 == 28`（`user_sessions_preserved=True`），零私有工程触碰。

---

## 一、三个公开可运行 `.eprj3` 工程实测结果

### Case 1：元器件审查（`examples/eprj3/case1_component_audit`）
- **工程名**：`Case1Audit`
- **基线 `manifest_sha256`**：`e9487d6b4c32be2a59726d6469dc953a1682eafc24a7664239415b679940fe74`
- **执行命令**：
  - `python -m m6eda audit-eprj3 examples/eprj3/case1_component_audit`（exit `0`）
  - `python -m m6eda lceda-inspect examples/eprj3/case1_component_audit --validate-only`（exit `0`）
  - `python -m m6eda lceda-inspect examples/eprj3/case1_component_audit`（exit `0`）
- **实测输出**：
  - `LCEDA-Pro format validate`：`sch/Case1SCH/Main.esch2` `error=0`，`pcb/Case1PCB.epcb2` `error=0`。
  - `LCEDA-Pro` 无头专场回读（`headless=True`, `version="4.1.128"`）：`schCount=3, pcbCount=2, nets=["FACTORY_OUT", "FACTORY_IN"]`。
  - `audit-eprj3` 检出全部 5 项预置异常：
    1. `invalid_value_format`（`schematic`, `R2`, `value="TBD"`）
    2. `invalid_value_format`（`schematic`, `R3`, `value="?"`）
    3. `missing_value`（`pcb`, `R2`）
    4. `missing_on_pcb`（`R3`）
    5. `footprint_mismatch_sch_pcb`（`R2`, `FactoryPads` vs `AltPads`）

### Case 2：原理图与 PCB 一致性检查（`examples/eprj3/case2_sch_pcb_consistency`）
- **工程名**：`Case2Consistency`
- **基线 `manifest_sha256`**：`1b746b8fe5bc53762448308b35d4b3a58b6aaf4e673a9e11d9708a48813b1312`
- **执行命令**：
  - `python -m m6eda check-consistency-eprj3 examples/eprj3/case2_sch_pcb_consistency`（exit `0`）
  - `python -m m6eda lceda-inspect examples/eprj3/case2_sch_pcb_consistency`（exit `0`）
- **实测输出**：
  - `LCEDA-Pro format validate`：`error=0`。
  - `LCEDA-Pro` 无头专场回读：`schCount=2, pcbCount=3, nets=["FACTORY_OUT", "FACTORY_IN"]`。
  - `check-consistency-eprj3` 报告 `status="inconsistent"`：`missing_on_schematic=["R4"]`、`footprint_mismatch=[{"ref":"R2","schematic_footprint":"FactoryPads","pcb_footprint":"AltPads"}]`，并将未显式连线的原理图引脚归入 `unobserved_schematic_pins`（不误报网络冲突）。

### Case 3：受控改版、差异验证与失败恢复（`examples/eprj3/case3_controlled_revision`）
- **工程名**：`Case3Revision`
- **基线 `manifest_sha256`**：`a2a33a8c758397b41375a49a2478723b46044cfbbbc6d784d642aadedbea09d0`
- **改版规范**：`examples/eprj3/case3_controlled_revision/revision_spec.json`（将 `R1` 原理图与 PCB 阻值改为 `22k`，并将 PCB `R1.1` 焊盘网络从 `FACTORY_IN` 改为 `FACTORY_OUT`）。
- **执行命令与实测结果**：
  1. 生成待审批计划：`python -m m6eda plan-revision-eprj3 examples/eprj3/case3_controlled_revision --operations examples/eprj3/case3_controlled_revision/revision_spec.json` → `plan_sha256="1ec9ef3d9c3b0645b244566d4273d5ac30249062b84145e627d91319fd972297"`。
  2. 模拟失败自动回退（`--simulate-failure`）：返回 `status="rolled_back"`，`result_sha256 == base_sha256`（`a2a33a8c...09d0`，逐字节还原）。
  3. 持审批令牌 `APPROVE:<plan_sha256>` 在独立副本执行改版：返回 `status="applied"`，`applied_operations=3`，`result_sha256="12fa8e72ed0d23c766a1cf12a77d5ca5ad668f4222ce58c6c97d012ad09ad2c5"`。
  4. 改版前后 `LCEDA-Pro 4.1.128` 无头专场回读对比：
     - 改版前：`schCount=2, pcbCount=2, nets=["FACTORY_OUT", "FACTORY_IN"]`
     - 改版后：`schCount=2, pcbCount=2, nets=["FACTORY_OUT"]`
     - 改版后 `audit-eprj3` `findings=[]`、`check-consistency-eprj3` `status="consistent"`；源目录 `manifest_sha256` 保持 `a2a33a8c...09d0` 完全不变（`source_unchanged=True`）。

---

## 二、多模型 Agent 闭环实测对比（零 OpenAI API 付费约束）

依据《项目章程》§8（禁止产生 OpenAI API 令牌计费、禁止静默降级付费 key），在取消 `OPENAI_API_KEY` 的环境下使用同一代码版本与同一组 `.eprj3` 案例执行 `python -m m6eda agent-run`：

| Provider / 模型通道 | CLI 版本 | Case 1 | Case 2 | Case 3 | 工具调用轨迹与实测结论 |
|---|---|---|---|---|---|
| `agy-cli`（`gemini-4-neon-medium` / Google） | `1.5.30` | **PASS**（exit `0`） | **PASS**（exit `0`） | **PASS**（exit `0`） | 默认与显式 `--model gemini-4-neon-medium` 均跑通 3 案例，零 OpenAI API 计费。 |
| `mock`（确定性基线） | `Python 3.11.16` | **PASS**（exit `0`） | **PASS**（exit `0`） | **PASS**（exit `0`） | 依次调用 `eprj3_audit` 与 `eprj3_consistency`，作为可重复回归基线。 |
| `agy-cli`（`claude-sonnet-5-5-medium` / Anthropic） | `1.5.30` | `blocked`（exit `2`） | `blocked`（exit `2`） | `blocked`（exit `2`） | 实测返回 `RESOURCE_EXHAUSTED (code 429): Third-party quota reached`（149h48m 冷却），未绕过或降级付费 API。 |
| `codex-cli`（ChatGPT OAuth） | `codex-cli 0.174.0` | `blocked`（exit `2`） | `blocked`（exit `2`） | `blocked`（exit `2`） | 实测触发账户配额上限（`You've hit your usage limit ... try again at Dec 19th, 2026`），未绕过或降级付费 API。 |
| `claude-cli` | `2.1.333` | `blocked`（exit `2`） | `blocked`（exit `2`） | `blocked`（exit `2`） | 实测返回 `API Error: 402 Insufficient Balance`，未启用付费余额。 |
| `gemini-cli`（Google CLI） | `0.72.0` | `blocked`（OAuth） | `blocked`（OAuth） | `blocked`（OAuth） | 无 `GEMINI_API_KEY` 时弹出浏览器 OAuth 交互登录提示，按零付费及非交互原则保持 `fail-closed`。 |

---

## 三、F006 Control Tower 本地只读看板冒烟实测

在回环地址 `127.0.0.1` 临时端口启动 `f006_tower.server.create_server`：
- `GET /?project=m6-eda-agent` → `200 OK`（`7381` 字节移动端自适应只读 HTML，零外链脚本、零内嵌密钥、零写控件）
- `GET /api/snapshot?project=m6-eda-agent` → `200 OK`
- `GET /api/timeline?project=m6-eda-agent` → `200 OK`
- `POST /api/snapshot?project=m6-eda-agent` → `405 Method Not Allowed`
