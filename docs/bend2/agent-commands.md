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
that already have receipts. Each ID has its own result. During an admitted native
turn, complete owned `inbox` and `read` output records the exact message IDs after
the output write succeeds. A later read includes their `nativeInputStatus`.
Its delivered and read fields describe that complete owned action output. Initial
prompt selection alone leaves these fields unrecorded.

A naturally successful native turn records routine handling for those messages
when its semantic result, full output checkpoint, actor, native identity and
execution match. Failed, stopped and incomplete turns preserve the read fact and
pending handling. Administrative reads and reads for another actor preserve the
observations. Task confirmation and coordinator decisions retain their separate
message authority.

`acknowledge` records an explicit handling decision for each owned message and
returns its retained receipt. Automatic and explicit handling preserve the first
receipt.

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

Read session, Player and assignment state through the same launch context:

```sh
baton session
baton player worker
baton players
baton assignment
```

`session` and `assignment` accept an optional session ID. Their output uses the
existing session projection, including `taskCompletion`. `player` reads one
registered Player and `players` reads the current Players projection.

Workers send a completion request with a complete report body. A coordinator
confirms a request by sending its exact message ID as the confirmation body:

```sh
baton completion-request --text 'The assigned work is complete.'
baton completion-confirmed --request completion-request-id
baton guide --to worker --text 'Continue the assigned work and report the result.'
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

The leading words `session`, `player`, `players`, `assignment`,
`completion-request`, `completion-confirmed` and `guide` select contextual
commands. Session IDs such as `read`, `inbox` and `send` are accepted by these
inspection commands. Address a database file named with one of those seven
command words through `./NAME` or its full path, for example
`baton2 ./session player worker`.

[#714](https://github.com/Flip-Engineering/baton/issues/714) covers these
contextual reads, inbox actions and explicit task messages. [#715](https://github.com/Flip-Engineering/baton/issues/715)
also tracks contextual managed commands, worktree operations, knowledge,
project settings and broader batches.
