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

Project registration uses `baton2 DATABASE project PATH`. Missing registration
reports that command and the pointer path. Help works before project registration.
The existing database-first commands remain available. `BATON_DATABASE` and
`BATON_SESSION` are bound in the child process environment by Baton. An explicit
project or actor takes precedence over that part of the launch context. Missing
context reports how to launch or select an actor before applying the command.

[#714](https://github.com/Flip-Engineering/baton/issues/714) covers these inbox
actions. [#715](https://github.com/Flip-Engineering/baton/issues/715) extends the
contextual grammar to other agent commands.
