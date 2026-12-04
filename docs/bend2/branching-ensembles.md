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

## Evaluation rounds and the selection bound

One evaluation of each branch is a single noisy sample. A selection made on it
can reflect the sample more than the branches. Baton therefore records repeated
evaluation rounds and reports a bound on the probability that the selected
branch is no better than a rejected branch. The bound holds at every look at the
rounds, so a Conductor may read it after each round and select when it is small
enough for the decision at hand.

Each `branch evaluate` is one evaluation round. It runs the round's evaluator on
every settled branch, with the arguments of `--inputs` appended to the
evaluator's argv:

```sh
baton branch evaluate --ensemble experiments --inputs '["--seed","7"]'
```

`branch_evaluation_rounds` records each round with its inputs, and
`branch_evaluation_round_members` records the evaluations it holds. Status lists
the rounds under `bound.evaluationRounds` and gives each evaluation its
`evaluationRound` and `outcome`. Evaluations recorded before evaluation rounds
existed count as one round, listed with a null id.

An outcome is a number in [0, 1]. When the evaluator's JSON object states
`"range": [low, high]`, the outcome is `(score - low) / (high - low)` for
direction `max` and `(high - score) / (high - low)` for direction `min`; a score
outside its stated range has no outcome. Otherwise `accepted: true` is 1 and
`accepted: false` is 0. An evaluator that does not exit 0 with one JSON object
gives no outcome.

For a selected branch `s` and a rejected branch `r`, a paired round is a round
in which both have an outcome. With `y_k = (1 + x_s,k - x_r,k) / 2`, the pair's
value after `n` paired rounds is

```
K_n = (1 + λ_1 (y_1 - 1/2)) ... (1 + λ_n (y_n - 1/2))
```

where each `λ_k` in [0, 1] is computed from rounds 1 to k-1 only. This is the
capital process of Waudby-Smith and Ramdas (2023, *Estimating means of bounded
random variables by betting*, JRSS-B), Section 4, equation (23), with the null
mean `m = 1/2` and a non-negative bet. `λ_k` is their aGRAPA bet (Appendix B.3),

```
λ_k = (μ_{k-1} - 1/2) / (σ²_{k-1} + (μ_{k-1} - 1/2)²),  truncated to [0, 1]
μ_t  = (1/2 + y_1 + ... + y_t) / (t + 1)
σ²_t = (1/4 + (y_1 - μ_1)² + ... + (y_t - μ_t)²) / (t + 1)
```

with their regularized estimates of equation (26) and the truncation `c/m` for
their default level `c = 1/2`. In terms of the difference `d_k = x_s,k - x_r,k`,
each factor is `1 + (λ_k / 2) d_k`, so the coefficient of `d_k` lies in
[0, 1/2] and every factor is at least 1/2. The first paired round has no
earlier round, so `λ_1 = 0` and its factor is 1.

If `s` is no better than `r`, the mean of `d_k` given the earlier rounds is at
most 0 in every round, and `K_n` is a non-negative supermartingale that starts at
1. Ville's inequality (1939) gives `P(K_n ≥ 1/α for some n) ≤ α`. The pair's
bound is `min(1, 1/K_n)`. The selection bound of a branch among `N` branches is

```
min(1, N × (1/K_n(s, r_1) + ... + 1/K_n(s, r_{N-1})))
```

The sum covers the hypothesis that `s` is no better than any one rejected
branch. The factor `N` makes the bound hold for a selection made after the
outcomes were seen, as score-based selection and a Conductor reading status are:
the probability that any branch whose bound reached `α` at any round is no
better than another branch is at most `α`.

`branch status` and `branch select` print `bound` with the number of branches,
the evaluation rounds, the selected branch, its bound `value`, its
`pairedRounds` (the fewest over its pairs) and the `reason` when the value is
null. `candidates` gives the same for every branch taken as the selection, with
each pair's `pairedRounds`, `value`, `bound` and, per paired round, both
outcomes, the bet, the factor and the value after that round. The value is null
with a reason when no branch is selected, when the round has one branch, when a
rejected branch has no paired round, and when every pair has one paired round:
one evaluation per branch gives no bound. Selection does not depend on the
bound.

The bound assumes that each round's inputs give a fresh sample: given the
earlier rounds, the round's outcomes are a new draw. Rounds that repeat a
deterministic evaluation on the same inputs repeat one sample, and the bound
then overstates the evidence. It also assumes that whether a branch has an
outcome in a round does not depend on the outcome it would have had. A branch
that changes between rounds is compared as it stands in each round.
`branching-bound.bend` states the recurrence over exact rationals and
`branching-laws.bend` proves its arithmetic: a pair with no round has value 1,
each round multiplies the value by a factor whose bet depends on the earlier
rounds only, and every reported bound is at most 1. The read evaluates the same
recurrence in SQLite double precision.

## Continuation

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

The later result of reviewed work has two sources, both recorded after the
round started. The latest branch evaluation of the Player's reviewed attempt
marks the work correct when it accepted and defective when it rejected. The
verifications of the Player's findings by another session (`verify`) mark the
work defective when the first verification of any finding failed and correct
when every one held. The work is defective when either source says so. Landing
checks print their outcome and record nothing in the database. The read reports
the sources, the counts of rounds with and without a later result, and null for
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

## Experiments

A branch round is the recorded boundary of an experiment. `experiment replay
ROUND --coupling POLICY` or `--route ROUTE` copies the round into a new
Ensemble with one rule changed and starts its Players with the same workspace
snapshot, complete task text, inherited inputs and selected findings; the
recorded round is the pair. `experiment noise ROUTE K --text TEXT` creates a
round of `K` sessions on one route in a loose Ensemble at a snapshot of the
caller's workspace, all with the same input. Both rounds are ordinary branch
rounds in the new Ensemble: `branch status`, `evaluate`, `select`, `continue`,
`recover` and `stop` accept `--ensemble ID` with the experiment's ID. A replay
keeps the recorded evaluator, so `branch evaluate` scores the replay with the
same command. `experiment read ID` compares the two sides of a replay or reads the
answers of an audit; [agent commands](agent-commands.md#experiments) gives the
measures, random choices and findings.

## Research reference

[Fork-and-Flush](https://arxiv.org/html/2610.07447v1) describes retaining a workspace
while starting fresh agent conversations, evaluating parallel continuations and
continuing selected work. Baton records these operations at explicit Conductor
boundaries. Native lifecycle, scoped authority and the project's runtime rules
govern execution.
