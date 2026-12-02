"""Keep a fixture database available until its native owner and final sweep exit."""

import subprocess
import time


def shutdown_fixture_database(executable, database, env=None):
    subprocess.run([str(executable), '--instance-shutdown', str(database)], env=env,
                   check=True, capture_output=True, text=True)
    wait_for_fixture_database_writers(executable, database)


def wait_for_fixture_database_writers(executable, database):
    writers = {f'{command} {operation} {database.resolve()}'
               for command in (executable.resolve(), '/proc/self/exe')
               for operation in ('--instance-owner', '--drain-sweep')}
    while True:
        processes = subprocess.run(['ps', '-axo', 'stat=,command='], check=True,
                                   capture_output=True, text=True)
        rows = (line.strip().split(None, 1) for line in processes.stdout.splitlines())
        if not any(len(row) == 2 and row[1] in writers and not row[0].startswith('Z')
                   for row in rows):
            return
        time.sleep(.01)
