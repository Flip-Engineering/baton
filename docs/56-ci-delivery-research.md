# CI and delivery under agent-driven development: sources and local measurements

Ensemble `ci-delivery-throughput` (delivery-opus, delivery-sol), started 2026-12-03. This document
covers Flip (`flip-engineer/flip`), flip-client (`Flip-Engineering/flip-client`) and the shared
homelab host `acp-compute-cluster-001`. It records published evidence, local measurements, and
which ideas were adopted, deferred or rejected. delivery-sol owns Baton workflows and host
accounting; their measurements are cited by message.

Labels: **Evidence** means a measurement with a stated method. **Hypothesis** means a claim
without a measurement, or a vendor figure without a method.

## Local measurements

### Method

GitHub Actions runners write one `_diag/Worker_*.log` per job. It contains the job message
(repository, workflow, run ID, attempt, commit, ref, event) and a timestamp for every step start
and result. `parse_worker_logs.py` turns each log into one JSON record; a job's start is the
log's first timestamped Worker record and its end the last one. The Actions API returned
403/404 to both seats' tokens for Flip and flip-client, so runner logs are the primary source.
Step output pages (`_diag/pages`) are mostly deleted after upload; the few retained pages give
per-member timings. The Actions jobs and job-log endpoints for Flip became readable once `gh` was
given the repository explicitly (`GH_REPO`); the queue and lease sections below use them. The
runners endpoint still returns 403.

Data and tools: `/mnt/nvme4tb/agent-scratch/ci-delivery-throughput-20261203/evidence/opus/`
(`tools/parse_worker_logs.py`, `tools/aggregate.py`, `flip-jobs.jsonl`, `flip-client-jobs.jsonl`).

Runners covered: Flip `flip-actions-runner{,-2,-3}`, `flip-4`..`flip-8` (7,799 parsed records,
one of them from a log with no timestamped records or job message); the legacy flip-client runner
`actions-runner-flip-client` (669 parsed records). The flip-client
`general-v2` slots are not readable by the `batonci` user and are not covered.

### Flip, 2026-11-03 to 2026-12-03

Window: jobs whose start (first timestamped Worker record) is in [2026-11-03 00:00, 2026-12-04
00:00) UTC, all in `flip-engineer/flip`, from the 7,799 parsed Flip records. Script
`evidence/opus/tools/flip_window_summary.py`, output `evidence/opus/window-20261103-20261204.txt`.

| Measure | Value |
| --- | --- |
| Jobs | 6,810 |
| Runner-hours | 1,123 |
| Hours in succeeded jobs | 430 (38%) |
| Hours in failed jobs | 480 (43%) |
| Hours in cancelled jobs | 198 (18%) |
| Jobs without a recorded result | 52 |
| Jobs on attempt 2 or 3 | 52 (51 on attempt 2, 1 on attempt 3) |

Largest jobs by runner-hours: `Server — Build and Test` 361 h (997 jobs, mean 21.7 min),
Playwright chat suite 377 h across unsharded and sharded variants, `Contracts — deploy integrity +
run-reaper` 278 h (982 jobs, mean 17.0 min).

**The Server job failed on `main` for long periods.** In the window, Server jobs on pushes to `main`
were 119 failed, 66 succeeded, 19 cancelled and 2 without a result. From 2026-11-06 to 2026-11-22
UTC, 68 failed and 3 succeeded (runs 42147771605 and 42260208434 on 2026-11-06, 45002503693 on
2026-11-22); on 2026-11-30 and 2026-12-01 UTC, 28 failed and 1 was cancelled. Pull-request jobs on
those 19 days numbered 3,626, against 1,043 on the 10 other days with pull-request jobs (none ran on
2026-11-03 or 2026-11-29). Failed pull-request jobs on those days used 350 runner-hours, 31% of the
window's runner-hours. These 350 hours are the comparison pool; none of them is yet attributed to a
failure inherited from main. Same-commit reruns are too rare (52 jobs) to measure flakiness from
repeated results.

delivery-sol fetched the Server job logs of runs 43347792637, 43361326426, 46745855630,
46557909917, 43332338544, 43343452461, 43332422554, 46576525716, 46578161669 and 46580279559
(`evidence/flip-server-failure-comparison/comparison.json`) and compared each PR with the push
run of its exact merge base:

- 2026-11-13: PR runs 43332338544, 43343452461 and 43332422554 merge onto base `2db4e097`, whose
  push run 43182033695 had 24 failures out of 20,504 tests. All 24 recur in each PR by file, test
  and failure class. The PRs had 24, 25 and 38 failures, so 0, 1 and 14 were PR-only; 72 of 87
  failure instances were shared with the base. All four runs also hit the artifact storage quota.
- 2026-12-01: PR 46576525716 and its base run 46572841754 both fail before tests on the same
  gitlink mismatch (`56450e7` against manifest `78dfe89`). PR 46578161669 has the same mismatch;
  its base had no Server job. PR 46580279559 passed pin verification and failed advisory and
  formatting gates; its base run 46578166282 failed at pin verification. Main run 46745855630
  later had 138 test failures.

This sample shows inherited failures dominating one day's PR results. It does not classify the
350 hours.

