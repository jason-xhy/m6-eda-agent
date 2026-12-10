# F002 — Reliable Messaging and Delivery

Status: reusable local durable delivery queue implemented; bounded retry for idempotent GitHub GET requests implemented; GitHub PUT retains read-after-write reconciliation. The durable queue is not yet wired into Daemon B's ChatGPT UI sender. It cannot repair failures inside the ChatGPT service or guarantee that the platform accepts every message.

## 1. Failure classes

Treat these as separate fault domains:

1. **ChatGPT UI submission:** accessibility action fails before send; send is rejected; or the UI/network times out after submission and the outcome is unknown.
2. **Cloud transport:** GitHub/HTTPS requests fail, rate-limit, time out, or lose an acknowledgement.
3. **Local execution:** a task has been claimed or executed but the result is not durably recorded or published.
4. **Conversation lifecycle:** a new chat is created but its conversation locator or first-message receipt is not observed.

Do not report a local button click, process exit code zero, or an HTTP client timeout as proof that a message was delivered.

## 2. Delivery semantics

Exactly-once delivery cannot be guaranteed for arbitrary UI automation because the ChatGPT UI does not expose an application-level idempotency key for message submission. F002 therefore uses:

- **At-least-once retry only for definite non-delivery:** e.g. a local validation failure before submission or an explicit remote rejection known not to have been accepted.
- **No automatic retry for ambiguous outcomes:** if the send may have reached ChatGPT but the acknowledgement/visible state was lost, mark it `unknown` and reconcile the conversation before retrying.
- **Idempotent task execution:** task ID + manifest digest and the A SQLite execution ledger prevent a transport retry from re-running a completed local operation.
- **Read-after-write reconciliation for GitHub:** if a PUT response is lost, read the target outbox path and accept only byte-identical content; never overwrite a conflicting result.

## 3. Implemented queue

Module: `mac_companion/delivery.py`

Storage: SQLite WAL with FULL synchronous mode, canonical JSON payload digest, atomic claim, and persisted attempt/receipt state.

Public operations:

- `enqueue`: durable write before sending; exact duplicate enqueue is a no-op; changed payload under the same message ID is rejected.
- `claim_next`: atomically claims one due message and increments its attempt count.
- `acknowledge`: records a delivery receipt; duplicate identical acknowledgement is idempotent.
- `retry_definite_failure`: bounded exponential backoff for confirmed non-delivery only.
- `mark_ambiguous`: moves uncertain submission to `unknown`, never automatically resubmitted.
- `recover_expired_sends`: converts a crashed/expired in-flight lease to `unknown`, not pending.
- `resolve_unknown`: requires explicit reconciliation; either record a verified receipt or confirm non-delivery before requeueing.

States:

```text
pending -> sending -> delivered
                   -> retry_wait -> sending
                   -> failed
                   -> unknown -> delivered (verified receipt)
                              -> pending (confirmed not delivered)

expired sending -> unknown
```

The queue stores payloads locally. The caller must use a private state directory with restrictive permissions, keep secrets out of message bodies, and publish only sanitized status/receipt metadata.

## 4. Integration rules

### Daemon A / GitHub

- Reuse the existing task ledger for execution idempotency.
- Persist the result before attempting GitHub upload.
- For a failed/ambiguous GitHub PUT, perform GET reconciliation at the exact pinned path.
- If existing bytes match the saved result, mark published.
- If missing, retry with bounded backoff.
- If bytes differ, quarantine as conflict and require investigation.
- Never rerun EDA merely because the result upload failed.
- Never blindly retry a task in `claimed` state; inspect the durable execution record.

The existing `cloud_probe.py` implements saved-result recovery and byte-identical outbox reconciliation. It now retries transient failures/timeouts for idempotent GET requests up to three attempts with bounded backoff. Authentication/permission failures and other permanent errors are not retried. PUT is deliberately attempted once; on an ambiguous outcome, the exact outbox path is read back and only byte-identical content is accepted. The new generic queue is not yet wired into this HTTP layer; preserve the existing execution ledger and reconciliation behavior during future integration.

### Daemon B / ChatGPT UI

