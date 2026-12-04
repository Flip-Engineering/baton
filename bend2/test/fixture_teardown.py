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
    not absent."""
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

    def names():
        # Native custody can also launch the owner through /proc/self/exe on Linux,
        # and endpoints and natives of a fixture are often scripts in its directory.
        found = {'exe', 'omp', 'node', pathlib.Path(sys.executable).name[:15]}
        for folder in (pathlib.Path(executable).parent, pathlib.Path(directory)):
            if folder.is_dir():
                found |= {path.name[:15] for path in folder.iterdir()}
        return found

    def coordinator(process):
        program = process['command'].split(' ', 1)[0]
        return program in baton or re.fullmatch(r'/proc/\d+/exe', program) is not None

    def step():
        processes = [process for process in receive_fixture.process_table(names=names())
                     if any(text in process['command'] for text in texts)
                     and not process['status'].startswith('Z')]
        owners = {process['pid'] for process in processes
                  if ' --instance-owner ' in process['command']
                  and any(text in process['command'] for text in databases)}
        if owners - drained and os.path.exists(database):
            owner(['--instance-shutdown'])
            drained.update(owners)
        for process in processes:
            if process['ppid'] in owners and not coordinator(process) and process['pid'] not in ended:
                try:
                    os.kill(process['pid'], signal.SIGTERM)
                except ProcessLookupError:
                    pass
                ended.add(process['pid'])
        return None if processes else (processes,)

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
