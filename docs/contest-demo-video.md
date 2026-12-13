# 参赛演示视频说明与复现指南

- **话题标签**：`#嘉立创EDA AI生态热身赛`
- **视频文件名**：`m6-eda-agent-contest-demo.mp4`（随 GitHub Release `v1.0.0` 发布）
- **实测参数**：`1920x1080`、`H.264`（`yuv420p`）、`30 fps`、`2,339,891` bytes
- **SHA-256**：`df9e5b82cc55e23655e77702f2277c3d5d17c6ab824dbb21e9e4bd186e57e82f`

---

## 一、章节内容（全流程 6 段）

1. **00:00–00:10 场景与痛点**：硬件研发阻值/封装漏检、图板不一致、AI 误改风险与四层隔离架构（`factory_core/` + `m6eda/` + `f006_tower/`）。
2. **00:10–00:24 Case 1 实机操作**：`LCEDA-Pro 4.1.128`（`HALF_OFFLINE`）`format validate` + `--headless` 回读与 `audit-eprj3` 检出 5/5 预置异常（宿主会话 `28 == 28` 零污染）。
3. **00:24–00:38 Case 2 一致性核查**：检出 `missing_on_schematic=["R4"]`、`footprint_mismatch` `R2` 及 4 条 `unobserved_schematic_pins`（不误报冲突）。
4. **00:38–00:54 Case 3 异常处理与回滚**：未审批拒绝、`--simulate-failure` 逐字节回滚（`result_sha256 == base_sha256`）及 `APPROVE:<plan_sha256>` 隔离副本生效且源目录 SHA-256 不变。
5. **00:54–01:08 多模型实测 & F006 控制塔**：同一代码与 3 组 `.eprj3` 案例实测 `agy-cli`（`gemini-4-neon-medium`）与 `mock` 全通过，如实记录 `claude-sonnet-5-5-medium`（429）、`codex-cli`（12/19 限额）、`claude-cli`（402）与 `gemini-cli`（未登录）边界，并展示 `127.0.0.1` 只读看板端点。
6. **01:08–01:20 完备性、当前边界与复现命令**：列出公开仓库一键复现命令、已知边界（禁私有 M6 数据、§14 禁未授权公网云端部署、零付费不绕过外部配额）。

---

## 二、一键本地复现

```bash
python scripts/record_contest_demo.py --output m6-eda-agent-contest-demo.mp4
```

- 隐私与安全保障：脚本仅在隔离临时副本运行真实命令，自动脱敏本机绝对路径，不抓取桌面全屏像素，不触碰宿主已有 `LCEDA-Pro` 会话。

---

## 三、投稿标题与简介模板（可直接复制）

- **标题**：`M6 EDA Agent：面向嘉立创 EDA 专业版的工程审查与受控改版智能体 #嘉立创EDA AI生态热身赛`
- **简介**：
  `#嘉立创EDA AI生态热身赛`
  `独立开源仓库：https://github.com/jason-xhy/m6-eda-agent`
  `视频演示了基于 .eprj3 与 JLCEDA Pro 4.1.128 无头 CLI 的 Case 1 元器件审查、Case 2 原理图/PCB 一致性核查（含 unobserved 引脚隔离）、Case 3 审批令牌受控改版与模拟失败逐字节回滚、零 API 付费模型实测及 F006 本地只读控制塔看板。`
