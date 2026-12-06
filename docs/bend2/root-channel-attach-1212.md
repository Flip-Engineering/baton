# Attach the operator roots

This procedure attaches the operator's Claude Code and Codex conversations to
the runtime, flip, riff and film orchestra databases. It preserves each
database's unread messages. Run it after the release containing the root relay
and its coordinator changes is installed on the database host.

## Orchestra entries

| Orchestra | Claude Code MCP name | Codex MCP name | Database |
| --- | --- | --- | --- |
| runtime | `baton-runtime` | `baton-runtime` | `/mnt/nvme4tb/ci-runners/baton2-native-homelab/retained/baton-account-credits-793-702-20261017T0106Z/orchestra.db` |
| flip | `baton-flip` | `baton-flip` | `/mnt/nvme4tb/ci-runners/baton2-native-homelab/retained/flip-brusharena-research-20261019/orchestra.db` |
| riff | `baton-riff` | `baton-riff` | `/mnt/nvme4tb/ci-runners/baton2-native-homelab/home/.local/share/baton2/research/riff-backlog-20261019/orchestra.db` |
| film | `baton-film` | `baton-film` | `/home/atari2036/render-fframes-port-20261016/baton/orchestra.db` |

## Claude Code root

Set `ROOT_SESSION` to the existing Claude Code conversation ID and
`COORDINATOR` to the installed Baton executable on the database host. Attach
that same conversation to each orchestra before starting the MCP server:

```sh
ssh -T homelab "exec '$COORDINATOR' '/mnt/nvme4tb/ci-runners/baton2-native-homelab/retained/baton-account-credits-793-702-20261017T0106Z/orchestra.db' attach operator claude-code '$ROOT_SESSION' ''"
ssh -T homelab "exec '$COORDINATOR' '/mnt/nvme4tb/ci-runners/baton2-native-homelab/retained/flip-brusharena-research-20261019/orchestra.db' attach operator claude-code '$ROOT_SESSION' ''"
ssh -T homelab "exec '$COORDINATOR' '/mnt/nvme4tb/ci-runners/baton2-native-homelab/home/.local/share/baton2/research/riff-backlog-20261019/orchestra.db' attach operator claude-code '$ROOT_SESSION' ''"
ssh -T homelab "exec '$COORDINATOR' '/home/atari2036/render-fframes-port-20261016/baton/orchestra.db' attach operator claude-code '$ROOT_SESSION' ''"
```

Run `bend2/scripts/root-channel-config.mjs` on the database host once per
database. Save each printed entry on the Mac in the Claude Code MCP
configuration. Pass the matching server name and `--resume` ID:

```sh
node bend2/scripts/root-channel-config.mjs DATABASE COORDINATOR --session operator --resume ROOT_SESSION --ssh homelab --name baton-runtime
```

Use each table path with its matching server name. Start the existing
conversation with all four servers enabled:

```sh
claude --resume ROOT_SESSION --mcp-config FILE --dangerously-load-development-channels server:baton-runtime server:baton-flip server:baton-riff server:baton-film
```

The remote conductor sends one complete unread message at a time. Calling
`baton2_delivery` records the read and lets the next unread message be sent.

## Codex root

Use the same Codex `CODEX_HOME` for the app-server daemon, TUI and relay. Select
the existing root thread ID and retain it as `ROOT_THREAD`. Register its thread
in each database before starting the relay. Run these
commands from the Mac, substituting the installed coordinator and database
paths from the table:

```sh
ssh -T homelab 'exec COORDINATOR DATABASE attach operator codex ROOT_THREAD ""'
```

On the Mac, register one MCP server per database. `RELAY` is the checkout path
that contains `bend2/scripts/codex-root-relay.mjs`; the other paths are on the
database host.

```sh
codex mcp add baton-runtime -- node RELAY/bend2/scripts/codex-root-relay.mjs --ssh homelab --database DATABASE --coordinator COORDINATOR --conductor CONDUCTOR --session operator --thread ROOT_THREAD
codex mcp add baton-flip -- node RELAY/bend2/scripts/codex-root-relay.mjs --ssh homelab --database DATABASE --coordinator COORDINATOR --conductor CONDUCTOR --session operator --thread ROOT_THREAD
codex mcp add baton-riff -- node RELAY/bend2/scripts/codex-root-relay.mjs --ssh homelab --database DATABASE --coordinator COORDINATOR --conductor CONDUCTOR --session operator --thread ROOT_THREAD
codex mcp add baton-film -- node RELAY/bend2/scripts/codex-root-relay.mjs --ssh homelab --database DATABASE --coordinator COORDINATOR --conductor CONDUCTOR --session operator --thread ROOT_THREAD
```

`--ssh` may be repeated. The relay connects through the first host that
answers and tries the remaining hosts in order when one is unreachable, so a
LAN address and a Tailscale address for the same database host keep delivery
up when one route is down:

