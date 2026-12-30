"""The end of a test fixture's Baton processes before its directory is removed."""
import json
import os
import pathlib
import re
import signal
import subprocess
import sys

import receive as receive_fixture


def shut_down(executable, database, directory, environment=None):
    """Shut down every instance owner of DATABASE and return once no process of
    this user names DIRECTORY.

    --instance-shutdown starts the owner's drain: the owner admits no new attempt,
    lets its attempts finish and exits (bend2/src/host/instance.bend,
    Instance.drain). A native turn that a fixture session started and the test
    does not await can keep running: in mcp-root.py the OMP native of a guided
    player ran for more than ten minutes, and the drain waits for it (#1474).
    Processes outside the owner's custody also outlive it: a failed delivery
    launches a detached --redeliver-message (bend2/src/coordinator/control.bend,
    redrive), delivery runs a recipient's endpoint detached, and their receive
    can start a new owner of DATABASE after the first one exited.

    So each owner of DATABASE that appears is sent --instance-shutdown, the
    native processes it started for this fixture are ended with SIGTERM, and
    every other process that names DIRECTORY is awaited. Raises AssertionError
    when --instance-shutdown or the final --instance-wait fails or the owner is
    not absent.

    A process names DIRECTORY in its command line or by its working directory:
    the Claude Code client of a recovered turn runs in the session's checkout
    and its command line holds no path of the fixture. On Linux a scan reads
    the list of process ids once and then each process. A process that starts
    its successor and exits between the two is gone when the scan reaches it,
    and its successor is absent from the list. The recovery of a direct turn
    whose client was ended is such a sequence (--recover-direct, receive,
    --dispatch-message, receive, a new owner): in turn.py a scan found no
    process, the directory was removed, and the sequence then wrote state.db
    and state.db.root.log into it. A scan counts as empty when it finds no
    process and every process of this user that started during the scan was
    read and does not name DIRECTORY."""
    executable, database = str(executable), str(database)
    texts = {str(directory), os.path.realpath(directory)}
    databases = {database, os.path.realpath(database)}
    baton = {executable, os.path.realpath(executable)}
    drained, ended = set(), set()

    def owner(argv):
        result = subprocess.run([executable, *argv, database], capture_output=True, text=True,
                                env=environment)
        if result.returncode:
            raise AssertionError(f'{argv[0]} failed for {database}: exit {result.returncode}; '
                                 f'stdout={result.stdout!r}; stderr={result.stderr!r}')
        return json.loads(result.stdout)

    linux = sys.platform.startswith('linux')

    def own():
        """The process ids of this user."""
        found = set()
        for entry in os.listdir('/proc'):
            if entry.isdigit():
                try:
                    if os.stat('/proc/' + entry).st_uid == os.getuid():
                        found.add(int(entry))
                except OSError:
                    pass
        return found - {os.getpid()}

    def placed(pid):
        """Whether the working directory of PID is DIRECTORY or inside it."""
        try:
            place = os.readlink(f'/proc/{pid}/cwd')
        except OSError:
            return False
        return any(place == text or place.startswith(text + '/') for text in texts)

    def named(pid):
        """Whether PID names DIRECTORY; None when PID ended before it was read."""
        try:
            command = pathlib.Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
        except OSError:
            return None
        return any(text in command for text in texts) or placed(pid)

    def names():
        # Native custody can also launch the owner through /proc/self/exe on Linux,
        # and endpoints and natives of a fixture are often scripts in its directory.
        # Node gives its main thread the name MainThread after startup, so the
        # agent-summary check of a recovered turn (agent-summary-check.mjs seat-run,
        # launched detached) reports that name.
        found = {'exe', 'omp', 'node', 'MainThread', pathlib.Path(sys.executable).name[:15]}
        for folder in (pathlib.Path(executable).parent, pathlib.Path(directory)):
            if folder.is_dir():
                found |= {path.name[:15] for path in folder.iterdir()}
        return found

    def coordinator(process):
        program = process['command'].split(' ', 1)[0]
        return program in baton or re.fullmatch(r'/proc/\d+/exe', program) is not None

    def step():
        before = own() if linux else set()
        processes = [process for process in receive_fixture.process_table(names=names())
                     if process['pid'] != os.getpid() and any(text in process['command'] for text in texts)
                     and not process['status'].startswith('Z')]
        # A process of any name whose working directory is inside the fixture.
        listed = {process['pid'] for process in processes}
        processes += [{'pid': pid, 'ppid': 0, 'status': '', 'command': ''}
                      for pid in before - listed if placed(pid)]
        owners = {process['pid'] for process in processes
                  if ' --instance-owner ' in process['command']
                  and any(text in process['command'] for text in databases)}
        if owners - drained and os.path.exists(database):
            # The request reaches the owner that listens. A new owner has no
            # listener at first: the command then answers absent, or the owner
            # that answers is an earlier one. The answer names the owner it reached.
            answer = owner(['--instance-shutdown'])
            if answer.get('state') == 'draining':
                drained.add(answer['pid'])
        if not os.path.exists(database):
            # An owner whose database is gone cannot be reached by a command on
            # that database, and it does not end by itself: it stays, reading for
            # a file that no longer exists. In storage-writer-integration.py such
            # an owner kept this scan waiting for three days (#1713, run of
            # 27 Dec 2026). It is a process of this fixture, so it is ended here.
            for pid in owners - ended:
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                ended.add(pid)
        for process in processes:
            if process['ppid'] in owners and not coordinator(process) and process['pid'] not in ended:
                try:
                    os.kill(process['pid'], signal.SIGTERM)
                except ProcessLookupError:
                    pass
                ended.add(process['pid'])
        if processes:
            return None
        if linux and any(named(pid) is not False for pid in own() - before):
            return None
        return (processes,)

    # A command on DATABASE can itself launch a detached redelivery, so the scan
    # follows the last command.
    while True:
        if os.path.exists(database):
            owner(['--instance-shutdown'])
        receive_fixture.Receive.eventually(None, step, 'A process of this run still names the fixture directory.')
        if not os.path.exists(database):
            return
        state = owner(['--instance-wait'])['state']
        if state != 'absent':
            raise AssertionError(f'--instance-wait answered state {state} for {database}')
        if step() is not None:
            return
