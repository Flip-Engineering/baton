"""Exercise the managed update path through the coordinator with native fixtures."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from fixture_database import wait_for_fixture_database_writers


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2'))
FIXTURE = r"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

args = sys.argv[1:]
home = Path.home()
command = Path(sys.argv[0])
state = home / 'test-state'
if args == ['--version']:
    installed = (command.parent / '.muse-version').read_text().strip() if HARNESS == 'muse' else VERSION
    print(HARNESS, installed)
elif args == ['update'] or os.environ.get('MUSE_LAUNCHER_INSTALL') == '1':
    if HARNESS == 'codex':
        current = home / '.codex/packages/standalone/current'
        current.unlink()
        current.symlink_to(current.parent / 'releases/2.0.0')
        command.unlink()
        command.symlink_to(current / 'bin/codex')
        (current.parent / 'auto-update-version').write_text('2.0.0\n')
    elif HARNESS == 'claude-code':
        command.unlink()
        command.symlink_to(home / '.local/share/claude/versions/2.0.0')
    elif HARNESS == 'muse':
        (command.parent / '.muse-version').write_text('2.0.0\n')
    else:
        assert Path(shutil.which('omp')) == command
        shutil.copy2(state / 'omp-next', command.parent / '.next')
        (command.parent / '.next').replace(command)
    print('vendor output', flush=True)
    if (state / (HARNESS + '-fail')).exists():
        print('vendor error', file=sys.stderr)
        sys.exit(17)
elif args in (['debug', 'models'], ['models', '--json']):
    print(json.dumps({'models': [{'slug': 'model-' + VERSION}]}))
elif args[:3] == ['-c', 'forced_login_method="chatgpt"', 'exec']:
    sys.stdin.read()
    finished = subprocess.run([os.environ['BATON_COORDINATOR'], os.environ['BATON_DATABASE'],
                               'as', os.environ['BATON_SESSION'], 'completion-request',
                               '--text', 'Fixture completed.'], text=True, capture_output=True)
    assert finished.returncode == 0, finished.stdout + finished.stderr
    print(json.dumps({'type': 'thread.started', 'thread_id': 'native-fixture'}), flush=True)
    print(json.dumps({'type': 'item.completed', 'item': {
        'id': 'answer', 'type': 'agent_message', 'text': 'launched ' + VERSION}}), flush=True)
    print(json.dumps({'type': 'turn.completed', 'usage': {}}), flush=True)
elif args == ['hold']:
    print(VERSION, flush=True)
    sys.stdin.readline()
    print(VERSION, flush=True)
else:
    raise AssertionError(args)
"""


def recorded(path):
    """The spelling Baton records: persistent-path.h rewrites the runner's bind mount."""
    mounted, persistent = Path('/run/baton2-native-homelab'), '/mnt/nvme4tb/ci-runners/baton2-native-homelab'
    return str(Path(persistent) / path.relative_to(mounted) if path.is_relative_to(mounted) else path)


