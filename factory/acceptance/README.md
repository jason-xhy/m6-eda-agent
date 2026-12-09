# Independent acceptance boundary

Bootstrap acceptance is not independent yet. A trusted reviewer must freeze tests outside the candidate branch (separate protected repository or trusted base), mount them read-only in an isolated evaluator sandbox, and execute candidate code without credentials or network access. Candidate tests are regression evidence only. Never execute untrusted PR code in pull_request_target with secrets. No protected test store has been provisioned.

F001 reviewer: inspect state machine, caller identity trust, CI metadata association, path classification, ledger durability and bypasses. Record failures and candidate SHA; do not patch. Require a new review after any candidate change.
