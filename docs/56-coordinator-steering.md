# 56 — Coordinator steering: assignment-first standing text and the child digest on every wake

*Status: implementation on #1523. Issue: see the tracking issue linked in the PR.*

This document changes two things every Baton session already receives: the standing
instructions written at native launch (`receive.bend` `instructions()` and the `turn.bend` texts
it appends), and the pending-input notice written on every wake (`agent-guidance.bend`
`pending()`). Both are Baton's own text; no model writes either. The goal is that a coordinator
keeps each child on the unfinished part of its assignment, and that a child treats a result it
has shown as settled.

## 1. What happened on 2026-11-21

The flip orchestra's lead (`flip-lead-astra-20261121`, `gpt-6.2-astra`) and its #3221 coordinator
(`flip-3108-astra-20261120`, with about twenty recruited children) spent from about 04:30 to
11:00 PST without merging anything. The #3221 checklist stayed at 10 of 24 entries. The children
and both coordinators spent the time producing and re-reviewing evidence for one entry that was
already checked (frame counts, screenshot hashes, a second review of reviewed evidence). The
lead's operator reports relayed that evidence as progress, and the lead raised operator
questions for work it could do with its own access (a Dev User session, a Google test identity,
an OAuth test client). The Codex 7-day window ran out at 10:57 PST with the scope unbuilt.

Nothing in the orchestra recorded or showed this. Each coordinator saw only its next owed
message; nothing compared its children's activity with their assignments.

## 2. Where Baton's own text leads seats toward re-proof

Every session receives these strings; each one rewards accumulating proof:

| Location | Current text | Effect seen on 2026-11-21 |
|---|---|---|
| `receive.bend` `instructions()` | "On a child's completion request, review the work against its assignment and supplied evidence." | Coordinators reviewed evidence and asked for more of it before confirming. |
| `turn.bend` `task_instructions()` | "Keep unfinished work and outstanding qualification in your reports and project state." | Children kept an open-ended qualification backlog and worked it. |
| `turn.bend` `knowledge_instructions()` | "Preserve uncertainty and complete evidence" | Children recorded the same finding repeatedly with more evidence each time. |
| `agent-guidance.bend` `pending()` | One fixed line on every wake. | A coordinator woke with no view of its children's assignments or state. |

## 3. Changes

### 3.1 Standing instructions

The three strings are replaced. The rest of `instructions()` is unchanged.

`receive.bend` `instructions()`, the completion sentence becomes:

> On a child's completion request, check whether its assignment is met. Use completion-confirmed --to PLAYER when it is, or add --next TEXT to confirm and dispatch its next assignment together. When part of the assignment is unmet, use guide --to PLAYER --text TEXT to name that part. A result the child has shown once stays settled unless something has changed it since.

`turn.bend` `task_instructions()`:

> Carry out the coordinator-authorized assignment in full. Report what you finished and what remains unfinished. A result you have shown once stays settled; check it again only when something has changed that could break it. Direct operator instructions and explicit stops remain effective.

`turn.bend` `knowledge_instructions()`:

> Use baton knowledge to record and read scoped findings. Record a finding once, with the evidence that supports it and the limits of what it shows; baton help knowledge describes the actions.

### 3.2 Coordinator wakes and succession

Every coordinator wake includes the name and state of each direct child. The first roster shows the current assignments. Subsequent rosters include an assignment reference and first-line preview for a child that joined, changed state or received a new assignment. An unchanged child occupies one row with its name and state. A grandchild appears on its own coordinator’s roster. A seat with no children receives the ordinary wake text.

Each assignment reference opens its complete retained body with `baton DATABASE input ASSIGNMENT_ID`. A first-line preview of up to 96 characters keeps the wake compact. `baton DATABASE child-roster SESSION` reads the current roster. On successful takeover, `succeed` also returns the open assignments for which it is now the effective coordinator under `openAssignments`, including work that fell through an ended intermediate coordinator. Succession preserves the recorded parent and grants the successor the established inherited authority.

Native initial input retains its roster for the lifetime of the attempt. The Codex root relay keeps the original committed message as its read identity and queues the roster alongside it. A retry can recognize a previously queued message after a child assignment changes.

The assignment-first standing text is tracked in #1545. See #1522 and #1523 for the direct-child decision.
