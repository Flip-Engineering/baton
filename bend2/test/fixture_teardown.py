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
    """Shut down the instance owner of DATABASE and return once no process of this
    user names DIRECTORY.

    --instance-shutdown starts the owner's drain and answers before the owner
    exits (bend2/src/host/instance.bend, Instance.drain); --instance-wait answers
    once that owner has exited. Processes outside the owner's custody can outlive
    it: a failed delivery launches a detached --redeliver-message
    (bend2/src/coordinator/control.bend, redrive), delivery runs a recipient's
    endpoint detached, and their receive can start a new owner of DATABASE after
    the wait answered. That owner can then start a native turn for a fixture
    session; in mcp-root.py an OMP native started this way ran for more than ten
    minutes, and the drain waits for its attempts (#1474). Each detached process
    is awaited. When an owner of DATABASE runs again after the wait answered, the
    native processes it started for this fixture are ended with SIGTERM, and the
    owner is shut down in turn. Raises AssertionError when --instance-shutdown
    or --instance-wait fails or the owner is not absent."""
    executable, database = str(executable), str(database)
    texts = {str(directory), os.path.realpath(directory)}
    owners = {database, os.path.realpath(database)}
    baton = {executable, os.path.realpath(executable)}

    def names():
        # Native custody can also launch the owner through /proc/self/exe on Linux,
        # and endpoints and natives of a fixture are often scripts in its directory.
        found = {'exe', 'omp', 'node', pathlib.Path(sys.executable).name[:15]}
        for folder in (pathlib.Path(executable).parent, pathlib.Path(directory)):
            if folder.is_dir():
                found |= {path.name[:15] for path in folder.iterdir()}
        return found

    def owner(process):
        return (' --instance-owner ' in process['command']
                and any(text in process['command'] for text in owners))

    def coordinator(process):
        program = process['command'].split(' ', 1)[0]
        return program in baton or re.fullmatch(r'/proc/\d+/exe', program) is not None

    def settled():
        processes = [process for process in receive_fixture.process_table(names=names())
                     if any(text in process['command'] for text in texts)
                     and not process['status'].startswith('Z')]
        running = {process['pid'] for process in processes if owner(process)}
        if running or not processes:
            return (processes, running)
        return None

    while True:
        if os.path.exists(database):
            for flag in ('--instance-shutdown', '--instance-wait'):
                result = subprocess.run([executable, flag, database], capture_output=True, text=True,
                                        env=environment)
                if result.returncode:
                    raise AssertionError(f'{flag} failed for {database}: exit {result.returncode}; '
                                         f'stdout={result.stdout!r}; stderr={result.stderr!r}')
            if json.loads(result.stdout)['state'] != 'absent':
                raise AssertionError(f'--instance-wait answered an owner for {database}: {result.stdout!r}')
        processes, running = receive_fixture.Receive.eventually(
            None, settled, 'A detached process of this run still names the fixture directory.')
        if not processes:
            return
        # Each owner here started after the wait answered; it is drained before its
        # natives end, so it admits no further attempt.
        subprocess.run([executable, '--instance-shutdown', database], capture_output=True,
                       text=True, env=environment)
        for process in processes:
            if process['ppid'] in running and not coordinator(process):
                try:
                    os.kill(process['pid'], signal.SIGTERM)
                except ProcessLookupError:
                    pass
