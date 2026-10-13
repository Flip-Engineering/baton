"""Native generation, status grammar and owner custody coverage (#712).

Authored for remote admission against the built candidate binary. Live
cases admit real retained natives through instance-test hold and drive
them with signals; grammar cases isolate the file decoder with no owner
running. Crafted-directory cases build byte-valid admission, manifest,
lifecycle, birth and pid records without a keeper, so authority, pid
binding, artifact and substitution semantics are deterministic. Every
case asserts the recorded execution row stays unchanged.

Unreaped zombies are covered with fixture-owned zombies whose kernel
birth stamps come from /proc (Linux only): the sampled facts must report
the validated retained generation ended, never process-table existence as
live work, while the accepted generation stays unknown without an
owner-held invocation witness. The keeper-reaped path is covered
separately through real holds. PID reuse is covered by swapping two live
births and by a live process with substituted stamps: each observation
must sample its saved generation ended and withhold acceptance.
"""

import hashlib
import os
import select
import signal
import struct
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
        self.assertEqual(native['lifetimeRegistration'], 'registered')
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
        self.assertEqual(custody['drain'], 'unknown')
        self.assertIs(custody['ownerStatusUnavailable'], False)
        self.assertGreater(int(custody['spoolBytes']), 0)

    def test_clean_exit_is_known_through_file_and_owner(self):
        _child, directory = self.hold(source=EXIT_NATIVE)
        status = self.wait_settled_status(directory)
        self.assertEqual(status.read_bytes(), b'3328\n')
        payload = self.envelope()
        native = payload['nativeGeneration']
        self.assertEqual(native['state'], 'ended')
        self.assertEqual(native['lifetimeRegistration'], 'already-ended')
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

    def test_unpersisted_receipt_keeps_recorded_task_facts(self):
        # Recorded task facts do not depend on the terminal receipt: losing
        # the status bytes after the reap leaves taskCompletion, session
        # state and inputs identical to the pre-loss snapshot.
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        _child, directory = self.hold()
        pid = self.birth_pid(directory)
        self.kill_native(pid, signal.SIGTERM, directory)
        self.wait_settled_status(directory)
        before = self.envelope()['recordedExecution']
        (directory / 'status').unlink()
        recorded = self.envelope()['recordedExecution']
        self.assertEqual(recorded['taskCompletion'], before['taskCompletion'])
        self.assertEqual(recorded['sessionState'], before['sessionState'])
        self.assertEqual(recorded['inputs'], before['inputs'])
        self.assertEqual(recorded['inputs'][0]['body'], 'do the work')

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
        custody = payload['custody']
        # Release needs an explicit release RPC after the exit, so a bare
        # death leaves release pending and drain unknown rather than
        # completing either from the wait value alone.
        self.assertEqual(custody['release'], 'pending')
        self.assertEqual(custody['drain'], 'unknown')
        self.assertIsNone(custody['drainSource'])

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

    def test_reused_pid_shape_ends_the_saved_generation(self):
        # True PID reuse is the same PID with a different start time. Flipping
        # the birth stamps while keeping the live PID reproduces exactly that
        # shape from the retained bytes; the observer must end the saved
        # generation rather than report the live PID as its own work.
        _child, directory = self.hold()
        birth = directory / 'native.birth'
        saved = birth.read_bytes()
        pid, first, second = struct.unpack('=i4xQQ', saved)
        reused = struct.pack('=i4xQQ', pid, first ^ 1, second)
        try:
            birth.write_bytes(reused)
            state = self.envelope()['nativeGeneration']
            self.assertEqual(state['state'], 'unknown')
            self.assertEqual(state['sampledState'], 'ended')
            self.assertEqual(state['readiness'], 'saved-generation-ended')
            self.assertEqual(state['comparison'], 'mismatched')
        finally:
            birth.write_bytes(saved)
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')

    def test_cross_attempt_birth_copy_is_detected_as_unbound(self):
        # Copying another live attempt's whole birth tuple points the record
        # at that other live process, so kernel sampling agrees with it. The
        # keeper-recorded pid still names the admitted invocation, so the
        # substitution withholds the accepted generation and the terminal
        # receipt instead of laundering into a qualified claim.
        self.register('worker2')
        _first, first_dir = self.hold(session='worker', attempt='first',
                                      name='retained-first')
        _second, second_dir = self.hold(session='worker2', attempt='second',
                                        name='retained-second')
        first_birth = first_dir / 'native.birth'
        saved_first = first_birth.read_bytes()
        try:
            first_birth.write_bytes((second_dir / 'native.birth').read_bytes())
            payload = self.envelope('worker')
            native = payload['nativeGeneration']
            self.assertEqual(native['sampledState'], 'alive')
            self.assertEqual(native['state'], 'unknown')
            self.assertIn('birth', self.error_stages(payload))
            self.assertEqual(
                payload['binding']['admission']['links']['birthToSession'],
                'unavailable')
            self.assertFalse(payload['retainedStatus']['known'])
            self.assertEqual(payload['retainedStatus']['outcome'], 'absent')
        finally:
            first_birth.write_bytes(saved_first)
        self.assertEqual(self.envelope('worker')['nativeGeneration']['state'],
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
    def absent_payload(self):
        self.ensure_no_owner()
        self.row()
        return self.envelope()

    def test_absent_owner_is_absent_with_unknown_keeper(self):
        # No record file at all: the discovery search finds nothing.
        payload = self.absent_payload()
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'absent')
        self.assertEqual(custody['job'], 'unknown')
        self.assertEqual(custody['keeperLiveness'], 'unknown')
        self.assertEqual(custody['observer'], 'unknown')
        self.assertEqual(custody['drain'], 'unknown')
        self.assertIsNone(custody['drainSource'])
        self.assertIsNone(custody['ownerStatusUnavailable'])

    def test_stale_record_with_dead_owner_is_absent(self):
        # A lingering record whose socket refuses is absence too, distinct
        # from an answering owner with no registered job.
        self.row()
        record = self.owner_record_path()
        if record.exists():
            raw = record.read_bytes()
            if len(raw) == 144:
                pid = struct.unpack_from('=i', raw, 32)[0]
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.wait_socket_closed()
        payload = self.envelope()
        self.assertEqual(payload['custody']['ownerQuery'], 'absent')
        self.assertEqual(payload['custody']['job'], 'unknown')

    def test_restarted_owner_answers_with_job_missing(self):
        _child, directory = self.hold()
        first = self.envelope()
        old_token = first['custody']['ownerToken']
        self.assertEqual(first['custody']['job'], 'registered')
        worker_pid = self.birth_pid(directory)
        os.kill(self.owner_pid(), signal.SIGKILL)
        # The orphaned native sees EOF and exits on its own; waiting for its
        # death keeps the ended assertion deterministic.
        self.wait_native_dead(worker_pid)
        self.register('worker2')
        self.hold(session='worker2', attempt='second', name='retained-second')
        payload = self.envelope('worker')
        custody = payload['custody']
        self.assertEqual(custody['ownerQuery'], 'answered')
        self.assertEqual(custody['job'], 'missing')
        self.assertNotEqual(custody['ownerToken'], old_token)
        self.assertIsNone(custody['jobAttempt'])
        # The orphaned native sees EOF on its keeper-held stdin and exits with
        # no keeper left to record a receipt: the new owner answers but has
        # no job for this directory, so no invocation witness exists. The
        # sampled facts still report the ended native while acceptance and
        # status stay withheld rather than becoming a fabricated exit.
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['sampledState'], 'ended')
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
        self.ensure_no_owner()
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
        self.assertEqual(
            payload['binding']['admission']['sessionGuard']['comparison'],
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
        self.ensure_no_owner()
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
        self.assertEqual(status['fileBytesHex'], '30000a')

    @unittest.skipIf(os.geteuid() == 0, 'unreadable files stay readable for root')
    def test_unreadable_status_is_unreadable(self):
        self.ensure_no_owner()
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


class CraftedAuthority(CustodyFixture):
    """Lifecycle authority, pid binding, artifact and substitution cases.

    Each test crafts byte-valid retained records around a real fixture
    process, so the only varying fact is the one under test. A sleeper
    stays alive for the whole test; a zombie is already dead but
    unreaped. Both keep true kernel birth stamps from /proc.
    """

    def setUp(self):
        super().setUp()
        self.ensure_no_owner()

    def test_live_sleeper_with_latched_lifecycle_is_sampled_alive(self):
        self.register('craft1')
        _child, pid, first, second = self.sleeper_native()
        directory = self.craft_retained_dir('craft1', pid, first, second,
                                            name='craft-alive')
        self.row(session='craft1', attempt='craft-attempt', directory=directory)
        payload = self.envelope('craft1')
        # No keeper serves this crafted directory, so no invocation
        # witness exists: the accepted generation stays unknown while the
        # sampled kernel facts still report the live generation.
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['sampledState'], 'alive')
        self.assertTrue(payload['binding']['admission']['checksum'].isdigit())

    def test_cancelled_lifecycle_withholds_acceptance(self):
        self.register('craft1')
        self.register('craft2')
        _child, pid, first, second = self.sleeper_native()
        live = self.craft_retained_dir('craft1', pid, first, second,
                                       name='craft-control')
        self.row(session='craft1', attempt='craft-attempt', directory=live)
        cancelled = self.craft_retained_dir(
            'craft2', pid, first, second, name='craft-cancelled', latched=0,
            cancelled=1)
        self.row(session='craft2', attempt='craft-attempt', directory=cancelled)
        self.assertEqual(self.envelope('craft1')['nativeGeneration']
                         ['sampledState'], 'alive')
        self.assertEqual(self.envelope('craft1')['nativeGeneration']['state'],
                         'unknown')
        payload = self.envelope('craft2')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertNotIn('lifecycle', self.error_stages(payload))

    def test_unlatched_lifecycle_with_birth_withholds_acceptance(self):
        self.register('craft1')
        _child, pid, first, second = self.sleeper_native()
        directory = self.craft_retained_dir('craft1', pid, first, second,
                                            name='craft-unlatched', latched=0)
        self.row(session='craft1', attempt='craft-attempt', directory=directory)
        payload = self.envelope('craft1')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')

    def test_unlatched_lifecycle_without_birth_is_not_started(self):
        self.register('craft1')
        _child, pid, first, second = self.sleeper_native()
        directory = self.craft_retained_dir('craft1', pid, first, second,
                                            name='craft-unstarted', latched=0)
        (directory / 'native.birth').unlink()
        (directory / 'native.pid').unlink()
        self.row(session='craft1', attempt='craft-attempt', directory=directory)
        payload = self.envelope('craft1')
        self.assertEqual(payload['nativeGeneration']['state'], 'not-started')

    def test_same_pid_different_birth_is_ended(self):
        self.register('craft1')
        _child, pid, first, second = self.sleeper_native()
        directory = self.craft_retained_dir(
            'craft1', pid, first ^ 0xFFFFFFFF, second, name='craft-reused')
        self.row(session='craft1', attempt='craft-attempt', directory=directory)
        payload = self.envelope('craft1')
        native = payload['nativeGeneration']
        self.assertEqual(native['state'], 'unknown')
        self.assertEqual(native['sampledState'], 'ended')
        self.assertEqual(native['comparison'], 'mismatched')
        self.assertEqual(native['readiness'], 'saved-generation-ended')
        self.assertFalse(payload['retainedStatus']['known'])

    def test_substituted_status_with_absent_owner_is_unqualified(self):
        self.register('craft1')
        _child, pid, first, second = self.zombie_native()
        directory = self.craft_retained_dir('craft1', pid, first, second,
                                            name='craft-substituted')
        self.row(session='craft1', attempt='craft-attempt', directory=directory)
        status = directory / 'status'
        status.write_bytes(b'0\n')
        os.chmod(status, 0o400)
        payload = self.envelope('craft1')
        retained = payload['retainedStatus']
        # A syntactically valid read-only file beside a silent owner stays
        # an unqualified outcome: mode alone never proves the keeper wrote
        # these bytes for this native.
        self.assertFalse(retained['known'])
        self.assertEqual(retained['outcome'], 'unqualified')
        self.assertEqual(retained['fileBytesHex'], '300a')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertEqual(payload['nativeGeneration']['sampledState'], 'ended')

    def test_rp2_regular_artifact_binds_but_symlink_is_refused(self):
        self.register('craft1')
        self.register('craft2')
        _child, pid, first, second = self.sleeper_native()
        digest = hashlib.sha256(b'artifact bytes').digest()
        regular = self.craft_retained_dir(
            'craft1', pid, first, second, name='craft-rp2',
            manifest_kind='rp2', artifact=(b'artifact.bin', digest))
        self.row(session='craft1', attempt='craft-attempt', directory=regular)
        self.assertEqual(self.envelope('craft1')['nativeGeneration']
                         ['sampledState'], 'alive')
        self.assertEqual(self.envelope('craft1')['nativeGeneration']['state'],
                         'unknown')
        linked = self.craft_retained_dir(
            'craft2', pid, first, second, name='craft-symlink',
            manifest_kind='rp2', artifact=(b'artifact.bin', digest))
        target = linked / 'artifact-target'
        (linked / 'artifact.bin').unlink()
        target.write_bytes(b'artifact bytes')
        (linked / 'artifact.bin').symlink_to(target.name)
        self.row(session='craft2', attempt='craft-attempt', directory=linked)
        payload = self.envelope('craft2')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')
        self.assertIn('manifest', self.error_stages(payload))


if __name__ == '__main__':
    unittest.main()
