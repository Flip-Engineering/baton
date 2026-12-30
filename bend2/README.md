# Baton command guide

The [architecture](../docs/bend2/architecture.md) describes the implemented
coordinator, native harness adapters, Git operations and recovery.

A Principal Conductor coordinates the overall work. An Associate Conductor
coordinates delegated work. Each individual agent, including a Conductor, is a
Player. Ensembles are coordinated teams, Sections are
capability-specific subgroups, and the Orchestra is the whole coordinated
system. The [naming legend](../docs/bend2/terminology.md) describes these roles
and groups and their runtime records. The examples use arbitrary session IDs
such as `root`, `lead` and `worker1`.

## Build and check

With Bend 2.0.25, clang and SQLite development headers available:

```sh
sh bend2/scripts/check-native.sh
```

The build uses `.bend/bin/bend` or `node_modules/.bend/bin/bend`. Set `BEND` to
another installed compiler path if needed. It emits C and links the native
executable at `.scratch/bend2/baton2`. Host bindings execute on Bend IO threads.
The [native installation procedure](../docs/bend2/installation.md) covers staging,
runtime paths, dependencies and retained state. [Harness setup](../docs/bend2/harness-setup.md)
describes the qualified routes. [Native artifacts](../docs/bend2/native-artifacts.md)
describes native packaging and the extracted-artifact runtime smoke.

Runtime fixtures are available in `bend2/test` and `bend2/tests`. Run checks for
the affected commands and host behavior on remote validation runners.

`python3 bend2/scripts/compare-coordinators.py --help` describes a repeatable
comparison of retained coordination operations with a pinned old Baton checkout.
The [measurement report](../docs/bend2/comparison-2026-09-28.md) records its
workload, source revisions, results and limits.

The historical helper integration requires an explicit local repository and revision.
It retains the exported source, complete helper output and process results:

```sh
python3 bend2/test/external/compare-original.py --old-repo /path/to/old/baton \
  --old-ref FULL_COMMIT --output /fresh/owned/comparison-test
```

## Agent commands

Choose an available model and dispatch complete task input through the project:

```sh
baton dispatch 'Review the assigned source and report the result.' \
  --project /path/to/repository --harness codex --model MODEL --effort high
```

Within the launched native context, Baton resolves the current database and actor.
Read complete owed input, perform the assigned work and report its result:

```sh
baton inbox
baton report --text 'The result and remaining work.'
```