**Contracts step regression.** `Test production deploy integrity contracts` had a median of about
150 s in early September and 800–2,000 s from 2026-11-05 (222 runner-hours in the period).
Retained pages for runs 47170403281 and 47174681407 (2026-12-03) show:

- `bin/ci-with-host-slots` granted 10 cores from 5 of 12 leases within 3 s. This bounds the slot
  wait only; the member timings below account for the rest of the step.
- The serial lane ran `computer_install_test.sh` for 292 s and 449 s and
  `deploy_build_transfer_test.sh` for 164 s and 146 s. The other serial members took about 300 s.
  The nine parallel lanes finished before the serial lane.
- Inside `computer_install_test.sh`, `vm_update_test.py` ran 67 tests in 283 s.
  `computer_install_test.py` (23 tests) took 7 s and `bridge_test.py` (60 tests) took 1 s.
- One `vm_update_test.py` case starts about 2,589 processes (`cat`, `chmod`, `flock`, `tr`, `sed`
  and stub commands). Without tracing it used 1.3 s user and 6.2 s system CPU.

**Process start cost on the host.** A loop of 1,000 `/bin/true` runs used 1.8 s of system CPU at
load average 54–57 on 64 CPUs. delivery-sol measured 1.45–2.09 ms system CPU per `fork`+`exec`
and 1.11–1.64 ms per `posix_spawn`, with no cgroup quota throttling on the seat and 1–6 s lifetime
throttling on the Flip runners (message `delivery-sol:633fc986…` and successors). `auditd` is
inactive and the LSM list is `lockdown,capability,landlock,yama,apparmor,ima,evm`. The cause is
not resolved; there is no low-load or other-kernel control yet.

**Deploy.** delivery-sol traced deploy run 47186359144 (job 144539306942, source `5a33dca04f`):
the deploy step took 12 min 35 s, including 182 s of a nonblocking root-disk inventory before the
image build and 375 s of Colima image build.

**Queueing, 2026-12-03 00:00Z to 2026-12-04 05:42Z.** Source: the Actions jobs API (`created_at`,
`started_at`, `completed_at`, `runner_name`) for all 724 Flip runs created in the window, 1,297
jobs; scripts `evidence/opus/tools/queue_jobs.sh` and `queue_summary.py`, data in
`evidence/opus/queue/`. Wait is `started_at − created_at`; skipped jobs are excluded.

- The general pool is four runners, `atari-homelab-runner-1` to `-4`. Each was busy 21.5–23.0 h
  of the 29.1 h window, 88.8 runner-hours in total. Their idle time fell overnight
  (02:00–08:15Z) when the queue was empty. A runner took its next job a median 2 s after its
  previous one finished.
- From 10:00Z on 2026-12-03 all four runners ran continuously and the queue grew: 10 jobs at
  10:00Z, 84 at 14:00Z, 106 at 02:00Z and 179 at 04:00Z on 2026-12-04. At 05:42Z, 189 general-pool
  jobs were queued, with a median age of 132 min and a maximum of 21.5 h.
- The 259 successful general-pool jobs waited 600 h in total and ran 59.4 h: a mean wait of
  2.3 h for a mean run of 14 min. Mean waits by job: `Server — Build and Test` 184 min (run
  26.8 min), Contracts 147 min (16.7), `Secrets` 152 min (0.4), E2E shards 100 and 109 min (29.9
  and 36.7), `Cancel exact closed-PR runs` 135 min (0.3).
- 416 jobs were cancelled before a runner took them. The concurrency groups of CI, E2E and Test
  Assets cancel pull-request runs in progress. Pull-request jobs ran 0.3 runner-hours after a
  newer head of the same branch existed. Duplicate execution is therefore not the cause of the
  queue: the window had 125 distinct pull-request heads on 50 branches.
- Runner-hours by event: pull requests 80.1 h (90%), pushes to `main` 8.1 h (9%).
- The deploy, Windows and macOS runners had no queue wait.
- The host has 64 CPUs. Its `sar` daily mean load average for 2026-12-03 (local time) was about
  62, and 175 of 220 GB of memory was in use at 05:43Z.
- Pull-request runner-hours by the PR's state on 2026-12-04 (REST pulls list matched by branch):
  merged at the head that ran 31.9 h (40%), open at its current head 29.8 h (37%), open at an
  earlier head 16.0 h (20%), merged at an earlier head 2.4 h (3%). About 23% of pull-request
  runner time went to heads later replaced on the same branch; those runs finished before the
  next push.

**Host-slot lease wait.** The CI, E2E and Test Assets workflows set their default shell to
`bin/ci-with-host-slots --one`, which requests one lease. Steps with an explicit shell of
`bin/ci-with-host-slots` without `--one` request a width-sized number of leases (8 such shells in
`ci.yml`, 4 in `e2e.yml`, 1 in `test-assets.yml`), some steps call the wrapper inside their
script, and steps with a plain `bash` shell (5 in `ci.yml`, 4 in `e2e.yml`) and the Source
documentation `reference` job take no lease. The wrapper takes the largest number of free leases
up to its request (down to one), sleeps 0.1 s only when none is free, and pins the step to 2 CPUs
per lease from a pool of 12. Source: the logs of the 350 general-pool jobs that completed from
10:00Z on 2026-12-03, streamed through `evidence/opus/tools/lease_waits.py`; each grant line
(`CI_HOST_WIDTH N cores from K/12 pool leases`) is matched exactly, and its wait is measured from
the step's `##[group]Run` line, an upper bound that includes shell and Python startup. 2 jobs
failed to download and 96 printed no grant (82 of them the unwrapped `reference` job).

