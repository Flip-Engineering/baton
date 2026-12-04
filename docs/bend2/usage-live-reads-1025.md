# Live account usage

Baton reads the provider account selected for a seat at admission, after a
provider quota refusal, at the reset of a held window, and on
`usage-window-refresh SESSION`. A provider response that exhausts an applicable
window holds its account's owed input. The provider clock ends that hold and
Baton reads again. A hold with no reported reset is checked again in one hour.
Unrelated accounts and models remain eligible to start.

Admission reads the account before starting the seat. Codex can report that
ordinary usage is unavailable while a displayed percentage is below 100.
Claude reports each window's utilization and reset. Baton applies its Claude
hold when the provider reports 100 percent for an applicable window.

## Provider sources

### Claude Pro and Max

Claude Code's `/usage` uses `GET https://api.anthropic.com/api/oauth/usage` with
the account's OAuth access token and `anthropic-beta: oauth-2025-04-20`.
`five_hour` and `seven_day` have `utilization` in percent and `resets_at` in
ISO 8601. Fields such as `seven_day_opus` and `seven_day_sonnet` carry the same
window fields and hold only their model family. Null model windows are omitted.

On the Linux seat runner, the credential file is
`$CLAUDE_CONFIG_DIR/.credentials.json`, with `$HOME/.claude` as the default
config directory. The file holds `claudeAiOauth.accessToken`, `refreshToken`,
`expiresAt` in epoch milliseconds, and `scopes`. A named profile uses its
own config directory. Baton renews an expired login with
`POST https://platform.claude.com/v1/oauth/token`. It sends the JSON refresh
grant, Claude Code's public client ID, and the account's scopes. It saves the
returned access token, any rotated refresh token, the access expiry, and the
scopes in the same file. The replacement is owner-only and is published by
rename.

Claude Code 2.1.332 uses directory locks at `<config>/.oauth_refresh.lock` and
`<config>.lock` for refresh. Its credential-store writer takes
`<config>/.storage-write.lock`. Baton takes the same locks, rereads the file
under the locks, and checks their inode and age before sending the grant and
publishing the file. An abandoned empty lock becomes eligible for recovery
after the client's stale interval. A replacement lock belongs to its new
owner. The file reader requires the actual regular credential file in the
selected profile directory. A symlink on the final filename needs a profile
binding to the directory that owns the file.

