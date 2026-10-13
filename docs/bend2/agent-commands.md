# Agent commands

Baton uses the database and session bound when the agent was launched. Existing
Codex conversations resolve their session through the current project's registered
database and native conversation ID.

```sh
baton inbox
baton read message-one message-two
baton acknowledge message-one message-two --receipt 'Read and handled.'
```

`read` returns complete stored deliveries in argument order, including messages
that already have receipts. Each ID has its own result. `acknowledge` updates each
owned message separately and returns its retained receipt. The first receipt
remains stored. Reading preserves pending receipts.

Send several independent messages with `and` between complete clauses:

```sh
baton send parent --kind report --text 'Result.' --id report-one \
  and parent --kind report --file result.txt --id report-two
```

Each clause has a recipient, kind and text or file body. `--id` applies to that
clause; an omitted ID is generated and returned. Explicit IDs use Baton's existing
exact retry and conflict rules. Each item reports admission, wake and receipt
separately. File, admission and wake failures retain their individual causes and
the results of other items. A malformed command returns before message admission.
`--file -` reads standard input.

Select another registered project or an explicit actor when needed:

```sh
baton --project /path/to/project inbox
baton as worker inbox
baton help send
```

Read session, Player and assignment state through the same launch context.
`as SESSION` selects the actor; the database comes from the launch context or
registered project:

```sh
baton as worker session
baton as root player worker
baton as root players
baton as worker assignment
```

`session` and `assignment` accept an optional session ID. Their output uses the
existing session projection, including `taskCompletion`. `player` reads one
registered Player and `players` reads the current Players projection.

Workers send a completion request with a complete report body. A coordinator
confirms a request by sending its exact message ID as the confirmation body:

```sh
baton as worker completion-request --text 'The assigned work is complete.'
baton as root completion-confirmed --request completion-request-id
baton as root guide --to worker --text 'Continue the assigned work and report the result.'
```

The completion request uses the current session's recorded parent. A parentless
session receives a structured refusal. The coordinator can use `guide` to send
further work. Each decision action uses the ordinary message admission result,
wake result and retained delivery. A confirmation names the request ID consumed
by the existing task-completion projection. Use `--file PATH` for a complete
text body and `--id ID` to choose a message ID. `completion-confirmed` resolves
the target from the retained request. An optional `--to PLAYER` must match its
author; the request must be addressed to the current session.

Project registration uses `baton2 DATABASE project PATH`. Missing registration
reports that command and the pointer path. Help works before project registration.
The existing database-first commands remain available. `BATON_DATABASE` and
`BATON_SESSION` are bound in the child process environment by Baton. An explicit
project or actor takes precedence over that part of the launch context. Missing
context reports how to launch or select an actor before applying the command.

[#714](https://github.com/Flip-Engineering/baton/issues/714) covers these
contextual reads, inbox actions and explicit task messages. [#715](https://github.com/Flip-Engineering/baton/issues/715)
also tracks contextual managed commands, worktree operations, knowledge,
project settings and broader batches.
