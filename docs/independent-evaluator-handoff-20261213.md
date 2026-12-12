# AI Engineering Factory — 独立评审者（Evaluator）验收交接规范

> Handoff ID: `GOV-7-INDEPENDENT-EVAL-20261213`
>
> 角色：**Owner 本人指定的独立评审者（Independent Evaluator）**
>
> 评审对象：**`validation/gov-7-f702f9c-builder` @ `f702f9cac09f354156e6616e369722bb6674bd2e`**（注意：本文档所在的 `docs/...` 分支仅用于承载本交接说明，**不是**待验收代码分支）。

---

## 1. 独立性原则与证据纪律

1. 你与 Builder（另一个 AI 会话）相互独立：Builder 的报告、advisory 审查记录、测试数字一律仅作为**待核实的线索**，不可直接当作验收证据。
2. 所有结论必须来自你在**独立工作区**亲自检出、阅读与运行的结果。
3. 未亲自跑出并观察到全文输出的数字，不写 `PASS`；任何因权限、环境或额度无法完成的项，一律标为 `blocked` 并说明原因，严禁降级为通过。
4. 证据与 Builder 声明不一致时，以你实测为准，并在 `verdict.md` 中逐条指明差异。

---

## 2. 评审范围与提交链

- **仓库**：`https://github.com/jason-xhy/m6-eda-agent`
- **待评审分支**：`validation/gov-7-f702f9c-builder`
- **待评审候选提交**：`f702f9cac09f354156e6616e369722bb6674bd2e`
- **已验收本地有界基线**：`9896458068d66f33046842233b549b2e9cf0cede`
- **治理规则**：以候选提交 `f702f9cac09f354156e6616e369722bb6674bd2e` 中的 `AGENTS.md`（F004 测试门、F005 架构六项）为准；评审开始前先完整阅读并计算其 SHA-256。

逐包提交链（需按包核验，最后给出逐包与总体裁决）：

| 包 | 提交（40 位 SHA） | 声称的目标 |
|---|---|---|
| `gov-1` | `60e833342a180bcea1079853c5a41e6b63da748c` | F005 六项机检门 + Ed25519 钉住公钥签名验收（`docs/governed-acceptance.md`） |
| `gov-2` | `319cf6bb68258560efa14ed2c83cfabd2b5eae7b` | 确定性语义验收门，禁用 LLM 裁判（`docs/semantic-gate.md`） |
| `gov-3` | `862a30f82bdc7d9b7cdd9699d2e7b6ef217345c7` | 完成后证据失效登记与下游传递阻断（`docs/evidence-invalidation.md`） |
| `gov-4` | `0b1c5b250878aa03c4271dedf74f649c56b4a1ea` | Evaluator 密钥撤权、可选追溯作废与密钥轮换（`docs/key-revocation.md`） |
| `gov-5` | `07580a345400d65eb76917056a01688f3d756183` | 运行中 attempt 撤权、迟到结果隔离与 D004 在途回执保留（`docs/midrun-revocation.md`） |
| `gov-6` | `d87ad05a9a864867131b639253a8032816b5a059` | 应用层 EDA 命名网表语义判据 `m6eda.named_connectivity` v1（`docs/semantic-gate.md`） |
| `gov-7` | `f702f9cac09f354156e6616e369722bb6674bd2e` | 类型化任务计划 DAG 门禁 + fail-closed 执行器（`docs/typed-plans.md`） |

Builder 侧参考 CI 运行（仅作线索核对）：
- `gov-3`：GitHub Actions `Offline tests` run `49007810098`
- `gov-7`：GitHub Actions `Offline tests` run `49011527499`

---

## 3. 工作区与安全边界（必须遵守）

1. **新建独立工作目录**：创建一个全新的独立目录并从 GitHub 重新 `git clone`（切勿使用或修改 Builder 的任何本地目录）：
   ```sh
   git clone --no-single-branch https://github.com/jason-xhy/m6-eda-agent.git eval-gov7
   cd eval-gov7
   git checkout -b review/gov-7-f702f9c validation/gov-7-f702f9c-builder
   git rev-parse HEAD   # 必须严格等于 f702f9cac09f354156e6616e369722bb6674bd2e
   ```
