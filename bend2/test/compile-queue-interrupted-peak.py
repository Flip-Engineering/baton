#!/usr/bin/env python3
"""Retain measured memory when an owned queue supervisor is interrupted (#1068)."""
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time


BINARY = Path(os.environ['BATON2_COMPILE_QUEUE_BIN']).resolve()
T = Path(tempfile.mkdtemp(prefix='compile-queue-interrupted-peak-'))
STATE = T / 'queue'
STATE.mkdir(mode=0o2770)
STATE.chmod(0o2770)
SOURCE = T / 'source'
SOURCE.mkdir()
ENTRY = SOURCE / 'main.bend'
ENTRY.write_text('import Base\ndef main() -> IO(Unit): IO.pure(Unit, Unit{})\n')
FAKE = T / 'compiler'
FAKE.write_text('''#!/usr/bin/env python3
import gc,json,os,pathlib,sys,time
root=pathlib.Path(os.environ['INTERRUPTED_PEAK_ROOT'])
output=pathlib.Path(sys.argv[sys.argv.index('-o')+1])
if '--hold' in sys.argv:
 memory=bytearray(32*1024*1024)
 for offset in range(0,len(memory),4096):memory[offset]=1
 (root/'child.tmp').write_text(json.dumps({'pid':os.getpid(),'supervisor':os.getppid()}))
 (root/'child.tmp').replace(root/'child.json')
 while not (root/'drop').exists():time.sleep(0.02)
 del memory
 gc.collect()
 (root/'dropped').touch()
 while not (root/'release').exists():time.sleep(0.02)
output.write_text('int main(void) { return 0; }\\n')
print('disposable child completed',flush=True)
''')
FAKE.chmod(0o755)
ENV = dict(os.environ, BATON_COMPILE_QUEUE_ROOT=str(STATE),
           INTERRUPTED_PEAK_ROOT=str(T))
ENV.pop('BATON_COMPILE_QUEUE_COMPILED', None)
ENV.pop('BATON_COMPILE_QUEUE_TELEMETRY', None)


