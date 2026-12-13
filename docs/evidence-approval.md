# 审批与证据记录规范

- **合成/内存预演接口（`m6eda/approval.py`、`m6eda/evidence.py`）**：`record_decision` 与 `approved_simulation` 用于离线内存预演与回归测试；该通道仅作预演使用，不授予真实文件写入权限。
- **真实 `.eprj3` 审批与证据链路（`m6eda/eprj3_revision.py`）**：基于 `manifest_sha256` 生成不可变 `plan_sha256`，强制 `APPROVE:<plan_sha256>` 令牌匹配、隔离副本执行与失败逐字节回滚，并在 [docs/eprj3-live-acceptance.md](eprj3-live-acceptance.md) 归档 `LCEDA-Pro 4.1.128` 实机对照证据与多厂商模型运行记录。
- **受治理发布鉴证（`factory_core/attestation.py`）**：F003/F005 正式发布由隔离托管 `UID 504` Release Steward 执行 Ed25519 密码学签名并经 GitHub App CAS 验签合并。
