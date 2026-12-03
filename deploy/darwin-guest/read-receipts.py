#!/usr/bin/env python3
"""Retain the structured results and standard streams at their published paths."""
import json
from pathlib import Path
import shutil
import sys
import tarfile

root = Path(sys.argv[1])
expected = {'smoke/summary.json': 'passed', 'install-check/result.json': 'ready'}
streams = {"smoke.stdout", "smoke.stderr", "install-check.stdout", "install-check.stderr"}
seen = set()
with tarfile.open(root / 'guest-evidence.tar.gz', 'r|gz') as archive:
    for member in archive:
        if member.name not in expected and member.name not in streams:
            continue
        if not member.isfile() or member.name in seen:
            sys.exit(f'Invalid guest receipt {member.name}')
        target = root / member.name
        target.parent.mkdir(exist_ok=True)
        with archive.extractfile(member) as source, target.open('xb') as destination:
            shutil.copyfileobj(source, destination)
        seen.add(member.name)
if sys.argv[2] == '0':
    for name, status in expected.items():
        if name not in seen or json.loads((root / name).read_text()).get('status') != status:
            sys.exit(f'Guest exited successfully without a {status} receipt at {name}')
