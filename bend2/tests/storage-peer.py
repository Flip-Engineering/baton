"""A consumer owned by the native storage fixture."""
import ctypes
import os
import pathlib
import shutil
import signal
import sys

LINUX = sys.platform == 'linux'
proc = pathlib.Path(os.environ['BATON_STORAGE_TEST_PROC'])
entry = proc / str(os.getpid())
held = os.open(sys.argv[1], os.O_RDONLY) if sys.argv[1] else None


def finish(signum, frame):
    raise SystemExit(0)


signal.signal(signal.SIGTERM, finish)
if LINUX:
    # Failed native tests release their fixture consumers when the parent exits.
    assert ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0) == 0
if os.getppid() == 1:
    raise SystemExit('native fixture already exited')
closed = entry / 'closed'
if sys.argv[2] == '1' and LINUX:
    # The status of another account's process can be read, and its cwd,
    # executable, descriptors and mappings refuse access. The entry refuses
    # them itself: a host that mounts /proc with hidepid answers for such a
    # process as if it had ended.
    closed.mkdir(parents=True)
    for name in ('cwd', 'exe', 'fd', 'maps'):
        (entry / name).symlink_to(f'closed/{name}')
    (entry / 'status').symlink_to(f'/proc/{os.getpid()}/status')
    closed.chmod(0)
else:
    entry.symlink_to(f'/proc/{os.getpid()}')
try:
    print('ready', flush=True)
    signal.pause()
finally:
    if entry.is_symlink():
        entry.unlink()
    else:
        closed.chmod(0o700)
        shutil.rmtree(entry)
    if held is not None:
        os.close(held)
