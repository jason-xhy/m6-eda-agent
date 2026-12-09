# 隔离工作区操作规范

Mac 可信操作者从冻结 base 创建独立任务分支及 worktree，例如 `git worktree add -b task/F002 ../m6-F002 <base-sha>`。Evaluator 使用不同的只读沙箱或独立 checkout，不共享 Builder 的可写目录；worktree 本身不是安全沙箱。禁止共享写权限、自动删除未知目录或直接推 main。当前手机端只建立远端任务分支，未执行本地 worktree。

change_gate 分类实际变更路径并核对声明层；ci_evidence 检查外部可信读取器提供的 PR CI 元数据。两者尚未连接 GitHub 强制门禁或状态机，不能视为真实授权证明。
