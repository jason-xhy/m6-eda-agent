# 运行中任务撤权与迟到结果隔离（Mid-run Attempt Revocation）

- 状态：**实现候选；未经独立验收；未部署**。
- 目的：支持可信本地控制面对正在运行的 `running` 或 `awaiting_evaluation` 尝试（attempt）即时撤权，阻断僵死执行器（zombie executor）的迟到心跳、检查点、提交与评估，同时保留已准入 D004 调用的副作用审计回执与冷读能力。

## 1. 状态与撤权台账（`mac_companion/supervisor.py`）

- 新增只增台账 `attempt_revocations(task_id, attempt, builder_id, workspace_id, reason_code, actor_id, revoked_at)`，主键 `(task_id, attempt)`。
- `revoke_attempt(db, *, task_id, expected_attempt, reason_code, actor_id, now=None)`：
  - 仅作用于 `status IN ('running', 'awaiting_evaluation')` 且 `attempt_count == expected_attempt` 的当前尝试；同一 `(task_id, expected_attempt, reason_code)` 幂等，不同原因报错。
  - 写入 `attempt_revocations`，将任务置为 `status='interrupted'`、`last_error_code='ATTEMPT_REVOKED'` 并清空 `builder_id`/`workspace_id`/`lease_until`，记录 `attempt_revoked` 事件。
- `check_attempt_active(db, *, task_id, attempt, builder_id, workspace_id, now=None)`：
  - 供编排层在阶段边界调用；若该 attempt 已在 `attempt_revocations` 中立即 fail closed（`"attempt lease revoked"`），若租约非 `running` 或已过期则报 `"attempt lease is inactive or expired"`。

## 2. 迟到结果与 D004 边界

- **迟到提交与评估阻断**：
  - `heartbeat` / `save_checkpoint` 因租约被清空自动拒绝。
  - `submit_for_evaluation` 对已撤权 attempt 明确拒绝（`"attempt lease revoked; late submission rejected"`）。
  - `verify_iteration_ci` 与 `evaluate_task` 对已撤权 attempt 拒绝（`"revoked attempt cannot enter evaluation"`）。
- **已准入 D004 调用与冷读边界**：
  - 已经进入事务的 D004 `finish_call` 仍记录其副作用回执（`d004_admissions`，可通过 `read_scope` / `read_receipts` 查阅），撤权后不允许再新建 `seal`；新的 D004 调用因任务不再处于 `running` 被立即拒绝。
  - 在撤权前已完成 `owner.seal` 的作用域，其 `read_local_result` 冷取证读取不受撤权及后续 `resume` 推进 `attempt_count` 影响。
- **恢复路径**：
  - Owner/Operator 通过 `reconcile_interrupted(..., decision="resume")` 恢复后，旧 attempt 1 的迟到提交仍被永久拒绝，新 `claim_next` 开启 attempt 2 并可正常完成验收。