Successful native turns record handling of their exact consumed input.
Baton records a real read event internally for each complete owned read; the
read persists even if the turn later fails or is interrupted. `baton read
MESSAGE_ID` records an explicit selected-message read. A worker uses
`completion-request --text SUMMARY` when its assignment is
ready for its parent's review. A coordinator reviews a Player's request with
`completion-confirmed --to PLAYER`, or sends further work with `guide --to PLAYER
--text TEXT`. Confirmation ends the Player's assignment. `completion-confirmed --to
PLAYER --next TEXT` (or `--next-file PATH`) confirms and dispatches the next
assignment in one transaction, and the assignment continues. Use `dispatch
--to PLAYER --text TEXT` for complete task input to an existing conversation.
The [agent command guide](../docs/bend2/agent-commands.md) describes named actions,
independent batches, explicit selected-message reads and context overrides.

## Low-level coordinator storage

The executable stores sessions and messages and supervises foreground Claude
Code, Codex, DeepSeek Harness, OMP and Muse turns. Recruitment creates a Git
worktree and records its resolved base. Native parent delivery through Claude
Code Channels MCP is connected to this interface. Git
landing advances a target branch to include a Player's committed tip, and the
checked landing (bend2/src/git/land_checked in bend2/src/git/land.bend)
prepares a squashed candidate in a scratch worktree, runs the selected checks
on the candidate and on a tree at the target tip, blocks on failures the
target run does not show, and advances the target through a compare-and-swap
ref update. A target that moved meanwhile returns a retry instruction and leaves
the candidate and Player work available. The next `land-checked` invocation
prepares and checks against the current target.

The following database-first forms expose explicit storage and administrative
identities. They remain available for integrations and exact replay:

```sh
.scratch/bend2/baton2 state.db attach root claude-code ROOT_SESSION ENDPOINT
.scratch/bend2/baton2 state.db role root principal-conductor
.scratch/bend2/baton2 state.db recruit worker1 root omp MODEL high REPO BRANCH WORKTREE BASE
.scratch/bend2/baton2 state.db bind worker1 NATIVE_SESSION omp OBSERVED_MODEL high
.scratch/bend2/baton2 state.db report turn1 worker1 BODY
.scratch/bend2/baton2 state.db inbox root
.scratch/bend2/baton2 state.db read turn1
.scratch/bend2/baton2 state.db land worker1 /path/to/repo target-branch
.scratch/bend2/baton2 state.db push /path/to/repo target-branch origin
.scratch/bend2/baton2 state.db remote-tip /path/to/repo target-branch origin
.scratch/bend2/baton2 state.db status
.scratch/bend2/baton2 state.db stall
.scratch/bend2/baton2 state.db stall-wake
```

Commands return JSON. `report` saves the full
body and pending parent delivery in one SQLite transaction. A matching retry
returns the stored message with its current delivery receipt. Conflicting reuse of
an ID fails. `read MESSAGE_ID` records a real read event for that stored
message.
`stall` reports every pending-input candidate with its recorded state. `stall-wake`
drives the oldest owed message for each candidate whose attempt exited, whose
endpoint is present, and which has no explicit stop or existing wake claim. Both
commands use the vocabulary of the coordinator database. A live attempt with
owed input is reported as `active`; the wake command selects `stalled`
candidates.
`stall-wake` also reports a native whose session holds a claimed wake with owed
input and whose `stdout` file has not been written for 900 seconds to the
session's coordinator; the observer runs the same check on commit notices.
The conditions and limits are in `docs/pure-bend2/pending-stall-bend2.md`.

`observe-file ID PLAYER PATH` consumes one
native harness event. An initialization event (type `session`) updates the
Player's observed native session and model. A terminal event (type `result`
or a terminal `agent_end`) creates a pending parent report containing the
extracted result text and records the turn. Non-terminal events are recorded
without creating a report. `observe-file` reads the JSON from a file. A repeated
observe with the same ID
and matching content returns the original result.

Requested and observed routes are stored separately. Reading status reports the
stored session binding; it does not establish that a process is alive.

`message ID SENDER RECIPIENT KIND BODY` and its `message-file` variant store
guidance and questions. `report` routes a report and `ask ID PLAYER BODY`
routes a question to the Player's recorded parent, with the same retry
behavior; `ask-file` reads the question from a path or `-` for stdin.
`delivery ID` returns the message with its recipient's current native endpoint.
`pending` returns undelivered messages with those current endpoints, and
`session ID` reads one stored binding. `connect ID NATIVE ENDPOINT` updates an
existing Player connection while retaining its parent and requested route.
`ENDPOINT` is an empty string to disconnect, or the literal JSON argv array
passed as one argument. The array contains a nonempty executable and text
arguments with no NUL characters. An invalid endpoint returns `invalid-endpoint`
with exit status 2 and keeps the stored binding and pending input. Inspect
`session` and `inbox`, connect valid argv, and retry the retained message ID.
Each CLI invocation opens the same
database, and SQLite serializes transactions.
Workspaces and source files are retained by these commands.

Public messages follow [the messaging contract](../docs/bend2/messaging.md).
Declare a Principal Conductor with `role SESSION principal-conductor` when the
session has no parent, or an Associate Conductor with
`role SESSION associate-conductor` when it has a parent. Unassigned sessions
are Players. A Conductor can message descendants, and subordinate agents can
message their immediate parent. Peer messages require non-operator sessions
with no ancestor relationship and shared tight Ensemble membership. An explicit
operator identity communicates with top-level Conductors.

Sessions with the same current coordinator exchange messages directly.
`ensemble ID OWNER` declares a tight Ensemble. Add members with
`ensemble-member ID OWNER SESSION add`; members with different coordinators
then exchange messages directly. `ensemble ID OWNER loose` removes the
same-coordinator route between the sessions the Ensemble holds. `role SESSION` and
`ensemble ID` read the declarations. Previously accepted input remains
available after configuration changes.

`players` reads all agent sessions, including both Conductor tiers; `player ID`
reads one Player. Results include the responsibility recorded by `role ID`.
Explicit operator identities are available through `session ID` and `status`.
The compatibility spelling `workers` retains its existing subordinate roster.

`section ENSEMBLE SECTION OWNER CAPABILITY` records a capability-specific
subgroup owned through that Ensemble. `section-member ENSEMBLE SECTION OWNER
PLAYER add|remove` manages members already in the named Ensemble. Removing an
Ensemble member also removes its Section memberships within that Ensemble.
Read a group with `section ENSEMBLE SECTION`. Section membership identifies
work organization; public messages use hierarchy and Ensemble coupling.

`orchestra` returns one stored-state snapshot containing Players, operators,
Ensembles, Sections and execution state and pending counts. Each database
represents its own Orchestra. See [terminology](../docs/bend2/terminology.md)
for the full naming contract.

## Project sessions

Register an existing database with its project checkout:

```sh
baton2 state.db project /path/to/project
baton2 --project /path/to/project project-sessions /path/to/project
baton2 --project /path/to/project inbox worker1
baton2 --project /path/to/project resume worker1
```

`project` writes the database's absolute path to `baton2/database` under the
canonical Git common directory. Linked worktrees and project subdirectories
resolve that same pointer. A directory outside Git stores it under that
directory. The database retains its sessions, messages, findings and native
conversation identities across CLI invocations.

`project-sessions` lists the project's recorded agents, their pending counts
and latest reports. `resume` requests delivery of the oldest owed message
through the agent's registered receiver or supported Codex queue. It returns
that message's current receipt and the latest retained report in separate
fields. A queued request keeps its receipt pending until the recipient handles
it. `resume SESSION` preserves an explicit stop. `resume SESSION --lift-stop`
clears the current stop and delivers pending input to the same native conversation.
Stored stop reports and turn history remain available. The MCP tool
`baton2_resume` accepts `liftStop: true` for this explicit operation.

Codex App notifications name the recipient's whole pending inbox. Additional
admissions share the notification until the recipient handles the earlier one.
A failed submission retains the daemon's output and owed messages;
`resume` retries that submission through the public queue.

For a managed Codex App session, `connect` accepts the installed helper endpoint
`["node","/absolute/libexec/baton2/codex-inbox-wake.mjs","--session","/absolute/bin/baton2","/absolute/database","PLAYER","THREAD"]`.
Codex App sessions with a recorded native conversation can also leave their
receiver endpoint empty. `serve` owns one lifecycle subscription for each
endpointless or configured App session with pending input. When its App turn
settles, the helper checks its pending inbox and prompts the same conversation
to handle it. The helper retains actual
turn failures and public input admission results. Recorded recipient handling
clears handled input; an explicit stop closes the subscription and preserves
the remaining messages.

The same coordinator serves recorded native receivers for Codex, OMP, Muse and
Claude Code. A receiver checks its owed inbox when a turn settles and continues
the pending work in its recorded session. An existing native turn keeps its
session lock until it releases observation; the coordinator's task then reads
the current stops and pending input under that lock.

## Status and report inspection

The native read commands format complete JSON with `--pretty`:

```sh
.scratch/bend2/baton2 state.db status --pretty
.scratch/bend2/baton2 state.db players --pretty
.scratch/bend2/baton2 state.db orchestra --pretty
.scratch/bend2/baton2 state.db pending --pretty
.scratch/bend2/baton2 state.db player worker1 --pretty
.scratch/bend2/baton2 state.db session worker1 --pretty
.scratch/bend2/baton2 state.db inbox worker1 --pretty
.scratch/bend2/baton2 state.db delivery REPORT_ID --pretty
.scratch/bend2/baton2 state.db turns worker1 --pretty
.scratch/bend2/baton2 state.db knowledge principal --pretty
.scratch/bend2/baton2 state.db worktree worker1 --pretty
```

`player ID` reads one stored Player binding. `orchestra` returns the snapshot,
including `latestReport`, `latestReportId`, execution state, routes, pending
counts and Ensemble and Section records. Pretty output retains every field.
`delivery REPORT_ID` returns the stored message with its full body, receipt and
current recipient endpoint. `turns PLAYER` lists native turn history with report
bodies and receipts.

Handled messages leave inbox and pending. delivery MESSAGE_ID reads any
retained message afterwards; turns PLAYER reads retained turn-associated reports.

Capture complete stdout and parse it when reviewing a report body; harness tool
display can truncate long strings.

`session ID`, `player ID`, `status`, `delivery ID` and `pending` present each
registered endpoint in two fields: `endpoint` holds the stored argv JSON text,
and `endpointArgv` holds the same argv as a JSON array, or null when the session
has registered none.

When the parentless `operator` session has the operator role, a Principal's
native terminal result is retained in its turn history and sent to that session.
`dispatch` registers the operator during routine task setup. `baton as operator
inbox` reads its pending reports. Baton records a real read event internally
for each complete read. Subordinate reports go to their recorded parent.

During an OMP turn, send guidance with:

```sh
baton guide --to worker1 --text 'Focus the review on recovery.'
```

The supervisor listens for newly committed guidance throughout an active OMP
turn and forwards it through OMP's `steer` command. The native response remains
in the observed stream. Forwarding advances the attempt's guidance cursor. The
recipient reads guidance with `inbox`. A successful turn records
handling for those complete owned reads. Unhandled guidance remains pending.

`join ID PARENT HARNESS MODEL EFFORT WORKSPACE` registers a Player in an
existing checkout. The recorded workspace is absolute; branch and base come
from that checkout. Multiple Players can share it. Repeating the assignment
preserves the Player's recorded base as the checkout advances.

`recruit ID PARENT HARNESS MODEL EFFORT REPO BRANCH PATH BASE` creates a branch
and worktree, then records the Player under its parent. A relative `PATH` is
resolved from `REPO`; the stored workspace path is absolute. The base is stored
as a commit ID. A matching repeated recruitment returns the existing Player.
Conflicting assignment fields return `player-assignment-conflict` with exit
status 2, the existing and requested assignments, and a next-step instruction.
The recorded assignment, binding, pending input, branch and workspace remain
available. Read `session ID` and `worktree ID` and retry the recorded assignment.
Use `join` for another Player in an existing checkout, or `recruit` for a task
that needs a separate worktree.
`worktree ID` reads its current Git branch, commit and dirty state.

For source work, Players coordinate edits in a shared checkout and commit
completed changes. Their reports identify the intended target branch and
remaining work. The Conductor integrates completed changes into that target
and pushes it to the requested remote. Temporary worktrees and task branches
are retired once they have no active owner or uncommitted work. The shared
checkout, target branch, unfinished source and explicit stops remain available.

`configure ID HARNESS MODEL EFFORT HARNESS_CMD OUTPUT_LOG EXPECTED_HARNESS
EXPECTED_MODEL EXPECTED_EFFORT` moves an existing registered session's next
admitted turn to another provider route. It keeps the Player's identity,
parentage, workspace, branch, base, native conversation and every stored
message, and rebuilds the receiver endpoint from `MODEL` for a Codex or OMP
route. A Muse or Claude harness keeps no receiver endpoint, because
`dispatch-turn` reads the recorded route when it launches. The expected route is
the route the caller read first: a delayed or repeated change that still names
the old route is refused, so a continuation that lost its transport response
cannot reconfigure a session whose route already moved. A terminal stop, an
owned attempt, a harness a Player is not launched with, an empty model or an
endpoint that is not admissible argv returns `configure-refused` with exit
status 2. For `codex` and `omp`, an unmapped model key is refused before
any row is written. `muse` and `claude-code` validate the model when the
next turn launches. To
continue a Player whose provider stopped accepting work, read `session` and
`inbox`, configure the recorded route to an available provider, and deliver the
retained input again.

`land PLAYER_ID REPO TARGET_BRANCH [--commit COMMIT]` looks up the Player's branch
from the database, verifies the selected commit is a fast-forward from the
target, and advances the target through its holding worktree or a
compare-and-swap `update-ref`. The answer is JSON
with a `status` field: `landed` with the new target commit, `already` when the
target already contains the Player commit, or `blocked` with a reason (the
Player branch diverged or the target moved during the update). Player branches
and worktrees are retained after landing.

`land-checked PLAYER_ID REPO TARGET_BRANCH CHECK FILES [--commit COMMIT]`
runs the checked landing.
CHECK runs as `/bin/sh CHECK FILE` inside each checked tree, once per selected
file per tree. `bend2/scripts/check-unittest.sh` judges one selected Python
test file: a selection under `bend2/test/` builds the coordinator binary in
the checked tree first, the selected file runs, and each failing case prints
one identity line of four hex-encoded fields: file, test id, failure type, and
semantic code. The `blocked` answer names every candidate failure line the
target run does not show. An unjudged candidate run blocks the landing; an
unjudged target run blocks when its candidate run fails. The gate reads failure
identities from stdout. Child stderr remains on the coordinator's stderr for
logging. A nonzero exit with empty stdout is unjudged.
The answer is JSON with a `status` field: `landed` with the new target commit
(the squash candidate), `already` naming the Player commit whose changes are
already present on the target, `conflict` naming the unmerged paths and the
scratch worktree it keeps, or `blocked` with a reason. A landing that answers `landed` or
`already` removes the candidate and target scratch worktrees as it answers. A
refused or conflicted landing keeps them for the requester, and that Player's
next landing request drops them before preparing its own.

If the target moves while checks run, the command returns `blocked` and names
`land-checked` as the retry. Repeating that command checks the new candidate and
target before advancing the branch. The Player's branch and worktree remain
available throughout these attempts.

`--commit COMMIT` selects a reviewed commit from the Player's recorded branch.
The command resolves the commit, verifies its ancestry on that branch and uses
the resolved object throughout landing. The Player's later commits and worktree
remain available. Omitting the option selects the branch's current tip. The MCP
landing tools accept the same selection through their optional `commit` field.

The squash message describes the Player history above its merge-base with the
target. A single commit retains its full message. Several commits use the tip
commit's subject, with every branch commit's subject in the body, oldest first
in topological order. The body also names the Player branch and any ignored
paths dropped during landing.

`remote-tip REPO BRANCH REMOTE` reads the named remote over the Git network
protocol and reports the object it advertises for the named branch. The answer
is JSON with a `status` field: `advertised` with the advertised `objectId`,
`absent` when the remote answered without advertising that branch, or `failed`
with the `exit` status of the read and a reason naming the command whose message
is on the coordinator's stderr. A branch the remote does not advertise answers
`absent` even when a local branch of that name exists. The declared remote and
branch follow the option terminator, so a remote value that begins with a dash is
read as the remote operand and answers `failed` with the read's own status.
`push` remains the publication operation and reports its own outcome.

```sh
.scratch/bend2/baton2 state.db remote-tip /path/to/repo target-branch origin
```

`baton models` lists the exact model IDs and efforts for dispatch through the
project's configured subscriptions. Each subscription appears once with its
remaining allowance and UTC reset times when the provider reports them.
Use the listed harness, model ID and effort in `baton recruit` or `baton join`.
When a Git identity registry is configured, `unmapped` lists catalog model IDs
that need a series mapping before Baton can dispatch them.

A fresh reading comes from the provider during the command. A stale reading
retains the last available observation and its timestamp. An unavailable
reading has no current allowance value, and zero means a provider-reported
balance of zero or a fully used window. A definitive login failure, such as a
missing Claude Code login on Linux, makes the allowance unavailable. The
affected routes show `loginRequired: true` and an empty dispatchable model list.
A scoped window applies to the named model or model family. Percentage
windows report the remaining share of their
named allowance. Vibe reports Mistral's monthly allowance for a Vibe chat
plan, including for DeepSeek models served through Vibe. A Vibe API plan
reports `funding: "api"` and an unavailable subscription allowance. Vibe
funding comes from the current chat or API plan. Vibe uses
`credentialSetupRequired` when the selected Mistral credential needs to be
provided or unlocked. Direct DeepSeek API balances use the currency returned
by DeepSeek.

Antigravity CLI routes (harness `antigravity`) list the model slugs printed by
`agy models` for the account signed in under the home of the user running
Baton. A slug that ends in an effort word, such as `gemini-4-neon-xhigh`, lists
that effort. The allowance comes from `agy usage --json` and keeps each quota
bucket ID from agy. A remaining fraction is reported as a percentage. A
remaining amount is reported with `unit: null`, because agy does not state its
unit. A successful quota read reports `funding: "subscription"`, and `plan`
repeats the plan tier that agy reports. When agy states that no account is
signed in, the route shows `loginRequired: true`, and the subscription's
funding is `unknown`. All agy seats share one route. Its catalog and quota reads
use the agy command recorded for the first of those seats by session ID,
or the installed `agy` when no seat records a command. `models --session
SESSION` does not read an agy seat's catalog and reports `unsupportedHarness`.

Install Baton's agy plugin once for each home that runs agy seats:

```sh
agy plugin install RELEASE/libexec/baton2/agy-plugin
```

Its hooks give a working seat the messages that arrive during its turn, and
keep a seat at work until it has sent a completion request. Without the plugin,
a message waits until the turn ends. An agy session that Baton did not start
runs the hooks without effect. `agy plugin list` shows whether it is installed.

`models --session SESSION` reads the recorded session's native catalog in its
workspace. The positional form `baton DATABASE models SESSION` also selects
this inspection.

`observed-usage SESSION` also queries Mistral Vibe subscription usage or OMP account usage through the recorded
harness command. `providerUsage` contains that provider answer beside the
conversation totals.

`observed-usage SESSION` projects the usage the session's own recorded native
conversation states. Only persisted assistant messages that carry an object
usage contribute, and each contributes under its persisted entry identity. The
answer names the session, its harness, its recorded native identity and the
conversation file it read, then `shape` (`message-usage` for a recorded
assistant-message conversation, `unavailable` when the route recorded no such
conversation), the record, observation, duplicate, conflict and unreadable-line
counts, the recorded provider, model and API of each observation, and the token
and cost component sums. A repeated entry identity counts once; a repeat whose
recorded usage or route changed is counted under `conflicts` and keeps its first
record. `absent` names the components the source did not state in every
observation and `invalid` names the components a record stated without a number,
per cost component included; either kind stays out of the sums. The sums are
left out of the answer when any line was unreadable or any identity conflicts,
and an object is left out when the source stated none of its components. The
cost fields are the harness's recorded estimates rather than billed charges, and
a zero component states an observed zero. The read covers the session's current
recorded conversation and writes nothing. It refuses when both conversation
stores carry a file for the session's native identity, and when the selected
file records a different or absent native identity.

```sh
.scratch/bend2/baton2 state.db observed-usage worker1
```

## Native turns

After registering the Player, send a foreground task through stdin:

```sh
printf '%s\n' 'Review the assigned source and report the result.' |
  baton state.db as root turn --session worker1 \
    --command /absolute/path/to/harness --model MODEL --effort high \
    --cwd /absolute/path/to/worktree --file - \
    --output-log /absolute/path/to/turn.jsonl
