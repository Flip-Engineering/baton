"""Muse headless inbox queue: admission, transport and handling stay separate (issue #671).

A Muse session with a recorded native conversation but no receiver endpoint
receives one inbox-pointer notification per acknowledgement generation over
the public session-message peer channel. The complete bodies stay owed in the
database until the recipient-owned ack. A refused transport keeps the pending
receipt for the ordinary post-settlement continuation.
"""
import json
import os
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from receive import install_public_queue_muse

ROOT = pathlib.Path(__file__).resolve().parents[2]
EXE = ROOT / '.scratch/bend2/baton2'


class MuseInboxQueue(unittest.TestCase):
    def setUp(self):
        if not EXE.exists():
            self.skipTest(f'Coordinator not built at {EXE}')
        if shutil.which('node') is None:
            self.skipTest('Node executable is unavailable for the inbox helper')
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.scratch/bend2')
        self.addCleanup(self.temp.cleanup)
        self.directory = pathlib.Path(self.temp.name)
        self.calls = install_public_queue_muse(self, self.directory)
        self.db = self.directory / 'state.db'
        self.coord('attach', 'w1', 'muse', 'native-muse-1', '')

    def coord(self, *args, ok=True):
        env = dict(os.environ)
        p = subprocess.run([str(EXE), str(self.db), *map(str, args)],
                           text=True, capture_output=True, env=env)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def queued_calls(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text().splitlines()]

    def wake_row(self):
        with sqlite3.connect(self.db) as database:
            return database.execute(
                'SELECT session, native, cause FROM muse_inbox_wakes').fetchall()

    def receipt_of(self, message):
        with sqlite3.connect(self.db) as database:
            return database.execute(
                'SELECT receipt FROM messages WHERE id=?', (message,)).fetchone()[0]

    def test_pointer_transport_keeps_bodies_owed_until_recipient_ack(self):
        self.coord('message', 'm1', 'root', 'w1', 'guidance', 'First complete body.')
        calls = self.queued_calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]['target'], 'native-muse-1')
        self.assertIn('m1', calls[0]['pointer'])
        self.assertIn('Admission, transport and your own handling are separate facts.',
                      calls[0]['pointer'])
        self.assertEqual(self.wake_row(), [('w1', 'native-muse-1', '')])
        self.assertIsNone(self.receipt_of('m1'))

        self.coord('message', 'm2', 'root', 'w1', 'guidance', 'Second complete body.')
        self.assertEqual(len(self.queued_calls()), 1,
                         'Ordinary admissions share one notification until acknowledgement.')
        self.assertIsNone(self.receipt_of('m2'))

        self.coord('ack', 'm1', 'w1', 'muse reviewed the first input')
        self.assertEqual(self.wake_row(), [],
                         'Recipient acknowledgement clears the notification marker.')
        inbox = json.loads(self.coord('inbox', 'w1'))
        self.assertEqual([row['id'] for row in inbox], ['m2'])
        self.assertEqual(inbox[0]['body'], 'Second complete body.')

        self.coord('message', 'm3', 'root', 'w1', 'guidance', 'Third complete body.')
        self.assertEqual(len(self.queued_calls()), 2)
        delivery = json.loads(self.coord('delivery', 'm1'))
        self.assertEqual(delivery['body'], 'First complete body.')
        self.assertEqual(delivery['receipt'], 'muse reviewed the first input')

    def test_refused_transport_keeps_input_pending_for_resume(self):
        (self.directory / 'muse-refuse').write_text('refuse\n')
        failed = self.coord('message', 'm1', 'root', 'w1', 'guidance',
                            'Complete body.', ok=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(len(self.queued_calls()), 1)
        self.assertIsNone(self.receipt_of('m1'))
        self.assertNotEqual(self.wake_row()[0][2], '',
                            'The wake row records the transport failure cause.')
        (self.directory / 'muse-refuse').unlink()
        resumed = self.coord('resume', 'w1')
        self.assertEqual(json.loads(resumed)['message'], 'm1')
        self.assertEqual(len(self.queued_calls()), 2,
                         'Explicit resume retries the rejected notification.')
        self.assertIsNone(self.receipt_of('m1'),
                           'A retried transport still leaves handling to the recipient.')

    def test_session_without_native_identity_reports_the_missing_identity(self):
        self.coord('attach', 'w2', 'muse', '', '')
        failed = self.coord('message', 'm9', 'root', 'w2', 'guidance', 'Body.', ok=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('records no native session identity', failed.stdout + failed.stderr)
        self.assertEqual(self.queued_calls(), [])


if __name__ == '__main__':
    unittest.main()
