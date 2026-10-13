# Attempt observation envelope (issue #712)

Public passive observation of one retained attempt. The observer opens the
database read-only, holds the database descriptor and attempt directory
descriptors, probes kernel birth, admission, manifest, lifecycle, owner and
status facts, revalidates the full recorded row, and projects one JSON
envelope per selected session and attempt. Recorded phase and status are
never overwritten; task completion stays with the recorded task facts.

## Reads and visibility scope

Only the `attempt-custody-scope` forms take a reader/subject scope. The
reader must be a registered session, and the subject must equal the
reader or record the reader as its direct parent. A detail actor must
sit inside the subject subtree. Admission is decided inside the same
read-only connection that runs the physical producer: the snapshot
selection embeds the admission predicate, so a denied scope captures no
rows and runs no probes, and the view projection rechecks admission,
membership and exact admitted-set equality in-connection before
disclosing anything. A denied or changed scope fails the command
nonzero with empty stdout and a `scope_admission_denied` refusal on
stderr; no captured bodies or observations leak. The supported scoped
entrypoints are:

- `baton2 DATABASE attempt-custody-scope READER SUBJECT` returns the
  collection view: the subject plus all transitive descendants sorted by
  session id, each with input metadata only.
- `baton2 DATABASE attempt-custody-scope READER SUBJECT ACTOR` returns
  the detail view: exactly the actor, with complete input bodies and
  receipts.

These unscoped named reads carry the same envelope but take no
reader/subject admission:

- `baton2 DATABASE attempt-custody SESSION [--pretty]` prints the
  envelope directly with complete input bodies and receipts.
- `baton2 DATABASE session SESSION` and `baton2 DATABASE player SESSION`
  carry `execution.observation` with the same envelope and complete
  input bodies.

Both view forms return one `baton.attempt-observation-view.v1` object
with `reader`, `subject`, `mode` (`collection` or `detail`) and
`players`. Each player carries `id`, `parent`, `harness`, `model`,
`effort`, `native`, `execution`, `taskCompletion` and `input`.
`execution` holds the original `id`, `mode`, `directory`, `phase`,
`status` and the complete unpruned `observation` envelope, or null when
the session records no execution; a missing execution keeps the player
with its task and input facts. `taskCompletion` is the canonical
task-state object. `input` holds `pending` (the owed-message count under
the existing pending-input predicate) and `messages` ordered by
sequence: `id`, `sender`, `recipient`, `kind`, `receipt` and boolean
`pending` in collection, plus the exact complete `body` in detail. The
same body rule applies inside `execution.observation.recordedExecution.
inputs`: metadata in collection, complete bodies in detail. The
per-message `pending` boolean and the `pending` count share one owed
predicate: unacknowledged and, for execution-input kinds, not stopped.
Admission, membership and exact admitted-set equality are rechecked in
the projection after the probe and before disclosure; scope loss fails
the command nonzero instead of leaking a stale view. A captured row the
projection no longer covers fails shut rather than appending a second
document.

`players`, `orchestra` and `status` (and their `--pretty` forms) are
unscoped collection reads, not scoped collection APIs: they select
visibility-admitted rows (named scope, operator exclusion) and attach the
same envelope per displayed actor, but they do not take a reader/subject
scope. Their projections carry input metadata entries (`seq`, `id`,
`sender`, `recipient`, `kind`, `receiptState`, `bodyBytes`,
`deliveryRead`, input state); complete bodies and receipts appear only in
the selected complete reads. Snapshot reads, selected-work reads and SSE
player updates all consume the view contract: change notices carry
cursors only, and the reader re-reads through the observed path above.
The UI performs no independent PID or status-file sampling.

`baton2 DATABASE recover-stuck SESSION OBSERVER_PID` adopts a retained
attempt whose keeper cannot finish it. The observer pid must be a live
process distinct from the native and the caller; adoption retires it.
When the keeper is gone and the native is an observably ended,
birth-verified zombie with no terminal record, adoption records the
`unknown-ending` marker and keeps every owed input. When the keeper
still serves, the owner reaps only the keeper's own recorded child
under the retained birth triple (`BI_REAP`, new owner-protocol op served
by new owners; old owners answer `EINVAL`) and persists the genuine
waitpid status, and adoption continues through normal observer
recovery with no marker. A running native, a settled attempt, a foreign
birth, a missing job, or no retained attempt all refuse nonzero with the
attempt retained. Nothing is invented and no lock is unlinked.