```

The command generates a turn identity and stores the complete task in the
database. Omitted model, effort, workspace and native identity use the selected
Player's recorded values. `--native ''` explicitly starts a new conversation.
`--file PATH` imports an existing caller-authored UTF-8 file. The Player's
recorded harness selects the adapter. Claude uses stream JSON.
OMP uses `--mode rpc`, retains sessions beside the database and keeps stdin open
for guidance until its terminal event. Its `get_state` response supplies the
native session ID and observed model.
The supervisor keeps the latest completed assistant message in memory. If OMP's
terminal envelope has an empty or missing message list, that completed message
supplies the parent report.
Codex uses `exec --json` and `exec resume SESSION`, with the task on stdin.
Its thread event records the native session. The supervisor retains the
current invocation's latest completed assistant message and terminal event in memory
and produces the parent report from those retained events after process exit.
Earlier successful turns in the same output log do not change the report.
Codex events do not name the observed model; that field stays empty.
Muse uses `exec --json --prompt-file` and resumes with `--session-id`.
Its session envelopes record the native session and observed model, and its
terminal envelope supplies the parent report. `players` includes the native
session ID and last completed turn for inspection.
The harness uses its existing login. A launch wrapper can set the harness's documented home
or config environment before executing its binary. This command runs one foreground
native process, sends the task and drains output while writing input. Claude,
Codex and Muse input closes after the task; OMP input closes at turn completion.
A later turn resumes the recorded
native session. The logical Player and its workspace remain available.

The supervisor retains native frames in the attempt generation registered for
the requested output log, with stderr in a separate per-run file.
The public log keeps the frames that carry a session, actor, turn, message, tool,
error, exit, delivery or validation identifier. At the default level it drops
the cumulative `message_update` and `tool_execution_update` snapshots the
provider resends while a message or a tool call is running, and holds the newest
`tool_execution_update` of each open call and the newest `message_start` and
`message_update` of each message until its `tool_execution_end` or
`message_end` arrives. The coordinator appends complete retained frames to a
per-turn log and writes native stderr to a separate per-run file. `logs` reads
and sets the concise level, `logs-storage` reports registered files, and
`logs-clean` removes eligible completed attempt artifacts. `storage-policy`
reports the configured root classes, `storage-preview SESSION` names one
session's cleanup candidates, and `storage-apply SESSION` runs the locked
apply for that session. `BATON_STORAGE_ROOTS` names each root and class;
`BATON_STORAGE_EXCLUSIVE_ROOTS` names the roots dedicated to cleanup.
[The log policy](../docs/bend2/logging.md) describes the levels and file ownership,
and [the storage policy](../docs/bend2/storage-policy-core.md) describes the
classes, preservation evidence and approved-root contract.
New supervisors use
the selected coordinator executable. Keep existing logs at their recorded paths
when changing the installed coordinator between lanes.
Native result events create pending parent reports. Process-start failures and
exits without a result also create reports. Deliberately repeating a completed
`--id` returns its retained report. A later `turn` generates a new identity and
resumes the recorded native conversation. Inspect the Player and send the next
complete task through stdin:

```sh
baton state.db as root session --session worker1
printf '%s\n' 'Review the retained result and complete the remaining change.' |
  baton state.db as root turn --session worker1 \
    --command /absolute/path/to/harness --file - \
    --output-log /absolute/path/to/next-turn.jsonl
