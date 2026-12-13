# Web Adapter 技术说明（辅助只读探测）

官方依据：`https://prodocs.lceda.cn/cn/api/guide/invoke-apis.html`

- 只读探测脚本：`scripts/web_probe.js` 调用官方 `SCH/PCB_PrimitiveComponent.getAll()`，用于辅助只读探测并记录页面局部状态；不会推断缺失封装或将局部页面当作完整工程。
- 按 2026-12-09 最终验收路线决策，正式验收以桌面 `LCEDA-Pro` CLI 与 `.eprj3` 工程转换链路为准（[docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md)），`scripts/web_probe.js` 保持只读辅助定位，不替代 CLI 实测证据。
