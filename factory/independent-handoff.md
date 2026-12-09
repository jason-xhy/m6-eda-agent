# F001 independent evaluator handoff

Observed GitHub state: main b9977407015feaa32d698eac98c00970683dae65, protected=false; rulesets list empty; protection endpoint 403 integration permission; PR #1 reviews empty. Prior candidate 32a14c4427a6bd17a286ee149ac5ce018a1a2b45 PR CI 48292775556 ran 83 tests OK in 0.214s.

## Independent reviewer task
Resolve current PR #1 head and base from GitHub at execution time. Use a fresh sandbox with no write/merge credentials and no builder conversation. Read factory/specs/F001.md and the diff. Run trusted tests from outside the candidate, plus regression tests in a disposable sandbox. Inspect identity spoofing, mutable state, stale CI/base, path classification, ledger partial writes, untrusted workflow changes and credential exposure. Report findings, severity, exact SHA and raw evidence; do not edit or approve automatically. Any new commit invalidates review.

## Repository administrator task
Configure main protection requiring PR, independent review, dismissal of stale approvals, required CI and up-to-date branch, no force pushes/deletion and no bypass where supported. Verify settings via API or UI. Do not claim protection until confirmed. Keep draft PR unmerged until independent acceptance. If no second eligible reviewer exists, escalate rather than waive review.

## Hardware track
Keep product CLI/DRC acceptance separate from factory bootstrap. No synthetic evidence substitutes for real EDA.
