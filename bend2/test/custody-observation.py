"""Passive custody observation across public read surfaces (issue #712).

Authored for remote admission against the built candidate binary. Named
reads (session, player) and visibility-admitted collections (players,
orchestra, status, including --pretty) carry execution.observation with
the same baton.attempt-observation.v1 envelope attempt-custody returns.
Each case asserts what the reader sees and that the recorded execution
row stays untouched. Live-native and generation-reuse boundaries live in
custody-lifecycle-observation.py; the directory shapes here need no live
process. No production state is touched.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from custody_fixture import CustodyFixture, EXE


class CustodyObservation(CustodyFixture):
    def surface(self, command, session='worker'):
        payload = self.cli(*command)
        if command[0] == 'orchestra':
            payload = payload['players']
        if isinstance(payload, list):
            payload = next(item for item in payload if item['id'] == session)
        return payload['execution']

    def test_absent_directory_presents_uncertainty_without_terminalizing(self):
        self.ensure_no_owner()
        gone = str(self.root / 'retained-gone')
        self.row(directory=gone)
        for command in (('players',), ('orchestra',), ('session', 'worker'),
                        ('player', 'worker')):
            with self.subTest(command=command):
                execution = self.surface(command)
                self.assertEqual(execution['recordedPhase'], 'running')
                self.assertEqual(execution['recordedStatus'], '')
                observation = execution['observation']
                self.assertEqual(observation['schema'],
                                 'baton.attempt-observation.v1')
                self.assertEqual(observation['recordedExecution']['directory'],
                                 gone)
                self.assertEqual(observation['binding']['directory']['comparison'],
                                 'unavailable')
                self.assertEqual(observation['nativeGeneration']['state'],
                                 'unknown')
                self.assertEqual(observation['custody']['ownerQuery'], 'absent')
                self.assertFalse(observation['retainedStatus']['known'])
        with self.connect() as db:
            recorded = db.execute('SELECT phase,status FROM executions WHERE '
                                  'session=?', ('worker',)).fetchone()
        self.assertEqual(recorded, ('running', ''))

    def test_empty_directory_before_birth_stays_uncertain(self):
        self.ensure_no_owner()
        starting = self.root / 'retained-starting'
        starting.mkdir()
        self.row(directory=starting)
        execution = self.surface(('players',))
        observation = execution['observation']
        self.assertEqual(observation['nativeGeneration']['state'], 'unknown')
        stages = [item['stage'] for item in observation['errors']]
        for stage in ('admission', 'manifest', 'lifecycle', 'birth'):
            self.assertIn(stage, stages)
        with self.connect() as db:
            recorded = db.execute('SELECT phase FROM executions WHERE '
                                  'session=?', ('worker',)).fetchone()
        self.assertEqual(recorded[0], 'running')

    def test_exited_row_reads_recorded_values_untouched(self):
        self.ensure_no_owner()
        settled = self.root / 'retained-settled'
        settled.mkdir()
        self.row(phase='exited', status='unknown after keeper loss',
                 directory=settled)
        execution = self.surface(('players',))
        self.assertEqual(execution['recordedPhase'], 'exited')
        self.assertEqual(execution['recordedStatus'],
                         'unknown after keeper loss')
        self.assertEqual(execution['phase'], 'exited')
        self.assertEqual(execution['status'], 'unknown after keeper loss')

    def test_repeat_observation_is_stable(self):
        self.ensure_no_owner()
        self.row()
        first = self.surface(('players',))
        second = self.surface(('players',))
        self.assertEqual(first, second)

    def test_shared_attempt_id_across_sessions_stays_separate(self):
        self.ensure_no_owner()
        self.register('worker2')
        first = self.root / 'retained-first'
        second = self.root / 'retained-second'
        first.mkdir()
        second.mkdir()
        self.row(session='worker', attempt='shared-attempt', directory=first)
        self.row(session='worker2', attempt='shared-attempt', directory=second)
        payload = self.cli('orchestra')
        by_id = {item['id']: item for item in payload['players']}
        self.assertEqual(
            by_id['worker']['execution']['observation']['recordedExecution']['session'],
            'worker')
        self.assertEqual(
            by_id['worker2']['execution']['observation']['recordedExecution']['session'],
            'worker2')
        self.assertEqual(
            by_id['worker']['execution']['observation']['recordedExecution']['directory'],
            str(first))
        self.assertEqual(
            by_id['worker2']['execution']['observation']['recordedExecution']['directory'],
            str(second))

    def test_operators_are_excluded_from_players_but_observed_in_orchestra(self):
        self.ensure_no_owner()
        self.cli('attach', 'op-seat', 'omp', 'native-op', '')
        self.cli('role', 'op-seat', 'operator')
        op_dir = self.root / 'retained-op'
        self.row(session='op-seat', attempt='op-attempt', directory=op_dir)
        players = self.cli('players')
        self.assertNotIn('op-seat', [item['id'] for item in players])
        orchestra = self.cli('orchestra')
        operators = {item['id']: item for item in orchestra['operators']}
        self.assertIn('op-seat', operators)
        observation = operators['op-seat']['execution']['observation']
        self.assertEqual(observation['schema'], 'baton.attempt-observation.v1')
        self.assertEqual(observation['recordedExecution']['session'], 'op-seat')
        # A named player read of an operator admits no rows: the ordinary
        # no-match contract (nonzero, empty stdout) holds instead of
        # another session's facts or a synthetic record.
        done = self.cli_raw('player', 'op-seat')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, '')

    def test_quoted_attempt_id_round_trips_on_surfaces(self):
        self.ensure_no_owner()
        attempt = "att'empt\"\u03a9"
        self.row(attempt=attempt)
        for command in (('players',), ('session', 'worker')):
            with self.subTest(command=command):
                execution = self.surface(command)
                self.assertEqual(execution['attempt'], attempt)
                self.assertEqual(
                    execution['observation']['recordedExecution']['attempt'],
                    attempt)

    def test_ordinary_reads_regress_unchanged_around_observations(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        before = {
            'pending': self.cli('pending'),
            'inbox': self.cli('inbox', 'worker'),
            'delivery': self.cli('delivery', 'task-1'),
            'input': self.cli('input', 'task-1'),
            'status': self.cli('status'),
        }
        for _ in range(3):
            self.public()
            for _, _execution in self.surfaces():
                pass
        after = {
            'pending': self.cli('pending'),
            'inbox': self.cli('inbox', 'worker'),
            'delivery': self.cli('delivery', 'task-1'),
            'input': self.cli('input', 'task-1'),
            'status': self.cli('status'),
        }
        self.assertEqual(before, after)
        self.assertEqual(after['delivery']['body'], 'do the work')
        self.assertEqual(after['input']['message']['body'], 'do the work')

    def test_pretty_surfaces_parse(self):
        self.ensure_no_owner()
        self.row()
        for command in (('status', '--pretty'), ('players', '--pretty'),
                        ('orchestra', '--pretty'), ('session', 'worker', '--pretty'),
                        ('player', 'worker', '--pretty'),
                        ('pending', '--pretty'), ('inbox', 'worker', '--pretty'),
                        ('attempt-custody', 'worker', '--pretty')):
            with self.subTest(command=command):
                done = self.cli_raw(*command)
                self.assertEqual(done.returncode, 0, done.stderr)
                json.loads(done.stdout)


class BaseComparison(CustodyFixture):
    """Target-versus-candidate compatibility for non-observed surfaces.

    pending, inbox, delivery and input carry no observation envelope; their
    JSON must be identical between the base binary and the candidate. The
    base gate is required, not skipped: compatibility cannot be claimed
    without the base binary. Observed surfaces intentionally differ
    (envelope added, inputs carried as metadata) and are pinned by the
    contract tests, not by identity.
    """

    def base_cli(self, *args):
        base = os.environ.get('BATON2_BASE_EXE', '')
        self.assertTrue(base and Path(base).exists(),
                        'base binary not built (BATON2_BASE_EXE unset)')
        done = subprocess.run([base, str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env)
        return done

    def test_non_observed_reads_match_base(self):
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        for command in (('pending',), ('inbox', 'worker'),
                        ('delivery', 'task-1'), ('input', 'task-1')):
            with self.subTest(command=command):
                candidate = self.cli_raw(*command)
                base = self.base_cli(*command)
                self.assertEqual(candidate.returncode, base.returncode)
                if candidate.stdout.strip() or base.stdout.strip():
                    self.assertEqual(json.loads(candidate.stdout),
                                     json.loads(base.stdout))
                else:
                    self.assertEqual(candidate.stdout, base.stdout)

    def test_missing_session_matches_base(self):
        self.ensure_no_owner()
        candidate = self.cli_raw('session', 'ghost')
        base = self.base_cli('session', 'ghost')
        self.assertNotEqual(candidate.returncode, 0)
        self.assertEqual(candidate.returncode, base.returncode)
        self.assertEqual(candidate.stdout, base.stdout)

    def test_observed_surfaces_differ_only_by_contract(self):
        self.ensure_no_owner()
        self.cli('message', 'task-1', 'parent', 'worker', 'task', 'do the work')
        self.row()
        candidate = self.cli('session', 'worker')
        base = json.loads(self.base_cli('session', 'worker').stdout)
        # The base named read has no execution object at all: every base
        # field must survive unchanged beside the added observation.
        self.assertNotIn('execution', base)
        for key, value in base.items():
            self.assertEqual(candidate[key], value, key)
        self.assertIn('observation', candidate['execution'])
        named_inputs = candidate['execution']['observation'][
            'recordedExecution']['inputs']
        self.assertEqual(named_inputs[0]['body'], 'do the work')
        candidate_players = self.cli('players')
        base_players = json.loads(self.base_cli('players').stdout)
        for base_item in base_players:
            if base_item['id'] != 'worker':
                continue
            candidate_item = next(item for item in candidate_players
                                  if item['id'] == 'worker')
            for key in ('attempt', 'mode', 'phase', 'status'):
                self.assertEqual(candidate_item['execution'][key],
                                 base_item['execution'][key], key)
        collection_inputs = next(item for item in candidate_players
                                 if item['id'] == 'worker')['execution'][
                                     'observation']['recordedExecution']['inputs']
        self.assertTrue(collection_inputs)
        for entry in collection_inputs:
            self.assertNotIn('body', entry)


class AdversarialBinding(CustodyFixture):
    def test_nul_recorded_text_fails_the_command(self):
        self.ensure_no_owner()
        self.row()
        with self.connect() as db:
            db.execute('UPDATE executions SET directory=? WHERE session=?',
                       ('bad\0dir', 'worker'))
        done = self.cli_raw('attempt-custody', 'worker')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, '')
        self.assertIn('NUL', done.stderr)

    def test_invalid_utf8_recorded_text_fails_the_command(self):
        self.ensure_no_owner()
        self.row()
        with self.connect() as db:
            db.execute('UPDATE executions SET directory=? WHERE session=?',
                       (b'bad\xff\xfedir'.decode('utf-8', 'surrogateescape')
                        .encode('utf-8', 'surrogateescape'), 'worker'))
        done = self.cli_raw('attempt-custody', 'worker')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, '')
        self.assertIn('UTF-8', done.stderr)

    def test_replaced_database_reads_current_rows(self):
        self.ensure_no_owner()
        self.row()
        first = self.envelope()
        self.assertEqual(first['recordedExecution']['phase'], 'running')
        with self.connect() as db:
            db.execute("UPDATE executions SET phase='exited' WHERE session=?",
                       ('worker',))
        second = self.envelope()
        self.assertEqual(second['recordedExecution']['phase'], 'exited')
        self.assertEqual(second['nativeGeneration']['state'], 'unknown')

    def test_removed_guard_unbinds_without_mismatch(self):
        _child, directory = self.hold()
        before = self.envelope()
        self.assertEqual(
            before['binding']['admission']['sessionGuard']['comparison'],
            'matched')
        self.owner_guard_path().unlink()
        payload = self.envelope()
        self.assertEqual(
            payload['binding']['admission']['sessionGuard']['comparison'],
            'unavailable')
        self.assertEqual(payload['binding']['admission']['comparison'],
                         'mismatched')
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')

    def test_corrupted_lifecycle_withholds_acceptance(self):
        _child, directory = self.hold()
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')
        path = directory / 'lifecycle'
        raw = bytearray(path.read_bytes())
        raw[8] ^= 1
        path.write_bytes(bytes(raw))
        payload = self.envelope()
        self.assertIn('lifecycle', self.error_stages(payload))
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')

    def test_truncated_manifest_withholds_acceptance(self):
        _child, directory = self.hold()
        self.assertEqual(self.envelope()['nativeGeneration']['state'], 'alive')
        path = directory / 'manifest'
        path.write_bytes(path.read_bytes()[:16])
        payload = self.envelope()
        self.assertIn('manifest', self.error_stages(payload))
        self.assertEqual(payload['nativeGeneration']['state'], 'unknown')


class EncodingAndLock(CustodyFixture):
    def test_utf16_database_is_refused(self):
        # A database file whose encoding is not UTF-8 fails the read
        # with a typed refusal, never a converted partial observation.
        # The file is rebuilt from a dump so the refusal is tested on a
        # fully populated database, not an empty one.
        with self.connect() as db:
            dump = '\n'.join(db.iterdump())
        self.db.unlink()
        holder = sqlite3.connect(str(self.db))
        holder.execute("PRAGMA encoding='UTF-16'")
        holder.executescript(dump)
        holder.close()
        self.row()
        done = self.cli_raw('attempt-custody-scope', 'parent', 'parent')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(done.stdout, '')
        self.assertIn('UTF-8', done.stderr)

    def test_transient_exclusive_lock_waits_then_reads(self):
        # Lock contention waits like the ordinary read path instead of
        # failing: the busy handler retries while another connection holds
        # an exclusive lock, then reads the current state wholesale. The
        # lock holder lives in the test thread and the CLI in a background
        # thread, so no SQLite handle ever migrates threads.
        self.ensure_no_owner()
        self.row()
        holder = sqlite3.connect(str(self.db), timeout=30,
                                 isolation_level=None)
        holder.execute('BEGIN EXCLUSIVE')
        holder.execute("UPDATE sessions SET harness=harness WHERE id='parent'")
        box, thread = self.run_cli_async('attempt-custody', 'worker')
        try:
            start = time.time()
            time.sleep(2.0)
            holder.commit()
            holder.close()
            thread.join(timeout=150)
            elapsed = time.time() - start
        finally:
            if thread.is_alive():
                self.fail('blocked read never returned after lock release')
        self.assertNotIn('error', box, str(box.get('error')))
        done = box['done']
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertGreaterEqual(elapsed, 1.5)
        payload = json.loads(done.stdout)
        self.assertEqual(payload['recordedExecution']['phase'], 'running')


class ReplacementAndReuse(CustodyFixture):
    def run_raw(self, *args, timeout=120):
        return subprocess.run([str(EXE), str(self.db), *map(str, args)],
                              capture_output=True, text=True, env=self.env,
                              timeout=timeout)

    def test_replaced_database_file_never_yields_partial_output(self):
        # The observation binds the exact opened database file: swapping
        # the path mid-flight either reads the uniformly old file or fails
        # the whole command when the final binding check sees the
        # replacement. Old rows are never mixed with new rows.
        self.ensure_no_owner()
        self.row()
        self.assertEqual(self.envelope()['recordedExecution']['phase'],
                         'running')
        old_stat = os.stat(str(self.db))
        copy = self.root / 'other.db'
        shutil.copy(str(self.db), str(copy))
        with sqlite3.connect(str(copy)) as db:
            db.execute("UPDATE executions SET phase='exited' "
                       'WHERE session=?', ('worker',))
        new_stat = os.stat(str(copy))
        self.assertNotEqual(old_stat.st_ino, new_stat.st_ino)
        holder = sqlite3.connect(str(self.db), timeout=30,
                                 isolation_level=None)
        holder.execute('BEGIN EXCLUSIVE')
        holder.execute("UPDATE sessions SET harness=harness WHERE id='parent'")
        box, thread = self.run_cli_async('attempt-custody', 'worker')
        try:
            time.sleep(1.0)
            os.replace(str(copy), str(self.db))
            holder.commit()
            holder.close()
            thread.join(timeout=150)
        finally:
            if thread.is_alive():
                self.fail('blocked read never returned after lock release')
        self.assertNotIn('error', box, str(box.get('error')))
        done = box['done']
        if done.returncode == 0:
            payload = json.loads(done.stdout)
            self.assertEqual(payload['schema'], 'baton.attempt-observation.v1')
            # Success means the read stayed on the uniformly old file: the
            # reported database inode is the pre-replacement one and every
            # projected fact comes from it.
            self.assertEqual(payload['recordedExecution']['phase'], 'running')
            self.assertEqual(int(payload['binding']['database']['inode']),
                             old_stat.st_ino)
        else:
            self.assertEqual(done.stdout, '')
        follow = self.envelope()
        self.assertEqual(follow['recordedExecution']['phase'], 'exited')
        self.assertEqual(int(follow['binding']['database']['inode']),
                         os.stat(str(self.db)).st_ino)

    def test_concurrent_reparent_fails_shut_or_reads_uniformly(self):
        # A reparent that lands while a collection is unblocked either
        # reads uniformly (before or after) or fails the whole command:
        # a half-admitted scope is never disclosed.
        self.register('worker2')
        self.register('grandchild', parent='worker')
        with self.connect() as db:
            db.execute("INSERT INTO sessions(id,harness) VALUES('stray','omp')")
        self.row()
        holder = sqlite3.connect(str(self.db), timeout=30,
                                 isolation_level=None)
        holder.execute('BEGIN EXCLUSIVE')
        holder.execute("UPDATE sessions SET harness=harness WHERE id='parent'")
        box, thread = self.run_cli_async('attempt-custody-scope', 'parent',
                                         'parent')
        try:
            time.sleep(1.0)
            holder.commit()
            holder.close()
            with self.connect() as db:
                db.execute("UPDATE sessions SET parent='stray' "
                           "WHERE id='grandchild'")
            thread.join(timeout=150)
        finally:
            if thread.is_alive():
                self.fail('blocked read never returned after lock release')
        done = box.get('done')
        self.assertIsNotNone(done, str(box.get('error')))
        out, err = done.stdout, done.stderr
        if done.returncode == 0:
            payload = json.loads(out)
            self.assertEqual(payload['schema'],
                             'baton.attempt-observation-view.v1')
            ids = {item['id'] for item in payload['players']}
            self.assertIn('worker', ids)
            self.assertNotIn('stray', ids)
            for item in payload['players']:
                self.assertIn('taskCompletion', item)
                if item['execution'] is not None:
                    self.assertEqual(
                        item['execution']['observation']['schema'],
                        'baton.attempt-observation.v1')
            # Uniform capture: a disclosed grandchild is visible only with
            # the parent the admitted scope binds. A grandchild shown
            # beside the stray parent (or with no parent fact at all)
            # would prove a half-admitted scope was disclosed.
            if 'grandchild' in ids:
                grandchild = next(item for item in payload['players']
                                  if item['id'] == 'grandchild')
                self.assertEqual(grandchild['parent'], 'worker')
        else:
            self.assertEqual(out, '')
            self.assertIn('scope_admission_denied', err)
        follow = self.cli('attempt-custody-scope', 'parent', 'parent')
        ids = {item['id'] for item in follow['players']}
        self.assertNotIn('grandchild', ids)
        self.assertNotIn('stray', ids)

    def test_no_execution_session_reused_by_new_row(self):
        self.register('spare')
        first = self.cli('attempt-custody-scope', 'parent', 'parent')
        spare = next(item for item in first['players'] if item['id'] == 'spare')
        self.assertIsNone(spare['execution'])
        self.row(session='spare', attempt='spare-attempt')
        second = self.cli('attempt-custody-scope', 'parent', 'parent')
        reused = next(item for item in second['players']
                      if item['id'] == 'spare')
        self.assertEqual(reused['execution']['id'], 'spare-attempt')
        self.assertEqual(reused['execution']['observation']['schema'],
                         'baton.attempt-observation.v1')
        self.assertEqual(
            reused['execution']['observation']['recordedExecution']['session'],
            'spare')

    def test_session_replaced_mid_collection_reads_uniformly(self):
        # Deleting and recreating a no-execution session while a
        # collection is blocked either discloses the uniformly old view
        # (no execution) or the uniformly new one: the admitted session
        # incarnation check never lets a recreated row wear the old
        # capture's authority.
        self.register('spare')
        before = self.cli('attempt-custody-scope', 'parent', 'parent')
        self.assertIsNone(next(item for item in before['players']
                               if item['id'] == 'spare')['execution'])
        holder = sqlite3.connect(str(self.db), timeout=30,
                                 isolation_level=None)
        holder.execute('BEGIN EXCLUSIVE')
        holder.execute("UPDATE sessions SET harness=harness WHERE id='parent'")
        box, thread = self.run_cli_async('attempt-custody-scope', 'parent',
                                         'parent')
        try:
            time.sleep(1.0)
            holder.commit()
            holder.close()
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE id='spare'")
                db.execute("INSERT INTO sessions(id,parent,harness,model,"
                           "effort,native,endpoint,workspace,branch,base) "
                           "VALUES('spare','parent','omp','fixture-model',"
                           "'high','native-spare','','','','')")
                db.execute("INSERT INTO executions(session,id,mode,directory,"
                           "phase,status) VALUES('spare','spare-attempt',"
                           "'retained',?, 'running','')",
                           (str(self.root / 'retained-spare'),))
            thread.join(timeout=150)
        finally:
            if thread.is_alive():
                self.fail('blocked read never returned after lock release')
        self.assertNotIn('error', box, str(box.get('error')))
        done = box.get('done')
        self.assertIsNotNone(done, str(box.get('error')))
        if done.returncode == 0:
            payload = json.loads(done.stdout)
            self.assertEqual(payload['schema'],
                             'baton.attempt-observation-view.v1')
            reused = next(item for item in payload['players']
                          if item['id'] == 'spare')
            # Old view (no execution, failing the incarnation recheck
            # would refuse instead) or new view (execution bound to the
            # recreated row): never the old session facts beside the new
            # execution row.
            if reused['execution'] is None:
                self.assertEqual(
                    {item['id'] for item in payload['players']},
                    {item['id'] for item in before['players']})
            else:
                self.assertEqual(reused['execution']['id'], 'spare-attempt')
                self.assertEqual(reused['execution']['observation']
                                 ['recordedExecution']['session'], 'spare')
        else:
            self.assertEqual(done.stdout, '')
            self.assertIn('scope_admission_denied', done.stderr)
        follow = self.cli('attempt-custody-scope', 'parent', 'parent')
        reused = next(item for item in follow['players']
                      if item['id'] == 'spare')
        self.assertEqual(reused['execution']['id'], 'spare-attempt')


class SpecialText(CustodyFixture):
    def test_control_unicode_and_quoted_bodies_round_trip(self):
        self.ensure_no_owner()
        body = ('tab\tnewline\nquote"backslash\\c0\x01\x02unicode '
                'Ω 漢 semicolon;equals=')
        self.cli('message', 'task-1', 'parent', 'worker', 'task', body)
        self.row()
        detail = self.envelope()['recordedExecution']['inputs'][0]
        self.assertEqual(detail['body'], body)
        collection = next(item for item in self.cli('players')
                          if item['id'] == 'worker')
        meta = collection['execution']['observation']['recordedExecution'][
            'inputs'][0]
        self.assertNotIn('body', meta)
        self.assertEqual(meta['bodyBytes'], len(body.encode('utf-8')))
        raw = subprocess.run([str(EXE), str(self.db), 'players'],
                               capture_output=True, text=True, env=self.env)
        self.assertEqual(raw.returncode, 0, raw.stderr)
        seen = next(item for item in json.loads(raw.stdout)
                    if item['id'] == 'worker')
        self.assertNotIn('body', seen['execution']['observation'][
            'recordedExecution']['inputs'][0])


class WorkloadScale(CustodyFixture):
    def test_representative_collection_and_detail_workload(self):
        # Twenty sessions with fifteen 2KB messages each plus two 1MB
        # bodies (one to a no-execution actor, one to an execution-backed
        # actor): collection stays metadata-only at every nesting level
        # while selected detail returns every body byte-exact. Every
        # execution-backed row carries a physical observation envelope,
        # so the probe fan-out runs over the whole workload.
        self.ensure_no_owner()
        bodies = {}
        with self.connect() as db:
            sessions = [('load-%02d' % i, 'native-load-%02d' % i)
                        for i in range(20)]
            db.executemany(
                "INSERT INTO sessions(id,parent,harness,model,effort,native) "
                "VALUES(?,'parent','omp','m','high',?)", sessions)
            messages = []
            for i in range(20):
                sid = 'load-%02d' % i
                for j in range(15):
                    body = 'load-%02d-msg-%02d:' % (i, j) + 'x' * 2048
                    bodies['msg-%02d-%02d' % (i, j)] = body
                    if j % 2 == 0:
                        sender, recipient = 'parent', sid
                    else:
                        sender, recipient = sid, 'parent'
                    receipt = ('ack-%02d-%02d' % (i, j)
                               if j % 4 == 0 else None)
                    messages.append(('msg-%02d-%02d' % (i, j), sender,
                                     recipient, 'task', body, receipt))
            big = 'B' * 2**20
            bodies['big-1'] = big
            messages.append(('big-1', 'parent', 'worker', 'task', big, None))
            big2 = 'C' * 2**20
            bodies['big-2'] = big2
            messages.append(('big-2', 'parent', 'load-01', 'task', big2,
                             None))
            db.executemany(
                "INSERT INTO messages(id,sender,recipient,kind,body,receipt) "
                'VALUES(?,?,?,?,?,?)', messages)
            for i in range(20):
                db.execute(
                    'INSERT INTO executions(session,id,mode,directory,phase,'
                    'status) VALUES(?,?,?,?,?,?)',
                    ('load-%02d' % i, 'load-attempt-%02d' % i, 'retained',
                     str(self.directory), 'running', ''))
        raw = subprocess.run(
            [str(EXE), str(self.db), 'attempt-custody-scope', 'parent',
             'parent'],
            capture_output=True, text=True, env=self.env, timeout=180)
        self.assertEqual(raw.returncode, 0, raw.stderr)
        self.assertNotIn('"body"', raw.stdout)
        payload = json.loads(raw.stdout)
        self.assertEqual(payload['mode'], 'collection')
        ids = [item['id'] for item in payload['players']]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual(len(ids), 22)
        load00 = next(item for item in payload['players']
                      if item['id'] == 'load-00')
        self.assertEqual(load00['input']['pending'], 4)
        self.assertEqual(len(load00['input']['messages']), 8)
        for entry in load00['input']['messages']:
            self.assertEqual(entry['pending'], entry['receipt'] is None)
        for item in payload['players']:
            if item['execution'] is not None:
                self.assertEqual(
                    item['execution']['observation']['schema'],
                    'baton.attempt-observation.v1')
        detail = self.cli('attempt-custody-scope', 'parent', 'load-00',
                          'load-00')
        entries = {entry['id']: entry
                   for entry in detail['players'][0]['input']['messages']}
        self.assertEqual(set(entries), {'msg-00-%02d' % j for j in range(15)
                                        if j % 2 == 0})
        for mid, entry in entries.items():
            self.assertEqual(entry['body'], bodies[mid])
        backed = self.cli('attempt-custody-scope', 'parent', 'load-01',
                          'load-01')
        backed_entry = next(entry for entry in
                            backed['players'][0]['input']['messages']
                            if entry['id'] == 'big-2')
        self.assertEqual(backed_entry['body'], bodies['big-2'])
        self.assertIsNotNone(backed['players'][0]['execution'])
        worker = self.cli('attempt-custody-scope', 'parent', 'worker',
                          'worker')
        big_entry = next(entry for entry in
                         worker['players'][0]['input']['messages']
                         if entry['id'] == 'big-1')
        self.assertEqual(big_entry['body'], bodies['big-1'])
        self.assertEqual(worker['players'][0]['input']['pending'], 1)


if __name__ == '__main__':
    unittest.main()