def fields(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


def until(description, observe):
    # This deadline detects a broken disposable fixture and retains its evidence.
    end = time.monotonic() + 30
    while time.monotonic() < end:
        value = observe()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError((description, T))


def proc_identity(pid):
    proc = Path('/proc') / str(pid)
    row = (proc / 'stat').read_text().rsplit(') ', 1)[1].split()
    return {'pid': pid, 'ppid': int(row[1]), 'session': int(row[3]),
            'starttime': row[19], 'uid': proc.stat().st_uid}


def signal_handled(pid):
    status = (Path('/proc') / str(pid) / 'status').read_text()
    row = dict(line.split(':', 1) for line in status.splitlines() if ':' in line)
    return int(row['SigPnd'].strip(), 16) == 0 and int(row['ShdPnd'].strip(), 16) == 0


def shared_peaks():
    return {p.name: p.read_bytes() for p in (STATE / 'peaks').iterdir() if p.is_file()}


def request(tag, hold=False):
    output = T / (tag + '.c')
    command = [str(FAKE), str(ENTRY), '-o', str(output)]
    if hold:
        command.append('--hold')
    args = ['--kind', 'cgen', '--state-root', str(STATE),
            '--cwd', str(SOURCE), '--root', str(SOURCE), '--source-root', str(SOURCE),
            '--entry', ENTRY.name, '--compiler', str(FAKE), '--artifact', 'output.c=' + str(output),
            '--option', 'fixture=' + tag, '--', *command]
    key = subprocess.check_output([str(BINARY), '--', 'key', *args], env=ENV, text=True).strip()
    with (T / (tag + '.stdout')).open('wb') as out, (T / (tag + '.stderr')).open('wb') as err:
        argv = [str(BINARY), '--', 'run', '--receipt', str(T / (tag + '.receipt')), *args]
        process = subprocess.Popen(argv, env=ENV, stdout=out, stderr=err)
    (T / (tag + '.request.json')).write_text(json.dumps({'key': key, 'argv': argv,
                                                       'client_pid': process.pid}, indent=2) + '\n')
    return process, STATE / 'keys' / key


client = None
try:
    client, success_key = request('success')
    assert client.wait(timeout=30) == 0, ('successful fixture exit', T)
    success = fields(success_key / 'completed/result')
    assert success['status'] == 'completed' and success['verified'] == '1', (success, T)
    before = shared_peaks()
    assert before, ('successful fixture recorded no shared history', T)
    successful_peak = max(int(v.decode().split('=', 1)[1]) for v in before.values())
    print('PASS successful fixture establishes shared history')

    client, keydir = request('interrupted', hold=True)
    until('owned child identity', lambda: (T / 'child.json').exists())
    child = json.loads((T / 'child.json').read_text())
    supervisor = child['supervisor']
    identity = proc_identity(supervisor)
    assert identity['uid'] == os.getuid() and identity['session'] == supervisor, (identity, T)
    assert proc_identity(child['pid'])['ppid'] == supervisor, (child, T)
    active = fields(keydir / 'active')
    assert int(active['pid']) == supervisor and active['starttime'] == identity['starttime'], (active, T)
    attempt, = (keydir / 'runs').iterdir()
    metadata = fields(attempt / 'meta')
    assert metadata['key'] == keydir.name and metadata['attempt'] == str(attempt), (metadata, T)

    def usage():
        for claim in (STATE / 'admission/running').iterdir():
            row = fields(claim)
            if row.get('pid') == str(supervisor) and row.get('key') == keydir.name:
                value = STATE / 'admission/usage' / claim.name
                if value.exists():
                    assert time.time() - value.stat().st_mtime < 10, ('stale owned usage', T)
                    return int(fields(value)['kb'])
        return 0

    measured = until('published memory above successful history',
                     lambda: (n if (n := usage()) > successful_peak + 16384 else 0))
    (T / 'drop').touch()
    until('child released its allocation', lambda: (T / 'dropped').exists())
    reduced = until('published memory decreased',
                    lambda: (n if 0 < (n := usage()) < measured - 16384 else 0))
    assert proc_identity(supervisor) == identity, ('supervisor identity changed', T)
    os.kill(supervisor, signal.SIGTERM)
    # The live child holds completion while the supervisor handles the signal.
    until('owned supervisor handled signal', lambda: signal_handled(supervisor))
    assert client.poll() is None, ('supervisor completed before child release', T)
    (T / 'release').touch()
    assert client.wait(timeout=30) == 130, ('interrupted fixture exit', T)
    result = fields(attempt / 'result')
    assert (result['status'], result['exit'], result['verified'], result['detail']) == (
        'canceled', '130', '0', 'execution canceled'), (result, T)
    assert result['key'] == keydir.name and result['attempt'] == str(attempt), (result, T)
    assert result['external'] == '0', (result, T)
    assert (attempt / 'stdout').read_text() == 'disposable child completed\n', (result, T)
    print('PASS interrupted supervisor preserves canceled result after child success')
    observed = {'child': child, 'supervisor': identity, 'measured_kb': measured,
                'reduced_kb': reduced, 'result': result}
    (T / 'observed.json').write_text(json.dumps(observed, indent=2) + '\n')
    attempt_peak = int(fields(attempt / 'peak')['peak_kb'])
    key_peak = int(fields(keydir / 'peak')['peak_kb'])
    assert attempt_peak >= measured and key_peak >= attempt_peak, (measured, reduced, attempt_peak, key_peak, T)
    assert shared_peaks() == before, ('interrupted fixture changed successful shared history', T)
    assert not (keydir / 'completed').exists(), ('interrupted result was published as successful', T)
    observed.update(attempt_peak_kb=attempt_peak, key_peak_kb=key_peak)
    (T / 'observed.json').write_text(json.dumps(observed, indent=2) + '\n')
    print('PASS interrupted attempt and exact key retain sampled high water; successful shared history is preserved')
finally:
    # Release only this fixture's child and keep ownership of its existing client.
    (T / 'drop').touch()
    (T / 'release').touch()
    print('evidence=' + str(T), flush=True)
    if client is not None and client.poll() is None:
        client.wait(timeout=30)
