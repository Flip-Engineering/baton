#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly RUNNER_USER=batonci-select
readonly RUNNER_GROUP=batonci-select
readonly RUNNER_NAME=atari-homelab-baton2-native-select
readonly RUNNER_GROUP_NAME=baton2-native-homelab
readonly RUNNER_LABELS=self-hosted,Linux,X64,baton2-native-select
readonly BASE=/mnt/nvme4tb/ci-runners/baton2-native-homelab-select
readonly RUNNER_DIR=$BASE/runner
readonly SERVICE_NAME=baton2-native-homelab-select.service
readonly SOURCE_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
readonly UNIT_SOURCE=$SOURCE_ROOT/deploy/systemd/baton2-native-homelab-select.service
readonly UNIT_DEST=/etc/systemd/system/baton2-native-homelab-select.service
readonly ARCHIVE=/mnt/nvme4tb/ci-runners/_dist/actions-runner-linux-x64-2.337.0.tar.gz
readonly ARCHIVE_SHA256=70920811a4f8ad4328818682bca5c6469c1c942fab52448868071d0063816613
readonly CONFIG_STDOUT=$BASE/.provision-config.stdout
readonly CONFIG_STDERR=$BASE/.provision-config.stderr

fail() {
    printf 'provision-baton2-native-homelab-select: %s\n' "$1" >&2
    exit 1
}

clear_registration_token() {
    unset registration_token ACTIONS_RUNNER_INPUT_TOKEN
}

[[ $EUID -eq 0 ]] || fail 'run as root'
[[ $(uname -s) == Linux && $(uname -m) == x86_64 ]] || fail 'host must be Linux x86_64'
[[ $# -eq 0 ]] || fail 'usage: provision-baton2-native-homelab-select.sh'
[[ ! -t 0 ]] || fail 'pipe one organization runner registration token on stdin'
[[ -r $ARCHIVE ]] || fail "runner archive is unavailable: $ARCHIVE"
[[ -r $UNIT_SOURCE ]] || fail "service unit is unavailable: $UNIT_SOURCE"
[[ ! -e $BASE && ! -L $BASE && ! -e $UNIT_DEST && ! -L $UNIT_DEST ]] \
    || fail 'runner path or service unit already exists; inspect the existing state'
! id "$RUNNER_USER" >/dev/null 2>&1 || fail "service account already exists: $RUNNER_USER"
printf '%s  %s\n' "$ARCHIVE_SHA256" "$ARCHIVE" | sha256sum --check --status \
    || fail 'runner archive digest does not match the pinned 2.337.0 release'

registration_token=
trap clear_registration_token EXIT
IFS= read -r registration_token || [[ -n $registration_token ]] \
    || fail 'registration token input is empty'
[[ -n $registration_token ]] || fail 'registration token input is empty'
extra_input=
if IFS= read -r extra_input; then
    fail 'stdin must contain exactly one registration-token line'
fi

useradd --system --create-home --home-dir "$BASE/home" --shell /usr/sbin/nologin \
    --user-group "$RUNNER_USER"
install -d -o "$RUNNER_USER" -g "$RUNNER_GROUP" -m 0700 \
    "$BASE" "$BASE/temp" "$BASE/tool-cache" "$RUNNER_DIR"
tar -xzf "$ARCHIVE" -C "$RUNNER_DIR"
chown -R "$RUNNER_USER:$RUNNER_GROUP" "$BASE"
chmod 0700 "$RUNNER_DIR"
install -o root -g root -m 0600 /dev/null "$CONFIG_STDOUT"
install -o root -g root -m 0600 /dev/null "$CONFIG_STDERR"

if ! HOME="$BASE/home" USER="$RUNNER_USER" LOGNAME="$RUNNER_USER" \
    TMPDIR="$BASE/temp" RUNNER_TOOL_CACHE="$BASE/tool-cache" \
    ACTIONS_RUNNER_INPUT_URL=https://github.com/Flip-Engineering \
    ACTIONS_RUNNER_INPUT_TOKEN="$registration_token" \
    ACTIONS_RUNNER_INPUT_NAME="$RUNNER_NAME" \
    ACTIONS_RUNNER_INPUT_RUNNERGROUP="$RUNNER_GROUP_NAME" \
    ACTIONS_RUNNER_INPUT_LABELS="$RUNNER_LABELS" \
    ACTIONS_RUNNER_INPUT_WORK=_work \
    runuser --preserve-environment -u "$RUNNER_USER" -- /bin/bash -c \
        'cd -- "$1" && umask 077 && exec ./config.sh --disableupdate --unattended' \
        provision-runner "$RUNNER_DIR" >> "$CONFIG_STDOUT" 2>> "$CONFIG_STDERR"; then
    if [[ -d $RUNNER_DIR/_diag && ! -L $RUNNER_DIR/_diag ]]; then
        chmod 0700 "$RUNNER_DIR/_diag"
    fi
    fail "runner registration failed; diagnostics are retained at $CONFIG_STDOUT, $CONFIG_STDERR, and $RUNNER_DIR/_diag"
fi
unset registration_token
for credential in .credentials .credentials_rsaparams .runner; do
    [[ -f $RUNNER_DIR/$credential && ! -L $RUNNER_DIR/$credential ]] \
        || fail "runner registration did not create $credential"
    chmod 0600 "$RUNNER_DIR/$credential"
done
install -o "$RUNNER_USER" -g "$RUNNER_GROUP" -m 0755 \
    "$RUNNER_DIR/bin/runsvc.sh" "$RUNNER_DIR/runsvc.sh"
install -o root -g root -m 0644 "$UNIT_SOURCE" "$UNIT_DEST"
systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"
systemctl is-active --quiet "$SERVICE_NAME" || fail 'new runner service is not active'
service_pid=$(systemctl show --property=MainPID --value "$SERVICE_NAME")
service_restarts=$(systemctl show --property=NRestarts --value "$SERVICE_NAME")
[[ $service_pid =~ ^[1-9][0-9]*$ ]] || fail 'new runner service has no stable main process'
[[ $service_restarts == 0 ]] || fail 'new runner service restarted during initial startup'
sleep 5
systemctl is-active --quiet "$SERVICE_NAME" || fail 'new runner service stopped during startup verification'
[[ $(systemctl show --property=SubState --value "$SERVICE_NAME") == running ]] \
    || fail 'new runner service is not running after startup verification'
[[ $(systemctl show --property=MainPID --value "$SERVICE_NAME") == "$service_pid" ]] \
    || fail 'new runner service main process changed during startup verification'
[[ $(systemctl show --property=NRestarts --value "$SERVICE_NAME") == "$service_restarts" ]] \
    || fail 'new runner service restarted during startup verification'
if [[ -d $RUNNER_DIR/_diag && ! -L $RUNNER_DIR/_diag ]]; then
    rm -rf -- "$RUNNER_DIR/_diag"
fi
rm -f -- "$CONFIG_STDOUT" "$CONFIG_STDERR"
trap - EXIT
printf 'service remained active with PID %s and no restarts for 5 seconds: %s; runner: %s; group: %s; labels: %s\n' \
    "$service_pid" "$SERVICE_NAME" "$RUNNER_NAME" "$RUNNER_GROUP_NAME" "$RUNNER_LABELS"
