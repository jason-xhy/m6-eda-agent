# 审批与证据预演

approval.record_decision 记录调用者声明的审批人、明确决定及方案 SHA-256；approved_simulation 检查决定、方案绑定及原始数据摘要后，仅执行内存模拟。审批记录不是身份认证或数字签名，不能授权真实 EDA 写入。原 simulate 函数仍是底层离线测试工具。

 evidence.rehearsal_record 只生成 synthetic 级别记录，compare_rehearsals 仅比较相同案例及版本的模拟结果；摘要检测意外变更，不防止有能力重算摘要的攻击者。真实模型对比及 CLI 证据归档待实现。
