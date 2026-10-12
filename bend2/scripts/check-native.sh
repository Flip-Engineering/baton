#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
cd "$root"
if python3 --version 2>/dev/null; then
  PYTHON3=python3
else
  PYTHON3=/usr/bin/python3
fi
sh bend2/scripts/build-native.sh
sh bend2/scripts/build-native.sh bend2/test/process.bend .scratch/bend2/process-test
sh bend2/scripts/build-native.sh bend2/test/instance.bend .scratch/bend2/instance-test
sh bend2/scripts/build-native.sh bend2/tests/git.bend .scratch/bend2/git-test
.scratch/bend2/git-test
sh bend2/scripts/build-native.sh bend2/tests/land.bend .scratch/bend2/land-test
.scratch/bend2/land-test
for test in bend2/test/*.py; do
  printf '%s\n' "$test"
  "$PYTHON3" "$test"
done
node --test bend2/test/git-series.mjs
node --test bend2/test/provider-availability.mjs
node --test bend2/test/context-provider.test.mjs \
  bend2/test/context-project-policy.test.mjs \
  bend2/test/project-settings.test.mjs \
  bend2/test/ui-orchestra-server.test.mjs \
  bend2/tests/context-models/*.test.mjs bend2/tests/runtime/*.test.mjs
