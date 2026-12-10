# Agent commands

Baton uses the database and session bound when the agent was launched. Existing
Codex conversations resolve their session through the current project's registered
database and native conversation ID.

```sh
baton inbox
baton report 'The checks passed.'
baton ask 'Which target should receive the change?'
baton send reviewer 'The change is ready for review.'
baton guide worker 'Check the remaining failure.'
baton finish 'The assigned work is complete.'
baton confirm worker
baton read message-one message-two
```

`inbox` returns complete pending bodies. `read` returns complete stored
deliveries in argument order, including messages that were already read. Each ID
has its own result. Baton records a real read event internally when the recipient
reads the input; the read persists even if the turn later fails or is
interrupted. Pending input means delivered but not yet read.

`inbox` records the read of every message it prints, and a later `inbox` call
does not print that message again. A shell pipeline that reduces the output of
`inbox` to a count therefore reads the messages and discards their text
(issue #1582 records 24 Orchestras whose Conductors did this in a polling
loop). `inbox --index` lists the same messages by `seq`, `id`, `sender`,
`recipient` and `kind`, without bodies, and records no read, so a count of its
rows leaves every message pending. `pending` prints the pending messages of
every recipient and records the read of the caller's own. A seat whose own
worker holds live work can end its turn; Baton starts the seat's next turn
with the worker's next message as its input.

`report` and `ask` address the recorded coordinator. `send PLAYER TEXT` sends a
report; `guide PLAYER TEXT` sends guidance. Baton creates the action identities.
The named forms retain explicit kinds and independent message clauses:

```sh
baton send parent --text 'Result.' and reviewer --kind guidance --text 'Review this result.'
```

Each clause has a recipient, kind and text or file body. `--id` applies to that
clause; an omitted ID is generated and returned. Explicit IDs use Baton's existing
exact retry and conflict rules. Each item reports admission, wake and read state
separately. File, admission and wake failures retain their individual causes and
the results of other items. A malformed command returns before message admission.
`--file -` reads standard input.

Complete UTF-8 input preserves a valid leading BOM and trailing whitespace.
Invalid UTF-8 and embedded NUL produce a refusal with the byte offset. Standard
input is read once per invocation and captured in memory. Every explicit stdin
reference in that invocation reads those same complete bytes. A native context
query import retains its context request artifact.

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
The positional forms retain these JSON shapes. Explicit named inspection forms,
such as `session --session worker` or `assignment --id worker`, use the named
action result array described below.

Workers send a completion request with a complete report body. A coordinator
confirms the selected worker's current owned request:

```sh
baton finish 'The assigned work is complete.'
baton confirm worker
baton guide worker 'Continue the assigned work and report the result.'
```

The completion request goes to the current session's coordinator, which is its
recorded parent while that parent is not over (see the succession section below). A
parentless conductor sends it to the registered operator. A parentless Player, and a
parentless conductor with no registered operator, receive a structured refusal. Baton generates the request
identity. An explicit `--id` must name the session's own current completion request
for its open assignment, and the request replays to the recipient it recorded; an
unrecorded identity, another message's identity or an older request is refused with its
cause and stores nothing. The coordinator can use `guide` to send
further work. Each decision action uses the ordinary message admission result,
wake result and retained delivery. Baton selects the current request addressed
to the coordinator and constructs its confirmation. The compatibility command
`completion-confirmed --request ID --to PLAYER` selects an exact retained request
from that worker addressed to the current coordinator. `confirm` without a Player
selects the sole current request.
The named completion commands retain explicit body and identity options.

A confirmation ends the Player's assignment unless the same decision dispatches the
next assignment. `taskCompletion.ended` in the session, player and assignment reads
is true when the Player's current completion request has a stored
`completion-confirmed` and the session has no explicit stop; a newer assignment from
the coordinator makes it false again. The state derives from the stored messages, so
the `message ... completion-confirmed` low-level form produces it as well. Baton
signals no native process and records no stop.

An ended assignment admits no new native attempt and starts no wake. The session
projection reports `blockedCause` `assignment-ended` and a pending count of zero.
An attempt that is already running keeps its identity and finishes normally. Input
from an operator and a newer coordinator assignment reopen the same native
conversation. An explicit stop keeps its effect: the Player is not ended while it is
stopped, and a stopped Player refuses every new confirmation and task. Owed input
stays unread in the inbox; Baton records no read for it.

`completion-confirmed --next TEXT` and `--next-file PATH` read the text or file
content first (UTF-8, no NUL, nonempty), then store the confirmation and a `task`
for the same Player in one transaction. Delivery wakes follow the committed outcome.
The task identity is the confirmation identity followed by `:next-assignment`, so
repeating the decision with the same `--id` stores no second task. The result array
holds the admitted confirmation and the admitted task. An explicit stop, a refused
route or an identity conflict stores neither message. The confirmation is written
only when the request is the Player's current request, or when both rows of the same
decision are already stored; a stored confirmation never admits a new task after a
newer assignment replaced its request. The MCP `baton2_guide` and
`baton2_message_batch` tools accept `next` on a `completion-confirmed` item and pass
it as `--next`; the legacy `body` field names the request, as `request` does.

## Teams and branching

A Principal Conductor coordinates the whole assignment; an Associate Conductor
coordinates a delegated subtask. An Ensemble records a team owner and members.
Sessions with the same current coordinator exchange messages directly.
Tight coupling additionally permits non-operator peers sharing the Ensemble to
exchange messages, including peers with different parents. Loose coupling
removes the same-coordinator route between the sessions the Ensemble holds. Sealed
coupling removes both peer routes between those sessions until every member has
sent its completion request in the current phase. Peers have no ancestor
relationship; operators use the top-level Conductor route. The recorded Ensemble
owner manages membership. A Section supplies capability labels and member subsets
for work organization; routing, knowledge visibility and branching use Ensemble
and session records.

Branching compares alternatives on a team with either coupling: snapshot a
settled agent's workspace, start fresh conversations in separate worktrees, evaluate,
select, then continue the selected conversation. Omit `--ensemble` only for a
Conductor's sole owned Ensemble. `--from SESSION` defaults to the latest selected
Player in that Ensemble, or the current Conductor before any selection; the
source needs a recorded Git workspace and settled native custody. `evaluate`
records evidence; `select` without `--player` chooses the unique accepted best
score after every branch settles successfully. Direction defaults to `max`.
Each `evaluate` is one evaluation round over every settled branch;
`--inputs '["argument"]'` appends the round's inputs to the evaluator's argv so
that repeated rounds evaluate fresh samples. `status` and `select` print `bound`:
for the selected branch and for each branch taken as the selection, a bound on
the probability that it is no better than a rejected branch, valid at every look
at the rounds, with each pair's value and paired rounds. With no paired round,
or one evaluation per branch, the bound is null with its reason. Selection does
not depend on the bound.

