"""The commands of the harnesses that a fixture recruits.

recruit looks the harness's command up on PATH and registers a receiver that runs
it for the session's input. A fixture brings its own commands, so its result does
not depend on the clients installed on the host, and no installed client runs.
"""
import os
import pathlib
import sys

NAMES = ('claude', 'codex', 'omp', 'muse', 'dsh')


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
