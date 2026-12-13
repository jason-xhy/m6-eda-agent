# 开发路线图

目标截止：2027-02-12（以官方规则为准）。

- **12月9–15日（已完成）**：核实官方 CLI（`JLCEDA Pro 4.1.128.eafc08c8`）与 `.eprj3` 格式规范，建立 3 个公开可运行合成 `.eprj3` 演示工程（`examples/eprj3/case1..case3`）。
- **12月16–31日（已完成）**：实现 `.eprj3` 原生只读解析、元器件审查（`audit-eprj3`）、原理图↔PCB 一致性核查（`check-consistency-eprj3`）及 `LCEDA-Pro` 无头专场只读回读（`lceda-inspect`）。
- **1月1–20日（已完成）**：实现基于审批令牌的受控改版（`plan-revision-eprj3` / `apply-revision-eprj3`）、差异验证与失败逐字节恢复，以及本地只读 `f006_tower` 控制塔投影与移动端看板。
- **1月21日–2月5日（已完成）**：完成全量 F004 黑盒/白盒与分支覆盖集成验证、`LCEDA-Pro 4.1.128` 真机实测及零付费 CLI 模型代理验证（`agy-cli 1.5.30`、`mock` 基线；`codex-cli`/`claude-cli` 配额/余额边界如实登记）。
- **2月6–10日（已完成）**：中文 README、目标验收表、3 个公开可运行 `.eprj3` 案例、`f006_tower` 本地控制塔、可复现 1080p 演示视频生成器（`scripts/record_contest_demo.py`）及 Release `v1.0.0` 物料均已交付（保留 `#嘉立创EDA AI生态热身赛`）。