## Entrypoints

- `bend2/src/coordinator/main.bend`: `read_command` routes all public reads;
  `execute` routes `AttemptCustody` through `AttemptCustody.read`.
- `bend2/src/coordinator/control.bend`: `read_observed` runs the single
  bound effect; `status_pretty` and `pretty` reuse it.
- `bend2/src/coordinator/attempt-custody.bend`: `selection`,
  `selection_meta`, `scope`, `read_command` and `read` build the
  sixteen-column snapshot selection and the projection. Named Session and
  PlayerRead selections narrow by session; Players excludes operators;
  Orchestra and Status select displayed rows. `read_view` resolves the
  subject transitive subtree to a quoted id set under the same admission
  predicate, observes it through the one producer (metadata for
  collection, complete bodies for the single detail actor), then the
  projection rechecks admission, membership and exact admitted-set
  equality in-connection; denial calls the producer-owned
  `scope_admission_denied` SQL function, which fails the statement.
- `bend2/src/coordinator/commands.bend`: `execution_object` attaches
  `observation` beside the stored execution fields; `sql_observed` serves
  the observed Session, PlayerRead, Players, Orchestra and Status shapes.
  The `--pretty` parser covers `attempt-custody SESSION --pretty` with the
  same envelope.
- `bend2/src/host/instance.bend`: `Instance.observe` declares the effect.
- `bend2/src/host/custody-read.c` (included by `process-spawn.c`): the `bo_*`
  probe, final validation and envelope projection.
- `receive ... recover-stuck SESSION OBSERVER_PID`
  (`bend2/src/coordinator/receive.bend` `recover_stuck`, host
  `baton_observer_stuck` in `process-spawn.c`): the stuck-attempt recovery
  entrypoint. Saved invocation facts (database, session, current execution
  id, harness/model/effort, native, configured endpoint, workspace, stop)
  are compared against the current row before any host effect; the keeper
  path compares its retained birth triple with the spawn-held birth and
  reaps only its own recorded child (`BI_REAP`, genuine wait retained in
  keeper memory before status persistence). Keeper-gone adoption acquires
  the session guard first, rechecks admission/birth/terminal absence, then
  writes the unknown-ending marker and adopts. Public output is the
  ordinary observation/settlement result through `IO.try`, not a dedicated
  recovery-success JSON object: an admitted exit, the saved phase, or an
  unknown-ending marker proves neither same-native continuation, input
  ACK, upstream handling nor task completion; those need the actual public
  gates (input consumption, parent read/receipt, matching
  completion-request/confirmation).

## Envelope `baton.attempt-observation.v1`

64-bit identities (database device/inode, directory device/inode, admission
checksum and guard inodes, digests, birth stamps, owner token/epoch, job
attempt/generation, spool bytes) are decimal strings. Raw wait, exit code
and signal are JSON numbers. Every comparison is `matched`, `mismatched`
or `unavailable`; unavailable values are null.

- `recordedExecution`: the stored row (`session`, `nativeConversation`,
  `attempt`, `mode`, `directory`, `phase`, `status`, `taskCompletion`,
  `sessionState`, `inputs`). A named read with no rows emits empty output
  and the CLI reports no match (the base behavior); a tuple that arrives
  after the snapshot is captured is reported separately with a null
  record and a snapshot error, never with a guess.
- `binding`: `database` and `directory` physical identity; `admission`
  schema, checksum, `sessionGuard` (current guard device/inode against
  the recorded admitting guard inode) and `links`: each cross-domain link
  the retained schema cannot prove (`manifestArgvToNative`,
  `lifecycleExpectedToAdmission`, `birthToSession`, `keeperToBirth`,
  `statusFileToNative`) is explicitly `unavailable`;
  `manifestDigest` and `bootstrapDigest` (null when absent; absence of
  `bootstrap` is ordinary); `finalRow` (full sixteen-column current-row
  equality), `retainedFiles` (probe-to-projection file stability) and
  `ownerIncarnation`.
