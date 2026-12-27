"""The commands of the harnesses that a fixture recruits.

recruit looks the harness's command up on PATH and registers a receiver that runs
it for the session's input. A fixture brings its own commands, so its result does
not depend on the clients installed on the host, and no installed client runs.
"""
import os
import pathlib
import sys

NAMES = ('claude', 'codex', 'omp', 'muse', 'dsh')

# A fixture's native calls this before it reads a message as its session: an owned read
# needs this attempt's running execution and its native recorded for the session (#1412).
WAIT_FOR_OWNED_TURN = '''def wait_for_owned_turn(native):
    import os,sqlite3,time
    from urllib.parse import quote
    while True:
        with sqlite3.connect("file:"+quote(os.environ["BATON_DATABASE"])+"?mode=ro",uri=True) as database:
            if database.execute("SELECT 1 FROM sessions s JOIN executions e ON e.session=s.id "
                                "WHERE s.id=? AND s.native=? AND e.directory=? AND e.phase='running'",
                                (os.environ["BATON_SESSION"],native,os.environ["BATON_ATTEMPT_DIRECTORY"])).fetchone(): return
        time.sleep(.01)
'''


def path(directory):
    """Write a command for each harness into DIRECTORY, except where the fixture has
    its own, and return a PATH that finds them first. The commands exit with status 1."""
    for name in NAMES:
        command = pathlib.Path(directory) / name
        if not command.exists():
            command.write_text(f'#!/bin/sh\necho "The {name} command of this fixture runs no model." >&2\nexit 1\n')
            command.chmod(0o755)
    return str(directory) + os.pathsep + os.environ.get('PATH', os.defpath)


if __name__ == '__main__':
    print(path(sys.argv[1]))
