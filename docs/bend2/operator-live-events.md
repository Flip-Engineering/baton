# Live operator seat events

The Baton seat-home follower observes committed updates in the seat databases.
It uses Git directory notifications to discover new databases and Baton database
subscriptions for committed messages. Its timer evaluates deadlines such as a
silent native and an overdue completion request. SQLite commit subscriptions
have no event for elapsed time or native stdout writes, so these checks run
inside the follower.

A first start with an empty cursor records the existing seat positions. A restart
resumes the retained cursor, including events produced while the operator was away.
The follower recovers committed native ends from the database change history
when a later attempt already replaced the ended attempt.
The follower sends events over a private Unix socket. The local Baton MCP bridge
opens that socket through SSH stdio and emits Claude Code Channel notifications.
Claude wakes when an event arrives while the session is idle. A busy session
can handle the queued events on its next turn.

Claude Code's channel protocol uses one-way notifications. The bridge observes the
native transcript named at launch. After Claude writes a channel input to that
transcript, the bridge acknowledges it and the follower removes it from the
existing cursor. On reconnect, the bridge compares retained event identities
with the transcript before injecting input. Keep the same transcript when
resuming the operator. Receipt establishes that the event entered the native
conversation. Completion review is a separate Baton action.

This receipt uses Claude Code's channel-origin transcript format, exercised with
Claude Code 2.1.332. Keep the transcript available and run a report and a restart
check when upgrading Claude Code. The [channel reference](https://code.claude.com/docs/en/channels-reference#notification-format)
documents the transport behavior and development-channel requirements. Ordinary
hooks add context at lifecycle boundaries. An asynchronous wake hook exits after
one wake. Background commands and Monitor watches also have ending conditions.
The channel keeps one subscription open for the session.

## Install on the homelab

The lead performs the steps below after telling the owner which Claude Code
session will load the Baton MCP entry and skill. Run each block on its named
machine. Wait for the active seats to finish their turns before changing followers.

From the Mac, open the homelab shell:

```sh
ssh atari-homelab-lan
```

On the homelab, verify and stage the release beside the current one:

```sh
baton_home=/mnt/nvme4tb/ci-runners/baton2-native-homelab/home
baton_stage=$baton_home/worktrees/baton-seat-batonlive-20261130-20261126/.scratch/lead-live-events/release
baton_release=$baton_home/.local/share/baton2/releases/2.0.25-lead-live-events
baton_state=/mnt/nvme4tb/agent-scratch/baton-operator
sudo -n -u batonci bash -eu -c 'cd "$1"; sha256sum -c SHA256SUMS' bash "$baton_stage"
sudo -n -u batonci test ! -e "$baton_release" &&
  sudo -n -u batonci cp -a "$baton_stage" "$baton_release"
sudo -n -u batonci install -d -m 0700 "$baton_state/channel"
```

To undo staging, move the side-by-side directory to a retired name after stopping
the follower and closing the Mac connection.

Stop the old waiter from the lead session and let it finish reading any output it
has already returned. On the homelab, verify the follower PID and stop that
process. The second command waits for the selected process to finish shutting down.

```sh
baton_old_pid=$(cat "$baton_state/follower.pid")
ps -p "$baton_old_pid" -o user=,pid=,args=
sudo -n -u batonci bash -eu -c '
  old_pid=$1
  old_state=$2
  tr "\000" "\n" < "/proc/$old_pid/cmdline" | grep -Fx -- --follow >/dev/null
  tr "\000" "\n" < "/proc/$old_pid/cmdline" | grep -Fx -- "$old_state/root-cursor.json" >/dev/null
  kill -TERM "$old_pid"
  while test -r "/proc/$old_pid/stat"; do
    case "$(ps -p "$old_pid" -o stat=)" in ""|Z*) break ;; esac
    sleep 1
  done
  mv "$old_state/follower.pid" "$old_state/channel/legacy.pid"
' bash "$baton_old_pid" "$baton_state"
```

Transfer the old cursor and any event lines the old waiter had yet to print.
The line count comes from the waiter's cursor. The migration preserves the
old files and deduplicates identical event keys in its input.

```sh
baton_seen=$(cat /home/atari2036/agent-work/fable-intra-turn/lead-state/seat-events-jsonl.cursor)
sudo -n -u batonci python3 -I - "$baton_state" "$baton_seen" <<'PY'
import json
import os
from pathlib import Path
import sys

os.umask(0o077)
state = Path(sys.argv[1])
seen = int(sys.argv[2])
legacy = json.loads((state / 'root-cursor.json').read_text())
assert legacy['version'] == 1
legacy['initialized'] = True
with (state / 'events.jsonl').open() as events:
    for line_no, line in enumerate(events, 1):
        if not line.strip() or line_no <= seen:
            continue
        event = json.loads(line)
        entry = legacy['databases'][event['database']]
        pending = entry.setdefault('pending', [])
        if not any(previous['key'] == event['key'] for previous in pending):
            pending.append(event)
with (state / 'channel/cursor.json').open('x') as output:
    json.dump(legacy, output)
    output.write('\n')
PY
sudo -n -u batonci chmod 0600 "$baton_state"/events.jsonl "$baton_state"/root-cursor.json
sudo -n -u batonci find "$baton_home/worktrees" -mindepth 3 -maxdepth 3 \
  -type d -path '*/.git/baton2' -user batonci -exec chmod 0700 {} +
```

Skip the migration when installing for a new operator with no previous cursor.
The follower creates a private cursor and starts at the current seat positions.
Launch new seats with a private umask so their message files stay within the seat
account. The operator uses its existing SSH and `sudo -u batonci` access.

Start the follower from the staged release:

```sh
sudo -n -H -u batonci bash -eu -s -- "$baton_home" "$baton_release" "$baton_state/channel" <<'SH'
baton_home=$1 baton_release=$2 baton_channel=$3
umask 077
export PATH="$baton_home/.local/bin:/usr/local/bin:/usr/bin:/bin"
cd "$baton_channel"
setsid nohup /usr/bin/flock -n -F "$baton_channel/lock" \
  "$baton_home/.local/bin/node" "$baton_release/libexec/baton2/mcp-seat-home.mjs" \
  --follow "$baton_home/worktrees" "$baton_release/bin/baton" operator \
  "$baton_channel/cursor.json" "$baton_channel/operator.sock" \
  >>"$baton_channel/follower.log" 2>&1 </dev/null &
printf '%s\n' "$!" > "$baton_channel/follower.pid"
SH
sudo -n -u batonci bash -eu -c '
  ps -p "$(cat "$1/follower.pid")" -o pid=,args=
  test -S "$1/operator.sock"
' bash "$baton_state/channel"
```

If the socket check runs before startup completes, read the recorded PID and
`channel/follower.log` before retrying that check. Keep the cursor when
restarting the follower. The Mac MCP bridge reconnects to the same socket.

## Configure the Mac session

Use a logged-in Claude Code release with Channels enabled. Team and Enterprise
accounts require their organization setting. A custom channel uses Claude
Code's development-channel opt-in. Open the operator's existing project
directory and set `baton_transcript` to the exact JSONL path of the conversation
Claude Code will resume. The filename contains the session ID.

```sh
umask 077
baton_remote=atari-homelab-lan
baton_home=/mnt/nvme4tb/ci-runners/baton2-native-homelab/home
baton_release=$baton_home/.local/share/baton2/releases/2.0.25-lead-live-events
baton_socket=/mnt/nvme4tb/agent-scratch/baton-operator/channel/operator.sock
baton_local="$HOME/.claude/baton-operator"
baton_skill="$HOME/.claude/skills/baton-operator"
baton_transcript='/absolute/path/to/the/existing/Claude/session.jsonl'
baton_session=$(basename "$baton_transcript" .jsonl)
test -f "$baton_transcript"
chmod 0600 "$baton_transcript"
baton_node=$(command -v node)
"$baton_node" --version
install -d -m 0700 "$baton_local" "$baton_skill"
ssh -T -o BatchMode=yes "$baton_remote" \
  "sudo -n -u batonci cat '$baton_release/libexec/baton2/mcp-seat-home.mjs'" \
  > "$baton_local/mcp-seat-home.mjs"
ssh -T -o BatchMode=yes "$baton_remote" \
  "sudo -n -u batonci cat '$baton_release/share/baton2/skills/baton-operator/SKILL.md'" \
  > "$baton_skill/SKILL.md"
python3 - "$baton_local" "$baton_transcript" "$baton_node" "$baton_remote" \
  "$baton_home" "$baton_release" "$baton_socket" <<'PY'
import json
from pathlib import Path
import shlex
import sys

local, transcript, node, host, home, release, socket = sys.argv[1:]
remote = shlex.join(['sudo', '-n', '-u', 'batonci', home + '/.local/bin/node',
                     release + '/libexec/baton2/mcp-seat-home.mjs', '--connect', socket])
entry = {'command': node, 'args': [local + '/mcp-seat-home.mjs', '--bridge', transcript,
                                  '/usr/bin/ssh', '-T', '-o', 'BatchMode=yes',
                                  '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3',
                                  host, remote]}
with (Path(local) / 'mcp.json').open('x') as output:
    json.dump({'mcpServers': {'baton-seats': entry}}, output, indent=2)
    output.write('\n')
PY
claude --resume "$baton_session" --mcp-config "$baton_local/mcp.json" \
  --dangerously-load-development-channels server:baton-seats
```

Accept the native development-channel prompt. Check `/mcp` for the connected
`baton-seats` server. Ask a test seat to send a report while the lead is idle,
then close Claude. Have a test seat send a second report, resume the same Claude
session and verify that each report appears once with its full text.

The Mac MCP entry is scoped to this launch command. To undo it, close the Claude
session and resume it with the previous command. Move the two installed
directories to retired names to remove them from use. Keep the native transcript.

## Restore the old follower

Close the Mac connection first. On the homelab, inspect and stop the new follower
by its recorded PID. Keep its cursor for review.

```sh
baton_new_pid=$(sudo -n -u batonci cat "$baton_state/channel/follower.pid")
ps -p "$baton_new_pid" -o user=,pid=,args=
sudo -n -u batonci kill -TERM "$baton_new_pid"
```

The old waiter counts lines in `events.jsonl`. Before restoring it, reconcile
any events handled in Claude since cutover with the old log. The old cursor
retains its position at cutover, so the old follower can recover committed
work from that point.

```sh
sudo -n -u batonci setfacl -m u:atari2036:r "$baton_state/events.jsonl"
sudo -n -H -u batonci bash -eu -s -- "$baton_home" "$baton_state" <<'SH'
baton_home=$1 baton_state=$2
baton_old=$baton_home/.local/share/baton2/releases/2.0.25-operator-frictions-a06e4a5d8d-20261127
umask 077
export PATH="$baton_home/.local/bin:/usr/local/bin:/usr/bin:/bin"
cd "$baton_state"
setsid nohup "$baton_home/.local/bin/node" "$baton_old/libexec/baton2/root-notice.mjs" \
  --follow --root "$baton_home/worktrees" --coordinator "$baton_old/bin/baton" \
  --session operator --cursor "$baton_state/root-cursor.json" \
  --notify '["/usr/bin/python3","-I","/mnt/nvme4tb/agent-scratch/baton-operator/bin/notify-append.py","/mnt/nvme4tb/agent-scratch/baton-operator/events.jsonl"]' \
  >>"$baton_state/follower.log" 2>&1 </dev/null &
printf '%s\n' "$!" > "$baton_state/follower.pid"
chmod 0644 "$baton_state/follower.pid"
SH
```

Once the Mac acceptance check passes and the lead no longer needs the rollback
path, retire `seat-wait-events.py`, `seat-knowledge.sh`, `seat-send.sh` and
`seat-end.sh` from `lead-state`. Retain their logs and cursors with the previous
follower evidence.
