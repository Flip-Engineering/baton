"""An urgent message climbs one level at a time.

A session sends an urgent message to its current coordinator. The message is
delivered and wakes the coordinator like any message, and the inbox lists it
first. When the session that holds it cannot run, or an attempt of that session
exits after it read the message and no level has sent the original sender a
message since its delivery, Baton delivers it to that session's own
coordinator, and from the root Conductor to the operator. The read lists each
level with its delivery, first read and answer times.

The fixture is an operator, a root Conductor (seat), an Associate Conductor
under it (lead) and a Player under the lead (worker).
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = pathlib.Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()


class Urgent(unittest.TestCase):
    def setUp(self):
        if not EXE.is_file():
            self.fail(f'Coordinator not built at {EXE}')
        (ROOT / '.scratch/bend2').mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2', prefix='urgent-')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.db = self.directory / 'state.db'
        self.environment = {key: value for key, value in os.environ.items()
                            if key not in ('BATON_DATABASE', 'BATON_SESSION', 'BATON2_GIT_REGISTRY')}
        self.environment['HOME'] = str(self.directory / 'home')
        (self.directory / 'home').mkdir()
        self.addCleanup(self.shutdown)
        self.call('attach', 'operator', 'fixture', '', '')
        self.call('role', 'operator', 'operator')
        self.call('attach', 'seat', 'claude-code', '', self.endpoint('seat'))
        self.call('role', 'seat', 'principal-conductor')
        for session in ('lead', 'worker'):
            self.call('attach', session, 'claude-code', '', self.endpoint(session))
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET parent='seat' WHERE id='lead'")
            db.execute("UPDATE sessions SET parent='lead' WHERE id='worker'")
        self.call('role', 'lead', 'associate-conductor')
        self.assign('seat-task', 'operator', 'seat', 'Deliver the merged tool.')
        self.assign('lead-task', 'seat', 'lead', 'Deliver part A.')
        self.assign('worker-task', 'lead', 'worker', 'Build part A.')

    def shutdown(self):
        if self.db.exists():
            subprocess.run([str(EXE), '--instance-shutdown', str(self.db)],
                           capture_output=True, text=True, env=self.environment)

    def endpoint(self, session):
        """A receiver that records each message identity it is given."""
        record = self.directory / f'{session}.wakes'
        return json.dumps(['/bin/sh', '-c', 'printf "%s\\n" "$1" >> "$0"', str(record)])

    def wakes(self, session):
        record = self.directory / f'{session}.wakes'
        return record.read_text().splitlines() if record.exists() else []

    def run_coordinator(self, *args, **kwargs):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.environment, **kwargs)

    def call(self, *args):
        result = self.run_coordinator(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def assign(self, ident, sender, recipient, text):
        self.call('message', ident, sender, recipient, 'task', text)
        self.call('as', recipient, 'read', ident)

    def stop_hook(self, session):
        result = subprocess.run([str(EXE), '--stop-hook'], input=json.dumps({'hook_event_name': 'Stop'}),
                                capture_output=True, text=True,
                                env={**self.environment, 'BATON_SESSION': session, 'BATON_DATABASE': str(self.db)})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def deliveries(self):
        """Every delivery of an urgent message: (id, sender, recipient, body) in order."""
        with sqlite3.connect(self.db) as db:
            return db.execute("SELECT id,sender,recipient,body FROM messages WHERE kind='urgent' "
                              "ORDER BY seq").fetchall()

    def end_turn(self, session, turn):
        """One attempt of the session that ends with a plain result and sends nothing."""
        native = self.directory / 'resting-native'
        native.write_text('#!' + sys.executable + '\n' + textwrap.dedent('''
            import json, sys
            if sys.argv[1:] == ['--version']:
                print('2.0.0 (Claude Code)')
                sys.exit(0)
            sys.stdin.readline()
            print(json.dumps({'type': 'system', 'subtype': 'init', 'session_id': 'native-fixture',
                              'model': 'fixture-model'}), flush=True)
            print(json.dumps({'type': 'result', 'result': 'Turn ended.',
                              'session_id': 'native-fixture', 'is_error': False}), flush=True)
            '''))
        native.chmod(0o700)
        task = self.directory / f'{turn}.txt'
        task.write_text('Continue the assignment.')
        result = subprocess.run([str(EXE), str(self.db), 'turn', session, turn, str(native), 'fixture-model',
                                 'high', str(self.directory), str(task), str(self.directory / f'{turn}.jsonl'), ''],
                                capture_output=True, text=True, env=self.environment, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with sqlite3.connect(self.db) as db:
            phase, = db.execute('SELECT phase FROM executions WHERE session=?', (session,)).fetchone()
        self.assertEqual(phase, 'exited')

    def send_urgent(self, sender, text):
        sent = self.call('as', sender, 'urgent', text)
        self.assertEqual(sent['sent']['admission']['status'], 'admitted', sent)
        return sent

    def test_an_urgent_message_wakes_a_resting_conductor_and_leads_its_inbox(self):
        # The lead holds live work for the seat, so the seat may end its turn and rest.
        self.assertEqual(self.stop_hook('seat'), '')
        self.call('as', 'lead', 'report', '--text', 'Part A is half done.')
        sent = self.send_urgent('lead', 'The build host is out of disk.')
        ident = sent['sent']['id']
        self.assertTrue(ident.startswith('urgent:1:lead:'), ident)
        self.assertEqual(self.deliveries(), [(ident, 'lead', 'seat', 'The build host is out of disk.')])
        # The unread urgent message holds the resting seat's next turn end.
        held = json.loads(self.stop_hook('seat'))
        self.assertEqual(held['decision'], 'block')
        self.assertIn('unread inputs', held['reason'])
        self.assertIn(ident, held['reason'])
        # The inbox lists the urgent message before the earlier report; reading it records the reads.
        inbox = self.call('as', 'seat', 'inbox')
        self.assertEqual([item['kind'] for item in inbox], ['urgent', 'report'])
        self.assertEqual(inbox[0]['id'], ident)
        # The admission wake delivers the message to the seat's receiver.
        waited = time.monotonic()
        while ident not in self.wakes('seat') and time.monotonic() - waited < 120:
            time.sleep(0.2)
        self.assertIn(ident, self.wakes('seat'))

    def test_an_answered_urgent_message_stays_at_its_level(self):
        ident = self.send_urgent('worker', 'The schema file is missing.')['sent']['id']
        self.call('as', 'lead', 'read', ident)
        self.call('message', 'lead-answer', 'lead', 'worker', 'guidance', 'Use schema.sql from main.')
        self.end_turn('lead', 'lead-turn-1')
        self.assertEqual([row[2] for row in self.deliveries()], ['lead'])
        view = self.call('as', 'worker', 'urgent')
        message, = view['urgent']
        self.assertEqual((message['role'], message['holder'], message['answered']), ('sent', 'lead', True))
        level, = message['levels']
        self.assertEqual((level['session'], level['answerId']), ('lead', 'lead-answer'))
        self.assertIsNotNone(level['answeredAt'])

    def test_a_turn_end_without_an_answer_climbs_one_level_once_and_reaches_the_operator(self):
        ident = self.send_urgent('worker', 'The schema file is missing.')['sent']['id']
        key = ident[len('urgent:1:'):]
        self.call('as', 'lead', 'read', ident)
        self.end_turn('lead', 'lead-turn-1')
        self.assertEqual(self.deliveries(), [
            (ident, 'worker', 'lead', 'The schema file is missing.'),
            ('urgent:2:' + key, 'worker', 'seat', 'The schema file is missing.')])
        self.end_turn('lead', 'lead-turn-2')
        self.assertEqual(len(self.deliveries()), 2)
        # The seat is the root: its turn end without an answer passes the message to the operator.
        self.call('as', 'seat', 'read', 'urgent:2:' + key)
        self.end_turn('seat', 'seat-turn-1')
        self.assertEqual([row[:3] for row in self.deliveries()][2], ('urgent:3:' + key, 'worker', 'operator'))
        self.end_turn('seat', 'seat-turn-2')
        self.assertEqual(len(self.deliveries()), 3)

        view = self.call('as', 'worker', 'urgent')
        message, = view['urgent']
        self.assertEqual((message['id'], message['holder'], message['answered']), (ident, 'operator', False))
        self.assertEqual(message['body'], 'The schema file is missing.')
        levels = message['levels']
        self.assertEqual([(level['level'], level['session']) for level in levels],
                         [(1, 'lead'), (2, 'seat'), (3, 'operator')])
        for level in levels:
            self.assertIsNotNone(level['deliveredAt'])
            self.assertIsNone(level['answeredAt'])
        self.assertIsNotNone(levels[0]['firstReadAt'])
        self.assertIsNotNone(levels[1]['firstReadAt'])
        self.assertIsNone(levels[2]['firstReadAt'])
        self.assertEqual(message['sentAt'], levels[0]['deliveredAt'])
        self.assertLessEqual(levels[0]['deliveredAt'], levels[0]['firstReadAt'])
        self.assertLessEqual(levels[0]['firstReadAt'], levels[1]['deliveredAt'])
        self.assertLessEqual(levels[1]['deliveredAt'], levels[2]['deliveredAt'])
        # Each level that held the message reads it as held.
        held, = self.call('as', 'seat', 'urgent')['urgent']
        self.assertEqual((held['id'], held['role']), (ident, 'held'))

    def test_a_holder_that_cannot_run_passes_the_message_up_at_once(self):
        self.call('connect', 'lead', '', '')
        sent = self.send_urgent('worker', 'The schema file is missing.')
        self.assertEqual([row[2] for row in self.deliveries()], ['lead', 'seat'])
        self.assertEqual(sent['urgent']['holder'], 'seat')
        self.assertEqual([level['session'] for level in sent['urgent']['levels']], ['lead', 'seat'])

    def test_a_stop_of_the_holder_passes_the_message_up(self):
        self.send_urgent('worker', 'The schema file is missing.')
        self.assertEqual([row[2] for row in self.deliveries()], ['lead'])
        self.call('stop', 'lead', 'lead-stop', 'Operator ended this lead.')
        self.assertEqual([row[2] for row in self.deliveries()], ['lead', 'seat'])

    def test_the_root_sends_to_the_operator(self):
        sent = self.send_urgent('seat', 'Production is down.')
        self.assertEqual([row[2] for row in self.deliveries()], ['operator'])
        self.assertEqual(sent['urgent']['holder'], 'operator')

    def test_a_session_without_a_coordinator_is_refused(self):
        self.call('attach', 'loner', 'claude-code', '', self.endpoint('loner'))
        refused = self.run_coordinator('as', 'loner', 'urgent', 'Nobody hears this.')
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn('urgent-recipient-missing', refused.stderr)
        self.assertEqual(self.deliveries(), [])

    def test_the_file_form_sends_the_file_text(self):
        text = self.directory / 'urgent.txt'
        text.write_text('The disk is full.\nSee the log.')
        self.call('as', 'worker', 'urgent', '--file', str(text))
        self.assertEqual([row[3] for row in self.deliveries()], ['The disk is full.\nSee the log.'])


if __name__ == '__main__':
    unittest.main()
