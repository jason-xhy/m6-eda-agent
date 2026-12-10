# 统一快照与证据规范

snapshot(source, revision, coverage, project) 封装规范化元器件列表。source 为 synthetic/web/cli，revision 为调用者记录的工程版本，coverage 为 partial/complete。标签不是自动证明，真实 CLI 验收必须另附命令、版本及原始输出。

Web probe 仅提供当前编辑器位号，保留 null 和失败状态，不填造封装，不转为完整快照。compare 仅比较同一声明版本、完整覆盖的元器件位号/封装多重集合，不证明网表或电气等价。真实转换器待实测。

运行 python -m unittest discover -s tests -v。新增测试使用合成数据，不作为赛事真实工程案例。
