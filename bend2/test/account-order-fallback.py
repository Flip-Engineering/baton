"""Focused account-order fallback tests (#1059).

These drive the focused native account-credits-entry, which imports the same
accounts.bend and subscription-fallback.bend functions the coordinator uses.

The repro case reproduces the observed 2026-10-24 Riff state: the operator profile
list names claude-max-primary then claude-max-incognito, the seat's profile record
names claude-credit-primary, which that list does not contain, and the provider
refuses with "Credit balance is too low". The accounts table holds the operator's
order in recording order and, when the column exists, in accounts.priority.
"""
import json
import os
import pathlib
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENTRY = pathlib.Path(os.environ.get('BATON2_ACCOUNT_ENTRY', ROOT / '.scratch/bend2/account-credits-entry'))
# The terminal frame the Riff conductor recorded for attempt
# receive:riff-backlog-conductor-20261019:2181.
CREDIT_EVENT = json.dumps({'type': 'result', 'is_error': True, 'result': 'Credit balance is too low', 'errors': []})
ORDER = (
    ('claude-credit-primary', 'api_key', 'file:/fixture/keys/credit-primary'),
    ('claude-credit-incognito', 'api_key', 'file:/fixture/keys/credit-incognito'),
    ('claude-max-incognito', 'subscription', 'max-incognito'),
    ('claude-max-primary', 'subscription', 'max-primary'),
)


class AccountOrderFallback(unittest.TestCase):
    def setUp(self):
        self.directory = pathlib.Path(tempfile.mkdtemp(prefix='account-order-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.directory, ignore_errors=True))
        self.db = self.directory / 'test.db'
        sqlite3.connect(self.db).close()
        self.assertEqual(self.entry('account', 'read', '', '', '', '', '', '', '', '').returncode, 0)
        self.execute("INSERT INTO sessions(id,parent,harness,model) VALUES('root',NULL,'claude-code','claude-opus-5-5')")
        self.execute("INSERT INTO sessions(id,parent,harness,model) VALUES('leaf','root','claude-code','claude-opus-5-5')")
        self.execute("INSERT INTO messages(id,sender,recipient,kind,body) VALUES('task-1','root','leaf','task','original task')")

    def store(self, name):
        path = self.directory / 'stores' / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path)

    def execute(self, sql, parameters=()):
        with sqlite3.connect(self.db) as database:
            database.execute(sql, parameters)
            database.commit()

    def query(self, sql, parameters=()):
        with sqlite3.connect(self.db) as database:
            return database.execute(sql, parameters).fetchall()

    def entry(self, *arguments):
        return subprocess.run([str(ENTRY), str(self.db), *arguments], capture_output=True, text=True)

    def record_order(self):
        for priority, (label, funding, secret) in enumerate(ORDER, start=1):
            reference = secret if funding == 'api_key' else self.store(secret)
            completed = self.entry('account', 'record', label, 'anthropic', 'claude-code', funding, reference, '', '', '')
            self.assertEqual(completed.returncode, 0, completed.stderr)
            columns = [row[1] for row in self.query('PRAGMA table_info(accounts)')]
            if 'priority' in columns:
                self.execute('UPDATE accounts SET priority=? WHERE id=?', (str(priority), label))

    def riff_profiles(self):
        listed = 'claude-code claude-max-primary {}\nclaude-code claude-max-incognito {}\n'.format(
            self.store('max-primary'), self.store('max-incognito'))
        pathlib.Path(str(self.db) + '.profiles').write_text(listed)
        record = pathlib.Path(str(self.db) + '.profile-' + 'leaf'.encode().hex())
        record.write_text(' claude-code claude-credit-primary {}\n'.format(self.store('credit-primary')))

    def current(self, session):
        completed = self.entry('current', session, 'claude-code')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()

    def reports(self, suffix):
        return self.query("SELECT recipient,body FROM messages WHERE id LIKE ? ORDER BY seq", ('%' + suffix,))

    def test_exhausted_credit_account_moves_to_max_incognito(self):
        self.record_order()
        self.riff_profiles()
        completed = self.entry('handoff', 'leaf', 'turn-leaf', CREDIT_EVENT)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        exhausted = self.reports(':profile-exhausted') + self.reports(':account-exhausted')
        self.assertEqual((completed.stdout.strip(), exhausted), ('advanced', []),
                         'observed sequence: handoff={!r} reports={!r}'.format(completed.stdout.strip(), exhausted))
        self.assertEqual(self.current('leaf'), 'claude-max-incognito')
        moves = self.query("SELECT recipient,body FROM messages WHERE kind='report' AND body LIKE 'account move:%'")
        self.assertIn('root', [recipient for recipient, body in moves])
        body = moves[0][1]
        for text in ('from claude-credit-primary to claude-max-incognito', 'Credit balance is too low',
                     'claude-credit-incognito not launchable: promotional-credit guard is false'):
            self.assertIn(text, body)


if __name__ == '__main__':
    unittest.main()