A review round asks fresh reviewer sessions to judge a Player's settled work.
`review start PLAYER ROUTE... [--command EXECUTABLE]` is called by the Player's
current coordinator. Each route is `HARNESS:MODEL` or `HARNESS:MODEL:EFFORT`
and gives one reviewer. Baton snapshots the Player's workspace, creates the
reviewers at the snapshot in a new loose Ensemble that also holds the Player,
and dispatches to each reviewer the Player's assignment text and the change from
the assignment's base to the snapshot. A reviewer records
`review verdict accept|reject PROBABILITY EVIDENCE` once; the last verdict of
the round sends the Conductor one report with every verdict, which wakes it.
`review read [ROUND] [--costs FALSE_ACCEPT FALSE_REJECT]` prints the round with
route error rates, error correlation, the effective number of reviewers, the
escape estimate and, with `--costs`, the expected costs of the two acceptance
rules. The [branching guide](branching-ensembles.md#review-rounds) describes the
measures.

Use `baton help role`, `baton help ensemble`, `baton help section` and
`baton help branch` for usage; `baton review --help` shows review usage. `baton branch --help` also shows branch usage.
The [branching guide](branching-ensembles.md) describes selection and recovery.

## Experiments

`experiment` tests a management rule on the Orchestra's own records. Its
results are JSON on standard output.

```sh
baton experiment replay BOUNDARY (--coupling POLICY | --route ROUTE)
baton experiment noise ROUTE K (--text TEXT | --file PATH)
baton experiment choose NAME OPTION OPTION...
baton experiment read [ID]
baton experiment record ID
```

`replay` starts a fresh Ensemble from a recorded branch round. BOUNDARY is the
round ID that `branch status` prints. The new round has the recorded workspace
snapshot, complete task text, inherited task inputs, selected findings, Player
count, evaluator and direction. Exactly one rule differs. `--coupling POLICY`
creates the new Ensemble with that policy; the Ensemble code accepts or refuses
the name, and a refused policy creates nothing. `--route ROUTE` reads the named
route from the project settings (`.git/baton2/settings.json` of the boundary's
repository): its harness, model and effort, its subscription profile, which is
bound to each new Player before its task is dispatched, and the harness
executable found in `PATH`. With `--route` the new Ensemble keeps the recorded
coupling. The recorded round is the replay's pair. Replay and noise require an
unstopped Conductor; the caller owns the new Ensemble and is the new Players'
parent.

`noise` gives one input to `K` fresh sessions on `ROUTE`. Each session runs in
its own worktree at a snapshot of the caller's recorded workspace and in its own
conversation. The sessions are members of a new loose Ensemble, so no session can
send a message to another. Each session's completion summary is its answer.
`branch status --ensemble ID` shows the round of a replay or an audit.

`choose` picks one of two or more distinct options with equal probability
(rejection sampling over 31-bit draws). It records the options, the probability
`1/n`, the pick and the draw, and prints them. With `BATON_EXPERIMENT_SEED` set to
a nonnegative integer `s`, picks follow the Park-Miller minimal standard sequence
`x' = 16807 x mod (2^31 - 1)`, which starts at `1 + s mod (2^31 - 2)` and continues
from the last pick recorded with the same seed; the pick is option `(x - 1) mod n`,
and an `x - 1` at or above the largest multiple of `n` below `2^31 - 2` is drawn
again. The read marks seeded picks.

`read` without ID lists every experiment and every choice. `read ID` gives one
choice, or the read of one experiment:

- A replay has `recorded` and `replay` sides. Each side names its round, Ensemble,
  coupling, harness, model, effort, snapshot, Conductor and Players. The coupling
  of a side in a `--coupling` replay is the policy that side ran under: the
  recorded value and the replayed value. A sealed Ensemble moves to its next
  phase when its last member sends its completion request, and the read keeps
  `sealed` for that side. Each side gives messages and characters from Players to the Conductor (completion requests and
  turn reports excluded), from the Conductor to Players (tasks and completion
  confirmations excluded) and between Players; the number of completion requests
  and turn reports; seconds from the round's first message to a Player until every
  Player had sent a completion request, and until the Conductor sent one; abnormal
  ends (a run that left the running phase with a status other than `exit 0`); and
  the provider usage that `branch evaluate` recorded for each Player.
- An audit gives each session's answer (its latest completion summary with
  surrounding white space removed), the distinct answers with their counts, the
  share of answer pairs that differ, and, when every answer is a JSON number, the
  mean and the sample standard deviation.

When every session of a replay or an audit has sent a completion request, the
transaction that stores the last request also stores one `report` from that
session to the caller with the read. A Conductor can end its turn after starting
an experiment; the completion requests wake it.

`record ID` writes the read of an experiment as a finding through the knowledge
record operation: the claim states the measured values of both sides, the
evidence names both rounds and their Players and carries the complete read, and
the limits state that each side is one run.

## Named action batches

Named operations use the same project and actor context. `--session SESSION`
selects another recorded session for an operation that addresses a session.
Each complete operation can be followed by `and` or `--and` and another named
operation. Context resolves once for the invocation. Operations execute in
argument order, and each item returns its actual process result. A malformed
later clause returns before any operation starts.

```sh
baton session --and player --session worker --and assignment --id worker
baton players --and attempt --and outbox
baton completion-request --text 'The assigned checks passed.' --and assignment
baton completion-confirmed --to worker --and player --session worker
baton guide --to worker --text 'Review the remaining source changes.' --and pending --and orchestra
baton attempt --and attempts --and outbox
```

Inspections, completion decisions, guidance and the native operations below
can share one batch. Session, Player and assignment clauses use `--session` or
`--id` to select a recorded target; omission selects the current actor. Each
item retains complete `stdout`, `stderr`, actual `waitStatus` and command
arguments. Its process status reports `completed`, `failed` or `refused`.
Decision stdout contains the ordinary per-message admission result, including
a structured authority refusal when the child process completed that refusal.
File and process failures preserve the results of later items.

Completion and guidance items invoke the same contextual handlers used by their
single forms. They resolve the recorded parent or retained request author and
enforce the current coordinator and explicit recipient checks. Complete bodies
travel to the child command through UTF-8 JSON standard input. Multiple explicit
stdin file references share the invocation's complete captured text. MCP contextual
arguments travel directly as a complete JSON array over standard input. One
`baton2_action` call names one top-level contextual CLI action. Its `arguments`
can contain the named batch grammar above; compact positional forms use their
own grammar. A branch operation uses one `branch` call with subcommand arguments.
The tool supports contextual inspections, dispatch, knowledge and team controls
as well as messaging. `action: "help", arguments: []` discovers the surface;
`action: "help", arguments: ["branch"]` reads complete branch usage.

## Native operations

```sh
baton receiver --command /path/to/harness --output-log /path/to/turn.jsonl
baton configure --session worker --effort high
baton resume --session worker
baton stop --session worker --reason-file stop.txt
baton continue-task --session worker
```

`attempt` reads the selected session's execution and assignment state.
`attempt --id INPUT_ID` reads the stored input and its related attempt. `attempts`
reads complete turn history, and `outbox` reads authored messages and their
recipient read state. These reads retain the existing task and read state.

`status` and `orchestra` read their existing database projections. The
`orchestra` object also has `state`: one row per Player (every session that is
not an operator) with `id`, its current `coordinator`, `assignment` (the message
that holds its current assignment: `id`, `sender` and `firstLine`, the first
non-blank line of its text), `running` (a native attempt of the Player is in the
`running` phase), `completionRequest` (its current completion request with
`ageSeconds`), `confirmedResult` (the last completion request of the Player that a
coordinator confirmed: `id`, `body` and the `confirmation` message) and
`openRequests` (its questions and blocked notices that no message from their
recipient to the Player has followed, with `body` and `ageSeconds`). One read
returns this state for every Player.
`pending`
reads complete pending input. `pending --index` enables native metadata filters:
`--sender`, `--recipient`, `--kind`, `--state`, `--after-seq` and `--through-seq`.
Native sequence bounds and stopped-input disposition apply to these reads.
`--pretty` selects the existing formatted projection for named session, Player,
Players, assignment, status, pending and Orchestra reads.

`measure` reads coordination measurements for the whole database. It derives them
from retained messages and from the commit and read times in `native_changes`,
and it changes no record. Its JSON object contains:

- `messages` and `largestRecipientShare`: the message count and the share of all
  messages addressed to the recipient that received the most.
- `recipients`: for each recipient, `received`, the number of distinct `senders`,
  `receivedPerHour` over the span of its received messages, and
  `readSecondsMedian` and `readSecondsP90` from a message's commit to its first
  recorded read.
- `answers`: for each recipient and each of the kinds `question`, `blocked` and
  `completion-request`, the counts `asked`, `answered` and `open`, with
  `answerSecondsMedian` and `answerSecondsP90`. A request is answered by the next
  message its recipient sends to its sender.
- `open`: every such request with no later message from its recipient to its
  sender, in sequence order, with `ageSeconds`.
