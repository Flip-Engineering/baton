# Attempt observation envelope (issue #712)

Public passive observation of one retained attempt. The observer opens the
database read-only, holds the database descriptor and attempt directory
descriptors, probes kernel birth, admission, manifest, lifecycle, owner and
status facts, revalidates the full recorded row, and projects one JSON
envelope per selected session and attempt. Recorded phase and status are
never overwritten; task completion stays with the recorded task facts.

## Reads

- `baton2 DATABASE attempt-custody SESSION` prints the envelope directly.
- `baton2 DATABASE session SESSION` and `baton2 DATABASE player SESSION`
  carry `execution.observation` with the same envelope.
- `baton2 DATABASE players`, `baton2 DATABASE orchestra` and
  `baton2 DATABASE status` carry `execution.observation` on every displayed
  actor. Players excludes operator rows before display; orchestra lists
  operators separately with the same envelope shape.
- Each read above plus `status --pretty` has a `--pretty` form printing the
  same producer output indented.

## Entrypoints

- `bend2/src/coordinator/main.bend`: `read_command` routes all public reads;
  `execute` routes `AttemptCustody` through `AttemptCustody.read`.
- `bend2/src/coordinator/control.bend`: `read_observed` runs the single
  bound effect; `status_pretty` and `pretty` reuse it.
- `bend2/src/coordinator/attempt-custody.bend`: `selection`, `scope`,
  `read_command` and `read` build the sixteen-column snapshot selection and
  the projection. Named Session and PlayerRead selections narrow by session;
  Players excludes operators; Orchestra and Status select displayed rows.
- `bend2/src/coordinator/commands.bend`: `execution_object` attaches
  `observation` beside the stored execution fields; `sql_observed` serves
  the observed Session, PlayerRead, Players, Orchestra and Status shapes.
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
  `sessionState`, `inputs`), or null with a snapshot error when the session
  has no recorded execution.
- `binding`: `database` and `directory` physical identity; `admission`
  schema, checksum and `sessionGuard` (current guard device/inode against
  the recorded admitting guard inode); `manifestDigest` and
  `bootstrapDigest` (null when absent; absence of `bootstrap` is ordinary);
  `finalRow` (full sixteen-column current-row equality),
  `retainedFiles` (probe-to-projection file stability) and
  `ownerIncarnation`.
- `nativeGeneration`: `state` (`alive`, `ended`, `not-started`, `unknown`;
  unknown whenever the binding is not fully accepted), `sampledState`,
  `savedBirth` and `sampledBirth` (`pid`, `first`, `second` or null),
  `comparison`, `lifetimeRegistration`, `readiness` and `source`.
- `custody`: `ownerQuery` (`answered`, `absent`, `malformed`, `failed`),
  `job` (`registered`, `missing`, `unknown`; an answering owner with no
  registered job stays answered plus missing), owner and job incarnation
  identities, `keeperLiveness` (answering registered custody, else unknown),
  `controlFile`, `observer`, `observerReadiness`, `drain` with
  `drainSource`, `spoolBytes`, `ownerSpoolBytes` and an explicitly
  unavailable checkpoint.
- `retainedStatus`: `known` with `outcome` (`known`, `conflicting`,
  `malformed`, `absent`, `unreadable`, `unqualified`), `source` (`file`,
  `owner`, `file-and-owner`), decoded `rawWait`, `exitCode`, `signal` and
  `coreDumped`, `fileBytesHex` with `fileRawWait` and `ownerRawWait`, and
  `generationBinding`. Ended natives without a qualified receipt stay
  unknown; a status file beside a live native conflicts.
- `errors`: one object per failed stage (`snapshot`, `binding`, `birth`,
  `lifetime`, `owner`, `keeper`, `status`, `final-row`, `database-final`,
  `directory-final`, `binding-final`, `owner-final`, plus per-file stages)
  with numeric `code`, exact `text`, `source` and `qualification`.

No argv exists for the legacy `Instance.job` text body; it remains a host
route only. Native conversation UUIDs have no recorded argv to link
against: the manifest schema check covers structure, not argv linkage.
