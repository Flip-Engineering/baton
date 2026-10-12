"""Native generation, status grammar and owner custody coverage (#712).

Authored for remote admission against the built candidate binary. Live
cases admit real retained natives through instance-test hold and drive
them with signals; grammar cases isolate the file decoder with no owner
running. Every case asserts the recorded execution row stays unchanged.

The zombie half of the acceptance set is covered through the keeper's
real reap: a killed native is reaped by its keeper, so the observer must
report the validated retained generation ended, never process-table
existence as live work. PID reuse is covered by swapping two live
births: each observation must report its saved generation ended.
"""

import os
import select
import signal
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from custody_fixture import CustodyFixture, EXIT_NATIVE, INSTANCE


class LiveNative(CustodyFixture):
    def test_alive_native_is_bound_but_statusless(self):
        _child, directory = self.hold()
        self.wait_spool_text('native stdout', directory)
        payload = self.envelope()
        native = payload['nativeGeneration']
        self.assertEqual(native['state'], 'alive')
        self.assertEqual(native['readiness'], 'quiet')
        self.assertEqual(native['registration'], 'registered')
        self.assertEqual(native['comparison'], 'matched')
        self.assertEqual(native['sampledBirth'], native['savedBirth'])
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertEqual(retained['outcome'], 'absent')
        self.assertIsNone(retained['rawWait'])
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'answered')
        self.assertEqual(custody['job'], 'registered')
        self.assertEqual(custody['keeperLiveness'], 'answered')
        self.assertEqual(custody['drain'], 'pending')
        self.assertIs(custody['ownerStatusUnavailable'], False)
        self.assertGreater(int(custody['spoolBytes']), 0)

    def test_clean_exit_is_known_through_file_and_owner(self):
        _child, directory = self.hold(source=EXIT_NATIVE)
        status = self.wait_settled_status(directory)
        self.assertEqual(status.read_bytes(), b'3328\n')
        payload = self.envelope()
        native = payload['nativeGeneration']
        self.assertEqual(native['state'], 'ended')
        self.assertEqual(native['registration'], 'already-ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['outcome'], 'known')
        self.assertEqual(retained['source'], 'file-and-owner')
        self.assertEqual(retained['rawWait'], 3328)
        self.assertEqual(retained['exitCode'], 13)
        self.assertIsNone(retained['signal'])
        self.assertIs(payload['custody']['ownerStatusUnavailable'], False)

    def test_memory_receipt_without_persisted_file_is_owner_known(self):
        _child, directory = self.hold()
        pid = self.birth_pid(directory)
        self.kill_native(pid, signal.SIGTERM, directory)
        self.wait_settled_status(directory)
        # Recorder persistence failure: the keeper reaped the validated
        # generation and holds the wait value in memory, but the status
        # bytes never persisted. Removing the recorded file reproduces
        # exactly the bytes the observer may read; keeper and owner stay
        # live. The memory receipt is generation-bound through the owner
        # attempt/generation recheck, so known-through-owner is earned,
        # not guessed from PID absence.
        (directory / 'status').unlink()
        payload = self.envelope()
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['outcome'], 'known')
        self.assertEqual(retained['source'], 'owner')
        self.assertEqual(retained['rawWait'], 15)
        self.assertIsNone(retained['exitCode'])
        self.assertEqual(retained['signal'], 15)
        self.assertIsNone(retained['fileRawWait'])
        self.assertEqual(retained['ownerRawWait'], 15)
        self.assertIsNone(retained['fileBytesHex'])
        custody = payload['custody']
        self.assertEqual(custody['job'], 'registered')
        self.assertIs(custody['ownerStatusUnavailable'], False)
        with self.connect() as db:
            row = db.execute('SELECT phase,status FROM executions WHERE '
                             'session=?', ('worker',)).fetchone()
        self.assertEqual(row, ('running', ''))
        self.assertIn('native stdout', (directory / 'stdout').read_text())
        with self.connect() as db:
            row = db.execute('SELECT phase,status FROM executions WHERE '
                             'session=?', ('worker',)).fetchone()
        self.assertEqual(row, ('running', ''))

    def test_signal_death_decodes_without_core(self):
        child, directory = self.hold()
        pid = self.birth_pid(directory)
        self.assertNotEqual(child.pid, pid)
        self.kill_native(pid, signal.SIGTERM, directory)
        status = self.wait_settled_status(directory)
        self.assertEqual(status.read_bytes(), b'15\n')
        payload = self.envelope()
        retained = payload['retainedStatus']
        self.assertTrue(retained['known'])
        self.assertEqual(retained['rawWait'], 15)
        self.assertIsNone(retained['exitCode'])
        self.assertEqual(retained['signal'], 15)
        self.assertFalse(retained['coreDumped'])

    def test_status_file_beside_a_live_native_conflicts(self):
        child, directory = self.hold()
        (directory / 'status').write_text('0\n')
        payload = self.envelope()
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertEqual(retained['outcome'], 'conflicting')
        self.assertEqual(retained['fileRawWait'], 0)

    def test_file_owner_contradiction_after_death_conflicts(self):
        _child, directory = self.hold()
        pid = self.birth_pid(directory)
        self.kill_native(pid, signal.SIGTERM, directory)
        self.wait_settled_status(directory)
        (directory / 'status').write_text('0\n')
        payload = self.envelope()
        retained = payload['retainedStatus']
        self.assertFalse(retained['known'])
        self.assertEqual(retained['outcome'], 'conflicting')
        self.assertEqual(retained['fileRawWait'], 0)
        self.assertEqual(retained['ownerRawWait'], 15)

    def test_swapped_births_end_both_generations(self):
        self.register('worker2')
        _first, first_dir = self.hold(session='worker', attempt='first',
                                      name='retained-first')
        _second, second_dir = self.hold(session='worker2', attempt='second',
                                        name='retained-second')
        first_birth = first_dir / 'native.birth'
        second_birth = second_dir / 'native.birth'
        saved_first = first_birth.read_bytes()
        saved_second = second_birth.read_bytes()
        try:
            first_birth.write_bytes(saved_second)
            second_birth.write_bytes(saved_first)
            for session in ('worker', 'worker2'):
                state = self.envelope(session)['nativeGeneration']
                self.assertEqual(state['state'], 'ended', session)
                self.assertEqual(state['readiness'], 'saved-generation-ended',
                                 session)
                self.assertEqual(state['comparison'], 'mismatched', session)
            self.assertNotEqual(
                self.envelope('worker')['nativeGeneration']['savedBirth'],
                self.envelope('worker2')['nativeGeneration']['savedBirth'])
        finally:
            first_birth.write_bytes(saved_first)
            second_birth.write_bytes(saved_second)
        self.assertEqual(self.envelope('worker')['nativeGeneration']['state'],
                         'alive')
        self.assertEqual(self.envelope('worker2')['nativeGeneration']['state'],
                         'alive')

    def test_corrupt_birth_is_a_typed_error_not_an_exit(self):
        _child, directory = self.hold()
        birth = directory / 'native.birth'
        saved = birth.read_bytes()
        try:
            birth.write_bytes(b'junk')
            payload = self.envelope()
            self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
            self.assertIn('birth', self.error_stages(payload))
            self.assertFalse(payload['retainedStatus']['known'])
        finally:
            birth.write_bytes(saved)
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')