```

`pending` shows reports awaiting native acceptance. Native receivers read
messages from the database. `turn` and `receive` share process ownership for
each logical session; separate sessions can run concurrently.
An overlapping `turn` returns an active-session error. Send a message to queue
input for a session with a registered receiver, or retry the turn after it exits.

The check command builds the coordinator, process and Git test executables, then
runs persistence, recruitment, Git, OS-process and controlled-protocol tests. A controlled
process fixture verifies supervision; a real subscription Player and a native
Conductor acceptance receipt are required for the live-slice result.

## Shared knowledge

Agents record knowledge with a kind, a claim, a source reference and stated limits.
A `message:MESSAGE_ID` reference includes the retained message body. References
can also name source files, commits, runs or other evidence. `knowledge READER`
returns all stored findings, including cited messages, relationships and promotion
history. `knowledge-scope` selects worker, group or universal shared holdings.

```sh
.scratch/bend2/baton2 state.db record finding1 worker1 'Observed claim' message:report1 'Observed limits'
.scratch/bend2/baton2 state.db record-typed correction1 worker1 correction 'Corrected claim' message:report2 'Observed limits'
.scratch/bend2/baton2 state.db relate correction-link worker1 finding:correction1 Supersedes finding:finding1
.scratch/bend2/baton2 state.db promote promotion1 root worker1 root finding1
.scratch/bend2/baton2 state.db knowledge-scope root universal root
```

After reviewing the evidence, the destination scope's owner can explicitly
promote the exact finding from its named source scope. Worker holdings include
authored and explicitly received findings. Group holdings use the Ensemble
owner; universal holdings use the Principal Conductor. Higher promotion names
the session that already carries the finding. The original
author and each promotion's source, destination and promoter remain recorded.
Kinds and relationship names are descriptive strings chosen by the author.
The Orchestra UI shows universal knowledge by default and the relevant graph
after a worker or group selection. The [knowledge API](../docs/bend2/knowledge-context-2026-09-29.md)
describes scoped retrieval and explicit all-data discovery.

## Native Conductor delivery

These controls require current development source; the
[historical 1.0 installation](../docs/bend2/installation.md#install-the-historical-10-archive)
retains its version-specific interface. Dispatch complete task text with the
installed coordinator and project path:

```sh
baton dispatch 'Review the assigned source and report the result.' \
  --project /absolute/path/to/repository \
  --harness codex --model gpt-6-astra --effort high
