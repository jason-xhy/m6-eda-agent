# Evaluator 密钥撤权与轮换（Key Revocation & Rotation）

- 状态：**实现候选；未经独立验收；未部署**。
- 目的：配合 Q1 独立账户私钥托管，提供 Evaluator 公钥的受控轮换与撤权能力；支持显式选择是否连带作废该密钥已签发的已完成任务。

## 1. 撤权与历史保护

- `revoke_evaluator_key(path, *, project_id, key_id, reason_code, actor_id, invalidate_signed_completions, now=None)`：
  - 将 `(project_id, key_id)` 写入 `evaluator_key_revocations`；此后 `evaluate_task` 对所有需要签名的裁决（含 `passed`/`changes_requested`/`rejected`）一律拒绝为 `attestation key revoked`。
  - 默认**不**自动改写历史；只有显式传入 `invalidate_signed_completions=True` 时，才会在同一事务内对由该 `key_id` 签发的 `completed` 任务追加 `EVALUATOR_KEY_REVOKED` 失效记录（`evidence_ref = key:<project_id>/<key_id>`）并传递阻断下游。原始 `evaluations` 与 `completed` 状态保持不变。

## 2. 轮换与不可变配置边界

- `rotate_evaluator_key(path, *, project_id, new_key_id, evaluator_id, public_key, actor_id, now=None)`：
  - 要求项目已配置 `governance_policies`，`new_key_id` 未曾存在（含已撤权），`public_key` 在本项目内从未注册（永久禁止复用现役或已撤权公钥），且轮换后活跃密钥总数 ≤ 10。
  - `configure_governance_policy` 保持不可变：轮换是唯一合法的密钥追加通道（轮换后若再次以初始集合调用 `configure_governance_policy`，会因全集变化而触发 `already pinned` 拒绝）。
