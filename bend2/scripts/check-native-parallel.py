#!/usr/bin/env python3
"""Run the native Python suites that check-native.sh leaves over, and the Node groups, in isolated workers."""
import concurrent.futures
import datetime
import json
import os
import pathlib
import re
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[2]
harness_path = runpy.run_path(str(ROOT / 'bend2/test/harness_commands.py'))['path']
BUILT_ARTIFACTS = ('baton2', 'process-test', 'process-test.c', 'codex-proxy-test',
                   'instance-test', 'git-test', 'land-test', 'stop-hook-entry',
                   'prompt-status-entry', 'usage-read',
                   'compile-queue-test', 'claude-credit-observe', 'api-key-exec',
                   'receive-focused', 'focused-codex-inbox', 'drain-sweep-store', 'stall-evidence',
                   'sqlite-failure-text-fixture', 'native-initial-sql-fixture')


# Several suites wait for a condition for as long as it takes, so a condition that can no longer come
# true held a runner for eight hours. The limit covers every suite here: five times the longest one
# measured on a loaded host (accept-kimi-hierarchy.py, 1,092 seconds on 30 December 2026).
SUITE_LIMIT_SECONDS = 5 * 1092


def suite_limit():
    return float(os.environ.get('BATON2_NATIVE_SUITE_LIMIT_SECONDS', SUITE_LIMIT_SECONDS))


def wait_for_suite(child, limit):
    """Return the suite's exit code and whether the limit ended it. A Python suite that is ended writes
    the place where each of its threads waited to its stderr (PYTHONFAULTHANDLER)."""
    try:
        return child.wait(timeout=limit), False
    except subprocess.TimeoutExpired:
        pass
    os.killpg(child.pid, signal.SIGABRT)
    try:
        child.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return child.wait(), True


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def run_by_check_native(root):
    """Return the suites that check-native.sh runs itself, with the programs each of them needs.

    A line that names single tests of a suite does not count: the whole suite runs here.
    """
    script = (root / 'bend2/scripts/check-native.sh').read_text().replace('\\\n', ' ')
    return set(re.findall(r'bend2/test/([\w.-]+\.py)(?!.*\.test_)', script))


def copy_tree(source, destination, log):
    destination.mkdir()
    argv = ['cp', '-a', '--reflink=auto', str(source) + '/.', str(destination)]
    result = subprocess.run(argv, stdout=log, stderr=log) if sys.platform.startswith('linux') else None
    if result is None or result.returncode:
        # Both attempts retain their output. A failed ordinary copy fails this suite.
        if result is not None:
            log.write(('Reflink copy exited ' + str(result.returncode) + '; running cp -a.\n').encode())
            log.flush()
        subprocess.run(['cp', '-a', str(source) + '/.', str(destination)],
                       stdout=log, stderr=log, check=True)


def cleanup_successful_run(work, ipc, successful):
    """Remove the copies of a suite, or of the whole run, once its test children exited cleanly."""
    if not successful:
        return False
    shutil.rmtree(work)
    shutil.rmtree(ipc)
    return True


