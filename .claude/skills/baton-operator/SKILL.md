---
name: baton-operator
description: Handle live Baton seat reports, questions, blocked work and completion requests through the Baton seat-home MCP channel.
---

Baton seat events arrive through the `baton-seats` channel. The event gives the
seat name, the database, and the complete authored text. The channel tracks
delivery from this conversation's transcript.

Use `mcp__baton-seats__baton2_seat_action` with the event's `database`.

- For a report, read the event in the conversation and act on its findings.
- For a question or blocked work, use `verb: guide` with the complete answer in
  `text`. For a native approval request, use `verb: native-reply` with the JSON
  the request names.
- For completion, use `verb: assignment` and review the assignment and supplied
  evidence. Use `verb: confirm` when the work satisfies the assignment. Use
  `verb: guide` to describe what remains.
- For an ended native, a silent seat, or unconfirmed completion, use
  `verb: status` if the current state matters before deciding what to do.

Baton selects the newest open assignment for this operator when `player` is
omitted. Use `player` when deliberately reviewing a specific conversation.
Use `inbox` and `read` to inspect selected retained input on request. Receipt of a
completion request leaves the decision with the operator.