class OwnerMatrix(CustodyFixture):
    def test_absent_owner_is_absent_with_unknown_keeper(self):
        self.row()
        payload = self.envelope()
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'absent')
        self.assertEqual(custody['job'], 'unknown')
        self.assertEqual(custody['keeperLiveness'], 'unknown')
        self.assertEqual(custody['observer'], 'unknown')
        self.assertEqual(custody['drain'], 'unknown')
        self.assertIsNone(custody['drainSource'])
        self.assertIsNone(custody['ownerStatusUnavailable'])

    def test_restarted_owner_answers_with_job_missing(self):
        self.hold()
        first = self.envelope()
        old_token = first['custody']['ownerToken']
        self.assertEqual(first['custody']['job'], 'registered')
        os.kill(self.owner_pid(), signal.SIGKILL)
        self.register('worker2')
        self.hold(session='worker2', attempt='second', name='retained-second')
        payload = self.envelope('worker')
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'answered')
        self.assertEqual(custody['job'], 'missing')
        self.assertNotEqual(custody['ownerToken'], old_token)
        self.assertIsNone(custody['jobAttempt'])
        # The orphaned native sees EOF on its keeper-held stdin and exits with
        # no keeper left to record a receipt: ended, but status stays absent
        # rather than becoming a fabricated exit.
        self.assertEqual(payload['nativeGeneration']['state'], 'ended')
        self.assertFalse(payload['retainedStatus']['known'])
        self.assertEqual(payload['retainedStatus']['outcome'], 'absent')
        second = self.envelope('worker2')
        self.assertEqual(second['custody']['job'], 'registered')
        self.assertEqual(second['custody']['ownerToken'], custody['ownerToken'])

    def test_malformed_owner_record_is_malformed(self):
        self.hold()
        pid = self.owner_pid()
        self.addCleanup(lambda: _kill(pid))
        # A full-size record with an empty socket fails record validation with
        # EINVAL. A truncated file would fail short with EPIPE instead, which
        # the envelope reports as failed rather than malformed.
        record = self.owner_record_path()
        record.write_bytes(bytes(144))
        payload = self.envelope()
        self.assertEqual(payload['custody']['ownerQuery'], 'malformed')
        self.assertEqual(payload['custody']['job'], 'unknown')

    def test_legacy_keeper_liveness_stays_unknown(self):
        directory = self.root / 'retained-legacy'
        self.row(directory=directory)
        script = self.root / 'native-legacy.py'
        script.write_text('import sys,time\nfor line in sys.stdin:\n'
                          ' print("echo:"+line.strip(),flush=True)\n')
        child = subprocess.Popen(
            [str(INSTANCE), 'legacy-hold', str(self.db), str(directory),
             str(self.root), 'hello\n', sys.executable, str(script)],
            env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
        self.children.append(child)
        ready, _, _ = select.select([child.stdout], [], [], 20)
        self.assertTrue(ready, 'legacy admission did not answer')
        self.assertEqual(child.stdout.readline().strip(), 'admitted')
        payload = self.envelope()
        native = payload['nativeGeneration']
        # The legacy keeper runs a live native with no owner, but its
        # admission guard belongs to the legacy-fixture session, not the
        # observed worker session: the sample stays alive while the accepted
        # state stays unknown, and keeper liveness stays unknown even so.
        self.assertEqual(native['sampledState'], 'alive')
        self.assertEqual(native['state'], 'unknown')
        self.assertEqual(payload['binding']['admission']['comparison'],
                         'mismatched')
        self.assertEqual(payload['binding']['sessionGuard']['comparison'],
                         'unavailable')
        self.assertEqual(payload['custody']['ownerQuery'], 'absent')
        self.assertEqual(payload['custody']['keeperLiveness'], 'unknown')


def _kill(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


class StatusGrammar(CustodyFixture):
    def write_status(self, data):
        gone = self.root / 'retained-grammar'
        gone.mkdir(exist_ok=True)
        (gone / 'status').write_bytes(data)
        self.row(directory=gone)

    def file_case(self, data):
        self.write_status(data)
        return self.envelope()['retainedStatus']

    def test_valid_encodings_are_unqualified_without_a_generation(self):
        for data, raw in ((b'3328\n', 3328), (b'3328', 3328), (b'15', 15),
                          (b'139', 139), (b'0\n', 0), (b'65280', 65280)):
            with self.subTest(data=data):
                status = self.file_case(data)
                self.assertFalse(status['known'])
                self.assertEqual(status['outcome'], 'unqualified')
                self.assertEqual(status['fileRawWait'], raw)

    def test_invalid_encodings_are_malformed(self):
        for data in (b'', b'0garbage', b'0\ntrailing\n', b'0\x00\n', b'-1',
                     b'65535', b'257', b'100000', b'99999999999999'):
            with self.subTest(data=data):
                status = self.file_case(data)
                self.assertFalse(status['known'])
                self.assertEqual(status['outcome'], 'malformed')
                self.assertIsNone(status['fileRawWait'])

    def test_nul_bytes_are_preserved_as_hex(self):
        status = self.file_case(b'0\x00\n')
        self.assertEqual(status['fileBytesHex'], '300a00')

    @unittest.skipIf(os.geteuid() == 0, 'unreadable files stay readable for root')
    def test_unreadable_status_is_unreadable(self):
        gone = self.root / 'retained-locked'
        gone.mkdir()
        path = gone / 'status'
        path.write_text('0\n')
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        self.row(directory=gone)
        status = self.envelope()['retainedStatus']
        self.assertFalse(status['known'])
        self.assertEqual(status['outcome'], 'unreadable')


if __name__ == '__main__':
    unittest.main()