- `runs` and `ends`: the count of native runs, their total and median seconds,
  the number of runs that ended with a status other than `exit 0`,
  `secondsPerAbnormalEnd`, and the count of each end status. A run spans a
  recorded `running` execution change and the `exited` change that follows it.

A value is `null` when no recorded time supports it.

### Flow measurements

`measure TOPIC` reads one flow measurement. Each topic is derived when asked
from the same records as `measure`: message commit and
first-read times in `native_changes`, native runs (a recorded `running`
execution change and the `exited` change that follows it), completion
confirmations (a `completion-confirmed` message whose body names a completion
request of its recipient), and the current `executions` rows. The read changes
no record, stores no metric and gates nothing. Times are seconds; a value is
`null` when the records do not support it.

Service time at a reader. Messages that a recipient first read at the same
instant form one read batch. The batch is in service from that instant until the
earliest of the recipient's next send, its next read batch and the end of the
run that holds the read. Each message of the batch takes an equal share of that
span. A batch with no later event has no service time. `stations` and
`delegation` use this definition.

- `measure stations` (principle 6). Each recipient's reading is a station. For
  each: `arrivals` (messages addressed to it with a commit time),
  `arrivalsPerHour` and `interarrivalSecondsMean` `E[A]` from the gaps between
  successive commits, `interarrivalScv` `c_a² = Var(A)/E[A]²`, `served`,
  `serviceSecondsMean` `E[S]`, `serviceScv` `c_s²`, and `utilization`, the
  share of the station's observed span that it spent in service: its summed
  service spans over the seconds from its first arrival to the later of its
  last arrival and the end of its last service span. `read` and `unread` count
  the arrivals with and without a recorded read. A read takes every waiting
  message at once, so the wait of a message is the time to the reader's next
  read: `readBatches`, `readCycleSecondsMean` `E[G]` over the gaps `G` between
  successive read batches, and `readCycleWaitSeconds` `E[G²]/(2·E[G])`, the
  mean wait of an arrival at an instant independent of the reads (the vacation
  term of Fuhrmann and Cooper 1985). The measured wait from commit to first
  read is `waitSecondsMean` and `waitSecondsMedian`. `arrivalsInRun` and
  `waitSecondsMeanInRun` cover the read messages committed while the recipient
  had a run (a recorded run, or a `running` execution change with no later
  change); `arrivalsOutsideRun` and `waitSecondsMeanOutsideRun` cover the
  rest. A measured wait below `readCycleWaitSeconds` shows that arrivals
  start reads. Baton records no landing time in its database (`land.bend`
  writes no row), so landing is not a station of this read.
