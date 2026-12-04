"""Stated ranges of essential variables and the notice of an excursion.

A session states the range of an essential variable of its Orchestra with
range VARIABLE LOW HIGH and reads it back with its current value. The
transaction that delivers a settled turn's report evaluates the ranges of the
player's Orchestras. A variable outside its range that was inside at the
previous evaluation produces one message of kind range to the session that
stated the range; the next excursion after a return inside produces the next
one. The notice is an ordinary message: its delivery runs the recipient's
endpoint, which wakes a Conductor whose turn has ended.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


class Ranges(unittest.TestCase):
    def setUp(self):
        if not EXE.is_file():
            self.fail(f'Coordinator not built at {EXE}')
        (ROOT / '.scratch/bend2').mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.db = self.directory / 'state.db'
        self.environment = {key: value for key, value in os.environ.items()
                            if key not in ('BATON_DATABASE', 'BATON_SESSION', 'BATON2_GIT_REGISTRY')}
        self.environment['HOME'] = str(self.directory / 'home')
        (self.directory / 'home').mkdir()
        self.addCleanup(self.shutdown)
        self.repo = self.directory / 'repo'
        self.repo.mkdir()
        for args in [('init', '-q'), ('config', 'user.name', 'Range fixture'),
                     ('config', 'user.email', 'fixture@example.invalid'),
                     ('commit', '-qm', 'Initial tree', '--allow-empty')]:
            subprocess.run(['git', '-C', str(self.repo), *args], check=True, text=True, capture_output=True)
        # The seat's endpoint records each message id that Baton delivers to it.
        self.deliveries = self.directory / 'seat-deliveries'
        recorder = self.directory / 'seat-endpoint'
        recorder.write_text('#!' + sys.executable + '\n' + textwrap.dedent(f'''
            import sys
            with open({str(self.deliveries)!r}, 'a') as record: record.write(sys.argv[-1] + '\\n')
            '''))
        recorder.chmod(0o700)
        self.endpoint = json.dumps(['/bin/true'])
        self.call('attach', 'operator', 'fixture', '', '')
        self.call('role', 'operator', 'operator')
        self.call('attach', 'seat', 'claude-code', '', json.dumps([str(recorder)]))
        self.call('role', 'seat', 'principal-conductor')
        self.call('message', 'seat-task', 'operator', 'seat', 'task', 'Deliver the merged tool.')
        self.call('as', 'seat', 'read', 'seat-task')
        self.task = self.directory / 'task.txt'
        self.task.write_text('Build part A.')

    def shutdown(self):
        if self.db.exists():
            subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                           capture_output=True, text=True, env=self.environment)

    def run_exe(self, *args):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.environment)

    def call(self, *args):
        result = self.run_exe(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def stop_hook(self, session='seat'):
        result = subprocess.run([str(EXE), '--stop-hook'], input=json.dumps({'hook_event_name': 'Stop'}),
                                capture_output=True, text=True,
                                env={**self.environment, 'BATON_SESSION': session, 'BATON_DATABASE': str(self.db)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def worker(self, name):
        self.call('recruit', name, 'seat', 'claude-code', 'model', 'low', str(self.repo),
                  name + '-branch', str(self.directory / name), 'HEAD')
        self.call('connect', name, '', self.endpoint)
        self.call('message', name + '-task', 'seat', name, 'task', 'Build part A.')
        self.call('as', name, 'read', name + '-task')

    def native(self, name, session, failing):
        """A Claude Code fixture native: it fails at once, or reads its input and ends its turn."""
        native = self.directory / name
        native.write_text('#!' + sys.executable + '\n' + textwrap.dedent(f'''
            import json, re, subprocess, sys
            if sys.argv[1:] == ['--version']:
                print('2.0.0 (Claude Code)')
                sys.exit(0)
            if {failing!r}: sys.exit(1)
            prompt = json.loads(sys.stdin.readline())['message']['content']
            for ident in dict.fromkeys(re.findall(r'\\[id: ([^\\]]+)\\]', prompt)):
                subprocess.run([{str(EXE)!r}, {str(self.db)!r}, 'as', {session!r}, 'read', ident], capture_output=True)
            print(json.dumps({{'type': 'system', 'subtype': 'init', 'session_id': 'native-' + {session!r},
                              'model': 'fixture-model'}}), flush=True)
            print(json.dumps({{'type': 'result', 'result': 'Turn ended.',
                              'session_id': 'native-' + {session!r}, 'is_error': False}}), flush=True)
            '''))
        native.chmod(0o700)
        return native

    def turn(self, session, ident, failing):
        native = self.native(ident + '-native', session, failing)
        return subprocess.run([str(EXE), str(self.db), 'turn', session, ident, str(native), 'fixture-model',
                               'high', str(self.directory), str(self.task), str(self.directory / (ident + '.jsonl')), ''],
                              capture_output=True, text=True, env=self.environment, timeout=300)

    def notices(self):
        with sqlite3.connect(self.db) as db:
            return db.execute("SELECT id,sender,recipient,body FROM messages WHERE kind='range' ORDER BY seq").fetchall()

    def unread(self):
        with sqlite3.connect(self.db) as db:
            return [row[0] for row in db.execute(
                "SELECT m.id FROM messages m WHERE m.recipient='seat' AND NOT EXISTS("
                "SELECT 1 FROM message_reads r WHERE r.message=m.id AND r.recipient='seat') ORDER BY m.seq")]

    def test_a_stated_range_is_read_back_and_a_later_statement_replaces_it(self):
        stated = self.call('as', 'seat', 'range', 'largest-recipient-share', '-', '0.4')
        # Every message so far is between the operator and the seat, so the larger
        # of the two recipients' shares is at least one half.
        with sqlite3.connect(self.db) as db:
            recipients = [row[0] for row in db.execute(
                "SELECT recipient FROM messages WHERE (sender='seat' OR recipient='seat') AND kind<>'range'")]
        share = round(max(map(recipients.count, recipients)) / len(recipients), 4)
        self.assertGreaterEqual(share, 0.5)
        self.assertEqual({key: stated[key] for key in ('owner', 'variable', 'low', 'high', 'value', 'inside')},
                         {'owner': 'seat', 'variable': 'largest-recipient-share', 'low': None, 'high': 0.4,
                          'value': share, 'inside': False})
        self.assertEqual(self.call('as', 'seat', 'range', 'largest-recipient-share'), stated)
        self.assertEqual(self.call('as', 'seat', 'range'), [stated])
        replaced = self.call('as', 'seat', 'range', 'largest-recipient-share', '0.25', '1')
        self.assertEqual((replaced['low'], replaced['high'], replaced['inside']), (0.25, 1.0, True))
        self.call('as', 'seat', 'range', 'answer-seconds', '-', '120')
        listed = self.call('as', 'seat', 'range')
        self.assertEqual([(row['variable'], row['low'], row['high']) for row in listed],
                         [('answer-seconds', None, 120.0), ('largest-recipient-share', 0.25, 1.0)])
        # No answer is recorded, so the median answer delay has no value and is neither inside nor outside.
        self.assertEqual((listed[0]['value'], listed[0]['inside']), (None, None))
        # Ranges belong to the session that stated them.
        self.worker('worker-a')
        self.assertEqual(self.call('as', 'worker-a', 'range'), [])

    def test_a_statement_is_refused_for_an_unknown_variable_or_bound(self):
        for args, text in [(('speed', '-', '1'), 'Unknown variable speed'),
                           (('answer-seconds', 'soon', '1'), 'LOW must be a number or -.'),
                           (('answer-seconds', '1', '.5'), 'HIGH must be a number or -.'),
                           (('answer-seconds', '9', '1'), 'LOW must not exceed HIGH.'),
                           (('answer-seconds', '1'), 'Use range')]:
            result = self.run_exe('as', 'seat', 'range', *args)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn(text, result.stderr)
        result = self.run_exe('as', 'seat', 'range', 'answer-seconds')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.call('as', 'seat', 'range'), [])

    def test_a_variable_outside_its_range_produces_one_notice_per_excursion(self):
        self.worker('worker-a')
        self.call('as', 'seat', 'range', 'abnormal-end-share', '-', '0.5')
        expected = []
        # Ends: fail (1/1 outside), fail (2/2), success (2/3), success (2/4 inside), fail (3/5 outside).
        for ident, failing, notice in [('w1', True, True), ('w2', True, False), ('w3', False, False),
                                       ('w4', False, False), ('w5', True, True)]:
            self.turn('worker-a', ident, failing)
            if notice:
                expected.append('range:' + ident + ':seat:abnormal-end-share')
            self.assertEqual([row[0] for row in self.notices()], expected, ident)
        ident, sender, recipient, body = self.notices()[0]
        self.assertEqual((sender, recipient), ('seat', 'seat'))
        self.assertIn('abnormal-end-share is 1.0, outside the stated range - to 0.5', body)
        self.assertIn('turn w1 of worker-a', body)
        self.assertIn('measure, structure and propose', body)
        self.assertIn('0.6, outside', self.notices()[1][3])
        read = self.call('as', 'seat', 'range', 'abnormal-end-share')
        self.assertEqual((read['value'], read['inside']), (0.6, False))

    def test_a_variable_inside_its_range_produces_no_notice(self):
        self.worker('worker-a')
        self.call('as', 'seat', 'range', 'abnormal-end-share', '-', '0.5')
        self.call('as', 'seat', 'range', 'answer-seconds', '-', '1')
        self.call('as', 'seat', 'range', 'largest-recipient-share', '0', '1')
        self.turn('worker-a', 'w1', False)
        self.turn('worker-a', 'w2', False)
        self.assertEqual(self.notices(), [])
        self.assertEqual(self.call('as', 'seat', 'range', 'abnormal-end-share')['value'], 0.0)

    def test_the_escaped_defect_share_is_the_failed_share_of_claims_no_draw_selected(self):
        self.worker('worker-a')
        self.call('as', 'seat', 'range', 'escaped-defect-share', '-', '0.2')
        self.assertIsNone(self.call('as', 'seat', 'range', 'escaped-defect-share')['value'])
        self.call('as', 'seat', 'inspection', 'worker-a', '1', '0.5')

        def claim(number):
            finding = f'worker-a-claim-{number}'
            self.call('record-typed', finding, 'worker-a', 'finding', f'Claim {number} holds.',
                      f'run:check-{number}', 'One run.')
            return finding

        # One hold reaches the clearance number, so the later claims are sampled.
        self.call('as', 'seat', 'verify', claim(0), 'holds')
        sampled = [claim(number) for number in range(1, 25)]
        with sqlite3.connect(self.db) as db:
            selected = dict(db.execute('SELECT finding, selected FROM inspection_draws'))
        results = {finding: 'fails' if index % 3 == 0 else 'holds' for index, finding in enumerate(sampled)}
        for finding in sampled:
            self.call('as', 'seat', 'verify', finding, results[finding])
        # A later verification and the author's own do not change a claim's outcome.
        self.call('as', 'seat', 'verify', sampled[0], 'holds')
        self.call('as', 'worker-a', 'verify', sampled[1], 'fails')
        unselected = [finding for finding in sampled if not selected[finding]]
        failed = sum(results[finding] == 'fails' for finding in unselected)
        value = self.call('as', 'seat', 'range', 'escaped-defect-share')['value']
        if unselected:
            self.assertAlmostEqual(value, failed / len(unselected), places=4)
        else:
            self.assertIsNone(value)

    def test_a_range_of_an_ancestor_is_evaluated_at_a_descendant_turn(self):
        self.worker('worker-a')
        self.call('recruit', 'helper', 'worker-a', 'claude-code', 'model', 'low', str(self.repo),
                  'helper-branch', str(self.directory / 'helper'), 'HEAD')
        self.call('connect', 'helper', '', self.endpoint)
        self.call('message', 'helper-task', 'worker-a', 'helper', 'task', 'Check part A.')
        self.call('as', 'helper', 'read', 'helper-task')
        self.call('as', 'seat', 'range', 'abnormal-end-share', '-', '0.5')
        self.call('as', 'worker-a', 'range', 'abnormal-end-share', '-', '0.5')
        self.turn('helper', 'h1', True)
        self.assertEqual(sorted((row[0], row[2]) for row in self.notices()),
                         [('range:h1:seat:abnormal-end-share', 'seat'),
                          ('range:h1:worker-a:abnormal-end-share', 'worker-a')])

    def test_the_notice_wakes_a_resting_conductor(self):
        self.worker('worker-a')
        self.call('as', 'seat', 'range', 'abnormal-end-share', '-', '0.4')
        # The seat ends its turn while its worker holds live work: no continuation is queued.
        ended = self.turn('seat', 'turn-1', False)
        self.assertEqual(ended.returncode, 0, ended.stdout + ended.stderr)
        self.assertEqual(self.stop_hook(), '')
        self.assertEqual(self.unread(), [])
        self.deliveries.write_text('')
        # The worker's failed turn makes one run of two end abnormally: 0.5 is above 0.4.
        self.turn('worker-a', 'w1', True)
        notice = 'range:w1:seat:abnormal-end-share'
        self.assertEqual([row[0] for row in self.notices()], [notice])
        self.assertIn(notice, self.unread())
        # Baton ran the seat's endpoint with the notice, which starts the seat's next turn.
        self.assertIn(notice, self.deliveries.read_text().splitlines())
        self.assertIn('unread inputs', json.loads(self.stop_hook())['reason'])


if __name__ == '__main__':
    unittest.main()
