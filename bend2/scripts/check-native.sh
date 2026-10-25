#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root"
if python3 --version 2>/dev/null; then
  PYTHON3=python3
else
  PYTHON3=/usr/bin/python3
fi
compiler=${BEND:-"$root/.bend/bin/bend"}
if [ ! -x "$compiler" ]; then
  compiler="$root/node_modules/.bend/bin/bend"
fi
(
  ulimit -s unlimited 2>/dev/null || true
  BEND_NO_TELEMETRY=1 BUN_JSC_maxPerThreadStackUsage="${BUN_JSC_maxPerThreadStackUsage:-67108864}" "$compiler" bend2/src/coordinator/laws.bend --check-only
)
sh bend2/scripts/build-native.sh
"$PYTHON3" bend2/test/package-receiver-layout.py
sh bend2/test/bend-launch-guard.sh
sh bend2/scripts/build-native.sh bend2/test/process.bend .scratch/bend2/process-test
"$PYTHON3" bend2/test/custody-adopt.py
"$PYTHON3" bend2/test/start-gate.py
"$PYTHON3" bend2/test/observer-monitor.py
sh bend2/scripts/build-native.sh bend2/test/instance.bend .scratch/bend2/instance-test
sh bend2/scripts/build-native.sh bend2/tests/git.bend .scratch/bend2/git-test
.scratch/bend2/git-test
sh bend2/scripts/build-native.sh bend2/tests/land.bend .scratch/bend2/land-test
.scratch/bend2/land-test
sh bend2/scripts/build-native.sh bend2/tests/storage.bend .scratch/bend2/storage-test
.scratch/bend2/storage-test
sh bend2/scripts/build-native.sh bend2/test/subscription-profiles.bend .scratch/bend2/subscription-profiles-test
.scratch/bend2/subscription-profiles-test
sh bend2/scripts/build-native.sh bend2/test/focused-reads.bend .scratch/bend2/focused-reads
BATON2_EXE="$root/.scratch/bend2/focused-reads" "$PYTHON3" bend2/test/observed-usage.py
BATON2_EXE="$root/.scratch/bend2/focused-reads" "$PYTHON3" bend2/test/harness-inventory.py
sh bend2/scripts/build-native.sh bend2/test/knowledge-behavior.bend .scratch/bend2/knowledge-behavior-test
BATON2_EXE="$root/.scratch/bend2/knowledge-behavior-test" "$PYTHON3" bend2/test/knowledge-behavior.py
sh bend2/scripts/build-native.sh bend2/harness/api-key-exec.bend .scratch/bend2/api-key-exec
sh bend2/scripts/build-native.sh bend2/test/api-key-spec.bend .scratch/bend2/api-key-spec
BATON2_API_KEY_SPEC="$root/.scratch/bend2/api-key-spec" "$PYTHON3" bend2/test/api-key-spec.py
sh bend2/scripts/build-native.sh bend2/test/account-credits-entry.bend .scratch/bend2/account-credits-entry
BATON2_ACCOUNT_ENTRY="$root/.scratch/bend2/account-credits-entry" "$PYTHON3" bend2/test/account-credits-focused.py
sh bend2/scripts/build-native.sh bend2/test/account-order-review-entry.bend .scratch/bend2/account-order-entry
BATON2_ACCOUNT_ENTRY="$root/.scratch/bend2/account-order-entry" "$PYTHON3" bend2/test/account-order-fallback.py
sh bend2/scripts/build-native.sh bend2/harness/claude-credit-observe.bend .scratch/bend2/claude-credit-observe
BATON2_CREDIT_OBSERVE="$root/.scratch/bend2/claude-credit-observe" "$PYTHON3" bend2/test/claude-credit-observe.py
sh bend2/scripts/build-native.sh bend2/harness/usage-read.bend .scratch/bend2/usage-read
"$PYTHON3" bend2/test/usage-read-codex.py "$root/.scratch/bend2/usage-read"
BATON2_API_KEY_EXEC="$root/.scratch/bend2/api-key-exec" BATON2_CREDIT_OBSERVE="$root/.scratch/bend2/claude-credit-observe" BATON2_USAGE_READ="$root/.scratch/bend2/usage-read" "$PYTHON3" bend2/test/native-helper-install.py
sh bend2/scripts/build-native.sh bend2/test/zai-quota.bend .scratch/bend2/zai-quota-test
.scratch/bend2/zai-quota-test
sh bend2/scripts/build-native.sh bend2/test/codex-rate-limits.bend .scratch/bend2/codex-rate-limits-test
.scratch/bend2/codex-rate-limits-test
for reader in deepseek-usage kimi-usage claude-usage; do
  sh bend2/scripts/build-native.sh "bend2/test/$reader.bend" ".scratch/bend2/$reader-test"
  rm -f ".scratch/bend2/$reader.db"
  ".scratch/bend2/$reader-test" ".scratch/bend2/$reader.db"
