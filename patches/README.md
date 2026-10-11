# Prepared patches for bend2/test/ui-orchestra-browser.mjs (Root-coordinated application)

Apply in order: driver-failure-retention.patch, then driver-provenance-manifest.patch, then
driver-derived-counts.patch (each later patch expects the earlier one applied). None of these
patches is applied to the shared driver by audit-surface; Root's agents coordinate application.
No patch adds a deadline or timeout to until(); no patch changes stdout bytes of passing runs
except the single provenance.json artifact and, after a failure, the two retention artifacts.

## driver-failure-retention.patch — mid-suite failure retention

Rationale: after any check throws, the live page is still open but teardown is about to run, so
this patch adds a catch between qualify()'s try and its finally that retains the terminal
document.documentElement.outerHTML, the `#map-scope` text, one Page.captureScreenshot PNG
(browser-check-failure.png), and the failing check's name, detail and expression source
(lastEvalExpression is recorded by evalJs before each evaluation) into
OUT/browser-check-failure.json — then rethrows the ORIGINAL failure unchanged. Retention writes
are individually guarded: any retention error is attached as failure.retentionError (the
chromium-target-failure.json retentionError pattern at :288-290) and never masks the original
failure. Retention happens strictly post-boundary: nothing observes before a predicate has
already failed. No deadline or timeout is added to until().

## driver-provenance-manifest.patch — provenance manifest written once

Rationale: records the four identities with the execution's artifacts — the driver commit
(`git -C <driver repo> rev-parse HEAD`), the coordinator binary identity
(sha256 of EXE), the database path (DB), the fixture records the driver created
(createdFixtures: every fixture-creation baton call with its literal arguments), and the
Chromium binary path — written once to OUT/provenance.json after the fixture records exist and
before the first view assertion, so the manifest already contains the created fixture ids while
remaining a single write. The baton wrapper gains the createdFixtures capture without changing
any call site; passing runs are unaffected apart from that one artifact.

## driver-derived-counts.patch — derive-don't-embed for fixture-state counts (applies after the provenance patch)

Rationale: converts the knowledge-map count literals that express fixture state into values
derived from the createdFixtures capture (the ab5bfa57 pattern): the universal scope's
'Universal knowledge · 0 items' (the driver creates no records for that scope), the worker
scope's '· 2 items' (the two worker `record` calls), and 'All held records · 3 items' (all
`record` calls), each interpolated into the browser expression via JSON.stringify of the
derived string. Kept literal on purpose: the later occurrences after the record-replacement and
live-record steps (the '· 2 items'/'· 3 items' checks past `second actor record replaces the
first` and the live-record step), because deriving those requires the replacement/live-record
count semantics that only remote validation can pin — converting them blind risked encoding a
wrong expectation. Also kept literal as producer contracts: the 'Universal knowledge' and
'All held records' scope headings, 'Back to universal knowledge', the region order and snapshot
state wording — these are producer UI copy, not fixture state. The one intentionally converted
producer-adjacent literal, 'Group qa-ensemble · 1 item', stays literal in this patch set for
the same reason (its count depends on the producer's section-grouping rule; deriving it needs
that rule named by the producer first).

## Binding facts carried (unchanged, for the coordinating agents)

- ACC7 setup /mnt/nvme4tb/baton-ui-browser-static-all-premises-93196-acc7e74f-8216-4fa0-95dd-9e756f028322
  is an UNLAUNCHED historical ab5bfa57 setup and must retain that binding.
- Root's retained compiled core on atari-homelab:
  /mnt/nvme4tb/baton-omp-selected-cleanup-93196-a7b0cb3f-9e00-480f-9849-cf88bfe79e7e,
  binary SHA256 0446b7a8602961c4e8fa43b10a4cedb07a1efcb7da8bed396d4d442d654ac43e,
  source 93196f193ae39293e6a4f4f73f0c1da060f54e65.
