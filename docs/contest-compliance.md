# 赛事合规门禁（2026-12-13 更新）

官方来源：
- https://oshwhub.com/activities/ai-hardware-tool-ecosystem
- https://activity.jlc-bbs.com/activity-detail/26120400562
- https://oshwhub.com/article/article_lmecuseu
- https://prodocs.lceda.cn/cn/api/guide/cli.html

## 强制验收核对

- [x] **赛期内独立新立项、公开源码、真实连续提交**，零复制私有 M6 Platform 源码或工程数据。
- [x] **正式接入真实嘉立创 EDA CLI 与 `.eprj3` 文件**：已在 `examples/eprj3/` 提供 3 个真实 `.eprj3` 工程，并在本机 `JLCEDA Pro 4.1.128.eafc08c8` 完成 `format validate`（`error=0`）与 `--headless` 专场打开/回读/关闭实测（见 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)）。
- [x] **AI Agent 接入模型实测**：已在同一代码与 3 组 `.eprj3` 样例上完成 `agy-cli 1.5.30`（含 `gemini-4-neon-medium`）与 `mock` 基线闭环实测（零 API 付费），并如实记录 `agy-cli claude-sonnet-5-5-medium`（429）、`codex-cli 0.174.0` 配额上限、`claude-cli 2.1.333` 402 余额不足及 `gemini-cli 0.72.0` 未登录边界。
- [x] **中文 README、目标验收表、三个可运行案例及安装/运行/预期说明**：已更新 [README.md](../README.md)、[docs/acceptance.md](acceptance.md) 与各案例 `README.md`，保留 `#嘉立创EDA AI生态热身赛`。
- [x] **演示视频录制与可复现产物**：已通过 [scripts/record_contest_demo.py](../scripts/record_contest_demo.py) 生成 1080p 隐私安全版演示视频（含场景痛点、真机操作、异常处理与回滚、多模型/控制塔与边界说明），并附可复制标题/简介 `#嘉立创EDA AI生态热身赛`（见 [docs/contest-demo-video.md](contest-demo-video.md) 与 GitHub Release `v1.0.0`）。
