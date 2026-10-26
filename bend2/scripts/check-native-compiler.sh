#!/bin/sh
set -eu
compiler=${1:?usage: check-native-compiler.sh COMPILER ARGS...}
shift
if [ -n "${BATON2_NATIVE_QUEUE_DRIVER:-}" ]; then
  python3 "$BATON2_NATIVE_QUEUE_DRIVER" stage check "$compiler" "$@"
else
  "$compiler" "$@"
fi
