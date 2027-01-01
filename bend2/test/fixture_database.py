"""Keep a fixture database available until its native owner and final sweep exit."""

import subprocess
import time


def shutdown_fixture_database(executable, database, env=None):
    subprocess.run([str(executable), '--instance-shutdown', str(database)], env=env,
                   check=True, capture_output=True, text=True)
    wait_for_fixture_database_writers(database)


def wait_for_fixture_database_writers(database, operations=('--instance-owner', '--drain-sweep')):
    # The program is named by its path, /proc/self/exe or /proc/PID/exe.
    writers = tuple(f' {operation} {database.resolve()}' for operation in operations)
    while True:
        processes = subprocess.run(['ps', '-axo', 'stat=,command='], check=True,
                                   capture_output=True, text=True)
        rows = (line.strip().split(None, 1) for line in processes.stdout.splitlines())
        if not any(len(row) == 2 and row[1].endswith(writers) and not row[0].startswith('Z')
                   for row in rows):
            return
        time.sleep(.01)
