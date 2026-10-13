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
  schema, checksum and `sessionGuard` (current guard device/inode against
  the recorded admitting guard inode); `manifestDigest` and
  `bootstrapDigest` (null when absent; absence of `bootstrap` is ordinary);
  `finalRow` (full sixteen-column current-row equality),
  `retainedFiles` (probe-to-projection file stability),
  `ownerIncarnation`, and `links`: each cross-domain link the retained
  schema cannot prove (`manifestArgvToNative`,
  `lifecycleExpectedToAdmission`, `birthToSession`, `keeperToBirth`,
  `statusFileToNative`) is explicitly `unavailable`.
- `nativeGeneration`: `state` (`alive`, `ended`, `not-started`, `unknown`;
  unknown whenever the binding is not fully accepted), `sampledState`,
  `savedBirth` and `sampledBirth` (`pid`, `first`, `second` or null),
  `comparison`, `lifetimeRegistration`, `readiness` and `source`.
- `custody`: `ownerQuery` (`answered`, `absent`, `malformed`, `failed`),
  `job` (`registered`, `missing`, `unknown`; an answering owner with no
  registered job stays answered plus missing), owner and job incarnation
  identities, `keeperLiveness` (answering registered custody, else unknown),
  `controlFile`, `observer`, `observerReadiness`, `release` (the witnessed
  owner-release fact: `complete`, `pending`, `unknown`), `drain` with
  `drainSource` (`pending` with `native-generation` while the bound
  native generation lives, else `unknown`; release alone never proves
  stream drain), `ownerStatusUnavailable` (boolean when the job is bound,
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
  with `domain` (`errno` or `sqlite`), numeric `code`, exact `text`,
  `source` and `qualification`. A final-stage failure clears every
  acceptance flag, so a partial snapshot never qualifies.

No argv exists for the legacy `Instance.job` text body; it remains a host
route only. Native conversation UUIDs have no recorded argv to link
against: the manifest schema check covers structure, not argv linkage.

## Tuple binding

The final projection re-reads all sixteen snapshot columns (session,
attempt, mode, directory, phase, status, native conversation, route
fields and the complete recorded-execution blob) and compares them byte
for byte with the probed snapshot; any difference fails the row with a
typed `final-row` error instead of composing cross-row evidence.
Duplicate session/attempt tuples refuse the whole call. The full-tuple
predicate, not the attempt id alone, keys every per-row envelope.

## Residual gaps

- A keeper that stays alive without reaping its native has no safe
  deterministic scratch reproduction: the owner exchange blocks without a
  timeout, so freezing the keeper would hang the observer. That shape is
  covered by code path only, not by an authored test.
- The owner's explicit status-unavailable bit is pinned by contract tests
  in its default state; setting the bit needs a monitor-only recovery
  observer, which has no lightweight scratch reproduction.
- Recorder persistence failure is covered by authored scratch cases
  (genuinely ended native, full spools, missing or empty terminal record:
  status stays unknown, the task stays open, the recording is unchanged).
  The envelope does not distinguish a file lost to ENOSPC from a file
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