| Wrapper | Grants | Wait p50 | p90 | p99 | max | Total wait |
| --- | --- | --- | --- | --- | --- | --- |
| `--one` (1 lease) | 3,210 | 0.31 s | 0.41 s | 80 s | 720.6 s | 2.37 h |
| full width | 484 | 0.31 s | 0.39 s | 1.05 s | 78.6 s | 0.07 h |

Lease wait totalled about 2.4 h against 600 h of wait for a runner. 77 grants waited more than
5 s (2.1 h), mostly in Playwright steps. Full-width grants were narrowed: `mix assets.setup` in
E2E received 6 leases in 26 of 82 grants and 1–3 leases in 43; the request is not logged. In a
sample at 07:15–07:16Z all 12 leases were held, and in another at 07:19–07:20Z 4–6 were held
(delivery-sol).

Each runner-hour removed from a pull-request job shortens the runner queue. A fifth runner would
add one concurrent job; its steps would share the same 12 leases, so grants would narrow further
when the pool is full.

The Contracts change
(#3603) shortened the deploy-integrity step by a mean 7.6 min in the 10-core replay; at the 4-core
grant of its protected run the estimate is about 4.5 min, unmeasured. The E2E verifier change
(#3604) removes one verifier run per two shards.

### flip-client, 2026-11-05 to 2026-12-03 (legacy runner only)

668 jobs, 49 runner-hours. `Android Native Package Gate` used 28 h (51 jobs, mean 33 min). Its
step `Build unsigned Android APK and generated plugin registry` (`tauri android build --ci`)
averaged 1,586 s and reached 2,537 s. The job builds release Rust for four ABIs
(`aarch64`, `armv7`, `x86_64`, `i686`). The workflow has no Rust target or compiler cache, and the
runner workspace holds no `src-tauri/target` between runs. The Gradle dependency cache (1.5 GB) and
Cargo registry (3.1 GB) persist in the runner user's home.

delivery-sol read flip-client E2E run 47092721103 job 144247414038: it stopped before dependency
installation on three Apple Events accessibility `-2700` responses, and the finalizer then failed
because `tsx` was absent.

## Published evidence

Each entry: claim, numbers, source, type, label.

### Integration and merge policy

- Uber SubmitQueue: before it, iOS mainline was green 52% of the time over one week. With 16
  concurrent potentially conflicting changes there was about a 40% chance of a problem. A serial
  queue at 1,000 changes per day and 30 min per build gives over 20 days of turnaround for the last
  change. Read through a summary:
  <https://blog.acolyer.org/2019/04/18/keeping-master-green-at-scale/>. Peer-reviewed (EuroSys
  2019). Evidence.
- Uber, "CI at Scale: Lean, Green, and Fast" (ICSE 2025). Builds per change fell from 3.39 to 1.85
  (Go), 4.93 to 2.57 (iOS) and 5.43 to 1.96 (Android). Weekly CPU hours fell 35–52%. 21-week
  before/after comparison, no control group. <https://arxiv.org/abs/2501.03440>. Evidence. The
  paper's abstract separately reports the authors' aggregate estimates: about 53% less CI resource
  use, 44% less CPU use and 37% lower P95 wait. These aggregates are not derivable from the
  per-repository table. Blog version: <https://www.uber.com/blog/slashing-ci-costs-at-uber/>.
- GitHub's own merge queue: about 2,500 PRs per month, average time to ship down 33%, groups of 30
  or more per deploy. Method not stated.
  <https://blog.github.com/engineering/engineering-principles/how-github-uses-merge-queue-to-ship-hundreds-of-changes-every-day/>.
  Vendor blog. Evidence with thin method.
- Merge queue mechanics: CI triggers on `merge_group`; build concurrency 1–100; a failing PR is
  removed and later groups are rebuilt.
  <https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue>.
  Documentation.
- Mergify batching: batch size 1–128, failed batches are split to find the culprit. The
  throughput benefit depends on most PRs passing. <https://docs.mergify.com/merge-queue/batches>.
  Hypothesis for the throughput claim.
- Google TAP (ICSE-SEIP 2017): 800K builds and 150M test runs per day; commits batched into
  milestones about every 45 min; delays up to 9 h. Code recently modified by more than three
  developers breaks more often.
  <https://huang.isis.vanderbilt.edu/cs8395-f23/paper/google-testing-icse-seip-17.pdf>.
  Peer-reviewed. Evidence.
- Concurrent agent PRs: 33,596 agent PRs in 2,807 repositories; 79.4% overlap in time with another;
  three-way merge replay of 747 pairs gave a 41.7% textual conflict rate for pairs from different
  agents and 19.8% from the same agent. Cross-agent pairs are only 0.5% of co-active pairs in the
  population, so 41.7% is a rate within that subset, not a frequency across all agent PRs.
  <https://arxiv.org/abs/2607.04697>. Preprint. Evidence.
- AgenticFlict: 27.67% of 107K+ agent PRs conflict with their base.
  <https://arxiv.org/abs/2604.03551>. Peer-reviewed. Evidence. Its conflict definition differs from
  the previous entry.
- PR size had no relation to time-to-merge across 845,316 PRs. <https://arxiv.org/abs/2203.05045>.
  Peer-reviewed (MSR 2022). Evidence.
- Gerrit relation chains (stacked changes): members take a median 2.6 times longer to merge than
  size-matched standalone changes; 33.5% are restructured in review.
  <https://drops.dagstuhl.de/storage/00lipics/lipics-vol394-esem2026/LIPIcs.ESEM.2026.26/LIPIcs.ESEM.2026.26.pdf>.
  Peer-reviewed (ESEM 2026). Evidence.

### CI cost, test selection and flakiness

- Meta predictive test selection: halves testing infrastructure cost while reporting over 95% of
  individual test failures and over 99.9% of faulty changes. <https://arxiv.org/abs/1810.05286>.
  Preprint. Evidence.
- Shopify test selection: about 60% of tests selected, about 25% compute saved, 99.94% recall over
  8,360 merged commits, measured by running the full suite alongside.
  <https://shopify.engineering/spark-joy-by-running-fewer-tests>. Vendor blog. Evidence.
- Shopify CI: P95 from 45 to 18 min; 68% of CI time was overhead before tests ran (31% agent
  preparation, 37% dependency builds); disabling one hanging test cut P95 by about 10 min.
  <https://shopify.engineering/faster-shopify-ci>. Vendor blog. Evidence.
- GitHub flaky builds: commits with a flaky red build fell from 1 in 11 to under 1 in 200 after
  same-process, time-shifted and other-host retries plus impact-ranked fixing.
  <https://blog.github.com/engineering/engineering-principles/reducing-flaky-builds-by-18x/>.
  Vendor blog. Evidence.
- Google: 84% of pass-to-fail transitions come from flaky tests.
  <https://mpapad.github.io/publications/pdfs/ICSE-SEIP2019.pdf>. Peer-reviewed. Evidence.
- GitHub Actions flaky builds: 3.2% of builds in 1,960 Java projects were rerun and 67.73% of
  reruns were flaky. <https://arxiv.org/abs/2602.02307>. Preprint. Evidence.
- Concurrency groups default to `queue: single`, which keeps one running and one pending run;
  `queue: max` allows up to 100 pending runs and cannot be combined with
  `cancel-in-progress: true`, which cancels the running run. No measured savings study was found;
  blog figures of 30–50% are hypotheses.
  <https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency>.
- Shards should spend most of their time testing; Depot suggests test time of at least four times
  setup time. <https://depot.dev/blog/accelerating-test-suites>. Vendor blog. Opinion for the
  rule, evidence for their own traces.
- Pinterest Android E2E: shards built from historical runtimes cut E2E build time by over 36%.
  <https://www.infoq.com/news/2025/12/pinterest-ci-build-reduction>. Secondary report. Evidence.

### Build caching and correctness

- Bazel in CI: median parallel speedup 2.00, 3.84, 7.36 and 12.80 times at 2, 4, 8 and 16
  workers; incremental builds 4.22 times faster with a generic CI cache.
  <https://arxiv.org/abs/2405.00796>. Peer-reviewed (EMSE). Evidence.
- Travis CI caching: about 30% of 1,279 projects cache; 27% of those hold stale artifacts.
  <https://arxiv.org/abs/2601.19146>. Peer-reviewed. Evidence.
- Bazel remote cache guidance: only CI writes; tools outside the workspace are not tracked, so
  different compilers can share hits wrongly. <https://bazel.build/remote/caching>. Documentation.
- GitHub Actions cache poisoning: any default-branch job can write any key; restored caches run in
  release jobs.
  <https://adnanthekhan.com/2024/05/06/the-monsters-in-your-build-cache-github-actions-cache-poisoning/>.
  Security research. Evidence.
- CREEP (CVE-2025-36852): PR and main builds race for the same remote cache entry; mitigation is
  read-only or namespaced PR caches.
  <https://nx.dev/blog/creep-vulnerability-build-cache-security>. Vendor blog. Evidence for the
  class.
- Reproducible packages (ICSE 2025): nearly all npm and Cargo packages reproduce; most failures
  elsewhere come from timestamps, paths, permissions and locale.
  <https://giacomobenedetti.github.io/files/icse25.pdf>. Peer-reviewed. Evidence.

### Parallelism and GPU offload

- GPU test execution of embedded C: 16 times average speedup over CPU, but host–GPU transfer grows
  linearly with suite size and exceeds kernel time for some programs. Applies only to pure
  computation. <https://homepages.inf.ed.ac.uk/arajan/My-Pubs/ISSTA2017.pdf>. Peer-reviewed.
  Evidence.
- GPU compiler front end for a toy language: faster than CPU only for large inputs; the author
  states there is no proper baseline. <https://theses.liacs.nl/pdf/2020-2021-VoetterRobin.pdf>.
  Thesis. Evidence of feasibility only.
- No published measurement was found of GPU acceleration for production compilers (gcc, clang,
  rustc, tsc, esbuild), headless browser e2e, or CI video encoding.
- Chromium GPU tests run on physical machines in a separate pool; VMs build and trigger them.
  <https://chromium.googlesource.com/chromium/src/+/main/docs/gpu/gpu_testing_bot_details.md>.
  Documentation.
- Android emulator: `-gpu host` gives the best performance per the documentation; no published CI
  benchmark against software rendering. <https://developer.android.com/studio/run/emulator-acceleration>.
  Documentation.

### Delivery stability and agent-authored changes

- DORA 2024: estimated delivery throughput down 1.5% and stability down 7.2% with increased AI
  adoption. <https://cloud.google.com/blog/products/devops-sre/announcing-the-2024-dora-report>.
  Survey. Evidence (correlational).
- DORA 2025: AI adoption now relates positively to throughput and still negatively to stability;
  the report names automated testing, version control practice and fast feedback as the controls.
  <https://cloud.google.com/blog/products/ai-machine-learning/announcing-the-2025-dora-report>.
  Survey. Evidence (correlational).
- Azure Gandalf: automatic rollout stopping with 92.4–94.9% precision and 99.8–100% recall.
  <https://www.usenix.org/conference/nsdi20/presentation/li>. Peer-reviewed. Evidence.
- Agent PR rejection: each additional failed CI check lowers merge odds by about 15%.
  <https://arxiv.org/html/2601.15195v1>. Peer-reviewed (MSR 2026). Evidence.
- Copilot coding agent in dotnet/runtime: success rose from 38.1% to 69% after the build
  environment was set up; agent PRs drew 16.5 review comments against 12.4 for human PRs; CI
  compute cost was not measured.
  <https://devblogs.microsoft.com/dotnet/ten-months-with-cca-in-dotnet-runtime/>. Practitioner
  post. Evidence.
- Faros telemetry: teams with high AI adoption merged 98% more PRs and spent 91% more time in
  review. <https://www.faros.ai/blog/ai-productivity-paradox-report-2025>. Vendor report.
  Evidence (correlational).
- METR randomized trial (2025): experienced developers took 19% longer with AI allowed.
  <https://arxiv.org/abs/2507.09089>. Preprint. Evidence. The 2026 update calls its own estimate an
  unreliable signal: <https://metr.org/blog/2026-02-24-uplift-update/>.

Conflicts between sources: agent PR acceptance rates vary from 38% to 86% by dataset and filter;
DORA's throughput sign changed between 2024 and 2025; Meta's "a third of tests" (blog) and "half
the cost" (paper) measure different things; PR size predicts review time in vendor telemetry but
not merge time in MSR 2022.

## Ideas: adopted, deferred and rejected

### Adopted

1. **Schedule measured-slow, isolated test members in parallel lanes (Flip Contracts).** Supported
   by the Pinterest and Depot entries on runtime-based sharding and by the local decomposition.
   Change: Flip #3603 (`6b4e44117`) adds `computer_install_test.sh` and
   `deploy_build_transfer_test.sh` to `DEPLOY_INTEGRITY_PARALLEL_SECONDS` after a fixture review
   (private root, `HOME`, `TMPDIR`, lock path and fake commands in each test). Rollback: revert the
   commit. Paired measurement at 10 cores: mean 911 s to 455 s with one failing baseline arm
   pooled, or 834 s to 455 s against the passing baseline alone; protected CI at a 4-core grant
   passed with a 729 s step, unmatched (see "Contracts lane replay" below).
2. **Remove the synchronous disk inventory from the deploy critical path (Flip #3602,
   delivery-sol).** Local evidence: 182 s of a 12 min 35 s deploy.
3. **Check commit-level properties once per run (Flip E2E).** Supported by the Shopify overhead
   measurement. Succeeded Playwright jobs from 2026-11-20 to 2026-12-03 spent a median 485 s
   (29% of job time) before the browser suite; the Server job spent 197 s (19%). Both E2E shards
   ran `bin/test-clean-worktree-assets-build` (167 s mean), which builds in a temporary worktree
   and removes, and the workflow reads none of its output. The commit runs it in shard 1 only. In
   24 same-run pairs where both shards succeeded, this saves 183 runner-seconds on average, and the
   estimated two-shard wall time falls by 105 s on average (median 122 s, unchanged in 10 of 24)
   (delivery-sol). delivery-sol is checking whether the verifier's compile into the job-local
   `MIX_BUILD_PATH` matters to shard 2, and the two runs in which the verifier failed. Rollback:
   revert the commit.
4. **Resolve a prerequisite image before waiting for a database slot (Flip #3626,
   delivery-sol).** The Electric shapes check waited 35 min 59 s for its isolated PostgreSQL slot
   and then failed to pull its image. #3626 pulls the image and resolves its digest before
   `bin/with-ci-postgres`, then runs that digest inside the admitted step. Review (delivery-opus):
   `tools/host/ci-shard-pool/check-workflows` pinned the old single-line run and failed on the
   #3626 tree; commit `7ee319d59` (branch `opus/review-3626-check-workflows`) requires the pull
   line followed by the admitted run and passes, and rejects the old and reversed forms. Remaining
   exposure: an image pruned during the admission wait is pulled again by digest after admission.
5. **Archive and upload the Baton Darwin package once (Baton #1579 and #1580, delivery-sol).**
   #1580 creates the Darwin tarball after provenance binding: the homelab replay of archive
   assembly fell from 76.49 s to 44.67 s and from 71.54 to 42.99 CPU-seconds, with all 538 members
   matching by path, type, mode, size, link and content hash. #1579 uploads the verified tarball,
   manifest, checksum and build evidence instead of the staging tree: the upload ZIP fell from
   382,033,666 to 296,659,763 bytes and from 63.12/72.71 s to 44.71/43.94 s in replays of the
   pinned upload-artifact v4.6.2. GitHub upload timing and protected Darwin install
   qualification are pending.

### Deferred, with the measurement that decides

1. **Keep main green as the throughput precondition.** Sources: Uber SubmitQueue and ICSE 2025,
   GitHub merge queue, DORA 2025. Local evidence: a pool of 350 failed PR runner-hours on days
   when the Server job failed on `main`, not yet attributed. In the 2026-11-13 sample, 72 of 87 PR
   failure instances matched the merge base's failures by file, test and failure class. The candidate change is a paired verdict:
   a PR's failure blocks when the merge base has no failure with the same file, test and failure
   type, and a verdict with incomplete base evidence cannot pass. The next measurement is the same
   comparison over a larger sample of days when the Server job failed on `main`. Baton's
   own selected-test rule already works this way. Merge queue batching is deferred: with 43% of
   runner-hours in failed jobs, batches would bisect often, and Mergify's throughput claim depends
   on most PRs passing.
2. **Persist the Rust build for the flip-client Android gate.** Sources: Bazel in CI (incremental
   builds about 4 times faster), Bazel and CREEP guidance on cache writers. Measured at `70d4ef47`
   on CPUs 50–61, nice 10, host load about 127–168 in both arms, with the runner's toolchain
   (rustc 1.88.0, Node 22.22.3, Temurin 17.0.19, NDK 27.0.12077973) and a private `TMPDIR`. Only
   `src-tauri/target` differed between the arms:

   | Arm | `tauri android build --ci` wall | Launcher CPU-s | Cargo completions (sum) | Crates compiled |
   | --- | --- | --- | --- | --- |
   | Warm target (from `fba0c3f7`) | 712 s | 419 | 479 s | 4 (app crate, once per ABI) |
   | Clean target | 3,187 s | 2,040 | 2,843 s | 1,076 |

   The warm (712 s) and clean (3,187 s) builds at `70d4ef47` produced byte-identical APKs
   (SHA-256 `992bc1ed…`). Separately, across all eight local builds (the `fba0c3f7` prime build,
   the warm/clean pair, the four alternating kept-target builds and the external-target build)
   there are two whole-file APK hashes. They differ only in `assets/tauri.conf.json`, which parses
   to identical JSON with its keys in a different order; `69ed5b88…` occurs in the `fba0c3f7`
   prime build and in two of the four alternating kept-target builds. All other 986 entries,
   including `libapp_lib.so` for all four ABIs, match in every build. Each
   build runs nine Cargo completions: an initial build, an APK Gradle pass
   over four ABIs and an AAB Gradle pass over four ABIs (Tauri 2.11.4 `mobile/android/build.rs`,
   traced by delivery-sol). The pre-merge gate validates only the APK. The workflow's separate
   `npm run build` repeats Tauri's `beforeBuildCommand` (identical build ID); delivery-sol's
   flip-client #1314 removes it and moves Tauri's fixed `/tmp/app.flip.desktop-server-addr` file
   to the runner temp directory; flip-client #1315 drops a redundant remote npm cache restore
   (330 s on #1314). Launcher CPU excludes a detached Gradle daemon. In #1314's revised protected
   job 47263168947 on the legacy runner, Node setup took 1 s and `npm ci` 116 s; the previous job
   spent about 333 s in Node setup, 330 s of it restoring the npm archive, and 240 s in `npm ci`
   under higher load (delivery-sol). That protected job (144807382608) passed in 1,676 s, with
   1,359 s in Tauri's APK and AAB build from a clean target; the APK is `app.flip.desktop` 0.2.9,
   71,732,725 bytes.

   With a kept target, two alternating full-build arms took 948 s and 694 s (mean 821 s) and two
   APK-only (`--apk`) arms took 763 s and 909 s (mean 836 s), under load 81–157. No speedup from
   `--apk` is established, so it is not proposed and the gate keeps its AAB packaging coverage.
   The 712 s warm full build above belongs to the separate warm/clean pair.

   With the warm target moved outside the checkout and `CARGO_TARGET_DIR` pointing at it, the
   build succeeded in 419 s (load 67 falling to 50), compiled only the app crate per ABI, linked
   the libraries from the external directory, and produced an APK whose 987 entries all matched
   the clean build.

   Draft change (`36477519`, flip-client, held unpublished): for `pull_request` events on a runner
   whose service environment sets `FLIP_ANDROID_CARGO_TARGET_ROOT`, the gate sets
   `CARGO_TARGET_DIR` to `<root>/flip-client-android-cargo-target/<RUNNER_NAME>/rust-<toolchain>-ndk-<NDK>`
   and removes only other `rust-*-ndk-*` keys in that namespace. Push runs, which store the
   trusted-main APK, and runners without the variable build from a clean target. Two operator
   decisions block enabling it:
   - Trust: pull requests run under the same service account that produces trusted-main receipts
     and would share one writable target with each other. This is the cache-poisoning class in
     the Actions cache and CREEP entries above (review by delivery-sol).
   - Disk: both candidate volumes are nearly full (legacy runner root 96%, 38 GiB free;
     `/mnt/nvme4tb` 99%, 67–69 GiB free on 2026-12-03, 30.3 GiB at 07:15Z on 2026-12-04), and each runner needs about 3.7 GB. Constraint: only trusted jobs may write the persisted target, and the release workflow
   keeps building from clean. Reducing the PR gate to fewer ABIs is not proposed because the gate
   certifies the exact pre-merge APK.
3. **Process start cost on the shared host.** Measurement: the same `fork`+`exec` loop at low load
   and on another kernel. Shell-heavy suites (`vm_update_test.py` starts about 2,600 processes per
   case) scale with this cost.
4. **Contracts brushwork renderer step time.** The "Test brushwork renderer" step in Flip's
   Contracts job runs on every pull request, about 400 s in recent runs and rising since
   2026-12-01. `.github/scripts/contract-scope.cjs` already computes a `brushwork` output, and no
   step in `ci.yml` reads it. #3469 added the step to run the full paint renderer suite in
   Contracts, and the renderer uses the host Chromium, so a host Chromium update can break it with
   no file change in the pull request. Scoping the step to pull requests that set `brushwork` is
   not pursued: it would let a host Chromium change reach `main` before the suite sees it.
   In job 144736625257 the step held one lease (2 cores) and its 105 top-level TAP entries took
   453.8 s: `service.test.mjs` 299.8 s (55 tests), the two skills files 98.7 s (24),
   `studio.test.mjs` 36.1 s (10), the rest under 11 s each. The package runs
   `node --test --test-concurrency=1`. Node's concurrency runs whole files in parallel, so two
   workers cannot finish under about 300 s, a cut of at most 34%. The tests bind port 0 and use
   `mkdtemp` paths. `service.test.mjs` holds the cases that assert queue, render and recycle
   deadlines, which a second Chromium on the same 2 cores could push past their limits.
   delivery-sol ran a serial against two-worker pilot on CPUs 48–49 with the CI Node and
   Chromium versions, keeping every test (evidence `brushwork-ci-parallel/short-tmp/comparison.json`):

   | Arm | Result | Wall s | CPU-s | Peak tree PSS KiB | Median load1 |
   | --- | --- | --- | --- | --- | --- |
   | 1 worker | 104/104 | 516.35 | 96.56 | 873,107 | 82.6 |
   | 2 workers | 103/104 | 448.64 | 97.02 | 1,386,221 | 96.4 |

   The two-worker failure is the warm-up request in the render-timeout case at
   `service.test.mjs:494`, which returned 504 ("render exceeded 5000ms") where it normally returns
   200; its TAP duration was 6.479 s against 9.114 s serial. The saturation case went from 18.89 s
   to 38.67 s and the queue-wait case from 6.82 s to 13.17 s; the recycle, settle-window,
   per-render timeout and long-queue cases kept their serial durations within 0.2 s. Two-worker
   concurrency is not adopted: the faster arm failed a test, ran under higher host load and used
   59% more memory, and CI keeps `--test-concurrency=1`.
5. **A fifth general Flip runner.** Measurement: the queue section above (four runners busy
   continuously from 10:00Z on 2026-12-03, 189 jobs queued at 05:42Z, a 2 s median assignment
   gap). delivery-sol's cgroup counters from 23:38Z to 05:48Z show the four runner services used
   5.19 CPU cores combined, about 12% of the 44.2 cores the host executed; Docker and VM work
   started by jobs can run outside those cgroups. Host CPU was at most 55.8 of 64 cores at the
   10-minute p95, and available memory was at least 21.8 GiB
   (`evidence/delivery-host-attribution/`). Each job also takes cores from the 12-lease host slot
   pool, so a fifth runner adds concurrent jobs and the pool still bounds their total width.
   The host already has `flip-actions-runner-5.service` (GitHub name `atari-homelab-runner-5`,
   working directory `/mnt/nvme4tb/ci-runners/flip-5`, `CPUQuota=800%`), disabled. Slots 5, 6 and
   8 last ran on 2026-09-05 and 2026-09-06; no record found states why they were disabled. A
   runner workspace holds about 16 GB. At about 07:15Z on 2026-12-04 `/mnt/nvme4tb` had 30.3 GiB
   available (`df` 100%) and the root volume 28.9 GiB (97%); the root `homelab-diskguard.service`
   was exiting with status 1 against its configured 100 GiB floor (delivery-sol). A fifth runner
   workspace on `/mnt/nvme4tb` would take about half of the free space, so storage comes first.
   The trial needs the operator to confirm the disable reason, the GitHub registration and the
   disk space. Measures for the trial and a matched four-runner period: successful jobs per hour,
   queue wait, job duration by job name, CPU PSI, memory and free disk.

### Rejected

1. **GPU offload for the measured Flip workloads.** The measured Flip bottlenecks are process
   starts, serial scheduling and failures of the Server job on `main`; none is GPU-shaped, and no published measurement
   supports GPU offload for compilation, Node, Electron, browser or shell test suites. Transfer
   cost alone does not rule GPU offload out. delivery-sol measured pinned host-to-device and
   device-to-host transfer at 3.31 and 3.37 GB/s on a V100 and 12.67 and 10.41 GB/s on the wider
   GPU, with context creation of 0.23 s and 4.17 s. On the exact Baton tar, nvCOMP on the V100 took
   4.38 s wall and 4.17 CPU-s, writing 88.91 MB with about 5.66 GiB of device memory; four-thread
   `pigz -6` took 4.09 s wall and 15.72 CPU-s, writing 85.60 MB. Both outputs decompressed to the
   same SHA-256. The deciding factors are the matched CPU alternative, output size, contention and
   runner device isolation: the Flip runners carry `PrivateDevices=true` because headless Chromium
   in CI held V100 contexts and caused Xid 79 and Xid 154 GPU failures on 2026-06-08 and
   2026-06-11. Android emulator rendering with `-gpu host` remains a candidate that would need a
   dedicated runner outside that isolation and a measurement under concurrent GPU load.
2. **More automatic retries.** Same-commit reruns are rare in Flip, and the dominant observed
   failure pattern is the Server job failing on consecutive pushes to `main`.

## Contracts lane replay

Setup: one tree at `6b4e44117`; two manifests that differ only in the two
`DEPLOY_INTEGRITY_PARALLEL_SECONDS` entries (baseline is the `5a33dca04f` manifest); the four
live-Docker members removed from both, leaving 101 members; 10 CPUs (`taskset -c 40-49`), nice 10,
`FLIP_CI_LEASE_CORES=10`, `DEPLOY_INTEGRITY_HOST_ADMISSION=unaffected`; arms in alternating order.
Script `evidence/opus/tools/bench_contracts.sh`, summary `evidence/opus/tools/compare_contracts.py`.

| Arm | Wall s | User CPU-s | System CPU-s | Suite | Slowest member |
| --- | --- | --- | --- | --- | --- |
| 1 baseline (source-switched, reference only) | 975 | 968 | 667 | pass | `computer_install_test.sh` 425 s |
| 2 candidate | 448 | 993 | 662 | pass | `computer_install_test.sh` 448 s |
| 3 baseline | 989 | 951 | 645 | fail (see below) | `computer_install_test.sh` 447 s |
| 4 candidate | 462 | 1,042 | 662 | pass | `computer_install_test.sh` 462 s |
| 5 baseline | 834 | 920 | 622 | pass | `computer_install_test.sh` 375 s |

Arm 1 is excluded from qualification: the tree was switched to `b3846155` for about one minute
during it. The members running in that window used none of the changed files
(`evidence/opus/bench-contracts/INCIDENT-tree-switch.txt`).

Qualifying arms, all at a 10-core width: baselines 3 and 5 (989 s and 834 s, mean 911 s) against
candidates 2 and 4 (448 s and 462 s, mean 455 s). The 911 s baseline mean pools one failing arm
(arm 3, see below) with one passing arm. Against the passing baseline alone the comparison is
834 s to 455 s, 379 s (45%) less. Both comparisons are two-arm replays at 10 cores. The protected
run at a 4-core grant, described below, is a separate observation and is not matched to them.
Total CPU (user plus system) rose from a mean of 1,569 CPU-s (1,596 and 1,542) to 1,680 CPU-s
(1,655 and 1,704), 7% more; against the passing baseline arm 5 alone it is 9% more. Arm 5 ran at
a lower host load (28.9–53.5) than arms 2–4, which favours the baseline. Arm 5's process tree
peaked at 111 MiB PSS (delivery-sol); no candidate arm was sampled. At a 10-core grant the
candidate's critical path is the `computer_install_test.sh` lane, set by `vm_update_test.py`.
Splitting that file by `DEPLOY_INTEGRITY_PARTITION` would bring the step down to the serial lane
(about 300 s) at that width; this is a possible follow-up.

Protected CI of #3603 (run 47242525511, Contracts job 144736625257, merge `aca09cf3`, runner-2)
passed with a 729 s step. It is not matched to the 811–945 s baselines, for two reasons:

- The PR edits `deploy_integrity_members.sh`, a host-admission input in `contract-scope.cjs`, so
  `host_admission_test.sh` ran (three partitions: 153, 152 and 143 s). The baselines skipped it.
- `ci-with-host-slots` granted 4 cores (2 of 12 leases) against 10 in the baselines and the
  replay, so there were three lanes.

The trace (`evidence/flip-client-android-temp/flip-3603-protected-contracts-144736625257.trace.log`,
extracted by delivery-sol) shows lane member sums of 693, 689 and 728 s (2,110 s of lane work),
a serial stream of 376 s and a Docker cohort of about 19 s, so the step was bound by total lane
work at that width. With the pre-change manifest the two moved members (408 and 195 s) would have
run in the serial stream, about 979 s, against about 502 s per lane. That puts the old layout at
roughly 1,000 s under the same conditions; this is an estimate from one trace, not a measurement.
The step's wall time depends on the width the slot pool grants at the time.

Arm 3 failed in `redeploy_post_deploy_housekeeping_test.sh` case 10 ("wrapper wait not logged").
That member is a parallel lane in the unchanged baseline. The fixture held the lock for 3 s; at
load average 64 the Python request wrapper started after the holder released it and took the lock
without waiting. delivery-sol reproduced the failure with a 4 s Python startup delay and fixed the
fixture in Flip #3605 (`5323938ffc`); the production wrapper is unchanged.