- Persist task ID, conversation locator (when observed), payload digest, and send state before interacting with the composer.
- Verify Chat mode, intended conversation, composer content, and task ID before the submit action.
- A failure before clicking Send is definite non-delivery and may be retried after UI state is revalidated.
- Once Send has been clicked, any timeout, app freeze, connection interruption, or missing acknowledgement is ambiguous unless the UI provides conclusive evidence otherwise.
- For ambiguous sends, inspect the current conversation for the task marker and visible user message. If present, record a receipt and do not resend. If absence is conclusively verified, a human/operator or a trusted reconciliation procedure may requeue.
- Never click Send repeatedly just because the UI did not respond.
- ChatGPT platform-side outages, account limits, and service delivery failures remain outside local control; B can queue, detect, report, and resume safely, not override the platform.

## 5. Retry policy

- Retry only transient, known non-delivery errors (connection refused before request, explicit 429/5xx rejection where the provider confirms non-acceptance, temporary local resource contention).
- Use bounded exponential backoff, maximum attempts, maximum task age, and a global circuit breaker.
- Respect server-provided retry-after values when available and clamp them to policy.
- Do not retry authentication/permission errors without user intervention.
- Do not retry invalid manifests, policy denials, unsupported operations, hash mismatches, or conflicting receipts.
- Avoid synchronized retry storms; production transport adapters should add bounded jitter.
- Log stable error codes, attempt counts, and hashes; never log raw prompts, tokens, cookies, or full private tool output.

## 6. Test evidence and limitations

Tests: `tests/test_mac_companion_delivery.py`.

Coverage includes idempotent enqueue, message-ID collision, atomic claim, backoff, max-attempt failure, duplicate acknowledgement, ambiguous send quarantine, expired lease recovery, explicit reconciliation, payload hash tampering, and invalid payload bounds.

At commit `2d8d0a3ced876a919b11010dd1fc421276245120`, GitHub Actions run `48428373310` passed: base suite 187 tests (175 passed, 12 optional-dependency skips), MCP contract passed, updater contract passed. The first CI run exposed two implementation defects (non-null retry timestamp and lowercased HTTP status parsing); both were fixed based on the actual logs before the passing run. This is CI evidence only, not Mac runtime validation. Passing queue tests do not prove live ChatGPT UI delivery or GitHub network reliability. The queue has not yet been wired into the running daemons, and no background service is installed.

## 7. Next implementation increments

1. Integrate the durable queue with Daemon B's UI send state machine and visible-message reconciliation.
2. Integrate cloud outbox publication and task execution recovery with one shared task/message correlation ID while preserving A's existing saved-result recovery.
3. Add chaos tests: connection loss before send, after remote acceptance but before ACK, duplicate poll, process crash after local result save, rate-limit, and outbox conflict.
4. Add bounded jitter, circuit breaker, retry-after handling, and task-age policy to production transports.
5. Only after tests pass, run a foreground Mac soak test; no LaunchAgent installation without separate approval.


### Recovery outcome when new inbox discovery fails

A poll may successfully recover and publish an already saved result before an
independent inbox read fails. It now retains the published entries and returns
partial with a separate discovery_error containing only the exception type.
The failed discovery yields no new executions; the durable published state
prevents a repeat upload in the following poll. The heartbeat remains degraded
until a successful poll. This changes reporting, not task permissions, execution
or delivery guarantees. Unexpected programming exceptions still propagate to
the loop's existing failure handling. Tests inject an initial failed upload,
successful recovery, and an inbox outage, then verify the next poll does not
execute or publish the same task again. No live Mac or GitHub write is used
by the test.


### Attempt fencing for B's future sender

Every send claim already increments the durable attempt number. Sender-side
acknowledge, retry_definite_failure and mark_ambiguous now require that
exact attempt and an unexpired lease; a late action from an older or expired
send cannot mutate a newer send. Duplicate ACK is idempotent only for the
same delivered attempt and receipt. resolve_unknown also requires the
specific quarantined attempt, so old reconciliation cannot resolve a new
ambiguous outcome. Existing SQLite schema is preserved. This is local
state fencing, not a capability token, authenticated sender identity or
proof of remote delivery. The trusted B adapter still must stop touching the
UI after lease loss and actually verify the target conversation before
asserting non-delivery/receipt. No live UI sender or model call is added.

The change is intentionally incompatible with legacy send mutation calls
that omit attempt; current production A and watchdog do not call these
mutation functions, and no B sender is installed. New public-API black-box
and white-box tests exercise stale ACKs, retries, expired leases and late
reconciliation. No restart of the running Mac pilot is required.