def process_group_exists(process_group):
    """Return whether a suite process group still has members after its leader exits."""
    try:
        os.killpg(process_group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def main():
    work = pathlib.Path(tempfile.mkdtemp(prefix='native-suites-', dir=ROOT / '.scratch'))
    ipc = pathlib.Path(tempfile.mkdtemp(prefix='b2-native-'))
    run = os.environ.get('BATON2_LINUX_RUN')
    output = ((pathlib.Path(run) / 'evidence/native-suites') if run else
              pathlib.Path(tempfile.mkdtemp(prefix='native-suites-results-',
                                            dir=ROOT / '.scratch/bend2')))
    output.mkdir(parents=True, exist_ok=True)
    seed = work / 'seed'
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    with (output / 'prepare.log').open('wb') as log:
        subprocess.run(['git', 'clone', '--no-hardlinks', '--no-checkout', '--', str(ROOT), str(seed)],
                       stdout=log, stderr=log, check=True)
        subprocess.run(['git', '-C', str(seed), 'checkout', '--detach', commit],
                       stdout=log, stderr=log, check=True)
    # Include the current worktree bytes when the script is used before a commit.
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).split(b'\0')
    extra = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard', '-z'],
                                    cwd=ROOT).split(b'\0')
    for name in dict.fromkeys(tracked + extra):
        if not name:
            continue
        relative = os.fsdecode(name)
        source, destination = ROOT / relative, seed / relative
        if destination.exists() or destination.is_symlink():
            destination.unlink()
        if not source.exists() and not source.is_symlink():
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_symlink():
            destination.symlink_to(os.readlink(source))
        else:
            shutil.copy2(source, destination)
    for dependency in ('.bend', 'node_modules'):
        if (ROOT / dependency).exists() and not (seed / dependency).exists():
            (seed / dependency).symlink_to((ROOT / dependency).resolve(), target_is_directory=True)
    scratch = seed / '.scratch/bend2'
    scratch.mkdir(parents=True)
    for name in BUILT_ARTIFACTS:
        shutil.copy2(ROOT / '.scratch/bend2' / name, scratch / name)
    python = sys.argv[1]
    already_run = run_by_check_native(seed)
    queue = [{'label': path.name, 'argv': [python, 'bend2/test/' + path.name]}
             for path in sorted((seed / 'bend2/test').glob('*.py'))
             if path.name not in already_run]
    queue.extend([
        {'label': 'node-git-series', 'argv': ['node', '--test', 'bend2/test/git-series.mjs']},
        {'label': 'node-api-key-exec', 'argv': ['node', '--test', 'bend2/test/api-key-exec.test.mjs']},
        {'label': 'node-provider-availability', 'argv': ['node', '--test', 'bend2/test/provider-availability.mjs']},
        {'label': 'node-agent-summary', 'argv': ['node', '--test', 'bend2/test/agent-summary-check.test.mjs']},
        {'label': 'node-root-channel', 'argv': ['node', '--test',
            'bend2/test/root-channel-attach.test.mjs', 'bend2/test/codex-root-relay.test.mjs',
            'bend2/test/root-notice.test.mjs']},
        {'label': 'node-context-runtime', 'argv': ['node', '--test',
            'bend2/test/context-provider.test.mjs', 'bend2/test/context-project-policy.test.mjs',
            'bend2/test/ui-orchestra-server.test.mjs',
            'bend2/test/ui-orchestra-subscription.test.mjs',
            *[str(path.relative_to(seed)) for path in sorted((seed / 'bend2/tests/context-models').glob('*.test.mjs'))],
            *[str(path.relative_to(seed)) for path in sorted((seed / 'bend2/tests/runtime').glob('*.test.mjs'))]]},
    ])
    write(output / 'queue.json', {'source': str(ROOT), 'commit': commit, 'work': str(work),
                                 'runtime_root': str(ipc), 'concurrency': 4, 'suites': queue})
    lock = threading.Lock()
    results = []

    def run_suite(item):
        index, spec = item
        directory = work / str(index)
        directory.mkdir(mode=0o700)
        runtime = ipc / str(index)
        runtime.mkdir(mode=0o700)
        evidence = output / spec['label']
        evidence.mkdir()
        source = directory / 'source'
        started = time.monotonic()
        row = {'label': spec['label'], 'argv': spec['argv'], 'cwd': str(source),
               'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
               'stdout': str(evidence / 'stdout'), 'stderr': str(evidence / 'stderr')}
        try:
            with (evidence / 'prepare.log').open('wb') as log:
                copy_tree(seed, source, log)
            for name in ('tmp', 'runtime', 'harness'):
                (runtime / name).mkdir(mode=0o700)
            native_evidence = evidence / 'native-context'
            native_evidence.mkdir(mode=0o700)
            # Recruitment looks harness commands up on PATH. No suite reaches a client of the host.
            environment = dict(os.environ, PATH=harness_path(runtime / 'harness'),
                               TMPDIR=str(runtime / 'tmp'),
                               XDG_RUNTIME_DIR=str(runtime / 'runtime'),
                               PYTHONFAULTHANDLER='1',
                               BATON2_STOP_HOOK_FIXTURE=str(source / '.scratch/bend2/stop-hook-entry'),
                               FINAL_NATIVE_CONTEXT_EVIDENCE=str(native_evidence))
            # Only the suites that test the queue use the queue program of this build.
            suite = source / spec['argv'][1]
            if suite.suffix == '.py' and 'BATON2_COMPILE_QUEUE_BIN' in suite.read_text():
                environment['BATON2_COMPILE_QUEUE_BIN'] = str(source / '.scratch/bend2/compile-queue-test')
            # The inherited Python shim records each selected suite in its original output directory.
            with (evidence / 'stdout').open('wb') as stdout, (evidence / 'stderr').open('wb') as stderr:
                child = subprocess.Popen(spec['argv'], cwd=source, env=environment,
                                         stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                         start_new_session=True)
                row.update(pid=child.pid, native_evidence=str(native_evidence))
                write(evidence / 'execution.json', row)
                with lock:
                    print(json.dumps({'started': spec['label'], 'pid': child.pid,
                                      'evidence': str(evidence)}), flush=True)
                limit = suite_limit()
                child_code, limit_reached = wait_for_suite(child, limit)
                if limit_reached:
                    stderr.write(f'The suite did not end within {limit:g} seconds and was stopped.\n'.encode())
                has_remaining_processes = process_group_exists(child.pid)
                row.update(exit_code=1 if has_remaining_processes else child_code,
                           child_exit_code=child_code,
                           limit_reached=limit_reached,
                           natural_wait_completed=not limit_reached,
                           process_group_empty=not has_remaining_processes)
        except Exception:
            with (evidence / 'stderr').open('ab') as stderr:
                stderr.write(traceback.format_exc().encode())
            row.update(exit_code=1, preparation_or_wait_error=True)
        row.update(elapsed_seconds=time.monotonic() - started,
                   completed_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
        write(evidence / 'execution.json', row)
        with lock:
            results.append(row)
            write(output / 'results.json', results)
            print(json.dumps({'completed': spec['label'], 'exit_code': row['exit_code'],
                              'elapsed_seconds': row['elapsed_seconds'], 'evidence': str(evidence)}), flush=True)
        if row['exit_code']:
            # `evidence` can be in a runner's workspace, which goes with the job. The log stays.
            with lock:
                for name in ('stdout', 'stderr'):
                    text = (evidence / name).read_text(errors='replace') if (evidence / name).exists() else ''
                    print(f'--- {spec["label"]} {name}\n{text}', file=sys.stderr, flush=True)
        # A passed suite's results are in `evidence`. Its source copy goes at once, so a run
        # with a failed suite, or a stopped run, does not leave a copy for every suite.
        cleanup_successful_run(directory, runtime, row['exit_code'] == 0)
        return row['exit_code']

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(run_suite, enumerate(queue)))
    cleaned = cleanup_successful_run(work, ipc, not any(codes))
    if not cleaned:
        print(json.dumps({'preserved_work': str(work), 'preserved_runtime_root': str(ipc),
                          'reason': 'one or more suites failed; their isolated trees stay for review'}),
              flush=True)
    print(json.dumps({'suites': len(codes), 'failures': sum(code != 0 for code in codes),
                      'results': str(output / 'results.json'), 'work': str(work),
                      'scratch_cleanup': 'removed' if cleaned else 'preserved'}), flush=True)
    return int(any(code != 0 for code in codes))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('usage: check-native-parallel.py PYTHON3')
    raise SystemExit(main())