baton --project /absolute/path/to/repository as operator inbox --pretty
```

`dispatch` stores the complete input and setup outcome in the database. It resolves
the configured route and preserves an existing selected assignment and conversation.
`--stdin` reads complete text from stdin; `--file PATH` imports an existing UTF-8
file. Use `--to SESSION` to select a registered conversation. The internal operation
identities and current handling state are resolved by Baton. In an actor context,
`task-input-read --current` inspects the actor's latest dispatch input and outcome.
Scratchpads contain deliberately authored working notes. Baton does not generate
task-source files.

A dispatch by the operator returns `wait`, an argv that runs
`libexec/baton2/root-notice.mjs` with `--after-message` set to the dispatched
task. The command blocks until a message for the operator is committed after that
task, prints the complete messages and the next position as one JSON notice and
exits. A script runs it again with `--after THROUGH` for the following messages.
The command needs Node 22 or later.

`baton seats --root SEAT_HOME` prints, as one JSON array, the status rows of
every seat database under SEAT_HOME, each with its `database`. A seat home is a
directory of checkouts. Each checkout's database is found the way dispatch finds
it, through the git common directory's `baton2/database` pointer. `--database
PATH` adds one database and `--table` prints one line per seat: database, seat,
state, blocked cause, newest message to the operator and since when operator
input waits unread. Status rows carry `state` (ended, asks-to-end, blocked,
working or waiting), `operatorLatest`, `operatorWaitingSince` and
`inputWaitingSince` (the oldest unread input of any sender); message rows carry
`committedAt`. The seat list shows `ended` when the current attempt has a
retained exit status and its execution row still says `running`. Once the
execution row records the exit, the seat list shows the assignment state,
including open blocked reports and completion requests.
`baton seats retire --database DATABASE` records explicit stops for the
database's open seats and waits for its owner to exit. The database and
transcripts remain at their recorded paths.
After a seat runs `blocked --text WHAT_IT_NEEDS`, its row has
state `blocked`, `blockedCause` `blocked-report` and the message in
`blockedReport`, and the end of its turn queues no continuation, until its
coordinator sends it new input or it sends a completion request. A dispatch to
a seat whose native attempt runs returns `taken`: `after-next-tool-call` for
Claude Code, which reads owed input after each tool call of its current turn,
and `next-turn-boundary` for the other harnesses.

The wait command takes several `--database` values or `--root SEAT_HOME` and
then returns the seat events of all of them as one JSON notice:

| Event | When |
|---|---|
| `message` | a message for the operator, of any kind and length |
| `blocked` | a seat's blocked cause becomes nonempty or changes |
| `native-ended` | a seat's native attempt stops running |
| `operator-input-untaken` | operator input stays unread for `--untaken-seconds` |
| `completion-unconfirmed` | a completion request stays unconfirmed for `--unconfirmed-seconds` |
| `silent` | a working seat's native writes no output for `--silent-seconds` |

The three periods default to 900 seconds, the silence period of Baton's own
silent-native report, so both report a stalled seat at the same age.
`--follow` keeps the command running and writes one JSON line per event.
`--cursor FILE` keeps the position, the seat facts last seen and the events not
yet delivered. `--notify JSON_ARGV` runs that command once per event with the
event as JSON on stdin; an event leaves the cursor only when the command exits
0, so each event is delivered at least once. With `--notify`, the `--follow`
line of a delivered event carries only `type` (`baton-seat-event-delivered`),
`at`, `database`, `event` and `key`, so the follower's log holds no second
copy of what the command stored. With `--root`, each interval
evaluation (at most 60 seconds apart) reads the seat home again; a seat
database found then is followed from its first message, and its first
evaluation reports each `blocked` cause and `native-ended` attempt that the
database already has. A commit notice from a database evaluates that database.
An interval evaluation runs `status` only on a database whose file or WAL file
changed since its last evaluation, or whose untaken, unconfirmed or silent
event is due; a working seat with no output yet or with a reported silence is
evaluated at every interval.

Project settings may name the notify command:
`"notify": {"argv": ["/path/to/notifier"], "untakenSeconds": 900}`, with the
optional `silentSeconds`, `untakenSeconds` and `unconfirmedSeconds`. A dispatch
by the operator then starts one follower for the project database when none
runs and returns it as `notify` (`status` started or running, `pid`, `log` and
`cursor`, which sit beside the database).

`receiver SESSION HARNESS_COMMAND OUTPUT_LOG [CWD]` generates the endpoint for an
existing Codex, OMP, Muse or Claude Code session and preserves its saved native ID. It resolves
executable and log paths and selects the recorded model, effort and workspace; the
optional `CWD` records the working directory the session's turns run in. A session
that records no model or no working directory is refused, because that endpoint
would start no turn.
The configured model Git registry applies to each launched session through the
installed Node helper; see [series Git identities](../docs/bend2/git-series-identities.md).

Each of these commands resolves the session's recorded model through the helper's
`check` verb before it stores an endpoint or launches a turn. A registry that
does not map that model key refuses with exit status 2 and leaves the stored
endpoint and pending input unchanged.

Independent `dispatch` calls can run concurrently. Inspect inbox, turns and logs
for completion. The explicit `dispatch-file ID SENDER RECIPIENT KIND PATH` and
`dispatch-turn PLAYER TURN_ID HARNESS_COMMAND OUTPUT_LOG PATH` forms remain
available to integrations that supply existing UTF-8 files. `dispatch-file`
commits an authorized message and launches delivery with regular output files;
its result names the launched PID. `dispatch-turn` launches a recruited Muse or
Claude Player with its recorded assignment. Use named `turn --file -` for a
foreground direct task supplied through stdin.

The command is `receive SESSION HARNESS_COMMAND MODEL EFFORT CWD OUTPUT_LOG
MESSAGE_ID`. Empty model, effort and working-directory arguments use the
session's recorded values. The native executable and output-log path are
required. A committed message invokes the registered endpoint with its ID
appended. An empty final argument explicitly replays pending input.

The receiver reads pending messages and supervises the native turn. When that
session already has a native turn, delivery returns `queued`; the active
supervisor checks for incoming messages after releasing session ownership.
Reports remain pending until recipient handling is recorded. Native events are
written to the attempt generation registered for `OUTPUT_LOG`, and report writers retain receiver output at
`DATABASE.root.log`. A failed native turn leaves its messages pending.

When the Bend receive observer exits while its retained process owner and
native process survive, the owner keeps the session lock, native stdin, and
exit status, and starts a replacement observer with the recorded recovery
command. The replacement attaches to the existing attempt directory, reads
its output from the beginning under the original report ID and inbox cutoff,
and a contending receive answers `queued`. The
[detailed recovery description](../docs/bend2/receive-recovery-2026-09-28.md#attempt-ownership)
records this observer-loss boundary.

When a resumed attempt exits without a terminal event and its stderr records
a refused conversation, receive stores a recovery input with the workspace
Git status, clears the refused native identity, and records a parent notice.
The next receive reads the pending task with that recovery input and starts
a fresh attempt; native initialization records the fresh identity.

If the retained process owner exits while the native process survives, the
receive observer keeps its session guard and reads the original output. If both
supervisors exit, a receive retry attaches to the recorded live attempt before
launching a native process. A direct turn refuses an unreleased recorded
retained attempt.
Completion records an unknown native wait status when the retained owner cannot
supply it. Pending input continues after the original attempt completes.
An adopted attempt with an unknown wait, no terminal result and no observation
error retains interruption reports, releases its custody and retries all
unread input using the recorded native identity. When that identity is
accepted, Receive retains the original failure status after the continuation
completes. The existing refused-conversation recovery applies if the harness
rejects the identity.
Live native input and stop control require an available keeper socket. The earlier
[observer-loss measurement](../docs/bend2/receive-recovery-2026-09-28.md#recovery-boundary)
retains its recorded scope.

`succeed SESSION PREDECESSOR` records SESSION as the successor of a conductor that
is over (explicitly stopped, or its completion was confirmed). The predecessor's
children keep their recorded parent, assignments and requests, and the successor
holds the coordinator authority for them. Each unresolved input of the predecessor
is forwarded to the successor as a `forwarded-input` message that carries the
complete original text; original messages and read states stay as recorded. A stop
or a completion confirmation of a session with live children, or with unresolved
input from its children, reports them to its current coordinator. The
[agent command guide](../docs/bend2/agent-commands.md#conductor-succession-and-ended-conductors-1257)
describes the coordinator derivation.

`recover-observer SESSION OBSERVER_PID` replaces the selected receive observer.
The operator supplies the PID of that receive process. On Linux, a keeper that
supports live transfer connects the replacement observer and hands over the
session lock while the native process is running. The command sends TERM and
CONT to the selected observer and waits for its exit. Recovery restores the
recorded observation checkpoint and continues reading the same output spool.
After native exit, recovery retains the original report and inbox cutoff and
continues pending input in the recorded conversation. An orphan attempt is
adopted under its existing session lock.
Explicit stops remain in effect. The retained native process, manifest, output,
messages and receipts remain recorded. Older keepers use ordinary attachment
after observer exit. If another recovery process attaches first, the command
reports that the attempt has an observer.

Recovery after loss of all coordinator and harness processes is described in
the [process-loss record](../docs/bend2/host-restart-2026-09-28.md); that run
kills processes while the host, its filesystem, and its storage keep running.
Host reboot and power-loss durability remain unvalidated.

For OMP, register harness `omp` and use its executable, model and effort in the
same endpoint. Each harness uses its existing login; a launch wrapper can set
its documented configuration environment. Native initialization records the
session ID. Subsequent turns resume that ID. `receiver` preserves that identity
when configuring an existing Conductor's endpoint.
Codex retains conversations in its configured storage. Native OMP receive uses
`DATABASE.root-sessions` for parentless sessions and `DATABASE.session-HEX_ID`
for sessions with a parent. The Node OMP adapter uses `DATABASE.root-sessions`
for logical ID `root` and `DATABASE.session-HEX_ID` for other IDs. Each directory
stores conversations by their native identity; the path does not assign a role.

For Muse, register harness `muse` and use its executable, model and effort in the
same endpoint. Muse reads its task from `exec --json --prompt-file`, so a Muse
receive attempt writes the composed pending input at `ATTEMPT.prompt.txt` beside
the attempt directory and passes that path to the adapter, adding
`--session-id` for the session's recorded conversation. The attempt closes the
child's input immediately and reads the child's `--json` stream. A Muse
Conductor with no recorded conversation starts one and records its identity from
the session envelope; later messages resume it. The principal `start` command
accepts `muse` as well as `codex` and `omp`.

For Claude Code, register harness `claude-code` and use its executable, model and
effort in the same endpoint. Claude reads one user frame from its input, so a
Claude receive attempt writes the composed pending input as that frame, adds
`--resume` for the session's recorded conversation and closes the child's input.
An interactive Claude Code Conductor keeps the channel attachment described
below; a Claude Player's endpoint is the native receive operation, and the
principal `start` command accepts `claude-code` as well as `codex`, `omp` and
`muse`.

Retained OMP children send native input, selection, confirmation and editor
questions to their registered parent. The question describes the response shape.
Use `baton native-reply --text '{"value":"answer"}'` to answer the unique pending
question through its existing keeper. `--to PLAYER` selects a child when several
questions are pending, and `--file PATH` imports an existing JSON response.
`stdin-written` records transport completion; subsequent native output records
progress. See [native interaction semantics and limits](../docs/bend2/native-interactions.md).

Use `baton stop --session PLAYER --reason TEXT` to end a retained OMP, Codex,
Muse, Claude Code, DSH or Antigravity session. The command records a terminal
stop, prevents further queued execution and submits
TERM to its current native process group. `baton force-stop --session PLAYER` explicitly
submits KILL to the same still-owned attempt. Baton generates or selects the
recorded stop identity. `session`, `inbox` and `pending`
retain the work, messages, receipts and stop state. The stop answer distinguishes
signal submission from actual exit; the observer reports completion to the
parent. Active direct `turn` execution without a retained keeper directory
returns an unsupported-stop refusal.
See [session stop behavior](../docs/bend2/native-interactions.md#terminal-session-stop).

`codex-conductor.mjs` and `omp-conductor.mjs` provide the Node adapters.
The former `*-root.mjs` paths forward to the canonical scripts for existing
endpoints. Native `receive` supplies the session ownership and
queued delivery described here.
`--attach` registers the native receiver and continues pending input in the
selected conversation. Stored `--message` callbacks register the same receiver.
`--once` invokes the same retained receiver with the recorded route and pending
input. It preserves the registered endpoint and returns the final assistant text.

### Contributor receive validation

The following Python driver is a developer qualification tool. It builds and
measures isolated native sessions:

`python3 bend2/scripts/accept-native-receive.py --config routes.json --output .scratch/native-review`
starts a Codex Conductor and two OMP source reviewers in an isolated clone. The route
file supplies each harness's executable, model and effort. The driver builds
the selected committed revision in the clone; `BEND` can select an installed
compiler. It verifies retained report text, acknowledgment, native session reuse
and unchanged source checkouts.
It retains the database, native logs, process records and source and binary hashes
under the output directory. The command starts real model sessions.

## Claude Code Conductor channel adapter

A Claude Code Conductor uses an interactive session with a Channels MCP configuration.
For example, save this as `conductor-mcp.json`, replacing `/repo` with absolute paths:

```json
{"mcpServers":{"baton-conductor":{"command":"node","args":["/repo/bend2/scripts/mcp-conductor.mjs","/repo/state.db","/repo/.scratch/bend2/baton2","--session","root"]}}}
```

```sh
claude --mcp-config conductor-mcp.json --dangerously-load-development-channels server:baton-conductor
```

Accept the local development-channel prompt. To recover a Conductor, use the same
command with `--resume NATIVE_SESSION` and the same database and harness
configuration. Claude resumes its conversation and the channel delivers pending
reports. Once initialized, the server attaches a local socket endpoint and
delivers pending messages after the client's discovery handshake.
Subsequent report writers notify that endpoint;
the server reads the committed message and emits a Claude channel notification.
The server stays attached to the Claude process. Its socket is created beside
the database and closes with the server.

Use `baton2_input` to inspect a stored message and its existing receipts.
History inspection leaves a pending wake available to its recipient. A Claude
channel that receives a notification records its read through `baton2_delivery`.
When the same Claude conversation reconnects, the current registered channel
can receive and acknowledge the pending message.

Within its recorded native context, the Conductor reads complete reports with
`baton inbox`; Baton records each complete read internally and `baton read
MESSAGE_ID` records an explicit selected-message read. `baton guide --to PLAYER --text TEXT`
sends guidance. After reviewing a Player's current completion request, the
Conductor records its decision with `baton completion-confirmed --to PLAYER`.
It can inspect Git state with `worktree`, read a declared remote's advertised
branch with `remote-tip`, and land and publish reviewed work with `land`,
`land-checked` and `push`. Report receipts retain input handling; completion
decisions retain the coordinator's task review.

### Root on another host

An operator for multiple seat worktrees can attach one Claude Code channel to
the seat home. See [Live operator seat events](../docs/bend2/operator-live-events.md).

The conductor server runs on the host that holds the orchestra database. Its
delivery socket is created beside that database, and report writers on that
host connect to it. A Claude Code session on another machine reaches the
server through an SSH stdio stream: the MCP server command is `ssh`, and the
remote command starts `mcp-conductor.mjs` on the database host.

`bend2/scripts/root-channel-config.mjs` prints the configuration. Run it on the
database host. It resolves the database, the coordinator executable and
`mcp-conductor.mjs` to absolute paths and refuses a path that does not exist:

```sh
node bend2/scripts/root-channel-config.mjs /data/orchestra.db /opt/baton/bin/baton --session operator --resume ROOT_SESSION --ssh homelab --name baton-homelab
```

It writes the server entry to stdout and the launch command to stderr:

```json
{"mcpServers":{"baton-homelab":{"command":"ssh","args":["-T","homelab","'exec' 'node' '/opt/baton/bend2/scripts/mcp-conductor.mjs' '/data/orchestra.db' '/opt/baton/bin/baton' '--session' 'operator'"]}}}
```

```sh
claude --resume ROOT_SESSION --mcp-config FILE --dangerously-load-development-channels server:baton-homelab
```

Save the entry as `FILE` on the machine that runs Claude Code. `ssh homelab`
must log in without a prompt. `--node PATH` selects the Node executable on the
database host. Each orchestra database has its own server entry and its own
server name. `--dangerously-load-development-channels` takes several values;
pass one `server:NAME` value for each orchestra.

`--resume ROOT_SESSION` also passes `--native-session ROOT_SESSION` to the
remote conductor. During initialization it attaches that Claude conversation
and preserves pending messages and the operator role. The SSH process on the
database host cannot discover the local Claude session ID from its process
arguments. Supply `--resume` when generating an SSH entry for an existing root.

The root attaches as the `operator` session. The operator keeps its operator
role, so reports and questions from parentless Conductors select it as their
recipient. The channel retains pending input for automatic delivery and read
tracking. Attachment must preserve unread input and the native conversation.

### Root input through a native background job

`bend2/scripts/root-notice.mjs` subscribes to the database owner's committed
change stream and writes complete root messages to stdout. It exits after
writing a batch. A native harness background job delivers that completion
to its running conversation. Run the subscriber on the database host with
`--database PATH --coordinator EXECUTABLE --session ROOT --native NATIVE_ID`.
The default includes retained unread input; `--new` selects messages committed
after the subscription command starts; `--after SEQ` selects messages whose
sequence number is greater than `SEQ`, read or unread. `--from SENDER`, which
may be repeated, limits any of these selections to the named senders.

`root-notice-ssh.mjs --ssh HOST --script REMOTE_SCRIPT` runs the subscriber
through SSH and passes the other arguments to it. `--node REMOTE_NODE` selects
the remote Node executable. `--as-user USER` runs the remote subscriber through
`sudo -n -u USER --`. The SSH login must already have that noninteractive
sudo permission. For the Mac root connecting to the homelab, use
`--ssh atari-homelab-lan --as-user batonci`. `--ssh-option VALUE`, which may be
repeated, is passed to `ssh` as `-o VALUE`. A subscription that waits for hours
passes `--ssh-option ServerAliveInterval=30 --ssh-option ServerAliveCountMax=3`:
when the connection drops, `ssh` exits with status 255, the job ends, and the
harness reports the completion to the conversation, which starts the
subscription again.
The scripts require Node 22 or later and use its
standard library. The native harness must run this command as a background job
that delivers completion output to its owning conversation.

`--index` emits one notification containing metadata and retained byte counts
for every message in the committed snapshot. The recipient reads complete
bodies through `baton read MESSAGE_ID` or `baton DATABASE inbox ROOT` before
acting. The message bodies remain stored in full.

Independent native roots can subscribe to the same recipient. The subscriber
preserves the recorded harness, conversation and endpoint. It appends a
`root-notice-written` event to the existing `.root.log` after writing stdout.
Messages remain unread until their recipient records a complete read. A
subscription failure exits with its actual cause and leaves that input
available for the next subscription. Repeated notices after interruption are
permitted. Each notification includes re-arm guidance. After reading and
handling a batch, start the same background command with `--new` omitted.
Pending replay includes messages committed while that batch was handled. One
job completion covers all messages selected by that snapshot.

Two roots that share one recipient each keep their own position. Every notice
carries `through`, the highest sequence number in its batch. A root started
with `--new` or `--after` starts its next subscription with `--after THROUGH`.
That selection reads sequence numbers only, so a read recorded by one root
leaves the message selected for the other, and a root receives each message
once. `--from` lets each root subscribe to the senders it directs.

The JavaScript resident `impl/scripts/mcp-web.mjs` has been removed. A Claude
Code configuration that still names it starts no server and receives no
Baton notifications. Replace that entry with the conductor entry above.

### Unattached root error

A root is a parentless session with the operator role, or one whose endpoint
runs `mcp-conductor.mjs`. A Claude Code root with owed input is unattached when
its endpoint is not a conductor `--deliver` endpoint or when a connection to
its delivery socket fails. Baton connects from the database directory and
closes the connection after checking it. A Codex root with a native
conversation and a recorded managed receiver is checked by connecting a Codex
app-server proxy through the receiver's recorded environment. An empty
endpoint cannot establish a route to a conversation on another host. Baton
checks recognized root notification routes for other harnesses. A generic
argv endpoint produces an unattached-root error.

`status`, `session` and `orchestra` print one line on stderr for each
unattached root:

```text
Baton error: root session operator has 7136 owed inputs and no attached channel: no channel endpoint is registered. Attach a Claude Code channel with bend2/scripts/mcp-conductor.mjs as described in bend2/README.md, section "Root on another host".
```

A message, report, question, completion request or knowledge notice addressed to
a root is committed before notification. Its answer retains the committed row
and adds `committed: true`. The separate `noticeDelivery` object has four fields:

- `status`: `notified` when notification succeeds, or `undelivered` when it fails.
- `code`: zero on success, or the notification error code.
- `cause`: the notification failure reason, or an empty string on success.
- `detail`: "The message is committed. The root reads it from its inbox."

A knowledge record whose notice fails for another recipient returns the same
notice shape. Its `detail` says: "The finding is committed. Its notice remains
in the recipient's inbox." Channel diagnostics and attachment instructions are
appended to the database's `.root.log`. Recovery retains completed native work
when the root notification channel is unavailable.

An input that Baton cannot route to a non-Codex session is reported to that
session's coordinator. The report names the input, delivery cause, owed input
count and endpoint repair command. Repeated delivery of the oldest unread
input keeps the same report; reading that input lets a later failed delivery
produce a new report.

## Account credential references

Automatic account ordering selects records for the seat's model provider. Codex
uses OpenAI account records, and Claude Code uses Anthropic account records.
OMP uses the provider prefix of its recorded model. Current account attribution
uses that provider as well. An explicit current binding is retained while its
provider is unrecorded.

Account writes and usage reads use the credential forms defined in
`src/coordinator/credential-reference.bend`:

| Form | Use |
|---|---|
| absolute store directory | Subscription accounts and OMP API-key accounts; OMP usage reads select the model provider's credential from this directory. |
| `omp-models:BLOCK` | Usage reads resolve the block's `apiKey` in the default OMP `models.yml`. |
| `omp-auth:PROVIDER` | Usage reads resolve the provider's enabled credential in the default OMP `agent.db`. |
| `claude-oauth:PATH` | Usage reads resolve the Claude OAuth credential file; an empty path selects the default file. |
| `file:PATH` | Claude API-key accounts and usage reads resolve the credential file. |
| `keychain:SERVICE/ACCOUNT` | Claude API-key accounts resolve the named keychain entry. |
| `codex-home:PATH` | Codex usage reads select the native credential directory; an empty path uses the recorded environment. |

OMP retains the same store-directory reference for native launches and usage
reads. Kimi and z.ai reads use their provider block in that store's `models.yml`.
DeepSeek reads use its enabled provider credential in that store's `agent.db`.
A refused account write names the row and its accepted forms. Provider reads
retain their response and reset times. An unreadable read records its reason
and the unknown provider-window state.

## OMP Associate Conductors and Players

A recruited OMP Player assigned as an Associate Conductor can receive reports
from its own Players. The examples use `lead` for that session and `root` for
the Principal Conductor. Join the Associate Conductor to the shared checkout, then connect its
native receiver:

```sh
baton2 /repo/state.db join lead root omp deepseek/deepseek-flash low SHARED_CHECKOUT
baton2 /repo/state.db role lead associate-conductor
baton2 /repo/state.db receiver lead /path/to/omp /repo/lead-native.jsonl
```

A Kimi K3 Associate Conductor uses `omp kimi-code/k3 high` for the harness, model and effort
arguments. OMP supplies the configured `kimi-code` provider credentials. The
same receiver endpoint selects the Associate Conductor's registered route.

`receiver` selects the Associate Conductor's recorded model, effort and workspace.
It preserves the Associate Conductor's native identity, parent, branch and base.
Messages addressed to the Associate Conductor invoke its endpoint; subsequent invocations
resume its native session. Each finished Associate Conductor turn submits its result through
the coordinator, which delivers the report to the Associate Conductor's parent. A failed native
turn also reports its failure and leaves unread input available.

Send complete task text with `baton dispatch 'Review the source.' --to lead`. The Associate Conductor
joins children by passing `lead` as their parent, coordinates their edits and
reviews their completed changes in the shared checkout. It integrates separate
worktree contributions into the intended target and publishes completed work.

Use the same receiver path for OMP children. After recruitment, register each
child's endpoint once and send its initial task:

```sh
baton2 /repo/state.db join worker1 lead omp deepseek/deepseek-flash low SHARED_CHECKOUT
baton2 /repo/state.db receiver worker1 /path/to/omp /repo/worker1-native.jsonl
baton /repo/state.db dispatch 'Review the assigned source.' --to worker1
```

For a correction, dispatch complete text to the same Player with `--to SESSION`. Receive resumes its stored native conversation, uses
its recorded route and workspace, and appends to its native log. A receiver that
finds an active turn returns `queued`; newly pending work starts after native exit.
The native recipient turn records complete input handling and reports its result
to the Associate Conductor; the recorded native reads settle the owned inputs.

`dispatch` returns the stored input and its setup or delivery outcome. End the
parent turn so incoming reports can resume it. The
[Associate Conductor instructions](trial/associate-conductor-instructions.md) give
the launch examples. The coordinator serializes native turns for each session.
Muse children use the same dispatch surface, which resolves their recorded
assignment and native identity:

```sh
baton /repo/state.db dispatch 'Implement the assigned change.' --to muse-player
```

Retained receive supports OMP and Codex within its documented
[recovery boundary](../docs/bend2/receive-recovery-2026-09-28.md#recovery-boundary).
OMP Associate Conductors and Players using receive retain conversations in
`DATABASE.session-HEX_ID`, with the session ID encoded as lowercase UTF-8 hex.
This preserves conversation storage used by the earlier OMP adapter.

### Contributor hierarchy validation

These Python drivers build or measure isolated hierarchies for developer
qualification. They retain their selected source and route evidence:

`python3 bend2/scripts/accept-hierarchy.py --config routes.json --output .scratch/hierarchy-run`
exercises the earlier Conductor adapters with a Codex Conductor, an OMP Associate Conductor and two OMP
Players in a scratch clone.
The route file uses the `codex` and `omp` executable/model/effort entries described
below. Build the coordinator first; `--coordinator` selects another executable.
The run retains native events, process records, SQLite messages, guidance receipts
and both levels of checked landings in its output directory.

`python3 bend2/scripts/accept-kimi-hierarchy.py --config routes.json --tasks tasks.json --output .scratch/kimi-hierarchy`
builds the selected source in a scratch clone and runs a subscription Codex Conductor,
a Kimi OMP Associate Conductor, and concurrent DeepSeek and Muse Players. The route file has
`codex`, `lead`, `omp` and `muse` entries. The task file assigns each Player its
source files and selected Python checks, and supplies the mid-task guidance.
The command's `--help` describes both files. Native process overlap, steering,
session reuse, report contents and both checked landing levels are verified.

## Source layout

Application logic belongs in imported Bend2 modules under `src/`. Small C
bindings supply host primitives. Tests have separate entry points and exercise
the native executable.

The existing JSON and replay programs are earlier experiments. Their optional
runner, `node bend2/scripts/run-checks.mjs`, compares interpreted and native
output with their `.expected.txt` fixtures. It can install Bend locally if
absent. Those programs carry no law annotations and no dependence on the
coordinator entry.

## Contributor real-route validation

This developer driver exercises its selected workflow with logged-in native
harnesses. Its result covers that finite workflow; full-working-day use remains
unqualified:

```sh
python3 bend2/scripts/accept-root-day.py --config routes.json --output .scratch/root-day-run
```

`--output` names a new directory. The script builds the current coordinator with
`build-native.sh`; `BEND` selects the installed compiler. `--coordinator /path/to/baton2`
uses an existing executable when investigating a run. The route file gives each
native executable or launch wrapper an absolute path:

```json
{
  "omp": {"executable": "/path/to/omp", "model": "deepseek/deepseek-flash", "effort": "low"},
  "codex": {"executable": "/path/to/codex", "model": "gpt-6-astra", "effort": "low"},
  "claude-code": {"executable": "/path/to/claude", "model": "claude-opus-4-6", "effort": "low"},
  "muse": {"executable": "/path/to/muse", "model": "muse-spark-1.3-contributor", "effort": "low"}
}
```

The sequence starts real Players on all four routes, interrupts and resumes their
native sessions, guides a running OMP Player, triggers native Codex, OMP and Muse Conductors
from Player reports, delivers a Claude channel notification, and recovers all
three Conductors. The Git stage lands reviewed Player commits, exercises a moving
target and conflict resolution, and pushes to a scratch bare remote whose ref
is read with `git ls-remote`.

The Claude stage starts a real interactive terminal and accepts the local
workspace and development-channel prompts. Its transcript and debug log remain
in the output directory. Configure the harness login and complete its initial
onboarding before starting the run. Launch wrappers can keep native session and
configuration writes in an operator-selected directory.

The script kills only processes started for its recovery cases. It does not
reboot the host. Databases, native logs, Git worktrees and per-stage evidence
remain available after the run. `result.json` records the completed selection.
A failure exits with its cause and retains the evidence; `--stage workers`,
`guidance`, `native-roots`, `claude-channel` or `git` runs that stage in a new
output directory during diagnosis. A full acceptance result requires the whole
sequence.

## Repository workflow

Start the Principal through the native controls above. Supply the repository,
integration branch, mutable state directory, native executable paths, check
program and complete task text in its assignment. The
[Principal Conductor instructions](trial/principal-conductor-instructions.md)
and [Associate Conductor instructions](trial/associate-conductor-instructions.md)
describe shared source work, detached task delivery, review, publication and
retirement of completed task branches.

Use the shipped `check-unittest.sh` for selected Python tests.
`check-native.sh` runs native fixtures and the current Node context/UI suites.
Each assignment names its selected test paths,
separated by spaces in one argument to `land-checked`. Test dependencies must
resolve in the Player and both checked trees. Python checks under `bend2/test/`
need an installed compiler selected through an absolute `BEND` path. An
unjudged check blocks landing under the documented comparison rules.

Landing advances a checked-out target through its holding worktree. Overlapping
uncommitted changes return a refusal with the affected worktree. The Associate
Conductor coordinates shared source edits and integrates completed Player
contributions into the intended target. The Principal publishes that target
through `push` and reports the resulting behavior and remaining work. After an
owned turn finishes, move the same Player to the shared checkout with `receiver`
and retire its clean inactive temporary worktree and integrated task branch.
Retain unfinished source, databases, native stores and pending input.

The earlier `bend2/scripts/trial-start.sh` launcher remains in source for
historical trial reproduction. Its source-specific measurements are recorded
in the [September trial report](../docs/bend2/trial-omp-report-2026-09-27.md).
