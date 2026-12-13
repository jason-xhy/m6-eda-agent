---
name: m6-eda-agent
description: 审查嘉立创EDA专业版 .eprj3 工程、核查原理图与PCB一致性并规划/执行隔离副本受控改版；仅使用已验证接口。
---

# 工作流

1. 确认用户授权、`.eprj3` 工程路径与目标；默认只读，禁止修改原工程目录，禁止触碰用户已打开的个人 GUI 会话或私有 M6 工程。
2. 核查本机 `LCEDA-Pro` 运行模式（必须为 `OFFLINE` 或 `HALF_OFFLINE`，禁止自动切换），使用 `python -m m6eda lceda-inspect <dir> --validate-only` 验证 `.esch2`/`.epcb2` 格式 `error=0`。
3. 使用 `python -m m6eda audit-eprj3 <dir>` 与 `python -m m6eda check-consistency-eprj3 <dir>` 获取确定性审查与一致性结论，并用 `python -m m6eda lceda-inspect <dir>` 在隔离临时副本上进行 `--headless` 专场回读，区分确定性规则发现与模型摘要。
4. 如需使用模型代理编排，调用 `python -m m6eda agent-run <dir> --provider agy-cli --task "..."`（零 OpenAI API 扣费，强制单步 JSON 动作边界）。
5. 改版前先通过 `python -m m6eda plan-revision-eprj3 <dir> --operations <spec>` 生成含 `base_sha256` 与 `plan_sha256` 的计划，获得 `APPROVE:<plan_sha256>` 后仅在隔离副本 `--target-dir` 上运行 `apply-revision-eprj3`；保留备份与差异验证，失败自动逐字节回退。
6. 保存脱敏运行记录（零本机用户路径、零凭据），并在实测台账记录工程版本、CLI 版本、模型版本、命令、退出码与 SHA-256。