@unittest.skipUnless(sys.platform == 'linux', 'Managed harness updates run on Linux')
class HarnessUpdate(unittest.TestCase):
    def setUp(self):
        if not EXE.is_file():
            self.skipTest(f'Coordinator not built at {EXE}')
        parent = ROOT / '.scratch/bend2'
        parent.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / 'service-home'
        self.bin = self.home / '.local/bin'
        self.bin.mkdir(parents=True)
        self.state = self.home / 'test-state'
        self.state.mkdir()
        self.db = self.root / 'orchestra.db'
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ('BATON_DATABASE', 'BATON_SESSION', 'BATON2_GIT_REGISTRY',
                                   'BATON_COORDINATOR', 'BATON_ATTEMPT_DIRECTORY')}
        self.env['HOME'] = str(self.home)
        data = self.home / 'xdg-data'
        self.env['XDG_DATA_HOME'] = str(data)
        name = 'baton-harness-update@.timer'
        self.timer = data / 'systemd/user' / name
        self.timer.parent.mkdir(parents=True)
        self.timer.write_text((ROOT / 'bend2/deploy/linux' / name).read_text())
        self.call('attach', 'root', 'codex', 'native-root', '')
        self.addCleanup(self.shutdown)

    def shutdown(self):
        def owner(action):
            return subprocess.run([str(EXE), action, str(self.db)], cwd=self.root,
                                  env=self.env, text=True, capture_output=True, timeout=60)

        drained = owner('--instance-shutdown')
        exited = owner('--instance-wait')
        self.assertEqual(exited.returncode, 0, drained.stderr + exited.stderr)
        self.assertEqual(json.loads(exited.stdout)['state'], 'absent', drained.stderr)
        wait_for_fixture_database_writers(EXE, self.db)

    def call(self, *args):
        result = subprocess.run([str(EXE), str(self.db), *map(str, args)],
                                cwd=self.root, env=self.env, text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def write_client(self, file, harness, version):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f'#!{sys.executable}\nHARNESS = {harness!r}\nVERSION = {version!r}\n' + FIXTURE)
        file.chmod(0o755)

    def install_codex(self):
        package = self.home / '.codex/packages/standalone'
        old = package / 'releases/1.0.0/codex'
        self.write_client(old, 'codex', '1.0.0')
        self.write_client(package / 'releases/2.0.0/bin/codex', 'codex', '2.0.0')
        (package / 'current').symlink_to(old.parent)
        (package / 'auto-update-version').write_text('1.0.0\n')
        (self.bin / 'codex').symlink_to(package / 'current/codex')
        return old

    def install_omp(self):
        command = self.bin / 'omp'
        self.write_client(command, 'omp', '1.0.0')
        self.write_client(self.state / 'omp-next', 'omp', '2.0.0')
        return command

    def route(self, command, harness='codex'):
        self.call('attach', 'worker', harness, 'native-fixture', '')
        endpoint = [str(EXE), str(self.db), 'receive', 'worker', str(command),
                    'fixture-model', 'low', str(self.root), str(self.root / 'receiver.log')]
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET parent='root', model='fixture-model', effort='low', "
                       "workspace=?, endpoint=? WHERE id='worker'",
                       (str(self.root), json.dumps(endpoint)))

    def records(self, harness):
        directory = self.home / '.local/state/baton2/harness-updates' / harness
        return [json.loads(path.read_text()) for path in sorted(directory.rglob('*.json'))]

    def test_models_updates_a_legacy_path_and_reads_the_new_client(self):
        old = self.install_codex()
        self.route(old)
        answer = json.loads(self.call('models', 'worker'))
        self.assertEqual(answer['response']['models'], [{'slug': 'model-2.0.0'}])
        self.assertEqual(answer['command'], str(self.bin / 'codex'))
        record, = self.records('codex')
        self.assertEqual((record['oldVersion'], record['newVersion'], record['result']),
                         ('1.0.0', '2.0.0', 'updated'))

    def test_new_native_attempt_uses_the_updated_client(self):
        old = self.install_codex()
        self.route(old)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET endpoint=? WHERE id='root'", (json.dumps(['/bin/true']),))
        task = self.root / 'input'
        task.write_text('Run the fixture.\n')
        log = self.root / 'native.log'
        self.call('turn', 'worker', 'attempt-update', old, 'fixture-model', 'low',
                  self.root, task, log, 'native-fixture')
        with sqlite3.connect(self.db) as db:
            report = db.execute("SELECT body FROM messages WHERE id='attempt-update' "
                                "AND sender='worker' AND kind='report'").fetchone()
        self.assertEqual(report, ('launched 2.0.0',))
        self.assertEqual(self.records('codex')[0]['result'], 'updated')

    def test_scheduled_check_keeps_a_running_client_and_reuses_fresh_observation(self):
        command = self.install_omp()
        with subprocess.Popen([command, 'hold'], env=self.env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as running:
            self.assertEqual(running.stdout.readline().strip(), '1.0.0')
            try:
                receipt = json.loads(self.call('harness-update'))
                self.assertEqual(receipt['result'], 'updated')
                self.assertEqual(subprocess.check_output([command, '--version'], text=True).strip(),
                                 'omp 2.0.0')
            finally:
                output, _ = running.communicate('\n', timeout=10)
            self.assertEqual(running.returncode, 0)
            self.assertEqual(output.strip(), '1.0.0')
        self.assertEqual(json.loads(self.call('harness-update'))['id'], receipt['id'])
        record, = self.records('omp')
        self.assertGreater(record['time'], 0)
        os.utime(receipt['log'], (0, 0))
        next_receipt = json.loads(self.call('harness-update'))
        self.assertNotEqual(next_receipt['id'], receipt['id'])
        self.assertEqual((next_receipt['oldVersion'], next_receipt['newVersion'],
                          next_receipt['result']), ('2.0.0', '2.0.0', 'current'))

    def test_failure_restores_prior_selection_and_reaches_the_root(self):
        old = self.install_codex()
        self.route(old)
        (self.state / 'codex-fail').touch()
        for _ in range(2):
            answer = json.loads(self.call('models', 'worker'))
            self.assertEqual(answer['response']['models'], [{'slug': 'model-1.0.0'}])
        self.assertEqual((self.bin / 'codex').resolve(), old)
        self.assertEqual((old.parents[2] / 'auto-update-version').read_text(), '1.0.0\n')
        record, = self.records('codex')
        self.assertEqual(record['result'], 'failed')
        self.assertEqual(record['newVersion'], '1.0.0')
        self.assertEqual(record['exitCode'], 17)
        self.assertIn('vendor error', record['stderr'])
        with sqlite3.connect(self.db) as db:
            rows = db.execute("SELECT sender, recipient, body FROM messages WHERE kind='report'").fetchall()
        sender, recipient, body = rows[0]
        self.assertEqual((sender, recipient), ('worker', 'root'))
        self.assertEqual(len(rows), 1)
        self.assertIn(record['id'], body)
        self.assertIn('vendor updater exited 17', body)

    def test_launch_and_scheduled_refresh_use_the_installed_timer_interval(self):
        self.route(self.install_codex())
        first = json.loads(self.call('harness-update'))
        self.timer.write_text('[Timer]\nOnUnitInactiveSec=120\n')
        past = time.time() - 125
        os.utime(first['log'], (past, past))
        self.call('models', 'worker')
        self.assertEqual(len(self.records('codex')), 2)
        current = json.loads(self.call('harness-update'))
        self.assertNotEqual(current['id'], first['id'])
        self.timer.write_text('[Timer]\nOnUnitInactiveSec=7200\n')
        past = time.time() - 4000
        os.utime(current['log'], (past, past))
        self.assertEqual(json.loads(self.call('harness-update'))['id'], current['id'])

    def test_legacy_omp_wrapper_and_standard_install_both_update(self):
        default = self.install_omp()
        legacy = self.home / '.local/share/baton-native-clients/omp-1.0.0-linux-x64/omp'
        self.write_client(legacy, 'omp', '1.0.0')
        wrapper = self.home / '.local/libexec/omp-batonci-env'
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\nexport OMP_WRAPPER_PRESENT=1\n'
                           f'exec "{legacy}" "$@"\n')
        wrapper.chmod(0o755)
        self.route(wrapper, harness='omp')
        answer = json.loads(self.call('models', 'worker'))
        self.assertEqual(answer['command'], str(wrapper))
        self.assertEqual(answer['response']['models'], [{'slug': 'model-2.0.0'}])
        self.assertEqual(subprocess.check_output([default, '--version'], text=True).strip(),
                         'omp 1.0.0')
        receipts = [json.loads(line) for line in self.call('harness-update').splitlines()]
        self.assertEqual({(r['installation'], r['newVersion']) for r in receipts},
                         {(str(default), '2.0.0'), (str(legacy), '2.0.0')})

    def test_scheduled_failure_reaches_the_root(self):
        command = self.install_omp()
        (self.state / 'omp-fail').touch()
        receipt = json.loads(self.call('harness-update'))
        self.assertEqual(receipt['result'], 'failed')
        self.assertEqual(subprocess.check_output([command, '--version'], text=True).strip(),
                         'omp 1.0.0')
        with sqlite3.connect(self.db) as db:
            recipient, body = db.execute(
                "SELECT recipient, body FROM messages WHERE kind='report'").fetchone()
        self.assertEqual(recipient, 'root')
        self.assertIn(receipt['id'], body)

    def test_scheduled_check_uses_claude_and_muse_vendor_update_commands(self):
        versions = self.home / '.local/share/claude/versions'
        self.write_client(versions / '1.0.0', 'claude-code', '1.0.0')
        self.write_client(versions / '2.0.0', 'claude-code', '2.0.0')
        (self.bin / 'claude').symlink_to(versions / '1.0.0')
        self.write_client(self.bin / 'muse', 'muse', '1.0.0')
        (self.bin / '.muse-version').write_text('1.0.0\n')
        receipts = [json.loads(line) for line in self.call('harness-update').splitlines()]
        self.assertEqual({(r['harness'], r['newVersion'], r['result']) for r in receipts},
                         {('claude-code', '2.0.0', 'updated'), ('muse', '2.0.0', 'updated')})

    def test_claude_receiver_keeps_the_standard_launcher_across_update(self):
        versions = self.home / '.local/share/claude/versions'
        old = versions / '1.0.0'
        self.write_client(old, 'claude-code', '1.0.0')
        self.write_client(versions / '2.0.0', 'claude-code', '2.0.0')
        launcher = self.bin / 'claude'
        launcher.symlink_to(old)
        custom = self.root / 'pinned-claude'
        self.write_client(custom, 'claude-code', '1.0.0')
        self.env['PATH'] = str(self.bin) + os.pathsep + self.env.get('PATH', os.defpath)
        log = self.root / 'native.log'

        started = json.loads(self.call('start-setup', 'worker', 'claude-code', 'claude',
                                       'fixture-model', 'low', self.root, log))
        self.assertEqual(started['endpointArgv'][-5], recorded(launcher))
        self.call('connect', 'worker', 'native-fixture', json.dumps(started['endpointArgv']))
        registered = json.loads(self.call('receiver', 'worker', launcher, log))
        self.assertEqual(registered['endpoint'][-5], recorded(launcher))
        self.call('start-setup', 'custom', 'claude-code', custom, 'fixture-model',
                  'low', self.root, self.root / 'custom.log')

        with subprocess.Popen([launcher, 'hold'], env=self.env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as running:
            try:
                self.assertEqual(running.stdout.readline().strip(), '1.0.0')
                receipt = json.loads(self.call('harness-update'))
                self.assertEqual(receipt['result'], 'updated')
                old.unlink()
                self.assertEqual(subprocess.check_output([launcher, '--version'], text=True).strip(),
                                 'claude-code 2.0.0')
            finally:
                output, _ = running.communicate('\n', timeout=10)
            self.assertEqual((running.returncode, output.strip()), (0, '1.0.0'))

        worker = json.loads(self.call('session', 'worker'))
        self.assertEqual((worker['harness'], worker['model'], worker['native'], worker['workspace']),
                         ('claude-code', 'fixture-model', 'native-fixture', recorded(self.root)))
        self.assertEqual(worker['endpointArgv'], registered['endpoint'])
        pinned = json.loads(self.call('session', 'custom'))
        self.assertEqual(pinned['endpointArgv'][-5], recorded(custom))
        self.assertEqual(subprocess.check_output([custom, '--version'], text=True).strip(),
                         'claude-code 1.0.0')


if __name__ == '__main__':
    unittest.main()
