# Fail-Closed 类型化任务计划与执行前门禁（Typed Task Plans）

- 状态：**已通过独立验收并合入 `main`**。
- 目的：落成 R4（类型化计划与工具调用前验证），在真正触发本地工具或工作流之前，通过纯标准库 `factory_core/typed_plan.py` 强制执行能力白名单、只读/有限写边界、风险等级预算、原始参数/连线类型校验与 DAG 无环拓扑排序，并由 `mac_companion/typed_plan_runner.py` 以严格 fail-closed 方式执行。

## 1. 类型化计划前门禁（`factory_core/typed_plan.py`）

- 顶层必填键：`schema_version` (`"1"`)、`task_id`、`attempt`、`mode` (`"read_only"` | `"bounded_write"`)、`max_risk_tier` (`"low"` | `"medium"` | `"high"`)、`max_tool_calls`、`fail_closed`（必须为 `True`）、`steps`。
- 外部能力规格 `capability_specs` 与任务 `allowed_capabilities` 共同约束每一步：
  - 未授权或未知能力立即拒绝；
  - `mode == "read_only"` 禁止任何 `side_effect != "none"` 的写入能力；
  - 能力 `risk_tier` 不得高于计划 `max_risk_tier`；
  - 原始参数严格区分 `bool` 与 `int`（`type(v) is int`），`{"$from": upstream}` 必须已在 `after` 中声明且上游 `output_type` 与目标参数类型一致；
  - Kahn 拓扑排序拒绝自环、未知依赖与依赖环，输出确定性 `execution_order`。

## 2. Fail-Closed 执行器（`mac_companion/typed_plan_runner.py`）

- 明确拒绝 R4 §4.4 “flagged 仍继续执行” 的退让策略：若配置了 `screener`，仅当返回 `{"verdict": "approved", "flags": []}` 时才允许执行；任何 `flagged`、非空 `flags` 或筛选器异常一律 fail closed（`SCREENER_BLOCKED` / `SCREENER_UNAVAILABLE`）。
- 每步执行前调用 `check_active()`（可直接组合 G5 `supervisor.check_attempt_active`），无论是抛出异常还是返回 `False` 均立即 fail closed 中止剩余步骤（`ATTEMPT_INACTIVE`）。
- 单步执行失败立即停止且不盲目重试（`STEP_EXECUTION_FAILED`），并校验工具输出满足声明的 `output_type`（`OUTPUT_TYPE_MISMATCH`）。
