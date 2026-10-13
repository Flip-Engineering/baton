#!/bin/sh
# 671 qualification build wrapper (corrected per Root F2/F4 and remaining
# limits L1/L3; source-only, unexecuted).
#
# Additive scope: issue #671 headless-input qualification only. This file is
# not product code and changes no coordinator behavior. It supersedes (without
# replacing) the staged v4-BUILD.sh and the executed v5-BUILD-jsc.sh, whose
# records stay preserved on the runner. Owner review is required before any
# execution; the author ran nothing new for this correction.
#
# Required environment (fail fast when unbound):
#   QUAL_EXPECTED_RECEIVE_SHA  sha256 of bend2/src/coordinator/receive.bend
#   QUAL_EXPECTED_FIXTURE_SHA  sha256 of bend2/test/muse-continuation.py
# Optional environment:
#   QUAL_DIR   qualification directory (default /mnt/nvme4tb/tmp/671-headless-qual)
#   QUAL_TREE  source tree under QUAL_DIR (default v4)
#
# Bindings recorded under QUAL_DIR with the v6-build record prefix: cwd, the
# wrapper script bytes, expected-vs-actual source pins, tool bytes and
# version, full inherited-plus-explicit environment (with TMPDIR explicitly
# owned and BEND_GENERATED_C explicitly refused), build argv, separate
# stdout/stderr, immediately captured child status, and output pins.
set -u
fail() { printf '%s\n' "$1" >&2; exit "$2"; }
Q=${QUAL_DIR:-/mnt/nvme4tb/tmp/671-headless-qual}
TREE=${QUAL_TREE:-v4}
R=v6-build
SCRIPT_ABS=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0") || exit 3
cd "$Q/$TREE" || fail "cannot cd to source tree $Q/$TREE" 3
pwd > "$Q/$R.cwd" || fail "cannot write $R.cwd" 5
: "${QUAL_EXPECTED_RECEIVE_SHA:?QUAL_EXPECTED_RECEIVE_SHA is required}"
: "${QUAL_EXPECTED_FIXTURE_SHA:?QUAL_EXPECTED_FIXTURE_SHA is required}"
export BEND=/home/atari2036/baton-logging-686/toolchain-home/bin/bend
export CC=/usr/bin/clang-19
export LD_LIBRARY_PATH=/home/atari2036/baton-sqlite-3460100
export BEND_NO_TELEMETRY=1
export BUN_JSC_maxPerThreadStackUsage=67108864
printf 'prior BEND_GENERATED_C: %s\n' "${BEND_GENERATED_C:-<empty>}" > "$Q/$R-generated-c.prior" || fail "cannot write $R-generated-c.prior" 5
if [ -n "${BEND_GENERATED_C:-}" ]; then
  fail "BEND_GENERATED_C is set (${BEND_GENERATED_C}); fresh source-bound generation requires it empty" 4
fi
unset BEND_GENERATED_C
mkdir -p "$Q/tmp" || fail "cannot create owned TMPDIR $Q/tmp" 5
export TMPDIR="$Q/tmp"
env > "$Q/$R.env" || fail "cannot write $R.env" 5
sha256sum "$SCRIPT_ABS" > "$Q/$R-script.sha" || fail "cannot write $R-script.sha" 5
[ -x "$BEND" ] || fail "tool is not executable: $BEND" 3
"$BEND" version > "$Q/$R-bend.version" 2> "$Q/$R-bend.version.stderr" || fail "bend version failed" 3
sha256sum "$BEND" > "$Q/$R-tool.sha" || fail "cannot write $R-tool.sha" 5
actual_receive=$(sha256sum bend2/src/coordinator/receive.bend) || fail "cannot hash receive.bend" 5
actual_fixture=$(sha256sum bend2/test/muse-continuation.py) || fail "cannot hash muse-continuation.py" 5
printf '%s\n%s\n' "$actual_receive" "$actual_fixture" > "$Q/$R-source.sha" || fail "cannot write $R-source.sha" 5
require_sha64() {
  case "$1" in
    *[!0-9a-f]*|"") fail "expected value for $2 is not lowercase hex" 6 ;;
  esac
  [ "${#1}" -eq 64 ] || fail "expected value for $2 is not 64 characters" 6
}
check_pin() {
  require_sha64 "$2" "$3"
  digest=${1%% *}
  [ "$digest" = "$2" ] || fail "pin mismatch for $3: $1" 6
}
check_pin "$actual_receive" "$QUAL_EXPECTED_RECEIVE_SHA" "bend2/src/coordinator/receive.bend"
check_pin "$actual_fixture" "$QUAL_EXPECTED_FIXTURE_SHA" "bend2/test/muse-continuation.py"
printf '%s\n' "sh bend2/scripts/build-native.sh" > "$Q/$R.argv" || fail "cannot write $R.argv" 5
# Control errors are explicit and never child results: both output
# descriptors are opened once here and retained for the child. An open
# failure launches nothing, records no child status, and stops everything.
# A close failure after launch likewise records no status. Only a launched
# child gets a recorded status below.
exec 3> "$Q/$R.stdout" || fail "cannot open $R.stdout" 7
exec 4> "$Q/$R.stderr" || fail "cannot open $R.stderr" 7
sh bend2/scripts/build-native.sh >&3 2>&4
status=$?
exec 3>&- || fail "cannot close $R.stdout" 7
exec 4>&- || fail "cannot close $R.stderr" 7
printf '%s\n' "$status" > "$Q/$R.status" || fail "cannot write $R.status" 5
if [ "$status" -eq 0 ]; then
  sha256sum .scratch/bend2/baton2 .scratch/bend2/baton2.c > "$Q/$R-output.sha" || fail "cannot write $R-output.sha" 5
fi
exit "$status"