- `nativeGeneration`: `state` (`alive`, `ended`, `not-started`, `unknown`;
  unknown whenever the binding is not fully accepted), `sampledState`,
  `savedBirth` and `sampledBirth` (`pid`, `first`, `second` or null),
  `comparison`, `lifetimeRegistration`, `readiness` and `source`.
- `custody`: `ownerQuery` (`answered`, `absent`, `malformed`, `failed`),
  `job` (`registered`, `missing`, `unknown`; an answering owner with no
  registered job stays answered plus missing), owner and job incarnation
  identities, `ownerBirthSource` (`spawn` when the answering keeper
  recorded the birth at spawn, `monitor` when it re-read the birth from
  retained files on recovery, `legacy` for the previous-protocol wide
  reply shape, null when the owner sent no birth witness; only `spawn`
  qualifies accepted generation),
  `keeperLiveness` (answering registered custody, else unknown),
  `controlFile`, `observer`, `observerReadiness`, `release` (the witnessed
  owner-release fact: `complete`, `pending`, `unknown`), `drain` with
  `drainSource` (always `unknown` with a null source: neither a living
  native nor owner release proves stream EOF; the reader-side heir
  witness retains collection but is not an EOF fact),
  `ownerStatusUnavailable` (boolean when the job is bound,
  null otherwise; the owner's explicit unobtainable-receipt signal),
  `spoolBytes`, `ownerSpoolBytes`, and `checkpointOffset` null with
  `checkpointQualification` `unavailable`.
- `retainedStatus`: `known` with `outcome` (`known`, `conflicting`,
  `malformed`, `absent`, `unreadable`, `unqualified`), `source`
  (`file-and-owner`, `owner`), decoded `rawWait`, `exitCode`, `signal` and
  `coreDumped`, `fileBytesHex` with `fileRawWait` and `ownerRawWait`, and
  `generationBinding`. `known` always needs the answering registered
  owner to retain the same wait value: a syntactically valid stable file
  counts only beside a fully bound generation, a keeper-written `0400`
  mode, owner agreement and no conflict, while owner memory alone counts
  when no file qualifies it. Ended natives without a qualified receipt
  stay unknown; a status file beside a live native conflicts.
- `errors`: one object per failed stage (`snapshot`, `binding`, `birth`,
  `lifetime`, `owner`, `keeper`, `status`, `final-row`, `database-final`,
  `directory-final`, `binding-final`, `owner-final`, plus per-file stages)
  with `domain` (`errno` or `sqlite`), numeric `code`, `text`, `source`
  and `qualification`. Valid UTF-8 text passes through unchanged; text
  that is not valid UTF-8 is hex-encoded as a whole with
  `textEncoding: hex-bytes`, so no cause byte is dropped or silently
  replaced. A final-stage failure clears every acceptance flag, so a
  partial snapshot never qualifies.

No argv exists for the legacy `Instance.job` text body; it remains a host
route only. Native conversation UUIDs have no recorded argv to link
against: the manifest schema check covers structure, not argv linkage.

## Tuple binding

The final projection re-reads all sixteen snapshot columns (session,
attempt, mode, directory, phase, status, native conversation, route
fields and the complete recorded-execution blob) and compares them byte
for byte with the probed snapshot; any difference fails the row with a
typed `final-row` error and clears every acceptance flag instead of
composing cross-row evidence. Duplicate session/attempt tuples refuse
the whole call. The observation envelope itself (`recordedExecution`
and every observation group) always comes from the one captured
snapshot: a changed row keeps its captured record with the typed error
beside unavailable groups. The outer player fields (current
execution id, mode, directory, phase and status beside the envelope)
are the live selection and can differ from a stale captured envelope;
only the envelope is tuple-keyed. Every captured session is
re-verified before the probe loop, and the final projection rechecks
admission, membership, the exact disclosed set and each session
incarnation. That bounds the authority window; it does not make the
snapshot current: on WAL databases a writer can commit between the last
check and disclosure, and that residual window stays a remote-gate
limit. Body-length equality detects replacement but does not prove
arbitrary replacement bytes.

## Residual gaps

- A keeper that stays alive without reaping its native has no
  deterministic scratch trigger: a live keeper reaps on its own waiter
  events, and the stuck/observation owner exchanges carry a 30s socket
  timeout, so a frozen keeper refuses with a timeout instead of hanging
  recovery forever. The keeper-present reap path (`BI_REAP`: the owner reaps only
  the keeper's own recorded child under the retained birth triple and
  persists the genuine waitpid status) is covered by refusal tests
  (running native, settled attempt, missing job); its success path needs
  a genuinely wedged keeper and stays a remote gate. The keeper-gone
  path is covered by a deterministic subreaper test (Linux-only):
  killing the keeper mid-turn leaves the native as the test's unreaped
  zombie, and recover-stuck adopts it with the unknown-ending marker.
- No stream-EOF witness exists: drain stays unknown because neither the
  owner release protocol nor leader exit proves stdout/stderr EOF, and no
  retained record tracks spool completion or descendant-held streams.
  Collection is retained separately from drain: on Linux, an empty spool
  pread after the leader's wait is end-of-output only when no living
  descendant of the reaped native still holds the spool file open (a
  bounded /proc descendant-fd scan); while a holder lives, the blocking
  reader lingers in bounded 200ms rounds and the awake reader re-polls
  on a bounded timeout, so a descendant trailer is collected instead of
  cut off. The linger expires into the established empty behavior, a
  double-fork escapee is invisible to the scan, and non-Linux platforms
  keep the exited-empty behavior: all three stay documented remote-gate
  limits, not EOF facts.
  `ownerStatusUnavailable` is projected but has no scratch trigger: the
  managed context path (`--recover-context-query` through
  `Context.Native.recover_managed_query` to `BI_RECOVER`, with bootstrap
  identity built by the managed writer) is source-reachable but needs a
  fixed lifecycle expectation no scratch caller sets, so owner-restart
  monitor recovery refuses at the expectation check outside the managed
  lane. A monitor-adopted birth is reported as `ownerBirthSource`
  `monitor` (a previous-protocol wide reply as `legacy`); both are useful
  independent witnesses, but only a spawn-held birth qualifies accepted
  generation. Accepted generation also needs the final owner recheck to
  agree: a changed or lost owner/job between probe and projection
  withholds acceptance.
- The owner's explicit status-unavailable bit is pinned by contract tests
  in its default state; setting the bit needs a monitor-only recovery
  observer, which has no lightweight scratch reproduction.
- Recorder failure with no terminal receipt is covered by authored
  scratch cases that kill the keeper before it can persist anything
  (genuinely ended native, full spools, missing or empty terminal record:
  status stays unknown, the task stays open, the recording is unchanged).
  That shape is keeper death, not a genuine recorder ENOSPC write
  failure: no hermetic trigger for ENOSPC exists in the scratch
  fixture, so the genuine-ENOSPC case stays an open remote gate. The
  envelope does not distinguish a file lost to ENOSPC from a file
  never written beyond the owner's explicit unavailable bit.
- Physical replacement between the held database open and the read-only
  SQLite open is refused through held-descriptor, path and `HAS_MOVED`
  comparison; remote evidence must still confirm that comparison on the
  qualified macOS and Linux SQLite builds.
- Kernel-birth cases (sleeper, unreaped zombie, PID reuse) read `/proc`
  and skip elsewhere: macOS lifetime qualification needs its own runner.
- Scale evidence rests on a 22-session synthetic workload with 2KB
  bodies and one 1MB body; the reported large real-state crash is an
  attributed regression case with unproven cause, not a reproduced gate.
- Allocation-failure propagation is source-reviewed at every builder
  boundary but has no scratch injection harness; only the busy, encoding
  and malformed-input refusals are authored as tests.
- Replacement/reparent/DB-swap tests mutate between two separate reads
  with locks and sleeps, not with an event barrier proving the mutation
  landed between admission, capture, probe and projection of one command:
  deterministic single-command race discrimination stays an open remote
  gate, as does live serving-keeper `BI_REAP` success and original busy
  legacy-keeper recovery (the old-owner path still refuses; only the
  refusal shape is source-pinned).
