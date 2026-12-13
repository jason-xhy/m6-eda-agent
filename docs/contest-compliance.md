# 赛事合规门禁（2026-12-13 更新）

官方来源：
- https://oshwhub.com/activities/ai-hardware-tool-ecosystem
- https://activity.jlc-bbs.com/activity-detail/26120400562
- https://oshwhub.com/article/article_lmecuseu
- https://prodocs.lceda.cn/cn/api/guide/cli.html

## 强制验收核对

- [x] **赛期内独立新立项、公开源码、真实连续提交**，零复制私有 M6 Platform 源码或工程数据。
- [x] **正式接入真实嘉立创 EDA CLI 与 `.eprj3` 文件**：已在 `examples/eprj3/` 提供 3 个真实 `.eprj3` 工程，并在本机 `JLCEDA Pro 4.1.128.eafc08c8` 完成 `format validate`（`error=0`）与 `--headless` 专场打开/回读/关闭实测（见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)）。
- [x] **AI Agent 接入模型实测**：已在同一代码与 3 组 `.eprj3` 样例上完成 `agy-cli 1.5.30` 与 `mock` 基线闭环实测（零 OpenAI API 付费），并如实记录 `codex-cli 0.174.0` 配额上限与 `claude-cli 2.1.333` 余额不足边界。
- [x] **中文 README、目标验收表、三个可运行案例及安装/运行/预期说明**：已更新 [README.md](../README.md)、[docs/acceptance.md](acceptance.md) 与各案例 `README.md`，保留 `#嘉立创EDA AI生态热身赛`。
- [ ] **演示视频录制与提交**（`hard_blocked` 人工物理动作）：需参赛者本人在截止日期 `2027-02-12` 前完成真机演示录屏并随简介 `#嘉立创EDA AI生态热身赛` 提交。
