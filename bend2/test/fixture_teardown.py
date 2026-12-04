"""The end of a test fixture's Baton processes before its directory is removed."""
import json
import os
import pathlib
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
    the wait answered. Each such process is awaited, and an owner that one of
    them started is shut down in turn. Raises AssertionError when
    --instance-shutdown or --instance-wait fails or the owner is not absent."""
    executable, database = str(executable), str(database)
    texts = {str(directory), os.path.realpath(directory)}
    owners = {database, os.path.realpath(database)}

    def names():
        # Native custody can also launch the owner through /proc/self/exe on Linux,
        # and endpoints and natives of a fixture are often scripts in its directory.
        found = {'exe', 'omp', 'node', pathlib.Path(sys.executable).name[:15]}
        for folder in (pathlib.Path(executable).parent, pathlib.Path(directory)):
            if folder.is_dir():
                found |= {path.name[:15] for path in folder.iterdir()}
        return found

    def only_owners():
        processes = [process for process in receive_fixture.process_table(names=names())
                     if any(text in process['command'] for text in texts)
                     and not process['status'].startswith('Z')]
        if all(' --instance-owner ' in process['command']
               and any(owner in process['command'] for owner in owners) for process in processes):
            return (processes,)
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
        remaining, = receive_fixture.Receive.eventually(
            None, only_owners, 'A process of this run still names the fixture directory.')
        if not remaining:
            return
