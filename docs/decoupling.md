# 四层解耦

能力：m6eda/capabilities.py 固定工具实现与安全边界。数据：model/snapshot 与 examples，独立于运行选择。策略：m6eda/policy.py 与 config/review-only.json、revision-rehearsal.json，限制工具及步数。配置：m6eda/config.py 与 runtime-demo.json，选择 provider/model/adapter/policy；不含密钥，不允许动态导入。Agent 编排接受策略并记录摘要。配置加载器当前仅解析选择，不自动创建真实客户端或适配器；实际装配待实现。策略文件与运行配置暂共目录但独立 schema。真实写入仍不存在。
