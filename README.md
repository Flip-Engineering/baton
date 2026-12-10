# Baton

**Coordinate native coding agents from assignment through review and Git integration.**

Baton gives separate agent conversations a recorded coordination workflow. A
coordinating agent can delegate implementation, tests, and review, receive each
session's reports and questions, continue its saved conversation, and integrate
reviewed commits from independent Git worktrees.

Each agent can select its own native client and model. Current `main` supports
Codex, Claude Code, OMP (Oh My Pi), Muse, DeepSeek Harness, and Antigravity CLI.
Clients provide their account access and conversation history; Baton records
complete assignments, parent relationships, reads, and execution results in SQLite.

[Start](#start-a-task) · [Architecture](#architecture) · [Team modes](#compare-alternative-implementations) · [Engineering example](#engineering-example) · [Contribute](#development-and-contributions)

## Start a task

Install the [Darwin arm64 2.0.0 release](https://github.com/Flip-Engineering/baton/blob/e6a56295f0f407ee6993d9d99ba158696d28f7be/docs/bend2/installation.md#install-or-update-a-published-release),
or follow [current source installation](docs/bend2/installation.md) for other hosts
and development packages. The release includes Codex, Claude Code, OMP, and Muse;
current source adds the DeepSeek Harness and Antigravity adapters.

Authenticate the selected client and choose a model available to its account.
This read-only example uses Codex; replace `MODEL` and the existing repository path:

```sh
baton dispatch 'Delegate source and CI inspection to separate Players, review their reports, and explain how to run this project.' \
  --project /absolute/path/to/repository --harness codex --model MODEL --effort high
```

Dispatch records the complete task, configures the native session, and returns
its actual setup and delivery results with inspection commands. Continue that
conversation with `dispatch --to PLAYER`; read complete operator reports with
`baton --project /absolute/path/to/repository as operator inbox`. The
[installation and client details](#installation-and-native-clients) cover package
requirements, account profiles, and retained state.

## Orchestra and activity

![Recorded Conductor, implementation, test, and review conversations in the Orchestra view](.github/assets/orchestra-demo.png)

This is the actual Orchestra view for a public-safe fixture run. Separate native
Players produced an implementation and independent tests. A reviewer continued
its saved conversation to check their composed candidate. Checked landings
produced a `main` tree identical to the reviewed tree, and the Conductor verified
its advertisement by the fixture's local Git remote.

The view exposes recorded parent links, team membership, activity, and message
references. The [engineering example](#engineering-example) below contains the
reproducible task, behavior, and actual command result.

## Architecture

Baton runs the coordinating processes and native agents on one host. A native
client supplies the model connection, account configuration, tools, and saved
conversation. Baton associates that conversation with a logical Player, its
workspace, assignment, parent, and recorded execution.

```mermaid
flowchart LR
    A["Conductor<br/>native conversation"]
    B["Baton commands<br/>CLI / MCP"]
    S[("SQLite<br/>tasks · messages · reads<br/>assignments · native identities")]
    O["Session receiver<br/>process owner and observer"]
    N["Native coding client<br/>start / resume / steer"]
    W["Player worktree<br/>source and commits"]
    G["Git operations<br/>selected checks · landing · push"]
    A -->|semantic actions| B
    B -->|transaction| S
    B -->|wake after commit| O
    O --> N
    N -->|inbox / report / completion request| B
    N -->|edit and commit| W
    O -->|native events and result| B
    B -->|wake recorded coordinator| A
    B --> G
    G -->|inspect and integrate| W
    classDef native fill:#edf5ff,stroke:#496d96,color:#172c45
    classDef runtime fill:#eef5ee,stroke:#557b5a,color:#203d24
    class A,N,W native
    class B,S,O,G runtime
```

The Bend coordinator implements message routing, assignment decisions, retained
execution state, and Git integration. Host bindings perform SQLite, filesystem,
and process operations. The JavaScript dispatch frontend resolves project
settings and native setup through coordinator commands; packaged adapters and
the browser view provide additional client interfaces. A complete installation
includes these helpers and their recorded dependencies.

### Native conversations and recorded lineage

A Player's logical identity connects its task, parent, worktree, native
conversation, and reports. Requested harness/model/effort and observed native
values have separate fields. A Conductor can inspect those records before
continuing a session or changing its route.

An agent supplies actions such as `inbox`, `report`, `guide`, and
`completion-request`. Baton resolves the current project, Player, coordinator,
assignment, and review request from recorded context and generates new action
identities. Explicit selectors support intentional inspection and integrations.
Named actions return the actual arguments, complete streams, and process status.

A **Principal Conductor** coordinates the overall task. An **Associate
Conductor** coordinates delegated work and can recruit its own Players. An
**Ensemble** records a team and its communication policy; a **Section** groups
its members by capability. One coordination database represents an **Orchestra**.
The [command guide](docs/bend2/agent-commands.md) explains these controls.

### Durable input and live process ownership

Dispatch stores complete input and setup results. Message admission commits
before Baton invokes the recipient's recorded endpoint. A complete owned read
records the receiving native attempt and conversation; successful native
settlement records handling and delivers the turn report to its coordinator.
The report remains available for review after that turn ends.

SQLite serializes coordination writes while independent native sessions execute
concurrently. Per-session ownership serializes turns within one conversation.
The retained owner and observer paths preserve native output, process results,
and pending input through the supported recovery operations. A crash can repeat
a wake or delivery; owed work is derived from the database's retained records.

`resume --session PLAYER` retries delivery through that Player's recorded
receiver. New task text sent with `dispatch --to PLAYER` continues an open
assignment. Explicit stops remain effective. Recovery also depends on retaining
the native client's conversation storage, database companion files, logs, and
recorded workspaces. [Recovery](docs/bend2/receive-recovery-example.md) and
[qualification boundaries](docs/bend2/readiness.md) describe the measured cases.

### Git isolation and checked landing

`recruit` creates a branch and worktree from a selected base; `join` registers an
existing workspace. Separate worktrees give contributors independent source
state. Each process still has its service user's filesystem permissions.

A checked landing prepares a candidate and runs the selected check files on
both target and candidate. Failure identities include the file, test, failure type, and semantic code. A new candidate failure blocks the landing; incomplete results retain their
cause and evidence. A target movement requires checking against the current tip.
The Conductor chooses the check program and selection.

Landing updates the integration branch. Publication to a named Git remote is an
explicit operation with its own result. Player branches, worktrees, native
conversations, and retained reports remain available after integration. See the
[Git command reference](bend2/README.md#low-level-coordinator-storage).

## Compare alternative implementations

An Ensemble can evaluate several solutions to the same task. `branch start`
snapshots a settled Player's workspace, creates separate worktrees and fresh
native conversations, and records the task inputs and selected knowledge at that
boundary. Each alternative retains its own configuration and evaluation results.

The evaluator returns an acceptance decision and numeric score. `branch evaluate`
records its complete output and process status. `branch select` can choose the
unique accepted best score after every branch settles successfully, or record
an explicit Player selection and reason. `branch continue` resumes the selected
Player's existing conversation and workspace. The other branches remain
available for inspection.

Players of one Conductor exchange messages directly, and so do Conductors of
one tier. A tight Ensemble extends direct messages to members with different
coordinators; a loose Ensemble separates its members. The [branching guide](docs/bend2/branching-ensembles.md)
covers evaluator arguments, snapshot boundaries, selection, and recovery.

## Share findings with their evidence

A finding records its author, claim, evidence, and limits. Named, typed relations
connect findings to source and reports. Holdings make sharing explicit at the
Individual, Ensemble, and Orchestra levels; the destination owner reviews and
admits a promotion into its scope.

The demo produced a useful detail: lowercase **before** ASCII filtering. The
Kelvin sign lowercases to ASCII `k`; a dotted capital I lowercases to `i` plus a
combining mark, which the filter then handles. The reviewer read the retained
report supporting that behavior, admitted the promoted finding into its own
holding, and followed its `SupportedBy` relation back to the complete report.

`knowledge read` retrieves scoped holdings. `knowledge record`, `relate`, and
`promote` retain authored content and sharing decisions in the same coordination
database. The [knowledge command interface](docs/bend2/agent-commands.md#knowledge-and-project-reads)
and [knowledge design](docs/bend2/knowledge-context-2026-09-29.md) describe fields,
visibility, and destination-owner notification.

## Engineering example

The fixture asks for a string-only URL-label normalizer. It turns
`"  Hello, Baton!  "` into `"hello-baton"`, returns an empty string for
punctuation-only input, and raises `TypeError` for non-strings. The full contract
is to strip surrounding whitespace, lowercase, replace each contiguous run
outside ASCII `a-z` and `0-9` with one hyphen, then strip boundary hyphens.

### Work and review

In the demonstration, the implementation Player owned `slug.py`. The test Player
received the contract and the original base commit and owned `test_slug.py`.
Its worktree still contained the original implementation, so its failing tests
identified the missing behavior directly. Independent source review ran
concurrently with the test work. The reviewer then continued its native
conversation to inspect and execute the composed candidate.

```mermaid
flowchart TD
    C["Conductor<br/>assignment and original base"]
    I["Implementation Player<br/>slug.py · separate worktree"]
    T["Test Player<br/>test_slug.py · separate worktree"]
    LI["Selected target/candidate checks<br/>implementation landing"]
    P["Composed candidate<br/>both committed contributions"]
    R["Independent reviewer<br/>continue saved conversation"]
    LT["Selected target/candidate checks<br/>tests landing"]
    M["main<br/>same source tree as reviewed candidate"]
    C -->|dispatch| I
    C -->|dispatch| T
    I --> LI
    I --> P
    T --> P
    P --> R
    LI --> LT
    R -->|review report| LT
    LT --> M
    classDef agent fill:#edf5ff,stroke:#496d96,color:#172c45
    classDef source fill:#f4f0e8,stroke:#897650,color:#342a18
    class C,I,T,R agent
    class LI,P,LT,M source
```

The Conductor used the ordinary agent command interface. With `REPO` and `CHECK`
set to the fixture repository and its absolute check-script path, the final
landing was:

```sh
baton land --session tests-codex --repo "$REPO" --target main \
  --check "$CHECK" --files test_slug.py
```

The command returned a completed action with `waitStatus: "exit 0"`. Its retained
`stdout` was:

```json
{"status":"landed","target":"main","commit":"ae027cbeda34927ea5b6fecaffa9be1f62c68473"}
```

The independent review passed on candidate `4d751d2`. The final unittest run
passed, and the reviewed and published source trees were identical. These are
separate observations: a Player's completion request, a review decision, a
checked landing, and an advertised remote ref each have their own result.

### Reproduce the result

Create a fresh fixture with the setup block below, authenticate Codex, and
choose a model available to that account. Then start a Conductor on that fixture.
Replace `MODEL` and the absolute project path. Dispatch accepts complete text,
standard input, or an existing UTF-8 file.

```sh
baton dispatch --stdin --project /absolute/path/to/repository \
  --to slug-demo --new --harness codex --model MODEL --effort high <<'TASK'
Implement a string-only URL-label slug function. Strip whitespace, lowercase,
replace each run outside ASCII a-z and 0-9 with one hyphen, and trim boundary
hyphens. Empty or punctuation-only strings produce ''. Non-strings raise TypeError.
Delegate implementation and contract tests to separate Players and worktrees
from the original base. Use this Conductor's authenticated Codex route for them.
Run independent read-only review concurrently with test work, then continue that
reviewer to check the composed candidate. Commit the contributions and use
checked landing into main with test_slug.py and the repository's absolute
check-unittest.sh path. Verify the final suite and report the commits, review,
landing results, and remaining work. Publish only to the fixture's local origin.
TASK
```

The JSON dispatch result includes its actual setup and admission outcomes and
commands for inspecting the recorded input, session, and turns. An operator reads
complete reports with:

```sh
baton --project /absolute/path/to/repository as operator inbox
```

Within the launched native sessions, `baton inbox` reads owed input,
`baton report --text TEXT` sends findings to the recorded coordinator, and a
subordinate uses `baton completion-request --text SUMMARY` when ready for review.
The coordinator reviews the report and changes, then confirms the current request
or sends concrete guidance. The [agent command guide](docs/bend2/agent-commands.md)
contains the full interface and named batch syntax.

<details>
<summary>Create a small repository for this workflow</summary>

Use a fresh directory on the agent host, with Git identity configured and Python
3 available. This creates the original implementation, its smoke test, the
canonical selected-test runner, and a local bare publication target:

```sh
mkdir baton-slug-demo
cd baton-slug-demo
git init -b main
printf 'def slug(value):\n    return str(value).strip().lower()\n' > slug.py
cat > test_slug.py <<'PY'
import unittest
from slug import slug

class SlugTests(unittest.TestCase):
    def test_lowercase(self):
        self.assertEqual(slug('Baton'), 'baton')
PY
printf '__pycache__/\n' > .gitignore
curl -fsSL https://raw.githubusercontent.com/Flip-Engineering/baton/49f62863d5bd142099f0b434a9e4a6d6e19765c5/bend2/scripts/check-unittest.sh \
  -o check-unittest.sh
git add slug.py test_slug.py .gitignore check-unittest.sh
git commit -m 'Add label normalization fixture'
git init --bare ../baton-slug-origin.git
git remote add origin ../baton-slug-origin.git
git push -u origin main
```

Use this directory's absolute path in the dispatch command. Inspect the returned
reports and the final `python3 -m unittest -v test_slug.py` result. Model-authored
commits and reports vary; the function's contract supplies the acceptance cases.

</details>

<details>
<summary>About the demonstration and capture</summary>

The image is an unmodified Orchestra hierarchy captured from a fresh,
public-safe fixture on a Linux runner. Successful implementation, test, and
review work used native Codex sessions. The test task was reassigned to an
available Codex Player; its original base and independent ownership were
preserved. Requested Codex model settings were recorded separately from its
native events, which supplied no observed model name.

The run used an installed source distribution with source tree
`ea43d073b84e35ef434fe6f0f6beb0c7ba630c69`. Implementation commit `96ea16f` and
test commit `1459362` were composed for review; final fixture commit `ae027cb`
was pushed to a local bare remote. The source, native outputs, messages, complete
reads, review, and landing results were retained. This demonstration has its own source and runtime scope. The
[engineering receipts](https://github.com/Flip-Engineering/baton/pull/1554#issuecomment-7359645690)
record the complete source, review, process, and publication evidence.

</details>

## Installation and native clients

This README describes `main`. Select an installation by its source and host:

| Installation | Scope and instructions |
| --- | --- |
| [Published Baton 2.0.0](https://github.com/Flip-Engineering/baton/releases/tag/baton2-v2.0.0) | Darwin arm64 archive, manifest, and `SHA256SUMS`; source `e6a56295`. Use the [matching release installer](https://github.com/Flip-Engineering/baton/blob/e6a56295f0f407ee6993d9d99ba158696d28f7be/docs/bend2/installation.md#install-or-update-a-published-release). |
| Current source and development packages | The [installation guide](docs/bend2/installation.md) covers the receiver layout, package checks, required REPL compiler and bundled Bun runtime, and host compiler/SQLite prerequisites. Linux and other architectures use source builds and platform-specific qualification. |

The public 2.0.0 package supports Codex, Claude Code, OMP (Oh My Pi), and Muse.
Current `main` also includes DeepSeek Harness and Antigravity CLI adapters.
The native client supplies its model access and saved conversations. The Codex
adapter enforces ChatGPT subscription login; other clients use their configured
subscription or provider credentials. Available models and usage terms follow
those accounts. [Harness setup](docs/bend2/harness-setup.md) covers executable
selection, authentication, account profiles, and client-specific protocols.

Git supplies repository operations. Node.js 22.15 or later supports the packaged
adapters and Git identity helper. Release installation uses Python 3 for manifest
checks. Retain each complete versioned installation used by running receivers;
keep databases, native conversations, and mutable logs at their recorded paths.
The [release notes](https://github.com/Flip-Engineering/baton/releases/tag/baton2-v2.0.0)
state the archive's qualification scope.

## Development and contributions

The native coordinator is written in Bend. Develop on `main`, read
[AGENTS.md](AGENTS.md) for source and prose rules, and follow
[CONTRIBUTING.md](CONTRIBUTING.md) for environment setup and publication.

Build dependencies include Bend 2.0.25 with its libraries, clang, SQLite
development headers and libraries, Python 3, Node.js, and Git. Run compilation,
builds, and tests on remote validation runners. On a prepared runner:

```sh
BEND=/absolute/path/to/bend sh bend2/scripts/build-native.sh
BEND=/absolute/path/to/bend sh bend2/scripts/check-native.sh
```

Select checks for the affected behavior and retain the exact source and
toolchain, complete output, and actual exit status. Pull requests carry the
change and its validation evidence. The
[generated package-command reference](docs/bend2/native-artifacts.md#package-command-options)
comes from the command's own help. Regenerate source-backed documentation with
`uv run --no-project docs/source_docs.py` on the runner; the
[source documentation workflow](.github/workflows/source-docs.yml) checks it.

| Further reading | Contents |
| --- | --- |
| [Architecture](docs/bend2/architecture.md) | Coordinator modules, native protocols, ownership, and recovery boundaries. |
| [Orchestra view](bend2/ui/orchestra/README.md) | Live agents, activity, complete messages, and scoped knowledge in a browser. |
| [Messaging](docs/bend2/messaging.md) | Hierarchy and peer routes, reads, handling, and retry behavior. |
| [Native artifacts](docs/bend2/native-artifacts.md) | Packaging, exact-source qualification, and extracted use. |

Use [GitHub issues](https://github.com/Flip-Engineering/baton/issues) for defects
and proposed work, and [SECURITY.md](SECURITY.md) for security reports.

## License

Baton uses the [Apache License 2.0](LICENSE). [NOTICE](NOTICE) records project
attribution. The Bend compiler and runtime retain their
[upstream license](docs/bend2/reference/upstream/LICENSE).