If the exchange is rejected, run `claude auth login` with
`CLAUDE_CONFIG_DIR` set to that profile. A lost or invalid reply, or a failed
local save, can leave the token service with a newer login than the file.
Renew the login in Claude Code before doing another manual usage read.
On Linux, an unreadable Claude document has `credential` set when the login
itself needs a new sign-in: `missing` when the selected profile directory or
its credentials file does not exist, and `loginRequired` when the access token
has expired and the file holds no refresh token. Lock contention, a rejected or
lost renewal, a failed save and provider responses leave `credential` unset,
because a later read or Claude Code itself can still succeed. On macOS the field
is not set, because the login can be held in Keychain instead of the file.
`baton models` lists an account whose login needs a new sign-in under
`diagnostics` and lists no models for its routes. `subscriptions` holds the
accounts funded by a subscription whose login is set up, with their read or
unavailable allowance. Vibe accounts with API funding, or with funding that
the account read did not identify, and DeepSeek credit balances are listed
under `diagnostics`.
The Linux writer uses an unnamed staging file when the filesystem supports
it. A later locked renewal clears any owner-only staging file left by an
interruption before rename. The credential store on macOS can use Keychain.
The file reader covers file-backed profiles.
See [Claude Code commands](https://code.claude.com/docs/en/commands),
[login and credential storage](https://code.claude.com/docs/en/authentication),
[the directory lock protocol](https://github.com/moxystudio/node-proper-lockfile/blob/master/lib/lockfile.js),
and [Claude Code refresh path evidence](https://github.com/anthropics/claude-code/issues/95822).

### Codex ChatGPT subscription

Baton runs the seat's `codex app-server` with its `CODEX_HOME`. After
`initialize` and `initialized` it asks for `account/rateLimits/read`.
`rateLimits.primary` and `secondary` contain `usedPercent`,
`windowDurationMins`, and `resetsAt` in epoch seconds. The helper converts
reset times to milliseconds. `ordinaryUsageAllowed` and
`rateLimitReachedType` report whether ordinary usage can proceed.

The app server uses the native auth manager when getting the rate limits. The
manager refreshes credentials due for renewal and saves them to the configured
login store. In file mode that is `$CODEX_HOME/auth.json`. Codex coordinates
writes with `auth.lock` and renames the completed replacement. The same
manager can use the OS credential store. An operator can run
`codex login status` and `codex login` with the affected `CODEX_HOME`.
See [the app-server protocol](https://github.com/openai/codex/blob/main/codex-rs/app-server/README.md),
[the usage handler](https://github.com/openai/codex/blob/main/codex-rs/app-server/src/request_processors/account_processor.rs),
[the auth manager](https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/manager.rs),
and [the login store](https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/storage.rs).

### Muse Code

Baton starts the seat's `muse serve --no-session-log` with the profile's
`XDG_CONFIG_HOME`. It enables experimental methods at initialization and
calls `usage/refresh`, which asks the native client for a fresh subscription
snapshot. The installed client exports the exact protocol with
`muse schema generate-json-schema --experimental --out DIR`.
`usage.window` carries `usedPercent`, `resetsAtMs` and
`windowDurationMins`. `usage.weekly` carries `usedPercent` and
`resetsAtMs`. `subscriptionActive` identifies the plan state.

Muse opens its configured API key or browser sign-in store and handles its own
authentication. Sign in through `/login` in the selected profile when the
client cannot resolve the subscription. See
[the Muse Code protocol entry point](https://dev.meta.ai/docs/muse-code),
[the Muse Code changelog](https://dev.meta.ai/docs/muse-code/changelog), and
[authentication and billing](https://dev.meta.ai/docs/muse-code/auth).

### z.ai GLM Coding Plan

The OMP z.ai client uses
`GET https://api.z.ai/api/monitor/usage/quota/limit` with the plan key as a
Bearer credential. `data.limits` contains `TOKENS_LIMIT` entries with
`percentage` and `nextResetTime` in epoch milliseconds. Unit 3 with a count
of 5 corresponds to the 5-hour window. Unit 6 corresponds to the weekly
window. `TIME_LIMIT` is the tool-call quota.

Baton reads the key from the chosen OMP store's `models.yml` key or uses the
recorded OMP client under that store if the key is absent. An expired or
revoked API key needs a new key in the selected native profile. See
[the OMP z.ai reader](https://github.com/can1357/oh-my-pi/blob/main/packages/ai/src/usage/zai.ts)
and [the GLM Coding Plan quota FAQ](https://docs.z.ai/devpack/faq).

### Kimi Code

Kimi Code reads `GET https://api.kimi.com/coding/v1/usages` with a Bearer
credential. `usages.limit_5h` and `usages.limit_7d` contain `used_ratio`
as a fraction and `reset_time` as an ISO 8601 string. The client source
also identifies monthly quota fields. Baton normalizes the two windows it
uses for the existing Kimi routes.

A seat can use a coding key in its selected OMP store. Replace a revoked key
there. When a seat uses an OAuth login in OMP, Baton delegates the quota read
to the recorded OMP client in the original store. The Kimi Code client also
supports OAuth and renews its own stored login through its OAuth manager.
See [the Kimi Code usage client](https://github.com/MoonshotAI/kimi-code/blob/main/packages/oauth/src/managed-usage.ts),
[the Kimi OAuth manager](https://github.com/MoonshotAI/kimi-code/blob/main/packages/oauth/src/oauth-manager.ts)
and [the OMP Kimi client](https://github.com/can1357/oh-my-pi/blob/main/packages/ai/src/usage/kimi.ts).

### Additional OMP subscription routes

Baton's OMP model catalogue comes from the installed client and its provider
store. For other provider names, Baton uses
`omp usage --json --redact --no-extensions --provider PROVIDER`, with
`PI_CODING_AGENT_DIR` set to the selected profile if specified. The client
reads and renews logins in that store. One account report supplies the
`limits` array. A limit can provide an explicit `status`, a used fraction
or amount, `window.resetsAt` in milliseconds, and `scope.modelId`. When a
store returns several accounts for the same provider, Baton reports unknown
until the operator selects an account-specific store. See
[the OMP usage command](https://github.com/can1357/oh-my-pi/blob/main/packages/coding-agent/src/cli/usage-cli.ts)
and [the OMP usage schema](https://github.com/can1357/oh-my-pi/blob/main/packages/ai/src/usage.ts).

### DeepSeek API balance

The OMP and DSH DeepSeek routes use
`GET https://api.deepseek.com/user/balance` with a Bearer API key. The reader
uses `is_available` and `balance_infos[].total_balance` to report one
`balance` window. DeepSeek provides no used percentage or reset time for
this balance. A revoked key needs a replacement in the account's native
store. A funded account is checked again after a hold on balance.
See [Get User Balance](https://api-docs.deepseek.com/api/get-user-balance/).

## Stored observations

`usage_reads.document` carries `rawResponse` with the original usage fields
and their wire values, plus the normalized `windows` when readable. The reader
keeps a usage body or client reply byte for byte when its fields fit the usage
schema. For other JSON replies it keeps the recognized usage fields and
numeric error codes. Malformed bodies record the read failure with an empty
`rawResponse`. Login endpoint responses stay within the renewal path.
JSON-RPC errors report their code and a client-specific repair step. The row
identifies the provider, account, seat, trigger, source, read state and
observation time.

An unreadable episode starts with the first failed read after the latest
successful read. Baton produces one report for that provider and account in
the orchestra. `baton seats` shows each seat\x27s account, the latest
authoritative window use and reset times, and the observation time. An unreadable
account shows `usage unknown since <time>`. A successful read ends the episode. A previously observed
hold can still apply until its provider reset. Hold and release reports name
the window and its account or model scope. On release, Baton wakes the seats
with owed input.

## Homelab lead verification

Install the candidate release, including its packaged `usage-read` helper,
on the homelab seat home. In the checkout, set `BATON_CANDIDATE` to the absolute
path of the candidate `baton` executable and `BATON_USAGE_DB` to the
orchestra database that owns the real seats. Run this block as the seat-home
user. The Claude selection checks account `b` from #1527.

```bash
set -euo pipefail
evidence="$PWD/.git/batonusage-evidence/live"
mkdir -p "$evidence"
"$BATON_CANDIDATE" "$BATON_USAGE_DB" seats > "$evidence/seats.json"
failed=0
for provider in $(jq -r 'map(.provider | select(length > 0)) | unique[]' "$evidence/seats.json"); do
  if ! seat=$(jq -er --arg provider "$provider" '
    first(.[] | select(.provider == $provider and
      ($provider != "claude" or .account == "b")) | .id)
  ' "$evidence/seats.json"); then
    printf '%s\n' "No selected seat for $provider" >&2
    failed=1
    continue
  fi
  if ! "$BATON_CANDIDATE" "$BATON_USAGE_DB" usage-window-refresh "$seat" |
    jq -e '
      .reads |= map(del(.rawResponse)) |
      if .reads[0].state == "read" then .
      else ., error("provider read remained unreadable") end
    ' > "$evidence/$provider.json"; then
    failed=1
  fi
done
exit "$failed"
```

Use the same command on the seat for any additional subscription provider in
`seats.json`. For #1055, inspect the recorded Claude response field names and
reset formats through the database without printing any login data. Confirm
whether the response includes model windows while their utilization is below
100 percent.
