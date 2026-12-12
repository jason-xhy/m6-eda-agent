# 确定性语义验收门（Deterministic Semantic Gate）

- 状态：**实现候选；未经独立验收；未部署**。
- 目的：在 F003 `evaluate_task` 门禁中接入确定性语义判据，防止“schema 合法、绑定一致、摘要匹配但业务语义错误”的结果通过验收（R2 §6：用 LLM 裁判反而使错误提交率升至 0.333）。

## 1. 四类事实分离

1. **Transport receipt**：消息投递回执（F002 `deliveries`），不证明工具执行。
2. **Execution receipt**：工具执行回执（`d004_admissions` / `d004_result_store`），不证明内容正确。
3. **Semantic evidence**：确定性判据对照任务契约与权威结果字节出具的 `match` / `mismatch` / `unavailable` 裁决（`factory_core/semantic.py`、`mac_companion/semantic_checkers.py`）。
4. **Acceptance verdict**：F003 `evaluate_task` 在 F004 双套件、两次 CI、F005 双报告、Evaluator 签名与语义门全部满足后的最终状态落账。

## 2. 确定性判据原则与钉住流程

- **严禁将模型/LLM 裁判注册为 semantic checker**。判据必须是确定性 oracle（当前内置示例为 `synthetic.line_count` v1，复用 `mac_companion.synthetic_lines.expected_result`）。
- 可信本地配置通过 `configure_semantic_checkers(db, project_id=..., checkers={checker_id: version})` 不可变钉住项目允许的判据版本。
- 任务 `payload["semantic_contract"]` 声明 `checker_id`、`checker_version` 与 `inputs`。`evaluate_task(..., verdict="passed", semantic_checkers=...)` 在事务内强制校验合约、已钉住版本、`trusted_result_reader` 返回的权威字节及判据结论；`mismatch` 或 `unavailable` 均保持 `awaiting_evaluation` 阻断。

## 3. 尚未覆盖项

- EDA 网表一致性判据（`m6eda.named_connectivity.compare_observations`）接入。
- 无确定性判据的开放式任务仍需人工与独立 Evaluator 复核。
