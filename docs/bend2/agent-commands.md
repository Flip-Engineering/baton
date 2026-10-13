# Agent commands

Use `as SESSION` to select the inbox recipient, message sender and acknowledgement
recipient. The current project's registered database supplies the database path.

```sh
baton2 as worker inbox
baton2 as worker read message-one message-two
baton2 as worker acknowledge message-one message-two --receipt 'Read and handled.'
```

`read` returns complete stored deliveries in argument order, including messages
that already have receipts. Each ID has its own result. `acknowledge` updates each
owned message separately and returns its retained receipt. The first receipt
remains stored. Reading preserves pending receipts.

Send several independent messages with `and` between complete clauses:

```sh
baton2 as worker send parent --kind report --text 'Result.' --id report-one \
  and parent --kind report --file result.txt --id report-two
```

Each clause has a recipient, kind and text or file body. `--id` applies to that
clause; an omitted ID is generated and returned. Explicit IDs use Baton's existing
exact retry and conflict rules. Each item reports admission, wake and receipt
separately. File, admission and wake failures retain their individual causes and
the results of other items. A malformed command returns before message admission.
`--file -` reads standard input.

Select another registered project or an explicit database when needed:

```sh
baton2 --project /path/to/project as worker inbox
baton2 /path/to/orchestra.db as worker inbox
baton2 as worker help send
```

Project registration uses `baton2 DATABASE project PATH`. Missing registration
reports that command and the pointer path. Help works before project registration.
The existing database-first commands remain available.

[#714](https://github.com/Flip-Engineering/baton/issues/714) covers these inbox
actions. [#715](https://github.com/Flip-Engineering/baton/issues/715) extends the
contextual grammar to other agent commands.