2. **禁止写入受保护分支/环境**：不修改候选分支源码，不 merge，不推送 `main` 或任何 `-builder` 分支，不部署。
3. **验证性复现**：如需证明某个缺陷，可在本地临时分支编写最小复现测试并运行，但不得推送到远端。
4. **禁止越界访问**：不读取任何 Evaluator 私钥托管目录或私有工程数据。
5. **禁止以模型主观判断替代实测**：不得跳过真实测试运行与逐行代码审查。

---

## 4. 必做核验清单

### 4.1 提交链与四项架构硬不变量
1. 核对上表 `9896458068d66f33046842233b549b2e9cf0cede..f702f9cac09f354156e6616e369722bb6674bd2e` 的父子谱系与 7 个包节点 SHA。
2. **原始 5 个 `factory_core` 核心文件零改动**：
   ```sh
   git diff 9896458068d66f33046842233b549b2e9cf0cede..HEAD -- \
     factory_core/__init__.py factory_core/evaluation.py factory_core/result.py \
     factory_core/task.py factory_core/workflow.py
   ```
   输出必须为空。
3. **Core / Runtime 层零 `m6eda` 导入**：`factory_core`、`mac_companion`、`mac_orchestrator`、`d004_contract`、`f006_export` 中不得存在任何 `m6eda` 导入（包括动态 `importlib` / `__import__`）。
4. **覆盖率基线锁定**：`scripts/check_test_coverage.py` 中 `REQUIRED_TARGETS` 保持原有 19 项不变，阈值（`80` / `65` / `65` / `45`）未放宽。
5. **纯标准库 Core 兼容 Python 3.9**：`factory_core/{architecture,attestation,semantic,typed_plan}.py` 仅使用标准库（及 `factory_core.task`），并可在系统 Python 3.9（如 `/usr/bin/python3`）下导入成功。

### 4.2 F004 正式测试与第二次独立 GitHub CI
1. **虚拟环境**：Python 3.11 venv，安装 `requirements-test.txt`、`requirements-updater.txt`、`requirements-mcp.txt`。
2. **代理环境清理**：运行套件前先执行 `unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`（本地 localhost 健康检查在启用代理环境变量时会失败）。
3. **干净 HEAD 运行双套件**：
   ```sh
   export GITHUB_SHA=f702f9cac09f354156e6616e369722bb6674bd2e GITHUB_RUN_ATTEMPT=1
   GITHUB_JOB=blackbox-contract GITHUB_RUN_ID=<你自选的唯一正整数> \
     python -m scripts.run_iteration_suite blackbox --output blackbox.json
   GITHUB_JOB=whitebox-coverage GITHUB_RUN_ID=<另一个唯一正整数> \
     python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json
   ```
   - 已知偶发：`tests/blackbox/test_synthetic_lines.py` 中的 `test_wal_initialization_contention_preserves_ownership_verdict` 偶发 `SQLITE_BUSY_RECOVERY`。若它是唯一失败项，重跑一次并如实记录两次运行结果；若另有其他失败或复跑仍失败，直接判 `FAIL`。
4. **第二次独立 GitHub CI（`-evaluator` 分支）**：
   - 将同一提交 `f702f9cac09f354156e6616e369722bb6674bd2e` 推送至 `validation/gov-7-f702f9c-evaluator`（若当前会话无 GitHub 推送凭据，在报告中将该项标为 `blocked` 并写明请 Owner 代推）。
   - CI 结束后亲自核对 `Offline tests` 全部 5 个作业（`blackbox-contract`、`whitebox-coverage`、`test`、`updater-contract`、`mcp-contract`）状态与 run ID。