```sh
codex mcp add baton-runtime -- node RELAY/bend2/scripts/codex-root-relay.mjs --ssh atari-homelab-lan --ssh atari-homelab --database DATABASE --coordinator COORDINATOR --conductor CONDUCTOR --session operator --thread ROOT_THREAD
```

Set each command's `DATABASE` to the matching table row. Set `COORDINATOR` and
`CONDUCTOR` to the installed executable and `mcp-conductor.mjs` paths on the
database host. Start the managed app-server and resume the selected root thread:

```sh
codex app-server daemon start
codex resume ROOT_THREAD
```

The managed app-server owns the thread resumed by the TUI.

### Root conversation identity

The relay resolves the root conversation in this order:

1. `--thread ID`, when given.
2. `CODEX_THREAD_ID` in the relay's environment, when Codex sets it for the
   processes it launches. Whether Codex sets it for MCP server processes has
   not been confirmed.
3. The conversation recorded for the session by `attach`. The conductor names
   it in each notification (`meta.thread`).

In cases 1 and 2 the conductor refuses a conversation that differs from the
recorded one, so a relay launched for another thread does not connect. In
case 3 the conductor follows the record: every 5 seconds, and when it sends a
notification, it compares the recorded conversation with the one it serves.
After `attach` records another conversation (which clears the endpoint), the
conductor registers its delivery endpoint for the new conversation and sends
the oldest unread message with the new thread, without a relay restart.

`--register` lets a relay record its own conversation. When the session has no
recorded conversation and the relay named one (case 1 or 2), the conductor
runs the equivalent of `attach SESSION codex THREAD ""` before connecting. A
recorded conversation of any harness is never replaced; the conductor refuses
to start and the operator attaches the Codex conversation explicitly. Use
`--register` only for a relay that is configured for the root, because a global
MCP entry starts a relay for every thread and the first one to register would
become the root.

The relay keeps the SSH conductor stream open. For each complete notification
it opens `codex app-server proxy` under the relay's `CODEX_HOME`, which finds
the running app-server's control socket on each delivery without a stored
address. The proxy copies raw bytes to that socket, which speaks HTTP and then
WebSocket. The relay sends an HTTP Upgrade request, requires status 101, and
exchanges masked JSON text frames, answering pings. The relay then:

1. Waits until `thread/loaded/list` contains the root thread. It queues nothing
   before that.
2. Takes the per-thread lock and reads the thread's newest turn and its item
   IDs with `thread/turns/list`.
3. Still under the lock, scans the turns for a copy of the notification left by
   an earlier attempt. The scan stops after the turn of the last recorded read,
   which the relay stores per database and thread; a leftover copy is always
   newer than that turn, so the scan does not grow with the age of the thread.
4. Runs `codex queue` with the complete notification when no copy was found
   and no relay has recorded a queue for it. For a recorded queue, the relay
   retries only after the app-server reports the submission absent and the
   thread idle, followed by a history scan that finds no copy.
5. Releases the lock and polls the thread for a new `userMessage` with the
   complete notification text. While waiting it periodically repeats the
   provider queue and history checks under the thread lock.
6. Calls the conductor's `baton2_root_delivery` with the thread, the complete
   notification, and the turn and item IDs that returned it.

The conductor then sends the relay a `baton/rootThreadItem` request with those
IDs. The relay reads that item from the thread and returns its type and text.
The conductor records the read only when the item is a `userMessage` that holds
the complete notification. The relay then records the delivered turn as the
scan boundary for later deliveries. This advances delivery to the next unread
message.

If the connection to the app-server is lost during the locked section (steps
2-4), the section fails, the lock is released, and the delivery retries from
the unread message. A connection lost at any other step is opened again and
the delivery continues, for as long as the SSH conductor is open. Other relay
contexts waiting on the lock proceed while a delivery waits in step 5 or 6.

When the conductor names a different conversation, for example after a
re-binding, the relay stops the delivery that is waiting on the previous
conversation and delivers the new notice. The earlier message stays unread. The
conductor does not record a read that arrives from the previous conversation,
and the relay does not treat that refusal as a failed delivery when the
conversation changed while it waited for the answer.

If the SSH
conductor connection is lost after it was established, the relay opens it again
every 2 seconds while Codex keeps the relay running, and the conductor sends the
oldest unread message on each new connection, including a connection lost
while the relay was reading a thread item for the conductor. A conductor that cannot be started
or initialized the first time ends the relay with status 1, as does a failed
delivery such as a queue error or refused read evidence. The refusal text names
the first custody condition that failed. Queue
acceptance does not record a read. A notification queued during a long turn
stays unread until the thread returns it. If the relay closes first, the next
relay checks the recorded submission against the provider queue and thread
history. A pending submission or an active turn keeps the relay waiting for
the returned item.

## Read the existing backlog

Leave all unread messages in place. Keep each relay connected while it queues
the oldest complete message and records its read. The conductor then sends the
next unread message. Continue until each database reports no owed operator
input. Use `status` to inspect owed counts; do not use `pending`, `inbox` or
age-based updates as a backlog-clearing step because those operations record
reads.