done
sh bend2/scripts/build-native.sh bend2/test/usage-windows-store.bend .scratch/bend2/usage-windows-store-test
rm -f .scratch/bend2/usage-windows-store.db
.scratch/bend2/usage-windows-store-test .scratch/bend2/usage-windows-store.db
sh bend2/scripts/build-native.sh bend2/test/usage-hold-error-text.bend .scratch/bend2/usage-hold-error-text-test
rm -f .scratch/bend2/usage-hold-error-text.db
.scratch/bend2/usage-hold-error-text-test .scratch/bend2/usage-hold-error-text.db
sh bend2/scripts/build-native.sh bend2/test/usage-live-reads.bend .scratch/bend2/usage-live-reads-test
rm -f .scratch/bend2/usage-live-reads.db .scratch/bend2/usage-live-reads.db.answer
.scratch/bend2/usage-live-reads-test .scratch/bend2/usage-live-reads.db bend2/test/fake-usage-read
for usage_case in ordering serialization persistence release-retry account-switch admission delay; do
  rm -rf .scratch/bend2/usage-live-reads-case.db .scratch/bend2/usage-live-reads-case.db.answer .scratch/bend2/usage-live-reads-case.db.serial
  .scratch/bend2/usage-live-reads-test --case "$usage_case" .scratch/bend2/usage-live-reads-case.db bend2/test/fake-usage-read