### 4.3 逐包对抗式代码审查（重点核查“能否绕过”）
- **`gov-1`**：能否使用未钉住密钥、自签名、重放 statement、或相同 `builder_id`/`workspace_id` 通过 `evaluate_task(..., verdict="passed")`？
- **`gov-2`**：提交伪造结果字节，或 semantic checker 不可用/未钉住时能否通过？是否存在把 LLM 注册为 checker 的路径？
- **`gov-3`**：上游 `completed` 任务证据被作废后，下游任务是否有任何路径进入 `ready` 或 `completed`？历史 `evaluations` 有没有被篡改？
- **`gov-4`**：已撤权密钥能否再签任何裁决（含非通过裁决）？`invalidate_signed_completions=True` 会不会误伤由另一密钥完成的后续 attempt？从 `False` 升级为 `True` 同原因再调用是否生效？
- **`gov-5`**：被撤权 attempt 能否再 `heartbeat`、`save_checkpoint`、`submit_for_evaluation`、`verify_iteration_ci` 或 `evaluate_task`？已准入的 D004 在途调用回执与 `read_local_result` 冷读是否完整保留？`reconcile_interrupted(..., decision="resume")` 后 attempt 2 能否正常完成？
- **`gov-6`**：伪造报告、引脚不匹配、`unobserved`（`allow_unobserved="false"`）、空端点、超长组件名能否判为 `match` 或绕过校验？Core/Runtime 分层是否干净？
- **`gov-7`**：`flagged` 计划、非空 `flags`、screener 异常、`bool` 冒充 `integer`、依赖环、未授权能力、`read_only` 模式写操作、执行中途撤权、不可哈希字段（如 `mode=[]`、`after=[[]]`）能否导致越权执行或未捕获异常？单步失败后是否有盲目重试？
- **重点待独立裁决观察项**：`mac_companion/typed_plan_runner.py` 中 `execute_typed_plan` 调用 `check_active()` 时仅在抛异常（如 `supervisor.check_attempt_active`）时中止，若调用方传入仅返回 `False` 而不抛异常的谓词则不会中止；请独立评估这是否构成接口缺陷或应保持契约。

### 4.4 F005 架构六项审查
按包输出 `separation`、`layering`、`decoupling`、`state_boundaries`、`independence`、`maintainability` 六项评审结果，每项标明 `passed | failed | blocked | not_applicable`、理由及具体证据（文件:行号或命令输出）。字段结构须符合 `factory_core/architecture.py`（`schema_version="1"`、`role="evaluator"`、`base_commit="9896458068d66f33046842233b549b2e9cf0cede"`、`candidate_commit="f702f9cac09f354156e6616e369722bb6674bd2e"`、使用你独立的 `reviewer_id` 与 `workspace_id`）。

---

## 5. 交付物与签名声明准备（全部保存在你的独立工作目录）

1. **`verdict.md`**：逐包裁决（`passed` / `changes_requested` / `rejected`）及一句话依据；总体结论；所有发现按严重程度分级列出（含复现步骤）。
2. **原始测试与 CI 证据**：`blackbox.json`、`whitebox.json`、`coverage.json`、完整运行日志、独立 `-evaluator` CI run ID 与链接，以及每个产物文件的 SHA-256。
3. **逐包 F005 六项 JSON**：符合 `factory_core/architecture.py` schema。
4. **`evidence.json` 与 canonical statement**：
   使用候选仓库内置 CLI 生成待签名声明（**注意：Ed25519 私钥签名由 Human Owner 在隔离托管账户下亲手完成，Evaluator 不触碰私钥或 `sudo`**）：
   ```sh
   python -m mac_companion.evaluator_attestation statement \
     --project-id <project_id> \
     --task-id <task_id> \
     --attempt <attempt> \
     --candidate-commit f702f9cac09f354156e6616e369722bb6674bd2e \
     --evaluator-id <evaluator_id> \
     --evaluator-workspace-id <evaluator_workspace_id> \
     --verdict <passed|changes_requested|rejected> \
     --evidence-file evidence.json \
     --rules-sha256 <sha256_of_AGENTS_md> \
     > statement.bin
   ```
   将 `verdict.md`、`evidence.json` 与 `statement.bin` 路径交回 Owner，由 Owner 核对声明原文后亲手签名并回传 128 位 hex 签名完成闭环。
