# 受治理验收契约（Governed Acceptance）

- 状态：**已通过独立验收并合入 `main`（见 `docs/unattended-merge.md` 与 `docs/release-steward.md`）**。
- 目的：在 F003 `evaluate_task` 完成门禁中强制绑定双角色 F005 架构审查报告与 Owner 预钉住公钥的独立 Evaluator Ed25519 签名声明，消除自报字符串和自评自批通道。

## 1. F005 架构审查报告契约（`factory_core/architecture.py`）

Builder（提交在 `submit_for_evaluation` 的 `evidence["architecture_review"]`）与 Evaluator（提交在 `evaluate_task` 的 `evidence["architecture_review"]`）均须提供如下结构：

- 顶层必填键：`schema_version` (`"1"`)、`role` (`"builder"` | `"evaluator"`)、`task_id`、`attempt`、`base_commit`（40 位小写 hex）、`candidate_commit`（40 位小写 hex）、`rules_sha256`（64 位小写 hex）、`reviewer_id`、`workspace_id`、`items`、`residual_violations`、`uncovered`。
- `items` 必须完整包含 `AGENTS.md` F005 规定的六项：
  1. `separation`（职责分离）
  2. `layering`（架构分层）
  3. `decoupling`（接口解耦）
  4. `state_boundaries`（状态、数据及进程边界）
  5. `independence`（安全与验收独立性）
  6. `maintainability`（可维护性与可替换性）
- 每项包含 `verdict`（`passed` / `failed` / `blocked` / `not_applicable`）、非空 `reason`（≤ 2000 字符）和至少 1 条 `evidence`（1..50 条）；`not_applicable` 无证据一律拒绝。
- `base_commit` 必须与 `candidate_commit` 不同；`architecture_passed` 要求 `residual_violations == []`、六项均为 `passed` 或 `not_applicable` 且至少有一项为 `passed`（拒绝全 `not_applicable` 空过）。按 `AGENTS.md` F005，`residual_violations` 记录阻断项，`uncovered` 为强制非阻断边界披露字段。
- Builder 与 Evaluator 报告的 `base_commit` 必须一致，且各自 `reviewer_id`/`workspace_id` 与任务当前身份绑定一致。

## 2. Evaluator 签名声明（`factory_core/attestation.py` & `mac_companion/evaluator_attestation.py`）

- 声明载荷 `factory-evaluation-attestation-v1`（canonical JSON UTF-8）绑定：`project_id`、`task_id`、`attempt`、`candidate_commit`、`evaluator_id`、`evaluator_workspace_id`、`verdict`、`evidence_sha256`、`rules_sha256`。
- `evaluate_task(..., attestation={"key_id": ..., "signature": ...})` 在事务内：
  1. 从 `governance_policies` 读取项目已钉住的 `rules_sha256`（无配置时禁止 `passed`）。
  2. 从 `evaluator_keys` 验证 `(project_id, key_id)` 对应的 `evaluator_id` 与调用方一致。
  3. 用已钉住的 Ed25519 公钥验证签名，并检查 `evaluation_attestations` 防止重放。
  4. 当配置了 `governance_policies` 时，非通过裁决（`changes_requested`/`rejected`）同样需要已钉住 Evaluator 的有效签名。

## 3. 信任模型与密钥托管声明

- **密钥托管决定真实独立性。** 如果私钥可被 Builder 所在的同一 OS 账号读取，则密码学签名不提供 OS 级独立性。
- Owner 须根据部署安全要求选择托管方式（例如：独立 macOS 账户、硬件安全密钥、独立主机或外部独立 Evaluator 持有私钥）。
- 本机测试夹具使用同进程临时生成的密钥验证协议与状态机逻辑，不代表真实 OS 隔离。

## 4. Owner 操作流程

1. Evaluator 侧生成密钥（`0o600`，禁止覆盖）：
   ```sh
   python -m mac_companion.evaluator_attestation keygen --private-out /path/to/evaluator.key
   ```
2. Owner 在可信侧钉住 `AGENTS.md` 规则摘要与 Evaluator 公钥（不可由云任务、Builder 或 Evaluator 调用）：
   ```python
   configure_governance_policy(
       db,
       project_id="...",
       rules_sha256="<sha256 of AGENTS.md>",
       evaluators={"eval-key-1": ("<evaluator_id>", "<public_key_hex>")},
   )
   ```
3. Evaluator 对本次裁决生成 canonical statement 并签名：
   ```sh
   python -m mac_companion.evaluator_attestation statement ... > statement.bin
   python -m mac_companion.evaluator_attestation sign --private /path/to/evaluator.key --statement-file statement.bin
   ```

## 5. 关联能力索引

- 密钥撤权与轮换已由 `gov-4` 合并交付，详见 [key-revocation.md](key-revocation.md)。
- 面向业务内容的确定性语义门（`ResultPolicy` 生产实现）已扩展至 EDA 领域，详见 [semantic-gate.md](semantic-gate.md)。
- 运行中任务撤权（mid-run revocation）已合并交付，详见 [midrun-revocation.md](midrun-revocation.md)。
- Fail-closed 类型化任务计划与执行前门禁已合并交付，详见 [typed-plans.md](typed-plans.md)。
- 确定性 Release Steward 与 GitHub App CAS 自动合并已合并交付，详见 [release-steward.md](release-steward.md) 与 [unattended-merge.md](unattended-merge.md)。

## 6. 确定性语义门扩展（G2 候选）

当任务 `payload` 包含 `semantic_contract` 时，F003 `passed` 还要求通过已钉住的确定性语义判据校验；详见 [semantic-gate.md](semantic-gate.md)。