- `measure scalability [SECONDS]` (principle 5). Accepted work is the number of
  confirmations in each window of `SECONDS` (default 3600) from the first run;
  `N` is the number of sessions with a run in the window. Gunther's universal
  scalability law `X(N) = λN / (1 + α(N−1) + βN(N−1))` in its linear form
  `N/X = a + b(N−1) + cN(N−1)` is fitted by least squares over the windows with
  a running session and accepted work, with `λ = 1/a`, `α = b/a`, `β = c/a`.
  The object gives `windowSeconds`, `windows` (with a running session),
  `fitted`, `sessionCounts` (distinct `N` among the fitted windows),
  `identified`, `lambdaPerHour`, `alpha`, `beta`, `maxThroughputSessions`
  `N* = √((1−α)/β)` (when `β > 0` and `α < 1`), `atSessions` (the `N` of the
  latest window with a running session), `throughputPerHour` `X(N)` there,
  `gainPerHour` `X(N+1) − X(N)`, `residualRms` of `N/X`, and `points` (each
  window's `start`, `sessions` and `accepted`). The fit has three unknowns:
  with fewer than three distinct `N`, `identified` is `false` and `reason`
  says so. Landings are not recorded, so confirmations are the accepted work.
- `measure checkpoint` (principle 8). Per route (`harness` and `model` of the
  session) in `routes`, and in `overall`: `runs`, `runSeconds`,
  `abnormalEnds` (runs that ended with a status other than `exit 0`),
  `secondsPerAbnormalEnd` `M`, `confirmations`, `confirmSecondsMean` `δ` (from
  completion request to confirmation), and `checkpointSeconds`
  `τ* = √(2δM)` (Young 1974). `assignments` gives the success share of
  assignments by duration, in powers of two seconds (`fromSeconds`,
  `toSeconds`, `ended`, `confirmed`, `share`). An assignment is a `task` or
  `task-assignment` message. It succeeds when its recipient receives a
  completion confirmation before its next assignment, and it fails when a next
  assignment or a stop of the recipient comes first; its duration runs to that
  event. Open assignments are left out.
- `measure delegation` (principle 17). For each Conductor (a session that is
  the parent of another): `players`, `playerRunHours`, `demands` (questions,
  blocked notices and completion requests from its Players to it),
  `demandsPerPlayerHour` `q`, `servedDemands`, `hoursPerDemand` `h` (the mean
  service time of those demands at the Conductor), and `span` `n = 1/(h·q)`
  (Garicano 2000): the Player running hours that one hour of the Conductor's
  service of demands carried.
- `measure order` (principle 7). For each recipient with open requests (the
  `open` list of `measure`), `requests` in descending `index`, the cost of delay
  divided by the expected service time (Smith 1956; the `cμ` rule of Cox and
  Smith 1961). `costOfDelay` is the number of sessions the request holds: its
  sender when the sender's assignment is open and the sender has no starting or
  running execution, plus each worker of the sender in that state.
  `expectedServiceSeconds` is the recipient's median answer time for the
  request kind. Requests without an expected service time follow in sequence
  order. Each entry also gives `sequence`, `id`, `sender`, `kind` and
  `ageSeconds`.
- `measure path` (principle 6; the critical path of Kelley and Walker 1959 and
  the overall planning method of Hua 1965). `paths` has one entry for each
  completion request of a session that has Players, when the span of the
  request holds a dispatch and a completion request of one Player. Sequence
  orders the messages, and a message a session sends itself is left out. A
  message's instant is its commit time in whole milliseconds; a message
  without a commit record, or with a commit time earlier than that of a
  message before it, takes the latest commit time before it, and
  `adjustedInstants` counts those messages. The `assignment` is the latest
  `task` or `task-assignment` message to the session before the `request`.
  The `playerRequest` is the latest completion request that one of its
  Players (the `player`) sent it between the two, and the `dispatch` is the
  latest `task` or `task-assignment` message the session sent that Player
  between the assignment and the `playerRequest`; `dispatches` counts those
  messages, and with more than one, `beforeDispatchSeconds` holds the
  Player's earlier rounds. A message is received at
  its earliest recorded read, or at its recipient's next message to its
  sender that is not a `report`, whichever is earlier, and no later than the
  next instant of the path; a message with neither counts as unread until
  that next instant. `seconds` runs from the assignment to the request and
  is the sum of seven segments: `assignmentUnreadSeconds` (to the
  assignment's receipt), `beforeDispatchSeconds` (to the dispatch),
  `dispatchUnreadSeconds` (to the dispatch's receipt), `playerSeconds` and
  `waitSeconds` (to the `playerRequest`), `resultUnreadSeconds` (to its
  receipt) and `afterLastResultSeconds` (to the request). Between the
  dispatch and the `playerRequest`, a wait opens at a question, blocked
  notice or completion request of the Player to the session when none is
  open, and closes at the session's next message to the Player or at the
  `playerRequest`. `waits` counts them and `waitSeconds` is their sum: the
  seconds in which the session owed the Player a message. The record does
  not say whether the Player worked in them. `playerSeconds` is the rest of
  the span. The record does not say which Player's work a request used.
  The read takes the request to have waited for every Player's last request;
  under that reading `slack` gives, for each other Player with a completion
  request in the span, the `seconds` from its latest one to the
  `playerRequest`. `withoutAssignment` counts the requests with no
  assignment before them, `withoutPlayerRequest` those with no Player
  request in their span and `withoutDispatch` those with no dispatch of the
  `player` in their span. On 48 recorded Orchestras of one Conductor and
  three Players (49 paths), `playerSeconds` had a median share of 0.56 of
  `seconds` and `waitSeconds` of 0.11; every segment except
  `dispatchUnreadSeconds` and `playerSeconds` together had a median share
  of 0.41, and 36 paths had a wait.
- `measure yield` (principle 12). Per route (`harness` and `model` of the
  sender) that sent one, in `routes`, and in `overall`: `requests`
  (completion requests to another session), `confirmed`, `returned` and
  `open`. A request is confirmed by a later `completion-confirmed` message
  to its sender whose body is the request. A request without one is
  returned when its sender later sent another completion request or later
  received `guidance` from another session, whatever the reason for that
  message, and it is open otherwise; a repeated request counts as a return
  of the one before it, and a request followed only by new work is open.
  `yield` is `confirmed` over `confirmed` plus `returned`, and
  `requestsPerConfirmation` is its reciprocal. `yieldLow` and `yieldHigh`
  are Wilson's (1927) interval at the 0.975 quantile of the standard normal
  distribution; the interval takes the requests as independent trials,
  which repeated requests of one sender are not. `senders` counts the
  sessions that sent a request and `firstConfirmed` those whose first
  request was confirmed. A field without a value is `null`. On the same 48
  Orchestras the Players sent 324 requests: 144 were confirmed and 180
  returned, and 29 of the 144 Players had their first request confirmed.
  One Conductor sent two requests; the read counts its first as returned.
- `measure limits` (principle 3). Page's (1954) cumulative sum chart per route
  for two sequences: `ends` (each run end, 1 when abnormal and 0 for `exit 0`,
  in end order) and `confirmations` (seconds from completion request to
  confirmation, in confirmation order). The reference mean and the standard
  deviation come from the route's own sequence, and each value is
  standardized, `z = (x − mean)/sd`. The sums are
  `upper_i = max(0, upper_{i−1} + z_i − k)` and
  `lower_i = max(0, lower_{i−1} − z_i − k)` with reference value `k = 0.5` and
  decision interval `h = 5` standard deviations, the design for detecting a
  shift of one standard deviation given by Montgomery, *Introduction to
  Statistical Quality Control*, section 9.1. `latest` states whether the
  latest value is inside the limits (both sums at most `h`). The object
  reports `averageRunLengthInControl` and `averageRunLengthOneSigmaShift` from
  Siegmund's approximation (Siegmund 1985,
  `ARL = (e^{−2Δb} + 2Δb − 1)/(2Δ²)` per side with `b = h + 1.166`, combined
  over both sides): about 469 values between false signals and about 10 values
  to detect a shift of one standard deviation. Baton shows the result and acts
  on none of it.

### Structure read

`structure` reads which files change together, the clusters they form, what a
proposed division of the files among Players cuts, and how much the Players'
changes overlapped. It derives every value at read time from Git and the session
records and stores nothing. The repository is the caller's recorded workspace,
or the current directory when none is recorded.

```
baton structure cochange [--since REVISION]
baton structure partition [--since REVISION] (--clusters | NAME=PATH[,PATH...] ...)
baton structure overlap
```

`cochange` reads `git log --no-merges --min-parents=1 --no-renames --name-only`
over `HEAD`, or over `REVISION..HEAD` with `--since`, and counts only paths in
`HEAD`'s tree. Merge commits and commits without a parent are not read. A commit
that changes `n` counted files gives each of its `n(n-1)/2` file pairs the
weight `2/(n(n-1))`, so each commit that changes two or more counted files
contributes one unit in total, however many files it changes. Its JSON object contains:

- `repository` and `since`: the directory read and the revision given, or `null`.
- `commits`: the commits read. `pairedCommits`: those that changed two
  or more counted files. `totalWeight`: the sum of all pair weights, which equals
  `pairedCommits`.
- `files`: each counted file with the number of commits that changed it.
- `pairs`: each pair of files `a` and `b` that changed together, with `commits`,
  the number of commits that changed both, and `weight`, in descending weight.
- `clusters`: the clusters of the weighted co-change graph, numbered by size, each
  with its `files` and the `weight` of the pairs inside it. A file that never
  changed together with another file is in no cluster.
- `modularity`: Newman's modularity `Q = Σ (inside_c/W - (ends_c/2W)²)` of the
  clusters, where `W` is `totalWeight`.

The clusters maximize modularity by greedy agglomeration (Clauset, Newman and
Moore 2004, "Finding community structure in very large networks"; Newman 2006,
"Modularity and community structure in networks"). Every file starts in its own
cluster. The pair of clusters whose merge raises modularity most is merged, with
ties broken by cluster number, and merging stops when no merge raises it. The
method has no threshold or cluster count to choose.

`partition` takes a proposed division. Each `NAME=PATH[,PATH...]` names an
assignment and the path prefixes it owns. A prefix matches by plain string
comparison, so `bend2/src/git/` names a directory and `bend2/src/git` also
matches `bend2/src/github.bend`. A file belongs to the assignment with the
longest matching prefix; when two assignments give the same prefix, the one
named first owns the file. Arguments with the same name form one assignment.
`--clusters` divides the files by the clusters of `cochange`, named
`cluster-1`, `cluster-2` and so on; each cluster owns exactly its files. Its JSON
object contains `repository`, `since`, `commits`, `pairedCommits` and
`totalWeight` as above, and:

- `assignments`: each assignment's `name`, its `paths` (the prefixes given, or the
  cluster's files), the number of `files` it owns, and the `weight` of the pairs
  inside it.
- `crossing`: each pair of assignments `a` and `b` that share at least one pair
  of files, with the `weight` of the pairs between them and the number of
  `commits` that changed files of both.
- `insideWeight`, `crossingWeight` and `crossingShare`, the crossing weight
  divided by the sum of the two (`null` when both are zero).
- `unownedWeight`: the weight of the pairs with a file no assignment owns.
  `unowned`: the files of `HEAD`'s tree that no assignment owns.

The crossing weight counts the co-change dependencies that a division cuts.
Players whose assignments have crossing weight between them change files that
have changed together. It is the proposed predictor of the coherency cost `β` of
the universal scalability law.

`overlap` reads, for each Player whose recorded parent is the caller, the paths
changed between its recorded `base` and the tip of its recorded `branch`
(`git diff --name-only BASE BRANCH`). The Player's workspace answers first; when
Git cannot answer there, the caller's repository answers, which holds the branch
refs of its worktrees. Its JSON object contains:

- `players`: each Player's `id`, `workspace`, `branch`, `base` and changed
  `paths`. A Player with no recorded branch or base, or whose diff fails, has
  `paths` `null` and a `cause`.
- `shared`: each path that more than one Player changed, with those `players`.
- `conflicts`: the landing attempts that conflicted. A conflicted landing keeps its
  worktree at `REPO/.scratch/bend2-land-PLAYER-HEX`; for each such worktree of a
  Player under the caller, its `worktree` and its unmerged `paths`.

`cochange` and `partition` give the log to SQLite through a spool file beside
the database, named `DATABASE.structure-HEX.log`, and remove it before they
answer.

The log reads only commits with one parent (`--no-merges --min-parents=1`). A
root commit and the boundary commit of a shallow clone, whose parent Git hides,
list every file of their tree and record no change against an earlier state, so
they are not read. A shallow clone therefore gives the matrix of the commits it
holds after its boundary. Before this rule, a shallow clone of this repository
whose boundary commit listed 4,342 files gave more than 9 million pairs, and
`cochange` failed after about 20 minutes with SQLite's "string or blob too big".

### Structure proposal

```text
baton propose [--since REVISION] [--target RATE] (--clusters | NAME=PATH[,PATH...] ...)
baton propose score [ID]
baton propose
```

`propose` with a division records a proposal for the caller and prints it. The
division is the one `structure partition` takes: stated assignments, or
`--clusters`. `RATE` is the target rate of outgoing defects, a decimal number
above 0 and below 1. The answer has `id`, `owner`, `recordedAt` and `proposal`,
which contains:

- `partition`: the answer of `structure partition` for the division.
- `coupling`: `pairs`, each pair of assignments with crossing weight, its
  `weight`, the weight `expectedByChance` and `coupling`. With `W` the co-change
  weight among owned files and `a` an assignment's share of all pair ends, a
  random graph with the same shares gives the pair `2 W a_i a_j` (Newman 2006).
  A pair above that weight is `tight`, any other pair is `loose`. `tight` lists
  the groups that tight pairs connect and `loose` the assignments in no group.
  `review` is `sealed`: reviewers of one piece of work record their verdicts
  before they see each other's.
- `routes`: `history`, one row per route (harness and model) with its `runs`,
  `abnormalEnds`, `runHours`, `accepted` completions, `verifiedClaims`,
  `failedClaims`, `failedShare`, `reviewVerdicts` and `reviewRejects`. `author`
  is the route with the lowest `failedShare` among routes with a verified claim
  (more verified claims first on a tie). `reviewers` lists the routes whose
  model differs from the author route's, most review verdicts first. Without a
  verified claim `author` is `null`, `reviewers` is empty and `authorReason`
  says so.
- `verification`: `target`, the author route's `observedFailedShare` and
  `plans`, one CSP-1 plan for each sampling fraction of Dodge's table (1/2, 1/3,
  1/4, 1/5, 1/7, 1/10, 1/15, 1/25, 1/50, 1/100, 1/200). A plan's `clearance` is
  the smallest clearance number whose average outgoing quality limit
  (`dodgeLimit`) is at or below the target. `liebermanLimit` is the limit that
  holds without a constant defect rate. `expectedVerifiedShare` is
  `f / (f + (1 - f) q^i)` at `q = 1 - observedFailedShare`. `plan` is the plan
  with the lowest expected share. Without a target `plans` is empty; without a
  verified claim `plan` is `null`; `planReason` states which.
- `predictions`: `sessions`, one for each assignment and one for the caller.
  `acceptedPerHour` is the fit of `measure scalability` at that number of
  sessions, `null` with `acceptedPerHourReason` when the records do not identify
  the fit; `scalability` is that fit. `outgoingDefectBound` holds the two limits
  of `plan`. `usage` has one row per harness, account and usage window: the
  recorded rise of the used fraction (`riseRecorded`, summed over reset
  periods), the completions accepted from that harness's sessions between the
  first and last usage record (`acceptedRecorded`), `risePerAccepted` and
  `predictedRise`, the rise per accepted completion times the number of
  assignments.

Baton stores the proposal and changes nothing else. The caller creates the
Ensembles, dispatches the assignments and states the inspection plans it
chooses.

`propose score` compares a proposal with the records made after it by its owner
and every session under the owner by recorded parent. Without `ID` it scores the
caller's latest proposal. Its JSON object contains:

- `sessions`: the `predicted` number and the number that `ran`.
- `acceptedPerHour`: the `predicted` rate, the completions `accepted`, the
  `hours` from the proposal to the last message one of those sessions sent or
  received, and the `actual` rate.
- `outgoingDefects`: the `target`, the `predictedBound`, the `claims` recorded,
  `verifiedClaims` and `failedClaims` (a claim's outcome is its first
  verification by another session), and for claims that their inspection draw
  did not select, `unselectedVerified`, `unselectedFailed` and `escapedShare`.
- `usage`: the `predicted` rows and the `actual` rise of each harness, account
  and window since the proposal.

`propose` without arguments lists the caller's proposals, newest first, each with
its `id`, `recordedAt`, `sessions`, `target`, number of `assignments`,
`crossingShare` and `predictions`.

### Ranges of essential variables

```sh
baton range abnormal-end-share - 0.2
baton range largest-recipient-share - 0.5
baton range answer-seconds
baton range
```

`range VARIABLE LOW HIGH` records the range in which an essential variable of
the current session's Orchestra must stay. The Orchestra is the session and
every session under it by recorded parent; for a session with the operator
role it is every session. A bound is a number, and `-` writes an open bound. A
later statement of the same variable by the same session replaces the earlier
one. `range VARIABLE` reads one stated range and `range` reads every range the
session stated. Each answer carries `owner`, `variable`, `low`, `high`, the
current `value`, `inside` (`null` while no record supports a value) and the
`stated` time. An unknown variable, a bound that is not a number, or a low bound
above the high bound is refused with exit status 2; reading a variable with no
stated range exits with status 1.

Baton derives each variable from its records, over the messages that a member
of the Orchestra sent or received, the members' native runs and the verifications
of the members' claims:

| Variable | Value |
| --- | --- |
| `oldest-unanswered-seconds` | Age of the oldest question, blocked notice or completion request with no later message from its recipient to its sender; 0 when there is none. |
| `answer-seconds` | Median seconds from such a request sent by a member other than the range's owner to the next message from its recipient to its sender. |
| `largest-recipient-share` | Share of the Orchestra's messages addressed to the recipient that received the most of them. |
| `accepted-per-hour` | Confirmed completion requests of members per hour, from the commit of the Orchestra's first message to now. |
| `abnormal-end-share` | Share of members' native runs that ended with a status other than `exit 0`. |
| `escaped-defect-share` | Share of members' claims that failed among the claims no inspection draw selected for verification; a claim's outcome is its first verification by another session. |

The variables are one table of name and SQL expression in
`bend2/src/coordinator/range.bend`; a new variable is a new row. Messages of kind
`range` are not counted in these values.

The transaction that delivers a settled turn's report evaluates every range
stated by the settling session, by one of its recorded ancestors or by the
operator, for owners whose work is not over. When a variable is outside its
range and was inside at the previous evaluation, the same transaction stores
one message of kind `range` from the owner to itself. Its body names the
variable, its value, the range, the turn and the reads `measure`, `structure`
and `propose`, which give predictions for a change of structure. The turn's
deliveries deliver it like any other message, so a Conductor that ended its
turn while its Players work is woken by it. The next notice for the variable
follows an evaluation that finds it inside the range again. The result of the
latest evaluation is stored with the range in the same transaction as the
notice; a new statement clears it, so the first evaluation of a new range
outside its bounds sends a notice. A value that no record supports keeps the
previous result. Baton refuses, delays and throttles nothing because of a range;
evaluation happens only at turn settlement.
`urgent TEXT`, `urgent --text TEXT` and `urgent --file PATH` send an urgent
message to the current session's coordinator; `PATH` `-` reads stdin. The
message is delivered and wakes the coordinator like any message, and `inbox`
lists it first. When the session that holds it cannot run, or an attempt of
that session exits after it read the message and no level has sent the
original sender a message since its delivery, Baton delivers it to that
session's own coordinator, and from the root Conductor to the operator. The
result is a JSON object with `sent`, the admission result of the first
delivery, and `urgent`, the message as the read shows it. `urgent` with no
argument reads the current session's urgent messages, sent and held, with the
session, delivery time, first read time and answer time of each level and the
current holder. [Messaging](messaging.md#urgent-messages) states the rule.

`handoff PLAYER` reads the hand-off of the Player's current assignment. The task
text is the message that holds the assignment. Its source is the text the
sender held at the dispatch: the sender's own assignment at that time and each
message to the sender, after that assignment, whose recorded read precedes the
dispatch in `native_changes`. Messages a session sent itself and usage notices
are Baton's own text and are left out. The JSON object contains:

- `player`, `dispatcher` and `assignment` (`id`, `kind` and the complete `body`).
- `source`: each source message with `id`, `part` (`assignment` or `read`),
  `kind`, `sender` and `body`, in sequence order.
- `sourceLines`: the distinct non-empty source lines, each trimmed of spaces,
  tabs and carriage returns; `carriedLines`: those the task text contains
  verbatim; `verbatimShare`: their ratio to four decimals, `null` when the source
  has no line.
- `missingLines`: the source lines the task text does not contain, in source order.
- `firstReport`: the first message the Player sent the dispatcher after its
  first read of the assignment (`id`, `kind`, `body`), or `null`. Notices that
  Baton writes in the Player's name before that read, such as the report that
  the assignment has no delivery route, are not reports of the Player.

`handoff` without PLAYER returns one row per session with an assignment:
`player`, `assignmentId`, `dispatcher`, `sourceLines`, `carriedLines` and
`verbatimShare`. A Player without an assignment exits with status 1.

```sh
baton handoff worker
baton handoff
```

`receiver` records an executable and output log for ordinary receive. Its
optional `--cwd PATH` sets the workspace; omission preserves the recorded
workspace. `configure` defaults harness, model, effort and expected route to
the selected recorded session. An omitted command and log use its recorded
native receiver. Explicit fields take precedence. The native configuration
operation enforces the expected route, current attempt and explicit stop rules.

For an OMP session, `receiver` runs the harness command before the endpoint is
recorded. The command starts in rpc mode with the recorded model and effort and
a fresh token-named session directory beside the database, so the recorded
session store is never an input to the probe. Its first stdout line must be a
JSON object with `"type":"ready"`; that line, read to its natural end, decides
admission and refusal, and no deadline or output-size limit gates the answer.
After the outcome the probe stops only its own child — stdin ends, then the
terminate signal, then the wait that reaps it — and removes its scratch files.
A refused command answers `receiver-refused` with the offending line as
`stdout` and the captured `stderr`. A refusal leaves the endpoint, workspace,
model, native identity and pending input as recorded, and creates no execution
row and no output log. A wrapper script is accepted when it delivers the
frame.

`resume --lift-stop` explicitly lifts an existing stop and resumes its recorded
conversation. `resume --clear-stop` (also `clear-stop`) removes a terminal stop
only: it preserves the native identity, conversation history, workspace and
retained input, and it delivers no input, drives no wake and starts no native.
`force-stop` selects the session's existing stop operation.
`stop` generates an identity for a new stop and reuses a recorded stop when
present; the native operation checks its complete reason. `stop SESSION --clear`
is the administrative clear-only form. Explicit `--id` remains available for
exact compatibility.
`recover-observer --observer PID` uses the existing observer recovery path.
`continue-task` sends an explicit continuation through the existing assignment
operation. Each action accepts `--session SESSION`.

## Conductor succession and ended conductors (#1257)

A session is over when it has an explicit stop, or when a coordinator of the session
confirmed its current completion request and nothing newer followed. The coordinators
that may confirm are those that hold authority over the assignment: the recorded
parent, every ancestor of the parent, every recorded successor of any of them, and the
registered operator. One authority set decides `taskCompletion.confirmed`, the exact
and inferred completion-confirmed selectors, the assignments that count as a newer
task, and native replies, so a session is over exactly when its assignment is confirmed
or it is stopped. A session outside the set, such as an unrelated tight Ensemble peer
or an unregistered name, is refused. The operator holds this authority over every
Player, including a parentless conductor; it can send a Player a task only as the
Player's parent or, when every ancestor is over, as its coordinator.

A Player's current coordinator is the nearest of those coordinators that is not over.
Distance counts recorded-parent steps; a recorded successor stands at its
predecessor's distance and is preferred. When every one of them is over, the
coordinator is the registered operator. Turn-end reports, failure reports,
`completion-request`, `report`, `ask`, native questions, knowledge notices and the
blocked owner use the current coordinator, and the Player and its current coordinator
may message each other. A Player with no coordinator that is not over and no
registered operator receives a structured refusal (`report-recipient-missing` for a
report or question).

A parentless conductor's coordinator is the registered operator. Its assignment from
the operator is open until confirmed, its task state names the operator as the
coordinator, and its completion requests, native questions and knowledge notices go
to the operator. A parentless conductor with no registered operator, and a parentless
Player, have no coordinator: their assignment is not open, their completion requests
and native questions are refused, and their findings send no notice.

A message that Baton admitted under a retained identity keeps its recorded recipient.
Repeating `report`, `ask`, a knowledge record, a turn-end report or a native question
with the same identity after a succession or an ending replays the original admitted
row; the same identity with different content is a `message-id-conflict` naming the
stored recipient. A new identity takes the coordinator at that time. A native question
records its coordinator when it is raised; that coordinator, any successor and any
ancestor in the Player's authority can reply to it.

`succeed --from PREDECESSOR [--session SUCCESSOR]` runs as the successor (omitted
`--session` selects the current actor) and records that the successor replaces a
predecessor that is over. The successor must not be over and must share the
predecessor's parent or be an ancestor of the predecessor. A second successor of the
same predecessor is refused. Baton records a message of kind `succession`, ID
`succession:PREDECESSOR:SUCCESSOR`, sent by the successor to the predecessor. Only
this action writes that kind; an ordinary message with kind `succession` is refused.
The record exists whether or not the predecessor has children or a report recipient.

The predecessor's children, their assignments, completion requests, confirmations,
messages and read states stay as recorded, and no session parent changes. The
successor and every ancestor of a Player hold coordinator authority over its
assignment, request and confirmation. A confirmation that the predecessor recorded
keeps ending the Player's assignment, and the successor can confirm a request that
was addressed to the predecessor without the Player sending it again.

`succeed` also forwards the predecessor's unresolved input to the successor. That
input is every message addressed to the predecessor with no recorded read, except
confirmations, task continuations and succession records, the current completion
request of each Player that the predecessor read but did not confirm, and each native
question that the predecessor read whose request has no stored reply and is not
closed. Each item
becomes a new message of kind `forwarded-input` sent to the successor. It keeps the
original sender, names the original message ID and kind, and carries the complete
original text. The forwarded copy has its own kind, so the Player's assignment and
current completion request stay as the Player recorded them. Repeating the
action forwards only input that arrived after the previous run. Baton wakes the
successor after the record commits.

When a session with live children, or with unresolved input from its children,
becomes over, by an explicit stop or by a confirmation of its completion, Baton
records a `session-ended` report in the same transaction and wakes its recipient: the
session's current coordinator. The report lists the live children and the unresolved
input IDs. The coordinator can
run `succeed --from SESSION` from a replacement conductor, adopt the children as an
ancestor with the same action, or assign or stop the children.

```sh
printf '%s\n' 'Review the assigned source and report the result.' |
  baton turn --command /path/to/harness --file - --output-log turn.jsonl
baton receive --session worker
baton profile-bind --profile work --store /path/to/profile
baton connect --endpoint '["/path/to/receiver"]'
baton bind --harness codex --model model-key --effort high
```

`turn` uses the selected session's model, effort, workspace and native identity
for omitted fields. `receive` uses its recorded receiver and native defaults.
The `turn --file PATH` compatibility form imports an existing caller-authored
UTF-8 file. Use `dispatch` for routine task input and native setup.
`profile-bind` binds an existing named account through the native profile
operation; an omitted harness selects the recorded harness. `connect` and
`bind` preserve the native identity when `--native` is omitted. An explicit
empty endpoint disconnects it.

`baton dispatch "task text"`, `baton dispatch --stdin` and
`baton dispatch --file PATH` own complete task input and routine native setup.
Use `--to SESSION` for an existing assignment; Baton selects continuation
automatically. Use `--route NAME` for a
named saved route, and explicit provider fields to override it. The printed JSON
result starts with `session`, `route` (`harness`, `model`, `effort` and the route
`name`) and `verbatim` (`share`, `sourceLines` and `carriedLines` of the hand-off,
present when the dispatched text holds the session's current assignment) and,
for a task that a session dispatched and Baton admitted, `turnEnd`: one sentence
that the dispatching session can end its turn now and that the new session's
next message to it (a completion request, a blocked report, a question or the
report of a failed turn) starts its next turn. The dispatching session is the
coordinator of the new assignment, which holds live work for it while it is
open. Then follow `status`, `task`, `kind`, `requestId`, `next` and, where they apply, `taken`,
`wait`, `notify` and `error`. `read.record` is the command that prints the
complete input request and setup outcome retained in the database, and
`read.handoff` the command that prints the hand-off. A result that the database
could not store is printed whole.
`task-input-read --current` selects the actor's latest request without copying
its identity. Native
transcripts are runtime files; scratchpads are deliberately authored working
notes. Automatic task-source file creation is prohibited. `baton dispatch --help`
describes the options, and `task` remains a compatibility alias.

```sh
baton report --file result.txt
baton ask --text 'Review this result.'
baton native-reply --to worker --file response.json
baton as parent dispatch --to worker --text 'Review the source.'
```

`report` and `ask` address the current actor's recorded coordinator.
`native-reply` selects the unique pending unanswered native request addressed
to the actor. `--to WORKER` selects a worker when several requests are pending;
absent or ambiguous requests produce a refusal. An explicit `--request ID`
remains available.
The named contextual `dispatch --to WORKER` action admits complete input
from the current actor and wakes the recipient through the ordinary message
operation. Its omitted kind is `task`. Explicit `as SESSION` selects that actor;
Baton generates the action identity. Optional `--id` retains an explicit identity
for this contextual action; the product dispatch frontend uses `--dispatch-id`
for an explicit message identity.

## Workspaces and publication

### New Flip operator seats

Refresh the approved bare mirror from the operator account that already has
GitHub read access. Use the mirror's resulting full `main` commit as the seat
base.

```sh
BASE=$(git -C "$MIRROR" fetch --prune origin >&2 &&
  git -C "$MIRROR" rev-parse --verify 'refs/heads/main^{commit}')
```

Pass that base and the approved HTTPS origin to the seat account. On atari-homelab
the seat account is `batonci`. From a maintained Baton source checkout, run
the following as that account with `WORKSPACE` set to the new, absolute seat
checkout path and its parent directory already created.

```sh
ORIGIN=https://github.com/flip-engineer/flip.git
node bend2/scripts/create-flip-seat.mjs "$MIRROR" "$BASE" "$ORIGIN" "$BRANCH" "$WORKSPACE"
```

The new checkout has its own Git directory, refs, configuration, stash and
objects. It keeps the approved HTTPS origin for fetch and push. Each new Flip
seat uses its own checkout. Register the workspace with `baton join` and the
desired model and harness. Baton binds the session's Git-series identity to
the repository named by its origin. For direct Git commands from an operator
shell, use the existing [Git-series launch](git-series-identities.md#direct-command-selection)
with `--repository flip-engineer/flip`. Use `baton push` with the registered
workspace and `origin` for publication.

### Workspace commands

```sh
baton recruit --session worker --harness codex --model model-key --effort high \
  --repo /path/to/repo --branch worker-change --path /path/to/worktree --base COMMIT
baton join --session worker --harness codex --model model-key --effort high \
  --path /path/to/existing-workspace
baton worktree --session worker
baton land --session worker --repo /path/to/repo --target main \
  --check /path/to/check --files 'src/changed.py'
baton remote-tip --repo /path/to/repo --branch main --remote origin
baton push --repo /path/to/repo --branch main --remote origin
```

An omitted recruit or join parent is the current actor. `land` calls the native
workspace landing operation. `--check` and `--files` together select checked
landing; `--commit COMMIT` names a specific commit. Workspace ownership,
remote publication and selected checks retain their native requirements.

## Knowledge and project reads

```sh
baton report --text 'Complete source, command, output and status evidence.'
baton knowledge record --id observation-one --kind observation \
  --claim-file claim.txt --evidence report --limits-file limits.txt
baton knowledge read
baton knowledge relate --source file:src/example.py \
  --relation Supports --target finding:observation-one
baton knowledge promote --from worker --to parent \
  --finding observation-one
baton knowledge search --scope all --query-file query.txt
baton knowledge traverse --scope all --reference finding:observation-one \
  --direction both --recursive
baton project register --path /path/to/project
baton project settings
baton project sessions --path /path/to/project
```

Knowledge record fields accept complete literal text or their corresponding
`--claim-file`, `--evidence-file`, `--limits-file` and `--links-file` arguments.
`--evidence report` selects the unique report authored by the current actor to
its recorded coordinator after the current assignment. An absent assignment,
missing report or several matching reports returns a refusal. Explicit evidence
references retain their complete supplied values for deliberate selections.
Baton generates record, relation and promotion operation identities when omitted.
Links use the existing authored JSON relation array; omitted link identities
derive from the finding identity and link position. Explicit identities remain
available. Relationship sources, targets and finding references select semantic
objects and remain explicit when needed. `knowledge read` accepts
`--id ID` or `--index`, and scoped reads use `--scope` and `--subject`.
An omitted scope is `worker` and an omitted subject is the current actor.
Search accepts `--query` or `--query-file`. Promotion preserves the existing
source holding, destination owner and notice delivery rules. Bare `knowledge`
reads the actor's visible findings.

`knowledge record --probability P` stores the probability, from 0 to 1, that
the claim holds. `knowledge record --unknown FACT` records the claim as unknown
with the fact that would settle it. A record accepts one of the two. The stored
probability or unknown, with the author's harness and model at record time, is
returned in the answer as `probability` or `unknown`. A record without either
option returns its existing fields.

Each finding that `knowledge read`, `knowledge search` or `knowledge traverse`
prints ends with `practice`, the record of its verification:
`probability` and `unknown` as stated by the author (null when not stated);
`counted`, the first verification by another session (`sequence`, `result`,
`verifier`, `evidence`, `recordedAt`), or null; and `runs`, the number of
verifications by `others` and by the `author`, each as `holds` and `fails`. A
finding that no session has verified reads `counted: null` with zero runs. A
match of `knowledge search` carries `matchScore` after `practice`.

## Claims, verification and sampling inspection

```sh
baton verify finding-one holds 'python3 bend2/test/claims.py: OK'
baton verify finding-two fails file:src/cache.py:41
baton verify
baton inspection worker 5 0.2
baton inspection worker
baton inspection
```

`verify FINDING holds|fails [EVIDENCE]` records that the current session
executed the finding's evidence again, whether the claim holds or fails, and the
evidence of that execution: the selected checks on target and candidate, a
command with its retained output, or a file and line. The answer contains
`sequence`, `finding`, `author`, `verifier`, `result`, `evidence`, `own`,
`counts` and `recordedAt`. `own` is true when the verifier is the finding's
author. The first verification of a finding by a session other than its author
is the finding's outcome and has `counts` true. An own verification and a later
verification of the same finding are recorded with `counts` false; no score and
no plan state uses them. A finding ID that is not recorded returns
`finding-missing`.

`verify` without arguments reads the calibration of each author route, the
harness and model of the author when the probability was recorded. Each entry of
`routes` contains:

- `claims`: findings recorded with a probability or an unknown.
- `verified`: those with an outcome. `unknown`: verified unknowns, scored as
  probability 0.5.
- `brier`: the mean of (p − o)² over verified claims, with o = 1 when the claim
  held and 0 when it failed; `null` without a verified claim.
- `groups`: for each distinct stated probability, the verified `claims`, the
  number that `held` and their `share`. `unknownGroup` gives the same for
  unknowns.
- `authorVerifiedOnly`: claims whose only verifications are the author's own.

A route that states 0.99 for every claim, half of which fail, scores
0.5 · 0.01² + 0.5 · 0.99² = 0.4901.

`inspection PLAYER I F` states the continuous sampling plan CSP-1 (Dodge 1943)
for the Player's claims: verify every claim until `I` claims in a row hold, then
verify a fraction `F` of claims, and verify every claim again after one fails.
`I` is a whole number of at least 1 and `F` is a decimal number above 0 and at
most 1. A plan starts in the every-claim state with count zero. A later plan for
the same Player replaces the earlier one and starts again. The answer is the
Player's inspection read.

When the Player records a finding under a plan, Baton draws a number uniform on
[0, 1) and selects the finding for verification when the draw is below the
selection probability: 1 in the every-claim state and `F` in the sampling state.
The draw, its probability, the state and the plan are recorded with the finding.
A selected finding without an outcome is due. A due finding blocks no command.

`inspection PLAYER` reads:

- `plan`: `sequence`, `clearance` (I), `fraction` (F), `statedBy` and
  `recordedAt`; `null` without a plan.
- `state`: `{"phase":"every","held":N,"clearance":I}` or
  `{"phase":"sampling","fraction":F}`. It is the fold of the CSP-1 transition
  over the outcomes of the Player's findings recorded after the plan, in
  recorded order. `claims-laws.bend` proves the transition equations.
- `claims` and `verifiedClaims`: the Player's findings and those with an
  outcome.
- `history`: every verification of the Player's findings with `own`, `counts`,
  and `folded`, which marks the outcomes that enter the state.
- `due`: selected findings without an outcome, in recorded order.
- `draws`: every recorded draw with `phase`, `held`, `selectionProbability`,
  `draw` and `selected`.
- `limits`: the plan's bounds on the share of defective claims that pass without
  verification.

`limits.dodge.averageOutgoingQualityLimit` is the AOQL of CSP-1 under Dodge's
assumptions: a constant defect rate p, q = 1 − p, and a defect found by
verification is removed. The average outgoing quality is
AOQ(p) = p(1 − f)qⁱ / (f + (1 − f)qⁱ) (McShane and Turnbull 1991, eq. 1, from
Dodge 1943), and the AOQL is its maximum over p. At the maximum, x = q solves
f·i·(1 − x) = f·x + (1 − f)·x^(i+1), and AOQL = (1 − f)·x^(i+1) / (f·i). Baton
finds x by bisection and reports `incomingDefectRateAtLimit` = 1 − x.
`limits.lieberman.averageOutgoingQualityLimit` is Lieberman's (1953) bound for
any sequence of defects: UAOQL = (1/f − 1) / (i + 1/f) (McShane and Turnbull
1991, eq. 3a).

`inspection` without arguments returns `{"players":[...]}` with the read of each
Player that has a plan. The reads change no record.

Sources:

- H. F. Dodge, "A Sampling Inspection Plan for Continuous Production", *Annals
  of Mathematical Statistics* 14(3), 264–279, 1943.
- G. J. Lieberman, "A Note on Dodge's Continuous Inspection Plan", *Annals of
  Mathematical Statistics* 24(3), 480–484, 1953.
- R. M. McShane and B. W. Turnbull, "Probability Limits on Outgoing Quality for
  Continuous Sampling Plans", *Technometrics* 33(4), 393–404, 1991.

## Roles and groups

```sh
baton role --session worker
baton role --session worker --role associate-conductor
baton ensemble --id review-team --coupling tight
baton ensemble-member --id review-team --player worker --action add
baton section --ensemble review-team --id review --capability 'Source review'
baton section-member --ensemble review-team --id review --player worker --action add
baton ensemble --id review-team --and orchestra
```

`role` reads the selected session role; `--role` assigns an existing session.
Principal Conductor and operator require no parent; Associate Conductor requires
a parent. Assignment updates the responsibility used by message routing and
Conductor operations. Parentage, Ensemble ownership, live work and accepted input
remain retained. `ensemble --id ID` reads a group. `--owner SESSION` ensures it
for the named owner, and `--coupling loose|tight|sealed` creates or configures its coupling. An omitted
configuration owner selects the current actor. `section` reads the named Section;
`--capability TEXT` creates or configures it for `--owner`, which also defaults
to the current actor. Membership actions require `--player` and `--action add|remove`.
Native recorded-owner, role, Ensemble membership and Section membership checks
apply to every item. An ownership refusal retains the group and later batch
results.

```sh
baton phase review-team loose sealed tight
baton phase review-team next
baton phase review-team
```

`phase ENSEMBLE POLICY...` states the coupling schedule of an Ensemble, one
policy (`loose`, `tight` or `sealed`) per phase, and begins its first phase.
`phase ENSEMBLE next` begins the next phase, or a tight phase after the last
stated phase. Only the recorded owner states the schedule or calls `next`; any
other session receives a `phase-refused` JSON error and exit status 2. A sealed
phase also ends when every member has sent its completion request: each member
receives one `sealed-records` message with the other members' completion
requests and findings, and the next phase begins. `phase ENSEMBLE` returns the
current coupling, schedule number, phase position, the phases of the current
schedule and their begin times (`beganAt`), the history of begun phases, and
each member's completion request in the current phase. See
[messaging](messaging.md#sealed-ensembles-and-phases).

## Project settings

Project settings and session reads default to the actor's recorded workspace.
`--path PATH` selects a project explicitly. `project settings` returns the
complete saved `baton2/settings.json` body, its canonical path and JSON syntax
and schema validation through the shipped strict settings reader. Malformed
settings retain their complete body and refusal cause. Invalid UTF-8 retains
the original bytes as `bytesHex`. Inspection preserves the saved settings.

## Context and logs

Context operations use `context engines`, `context install --module ID --path
PATH`, `context query --file PATH` and `context result`. Baton generates query
identities and selects the latest query owned by the current actor for its result.
An explicit `--id ID` selects a retained query.
`models`, `observed-usage` and `logs` select the current session, with an optional
`--session SESSION`; `logs --level LEVEL` uses the native log configuration.
`models --all` reports one observation per recorded session with a harness. Each
entry carries its source session, harness, command, model and recorded workspace,
so it reads as that session's own models read. A session without a recorded
harness has no entry in this read; account-wide usable models remain unknown.

## Bend2 REPL

`baton repl` evaluates Bend2 expressions and retains checked definitions in the
current actor's notebook. The standard installation includes the required
compiler and Bun runtime. `define`, `eval`, `bind`, `read`, `recover`, `share`,
`import` and `interactive` accept the named arguments in
[the REPL design](repl.md). The compiler infers expression types; `--type`
supplies an expected type. IO evaluation uses the actor's native process
authority and records complete stdout, stderr and the actual wait status.

## Results and compatibility

Named action batches return a JSON array with one result per item. `argv` records the
actual child dispatch and `nativeArgv` records its complete expanded
native arguments. Complete arguments travel as a JSON string array over stdin. Native operation
identities are generated or selected in the canonical database. Agents select
semantic targets and supply authored content; Baton resolves inferable control
state.
The item preserves full stdout, stderr, its retained stderr path and the actual
exit or signal status. Physical input, process and output failures retain their
causes. A failed item permits the remaining independently parsed items to run.
Project settings use the installed strict inspection helper and retain its
complete decoded or refused result in stdout.
Values equal to `and` or `--and` remain literal when a named argument consumes
them.

Project registration also uses `baton2 DATABASE project PATH`. Missing registration
reports that command and the pointer path. Action help works before project registration.
The existing database-first commands remain available. `BATON_DATABASE` and
`BATON_SESSION` are bound in the child process environment by Baton. An explicit
project or actor takes precedence over that part of the launch context. Missing
context reports how to launch or select an actor before applying the command.

The contextual action words listed by `baton help` select contextual commands.
Session IDs such as `read`, `inbox` and `send` remain ordinary named values.
Address a database file named with a contextual command word through `./NAME`
or its full path, for example
`baton2 ./session player worker`.

Use `baton help ACTION` or `baton ACTION --help` for the action's named arguments.
Compound actions also accept `baton knowledge record --help`,
`baton project settings --help` and the corresponding context action help.
