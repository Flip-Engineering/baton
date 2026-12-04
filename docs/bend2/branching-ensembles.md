# Branching Ensembles

Issue [#751](https://github.com/Flip-Engineering/baton/issues/751) adds explicit
branch boundaries to a Conductor-owned Ensemble. Each boundary records the source
Player, workspace snapshot, complete task inputs, selected scratchpad findings,
native configuration and evaluator command. Baton generates round, Player and
evaluation identities.

Use branching to compare alternative solutions and continue the selected Player's
existing conversation. Configure loose or tight coupling on the Ensemble; both
support branching. `help branch` and `branch --help` show the same complete usage.

## Commands

The current Conductor can create an Ensemble and start branches from one of its
Players:

```sh
baton ensemble --id experiments --coupling tight
baton branch start --ensemble experiments --from researcher --count 3 \
  --text 'Complete the assigned change and retain its validation evidence.' \
  --evaluator '["python3","evaluate.py"]' --direction max
baton branch status --ensemble experiments
baton branch evaluate --ensemble experiments
baton branch select --ensemble experiments
baton branch continue --ensemble experiments
```

Omit `--ensemble` when the current Conductor owns exactly one Ensemble. With
zero or several owned Ensembles, select an owned Ensemble explicitly; unresolved
selection refuses with `Select --ensemble NAME for one Ensemble owned by this
Conductor.` Commands default to the latest round within that Ensemble;
`--round` selects recorded historical work.

`--from SESSION` selects a source agent. Its default is the latest selected Player
in this Ensemble, including score-based and explicit selections. Before any
selection it uses the current Conductor. Either source needs a recorded Git
workspace and settled native custody.

Start inherits the source's recorded task and native configuration. `--text` or
`--file` supplies task text; Baton stores the complete text in the database.
`--harness`, `--model`, `--effort` and `--command` select explicit native
configuration. A source attached to an external conversation may require
`--command` when its registered endpoint does not contain a native executable.

## Workspace and input boundary

Start requires settled physical custody of the source. A private Git index
captures tracked files and nonignored untracked files without changing the
source's index or HEAD. `--include '["path"]'` adds explicitly selected ignored
inputs. Each child receives a separate worktree at the recorded snapshot and a
fresh native conversation. Existing native initialization records retain its
generated seed and complete guidance.

The task includes the source's recorded assignment and subsequent task guidance,
plus findings selected with `--knowledge '["finding"]'`. Finding selection uses
the source Player's and Ensemble's existing visibility rules. Existing native
identity, receipt and communication rules apply to each child.

## Evaluation and selection

The evaluator is a JSON argv array. Baton runs it in a separate snapshot checkout
of a settled branch and retains its complete stdout, stderr and actual wait
status. Successful evaluator output is one JSON object:

```json
{"accepted": true, "score": 12.5}
```

`branch evaluate` records the workspace snapshot, evaluator argv, observed native
attempt and result. Then `branch select` without `--player` performs score-based
selection. Every branch needs successful native settlement, no explicit stop and
an accepted current evaluation, with one unique best score. Start defaults to
`--direction max` for the highest score; `min` selects the lowest. Missing settlement remains visible as
unknown. Evaluation alone records evidence. Failed, partial and tied outcomes
require an explicit Conductor decision:

```sh
baton branch select --ensemble experiments --player PLAYER --reason 'Decision evidence.'
```

Continue dispatches guidance to the selected Player's existing conversation and
workspace. Its default guidance is the stored complete task. A subsequent explicit
start uses the selected Player as its default source and creates fresh branches.
All branch artifacts, reports, pending input and evaluator evidence remain
retained. Resource usage is observational; a Conductor chooses when to start,
evaluate, select or continue work.

## Recovery and stops

`branch recover` retries recorded setup and owed input, including interrupted
worktree creation and registration. Existing seven-field assignments constrain
registration recovery. Explicit session stops remain effective through recovery.
`branch stop --reason TEXT` uses the supported session stop operation; `--player`
selects one child. A stopped selected Player requires the supported explicit
`resume --lift-stop` operation before continuation.

## Review rounds

A review round starts fresh reviewer sessions on the settled work of one Player.
The Player's current coordinator calls:

```sh
baton review start author codex:gpt-5:high claude-code:sonnet
baton review read
baton review read review-1a2b --costs 10 1
```

Each route is `HARNESS:MODEL` or `HARNESS:MODEL:EFFORT` with a `codex`, `omp`,
`muse` or `claude-code` harness. The harness ends at the first colon; when the
text after it holds another colon, the text after the last colon is the effort.
`--command EXECUTABLE` selects the native executable of every reviewer; without
it, recruitment selects the harness executable.

Start requires settled native custody of the Player, a recorded workspace and
assignment base, and a recorded assignment. Baton snapshots the Player's
workspace as `branch start` does and records the round, its loose Ensemble and
one reviewer per route in one transaction. The Ensemble holds the Player and the
reviewers, so no reviewer reaches another reviewer or the Player by message; each
reviewer reaches its Conductor. Each reviewer is recruited as a child of the
Conductor in a separate worktree at the snapshot on branch `baton/ROUND-N`.
Every reviewer receives the same task: the Player's assignment text and the
output of `git diff BASE SNAPSHOT`. The Player's reports and completion summary
are not in it. Each setup command's complete result is retained with the round.

`review verdict accept|reject PROBABILITY EVIDENCE` records a reviewer's verdict,
its probability from 0 to 1 that the work has no defect, and the evidence it
executed. A reviewer records one verdict per round and then finishes its
assignment. When every reviewer of the round has a verdict, Baton sends the
Conductor one report, `ROUND:verdicts`, with every verdict. The report wakes a
Conductor that ended its turn while the reviewers held live work. Baton refuses
and holds nothing because of a verdict; the Conductor decides what follows.

`review read` prints the Conductor's latest round, or the named round:

- each reviewer's route, verdict, probability, evidence and setup results;
- for each pair of reviewers, the messages both read, matched by identical text
  from the read records;
- per route, from every recorded round whose work has a later result, the
  false-accept count and rate (accepts of defective work over verdicts on
  defective work) and the false-reject count and rate (rejects of correct work
  over verdicts on correct work);
- the correlation of the error indicators of each pair of routes in this round,
  over every ordered pair of reviewers of those routes in one round with a later
  result, and the effective number of reviewers
  `N_eff = N / (1 + (N - 1) * rho)` for the mean `rho` over this round's reviewer
  pairs;
- the escape estimate: the expected share of defective work that every reviewer
  of the round accepts.

The later result of reviewed work is the latest branch evaluation of the
Player's reviewed attempt recorded after the round started: an accepted
evaluation marks the work correct and a rejected one marks it defective. Landing
checks print their outcome and record nothing in the database. The read reports
the source, the counts of rounds with and without a later result, and null for
each value that has no data.

The escape estimate treats routes as independent. Within one route of `k`
reviewers it uses a shared blind spot: a defect is missed by every reviewer of
the route with probability `c`, and otherwise each reviewer misses it
independently with probability `mu`. With the route's false-accept rate `m` and
the rate `m2` at which two reviewers of the route in one round both accept
defective work, `c = (m2 - m^2) / (1 + m2 - 2m)` and `mu = (m - c) / (1 - c)`.
The route contributes the factor `c + (1 - c) * mu^k`. A route with one reviewer
in the round contributes `m`. False rejects of correct work use the same model.

`--costs FALSE_ACCEPT FALSE_REJECT` adds the expected cost per round of two
acceptance rules (Sah and Stiglitz, 1986). With the measured share `p` of
reviewed work that was defective, requiring every reviewer's accept costs
`p * FALSE_ACCEPT * P(all accept | defective) + (1 - p) * FALSE_REJECT * P(any reject | correct)`,
and requiring one accept costs
`p * FALSE_ACCEPT * P(any accept | defective) + (1 - p) * FALSE_REJECT * P(all reject | correct)`.

## Research reference

[Fork-and-Flush](https://arxiv.org/html/2610.07447v1) describes retaining a workspace
while starting fresh agent conversations, evaluating parallel continuations and
continuing selected work. Baton records these operations at explicit Conductor
boundaries. Native lifecycle, scoped authority and the project's runtime rules
govern execution.
