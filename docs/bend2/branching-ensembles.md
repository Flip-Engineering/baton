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

## Research reference

[Fork-and-Flush](https://arxiv.org/html/2610.07447v1) describes retaining a workspace
while starting fresh agent conversations, evaluating parallel continuations and
continuing selected work. Baton records these operations at explicit Conductor
boundaries. Native lifecycle, scoped authority and the project's runtime rules
govern execution.