done
sh bend2/scripts/build-native.sh bend2/test/clear-stop-quota.bend .scratch/bend2/clear-stop-quota-test
clear_stop_quota_db=$(mktemp "$root/.scratch/bend2/clear-stop-quota.XXXXXXXX")
rm -f "$clear_stop_quota_db"
(
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap '
    clear_stop_quota_test_status=$?
    trap - EXIT
    clear_stop_quota_shutdown_status=0
    .scratch/bend2/clear-stop-quota-test --instance-shutdown "$clear_stop_quota_db" || clear_stop_quota_shutdown_status=$?
    if [ "$clear_stop_quota_shutdown_status" -ne 0 ]; then
      printf "clear-stop-quota owner shutdown failed (exit %s) for %s\n" "$clear_stop_quota_shutdown_status" "$clear_stop_quota_db" >&2
    fi
    if [ "$clear_stop_quota_test_status" -ne 0 ]; then
      exit "$clear_stop_quota_test_status"
    fi
    exit "$clear_stop_quota_shutdown_status"
  ' EXIT
  .scratch/bend2/clear-stop-quota-test "$clear_stop_quota_db"
)
sh bend2/scripts/build-native.sh bend2/test/quota-backoff-dedupe.bend .scratch/bend2/quota-backoff-dedupe-test
quota_backoff_db=$(mktemp "$root/.scratch/bend2/quota-backoff-dedupe.XXXXXXXX")
rm -f "$quota_backoff_db"
(
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap '
    quota_backoff_test_status=$?
    trap - EXIT
    quota_backoff_shutdown_status=0
    .scratch/bend2/quota-backoff-dedupe-test --instance-shutdown "$quota_backoff_db" || quota_backoff_shutdown_status=$?
    if [ "$quota_backoff_shutdown_status" -ne 0 ]; then
      printf "quota-backoff-dedupe owner shutdown failed (exit %s) for %s\n" "$quota_backoff_shutdown_status" "$quota_backoff_db" >&2
    fi
    if [ "$quota_backoff_test_status" -ne 0 ]; then
      exit "$quota_backoff_test_status"
    fi
    exit "$quota_backoff_shutdown_status"
  ' EXIT
  .scratch/bend2/quota-backoff-dedupe-test "$quota_backoff_db"
)
sh bend2/scripts/build-native.sh bend2/test/usage-windows-wake.bend .scratch/bend2/usage-windows-wake-test
rm -f .scratch/bend2/usage-windows-wake.db
.scratch/bend2/usage-windows-wake-test .scratch/bend2/usage-windows-wake.db bend2/test/fake-wake-marker
sh bend2/scripts/build-native.sh bend2/test/usage-windows-wake-path.bend .scratch/bend2/usage-windows-wake-path-test
rm -f .scratch/bend2/usage-windows-wake-path.db
.scratch/bend2/usage-windows-wake-path-test .scratch/bend2/usage-windows-wake-path.db
sh bend2/scripts/build-native.sh bend2/test/route-change-identity.bend .scratch/bend2/route-change-identity-test
rm -f .scratch/bend2/route-change-identity.db
.scratch/bend2/route-change-identity-test .scratch/bend2/route-change-identity.db
sh bend2/scripts/build-native.sh bend2/test/quota-exhaustion-reset.bend .scratch/bend2/quota-exhaustion-reset-test
rm -f .scratch/bend2/quota-exhaustion-reset.db
.scratch/bend2/quota-exhaustion-reset-test .scratch/bend2/quota-exhaustion-reset.db
BATON2_API_KEY_EXEC="$root/.scratch/bend2/api-key-exec" "$PYTHON3" bend2/scripts/check-native-parallel.py "$PYTHON3"
sh bend2/scripts/build-native.sh bend2/test/omp-home-preflight.bend .scratch/bend2/omp-home-preflight-test
BATON2_EXE="$root/.scratch/bend2/omp-home-preflight-test" "$PYTHON3" bend2/test/omp-home-preflight.py
sh bend2/scripts/build-native.sh bend2/test/launch-store.bend .scratch/bend2/launch-store-test
BATON2_EXE="$root/.scratch/bend2/launch-store-test" "$PYTHON3" bend2/test/launch-store.py
sh bend2/scripts/build-native.sh bend2/test/launch-store-retained.bend .scratch/bend2/launch-store-retained-test
BATON2_EXE="$root/.scratch/bend2/launch-store-retained-test" "$PYTHON3" bend2/test/launch-store-retained.py
"$PYTHON3" bend2/test/native-dispatch-runtime.py
"$PYTHON3" bend2/test/check-install-dispatch-runtime.py
sh bend2/scripts/build-native.sh bend2/test/dsh-player.bend .scratch/bend2/dsh-player-test
BATON2_EXE="$root/.scratch/bend2/dsh-player-test" "$PYTHON3" bend2/test/dsh-player.py
sh bend2/scripts/build-native.sh bend2/test/dsh-retained.bend .scratch/bend2/dsh-retained-test
BATON2_EXE="$root/.scratch/bend2/dsh-retained-test" "$PYTHON3" bend2/test/dsh-retained.py
sh bend2/scripts/build-native.sh bend2/test/dsh-turn.bend .scratch/bend2/dsh-turn-test
BATON2_EXE="$root/.scratch/bend2/dsh-turn-test" "$PYTHON3" bend2/test/dsh-turn.py
sh bend2/scripts/build-native.sh bend2/test/agy-player.bend .scratch/bend2/agy-player-test
BATON2_EXE="$root/.scratch/bend2/agy-player-test" "$PYTHON3" bend2/test/agy-player.py
sh bend2/scripts/build-native.sh bend2/test/agy-retained.bend .scratch/bend2/agy-retained-test
BATON2_EXE="$root/.scratch/bend2/agy-retained-test" "$PYTHON3" bend2/test/agy-retained.py
sh bend2/scripts/build-native.sh bend2/test/agy-turn.bend .scratch/bend2/agy-turn-test
BATON2_EXE="$root/.scratch/bend2/agy-turn-test" "$PYTHON3" bend2/test/agy-turn.py
sh bend2/scripts/build-native.sh bend2/test/account-retained.bend .scratch/bend2/account-retained-test
BATON2_EXE="$root/.scratch/bend2/account-retained-test" "$PYTHON3" bend2/test/account-retained.py
sh bend2/scripts/build-native.sh bend2/test/account-credits.bend .scratch/bend2/account-credits-test
.scratch/bend2/account-credits-test
sh bend2/scripts/build-native.sh bend2/test/account-binding-smoke.bend .scratch/bend2/account-binding-smoke
BATON2_ACCOUNT_BINDING_SMOKE="$root/.scratch/bend2/account-binding-smoke" BATON2_API_KEY_EXEC="$root/.scratch/bend2/api-key-exec" "$PYTHON3" bend2/test/account-binding-smoke.py
