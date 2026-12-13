# 完成后证据失效与传播（Post-Completion Evidence Invalidation）

- 状态：**已通过独立验收并合入 `main`（无生产部署）**。
- 目的：当已 `completed` 任务的证据事后被发现失效时，以追加写方式登记失效记录并沿 `dependencies` 传递阻断，防止下游继续消费或交付（R0/R1）。

## 1. 不重写历史原则

- `invalidate_evidence(db, task_id=..., reason_code=..., evidence_ref=..., actor_id=...)` 仅对 `completed` 任务追加写入 `evidence_invalidations` 表与 `evidence_invalidated` 事件；原始 `evaluations` 记录与 `completed` 状态均保持不变。
- 相同 `(task_id, attempt, reason_code, evidence_ref)` 的重复调用幂等返回原记录。
- 复验通过新建任务或由 Owner 授权的新流程发起，不直接回改历史。

## 2. 依赖传播与门禁阻断

- `queued` / `ready` / `waiting_approval` 的传递下游任务自动转为 `blocked`（`last_error_code = 'UPSTREAM_EVIDENCE_INVALIDATED'`）。
- `running` / `awaiting_evaluation` / `completed` 的传递下游任务保留当前状态，追加 `upstream_evidence_invalidated` 事件；其中 `awaiting_evaluation` 任务若尝试 `evaluate_task(..., verdict="passed")` 将被拒绝（`changes_requested`/`rejected` 仍允许）。
- `_refresh_readiness` 阻止上游存在失效记录的 `queued` 任务进入 `ready`。

## 3. 信任边界

- `invalidate_evidence` 为可信本地配置入口；当前 `actor_id` 为非保留字字符串记录，密码学签核由 `factory_core/attestation.py` 与 `tools/release_steward/` 独立承担。
