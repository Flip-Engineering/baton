<p><img src=".github/assets/logo.svg" alt="Baton" width="72"></p>

# Baton

**Coordinate coding agents across native clients, models, and Git worktrees.**

Baton assigns work to agent sessions, delivers their reports and questions,
and continues their saved conversations. A coordinating agent can recruit
other agents, delegate coordination, review committed changes, and integrate
accepted work. SQLite retains tasks, messages, session relationships, and
execution results.

[Install](#install) · [Start a task](#start-a-task) · [Coordinate a team](#coordinate-a-team) · [Documentation](#documentation) · [Contribute](#development-and-contributions)

## What you can do

- **Delegate implementation and review.** Run independent agents concurrently,
  select each agent's native client, model, and effort, and give each source
  contribution its own branch and worktree.
- **Continue work in the same conversation.** Send further task input or
  guidance, read complete reports, and resume delivery to a recorded session.
- **Coordinate several levels of work.** An agent can supervise its own team,
  review its members' results, and report to its coordinator.
- **Review and integrate changes.** Inspect contributions, compare selected
  checks on the target and candidate, land accepted commits, and publish to an
  explicit Git remote.
- **Share findings with evidence.** Record observations and decisions, retrieve
  scoped knowledge, and promote reviewed findings to another agent or team.
- **Inspect activity.** Read assignments, messages, turns, and workspaces through
  the CLI, MCP tools, or the optional [Orchestra browser view](bend2/ui/orchestra/README.md).

Baton runs agent processes on one host with that user's filesystem access.
Native clients provide model access, authentication, and conversation storage.
The Codex adapter uses ChatGPT subscription login; other routes use their
client's configured account or provider credentials. Model availability and
usage terms follow those accounts. See [harness setup](docs/bend2/harness-setup.md)
for authentication, subscription profiles, and executable configuration.

## Install

### Published release

[Baton 2.0.0](https://github.com/Flip-Engineering/baton/releases/tag/baton2-v2.0.0)
provides a prebuilt **Darwin arm64** archive, a source/build manifest, and
`SHA256SUMS`. Its source is `e6a56295f0f407ee6993d9d99ba158696d28f7be`.
Use the [2.0.0 installation instructions](https://github.com/Flip-Engineering/baton/blob/baton2-v2.0.0/docs/bend2/installation.md#install-or-update-a-published-release)
to download, verify, and extract the complete package into a versioned directory,
then install the `baton` and `baton2` command links.

To download and verify the archive with [GitHub CLI](https://cli.github.com/):

```sh
gh release download baton2-v2.0.0 --repo Flip-Engineering/baton \
  --pattern '*.tar.gz' --pattern manifest.json --pattern SHA256SUMS \
  --dir "$HOME/Downloads/baton2-2.0.0"
(cd "$HOME/Downloads/baton2-2.0.0" && shasum -a 256 -c SHA256SUMS)
```

Complete extraction and command setup using the version-specific instructions
above. Keep the full extracted directory and previous versions used by running
receivers. Store mutable databases, logs, and native conversations outside the
installation directory.

Before dispatching work, install and authenticate at least one native client
under the account running Baton. Git supplies repository and worktree
operations. Node.js 22.15 or later supports the packaged adapters and Git
identity helper. The installation procedure uses Python 3 for manifest checks.

### Current source and development packages

This README describes `main`. The published archive and a package built from
current source have separate feature and dependency scopes:

| Version | Native clients and installation |
| --- | --- |
| Published 2.0.0 | Codex, Claude Code, OMP (Oh My Pi), and Muse. Use the tag-specific installer above. |
| Current `main` | Adds DeepSeek Harness and Antigravity CLI adapters. The [current installation guide](docs/bend2/installation.md) covers source staging and development packages, including the required Bend2 REPL compiler, bundled Bun runtime, and host compiler/SQLite prerequisites. |
| Proposed Mistral Vibe adapter | [Subscription and quota support is under review](https://github.com/Flip-Engineering/baton/pull/1550). Its branch has separate validation work. |

The archive's [release notes](https://github.com/Flip-Engineering/baton/releases/tag/baton2-v2.0.0)
state its qualification and remaining limits. Each native workflow and recovery
result applies to its recorded source, host, and clients. Linux and other
architectures use source builds and platform-specific qualification. Full
working-day and host-restart acceptance remain open in the
[qualification record](docs/bend2/readiness.md).

## Start a task

After installation, choose a model available in your authenticated client.
This example uses Codex and a fresh logical session named `review`. Replace
`MODEL` and the absolute repository path; the repository must already exist.

```sh
baton dispatch 'Inspect this repository and report its main entry points and test commands.' \
  --project /absolute/path/to/repository --to review --new \
  --harness codex --model MODEL --effort high
```

Baton registers the project database, configures a receiver, and delivers the
complete task to the native session. The JSON result includes the session,
input request, setup outcomes, and commands for inspecting them. Read its
actual admission and delivery results before continuing. `--command` selects
an explicit client executable. `--stdin` accepts piped task text; `--route NAME`
selects saved project settings.

From an operator terminal, inspect the session and read reports:

```sh
baton --project /absolute/path/to/repository as operator inbox
baton --project /absolute/path/to/repository as operator session review
baton --project /absolute/path/to/repository as operator attempts --session review
```

`inbox` returns complete owed messages. Within a launched agent session, Baton
resolves the current database and actor from its launch context:

```sh
baton inbox
baton report --text 'The entry points and test commands are listed in this report.'
baton completion-request --text 'The repository review is ready.'
```

Agents read their inbox as work continues. Baton records complete reads and
native turn results. A completion request asks the coordinator to review the
assignment; the coordinator can confirm it or send guidance for remaining work.
The [agent command guide](docs/bend2/agent-commands.md) describes these decisions
and the optional explicit selectors.

### Follow up and resume

Send another instruction to the recorded conversation:

```sh
baton dispatch 'Check which documented test command the CI workflow runs.' \
  --project /absolute/path/to/repository --to review
```

An open assignment receives continuation input automatically. To retry delivery
of already queued input through the recorded receiver:

```sh
baton --project /absolute/path/to/repository as operator resume --session review
```

`resume` preserves explicit stops. `resume --session review --lift-stop`
explicitly clears a stop and resumes pending input. Preserve the database and
its companion files, native conversation storage, logs, and recorded worktree
paths for recovery. The [recovery guide](docs/bend2/receive-recovery-example.md)
explains the retained process and observer behavior.

## Coordinate a team

Every agent session is a **Player**. A **Principal Conductor** coordinates the
overall task; an **Associate Conductor** coordinates delegated work. A database
represents an **Orchestra**. **Ensembles** record teams and their communication
policy; **Sections** group members by capability.

One possible assignment structure is:

```text
operator
└── lead (Principal Conductor, Codex)
    ├── implementation (Associate Conductor, OMP)
    │   ├── parser (Player, Muse)
    │   └── tests (Player, Codex)
    └── review (Player, Claude Code)
```

A Conductor can create a subordinate worktree, register its receiver, and
assign work from its launched session. The example below creates the `tests`
Player under the current Conductor. Replace the paths, model, and `BASE_COMMIT`
with an existing repository, an unused branch and worktree, an authenticated
Codex executable, and the intended starting commit:

```sh
baton recruit --session tests --harness codex --model MODEL --effort high \
  --repo /absolute/path/to/repository --branch agent/parser-tests \
  --path /absolute/path/to/worktrees/parser-tests --base BASE_COMMIT
baton receiver --session tests --command /absolute/path/to/codex \
  --output-log /absolute/path/to/logs/parser-tests.jsonl
baton dispatch --to tests --text 'Add parser regression tests. Commit the change and report the checks and remaining work.'
```

`recruit` records the current agent as parent and creates the selected branch
and worktree. `join` registers a Player in an existing shared workspace.
Independent Players run concurrently; turns within one logical session are
serialized. Subordinate reports and questions reach their coordinator. Tight
Ensemble membership permits peer communication; the [messaging guide](docs/bend2/messaging.md)
describes the routes.

After reviewing a Player's completion request and committed change, its
coordinator can confirm the work:

```sh
baton completion-confirmed --to tests
```

To request a correction, the coordinator sends guidance:

```sh
baton guide --to tests --text 'Include the failing input and the command output in the report.'
```

Confirmation ends the assignment;
Git integration is a separate operation. [Checked landing](bend2/README.md#low-level-coordinator-storage)
runs selected checks against the target and candidate and reports their
comparison. Contributions retain their branch and worktree after landing.

## Documentation

| Task | Guide |
| --- | --- |
| Configure native clients and subscription profiles | [Harness setup](docs/bend2/harness-setup.md) |
| Find CLI commands, context selection, and batch syntax | [Agent commands](docs/bend2/agent-commands.md) and [command reference](bend2/README.md) |
| Understand message delivery and review | [Messaging](docs/bend2/messaging.md) |
| Record and share findings | [Shared knowledge](docs/bend2/knowledge-context-2026-10-01.md) |
| Compare alternative implementations in separate worktrees | [Branching Ensembles](docs/bend2/branching-ensembles.md) |
| Inspect agents and messages in a browser | [Orchestra live view](bend2/ui/orchestra/README.md) |
| Use checked expressions and saved context | [Bend2 REPL](docs/bend2/repl.md) |
| Understand implementation and recovery boundaries | [Architecture](docs/bend2/architecture.md) and [terminology](docs/bend2/terminology.md) |
| Package and qualify a source build | [Native artifacts](docs/bend2/native-artifacts.md) |

## Development and contributions

The native coordinator is written in Bend. Source development uses `main`.
Read [AGENTS.md](AGENTS.md) for repository rules and
[CONTRIBUTING.md](CONTRIBUTING.md) for setup, validation, and publication.

Build dependencies include Bend 2.0.25 with its libraries, clang, SQLite
development headers and libraries, Python 3, Node.js, and Git. Compilation,
builds, and tests run on remote validation runners. On a prepared runner:

```sh
git clone https://github.com/Flip-Engineering/baton.git
cd baton
BEND=/absolute/path/to/bend sh bend2/scripts/build-native.sh
BEND=/absolute/path/to/bend sh bend2/scripts/check-native.sh
```

Select checks for the affected behavior and retain the exact source and
toolchain, complete output, and process exit results. Open a pull request with
the change and validation evidence. Use [GitHub issues](https://github.com/Flip-Engineering/baton/issues)
for defects and proposed work; follow [SECURITY.md](SECURITY.md) for security
reports.

## License

Baton uses the [Apache License 2.0](LICENSE). [NOTICE](NOTICE) records project
attribution. The Bend compiler and runtime retain their
[upstream license](docs/bend2/reference/upstream/LICENSE).
