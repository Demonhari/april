# Source-bound repair history and repeat detection

Coding workspace → Investigate recorded failures now shows matching failed
command receipts, earlier repair starts for their signature, and the remaining
repair-start budget for the exact current source. These observations describe
command results; a failed command is not automatically classified as a failed
test or a proven diagnosis.

## Starting a repair

Each exact failure receipt can start one reviewed repair. A new receipt on the
same source can support another reviewed start, up to three starts on that
source snapshot. The allowance is shared across failure signatures on the
same account and selected workspace. A justified source change gets its own
budget after fresh command evidence is recorded.

The repair task names repeated evidence and earlier starts and instructs the
coding runtime to inspect a new explanation before repeating a failed approach.
The owner still reviews the exact task and selected folder natively. APRIL
rechecks the account, runtime grant, workspace identity, current source, failure
receipt and repair history after that review. A conditional SQLite insert
atomically consumes the receipt and checks the remaining allowance immediately
before starting the ordinary coding turn. A second caller cannot consume the
same receipt or exceed the source allowance.

This bounds repeated repair starts through APRIL's repair workflow. The existing
restricted coding runtime continues to manage commands within each reviewed
turn. Its sandbox, disabled network access, command receipts and separate
publication review remain in force.

## Reading an attempt's outcome

| Recorded state | Meaning |
| --- | --- |
| Start requested | The receipt was consumed; a start acknowledgement was not recorded |
| Start accepted | The ordinary coding turn accepted the request; inspect its conversation for progress and result |
| Start unconfirmed | Starting returned an error or raised; the receipt remains consumed |

These states do not declare a repair complete or claim checks passed. Use
**Open attempt conversation** to review the actual task, including interruption
and required review, then refresh current command evidence. A later successful
receipt still supersedes an earlier failure for the same exact command and
directory. Unconfirmed starts are never silently replayed. Declining native
review consumes no attempt.

History is scoped to the account, selected folder and exact source snapshot.
The workflow uses saved conversations so the attempt remains reviewable and
follows conversation deletion. Ordinary temporary Local work remains available
through its existing controls. History stores identifiers, signatures, timestamps
and start status; it does not duplicate command output or repair prompts.

## Evidence and limits

A failure signature hashes the redacted exact command, working directory, exit
code and bounded observed output, independently of receipt IDs and timestamps.
Repeat counts cover the existing bounded source-verification evidence. Changing
output can yield another signature; all signatures still share the same
three-start allowance. The UI describes the coverage limit and does not claim
repository-wide verification or automatic root-cause diagnosis.

## Validation

```sh
.venv-chat/bin/python -m unittest tests.test_coding_repairs tests.test_coding_intelligence tests.test_coding_agent_integration
APRIL_REQUIRE_UI_BROWSER=1 .venv-chat/bin/python -m unittest tests.test_coding_agent_ui
```

Tests use temporary local Git repositories, actual captured command receipts,
SQLite and a fake coding start. They cover exact-receipt consumption, concurrent
budget claims, repeated signatures, source changes, native-review races,
decline, start failures, account/workspace scope and saved-conversation rules.
No provider request, unrestricted command execution or remote publication is
performed by these tests.
