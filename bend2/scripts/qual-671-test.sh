#!/bin/sh
# 671 qualification test wrapper (corrected per Root F3/F4 and remaining
# limits L1/L3; source-only, unexecuted).
#
# Additive scope: issue #671 headless-input qualification only. This file is
# not product code and changes no coordinator behavior. It supersedes (without
# replacing) the staged v4-TEST.sh and the executed v5-TEST-jsc.sh, whose
# records stay preserved on the runner. Owner review is required before any
# execution; the author ran nothing new for this correction. This script
# never builds.
#
# Required environment (fail fast when unbound, before any test invocation):
#   QUAL_EXPECTED_BIN_SHA       sha256 of .scratch/bend2/baton2
#   QUAL_EXPECTED_CONT_SHA      sha256 of bend2/test/muse-continuation.py
#   QUAL_EXPECTED_ROOT_SHA      sha256 of bend2/test/muse-root.py
#   QUAL_EXPECTED_MSG_SHA       sha256 of bend2/test/messaging.py
#   QUAL_EXPECTED_ACCEPT_SHA    sha256 of bend2/test/accept-receive-recovery.py
#   QUAL_EXPECTED_PYTHON_SHA    sha256 of the resolved python3 executable bytes
# Optional environment:
#   QUAL_DIR   qualification directory (default /mnt/nvme4tb/tmp/671-headless-qual)
#   QUAL_TREE  source tree under QUAL_DIR (default v4)
#
# A per-suite 0 is reported together with the retained unittest streams, so
# counts and explicit skips (missing-binary skip, kqueue platform skip) stay
# visible; a missing or mismatched binary refuses before invocation.
set -u
fail() { printf '%s\n' "$1" >&2; exit "$2"; }
Q=${QUAL_DIR:-/mnt/nvme4tb/tmp/671-headless-qual}
TREE=${QUAL_TREE:-v4}
R=v6-test
SCRIPT_ABS=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0") || exit 3
cd "$Q/$TREE" || fail "cannot cd to source tree $Q/$TREE" 3
pwd > "$Q/$R.cwd" || fail "cannot write $R.cwd" 5
: "${QUAL_EXPECTED_BIN_SHA:?QUAL_EXPECTED_BIN_SHA is required}"
: "${QUAL_EXPECTED_CONT_SHA:?QUAL_EXPECTED_CONT_SHA is required}"
: "${QUAL_EXPECTED_ROOT_SHA:?QUAL_EXPECTED_ROOT_SHA is required}"
: "${QUAL_EXPECTED_MSG_SHA:?QUAL_EXPECTED_MSG_SHA is required}"
: "${QUAL_EXPECTED_ACCEPT_SHA:?QUAL_EXPECTED_ACCEPT_SHA is required}"
: "${QUAL_EXPECTED_PYTHON_SHA:?QUAL_EXPECTED_PYTHON_SHA is required}"
export BEND=/home/atari2036/baton-logging-686/toolchain-home/bin/bend
export CC=/usr/bin/clang-19
export LD_LIBRARY_PATH=/home/atari2036/baton-sqlite-3460100
export BEND_NO_TELEMETRY=1
export BUN_JSC_maxPerThreadStackUsage=67108864
mkdir -p "$Q/tmp" || fail "cannot create owned TMPDIR $Q/tmp" 5
export TMPDIR="$Q/tmp"
env > "$Q/$R.env" || fail "cannot write $R.env" 5
sha256sum "$SCRIPT_ABS" > "$Q/$R-script.sha" || fail "cannot write $R-script.sha" 5
PYTHON3=$(command -v python3) || fail "python3 is not on PATH" 3
printf '%s\n' "$PYTHON3" > "$Q/$R-python.path" || fail "cannot write $R-python.path" 5
"$PYTHON3" --version > "$Q/$R-python.version" 2>&1 || fail "python3 --version failed" 3
actual_python=$(sha256sum "$PYTHON3") || fail "cannot hash python3 executable" 6
actual_bin=$(sha256sum .scratch/bend2/baton2) || fail "test binary is missing: .scratch/bend2/baton2" 6
actual_cont=$(sha256sum bend2/test/muse-continuation.py) || fail "cannot hash muse-continuation.py" 6
actual_root=$(sha256sum bend2/test/muse-root.py) || fail "cannot hash muse-root.py" 6
actual_msg=$(sha256sum bend2/test/messaging.py) || fail "cannot hash messaging.py" 6
actual_accept=$(sha256sum bend2/test/accept-receive-recovery.py) || fail "cannot hash accept-receive-recovery.py" 6
printf '%s\n%s\n%s\n%s\n%s\n%s\n' "$actual_python" "$actual_bin" "$actual_cont" "$actual_root" "$actual_msg" "$actual_accept" > "$Q/$R-pins.sha" || fail "cannot write $R-pins.sha" 5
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
check_pin "$actual_python" "$QUAL_EXPECTED_PYTHON_SHA" "python3 executable"
check_pin "$actual_bin" "$QUAL_EXPECTED_BIN_SHA" ".scratch/bend2/baton2"
check_pin "$actual_cont" "$QUAL_EXPECTED_CONT_SHA" "muse-continuation.py"
check_pin "$actual_root" "$QUAL_EXPECTED_ROOT_SHA" "muse-root.py"
check_pin "$actual_msg" "$QUAL_EXPECTED_MSG_SHA" "messaging.py"
check_pin "$actual_accept" "$QUAL_EXPECTED_ACCEPT_SHA" "accept-receive-recovery.py"
run_suite() {
  name=$1
  shift
  printf '%s\n' "$*" > "$Q/$R-$name.argv" || fail "cannot write $R-$name.argv" 5
  # Control errors are explicit and never child results: both output
  # descriptors are opened once here and retained for the child. An open
  # failure launches nothing, records no child status, and stops later
  # suites. A close failure after launch likewise records no status. Only
  # a launched child gets a recorded status, and its nonzero status still
  # continues the later suites with aggregate failure below.
  exec 3> "$Q/$R-$name.stdout" || fail "cannot open $R-$name.stdout" 7
  exec 4> "$Q/$R-$name.stderr" || fail "cannot open $R-$name.stderr" 7
  "$@" >&3 2>&4
  status=$?
  exec 3>&- || fail "cannot close $R-$name.stdout" 7
  exec 4>&- || fail "cannot close $R-$name.stderr" 7
  printf '%s\n' "$status" > "$Q/$R-$name.status" || fail "cannot write $R-$name.status" 5
  return "$status"
}
overall=0
run_suite continuation "$PYTHON3" bend2/test/muse-continuation.py -v || overall=1
run_suite root "$PYTHON3" bend2/test/muse-root.py || overall=1
run_suite messaging "$PYTHON3" bend2/test/messaging.py || overall=1
run_suite accept "$PYTHON3" bend2/test/accept-receive-recovery.py || overall=1
printf '%s\n' "$overall" > "$Q/$R-overall.status" || fail "cannot write $R-overall.status" 5
exit "$overall"
