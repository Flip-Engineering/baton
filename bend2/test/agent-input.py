"""Owned native reads and routine handling through controlled retained turns."""

import json
import pathlib
import sqlite3
import unittest

import receive


class AgentInput(unittest.TestCase):
    def setUp(self):
        self.fx = receive.Receive()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        source = self.fx.fixture.read_text()
        marker = "    if action.get('progress'):\n"
        operation = r'''    if 'agent_action' in action:
        arguments=action['agent_action']
        command=[config['exe'],config['db'],'as',model,*arguments]
        output=action.get('output_file')
        if output:
            with open(output,'wb',buffering=0) as target:
                result=subprocess.run(command,stdout=target,stderr=subprocess.PIPE,text=True)
        else:
            result=subprocess.run(command,capture_output=True,text=True)
        reply({'code':result.returncode,'stdout':result.stdout or '',
               'stderr':result.stderr,'arguments':arguments})
        continue
'''
        self.assertIn(marker, source)
        self.fx.fixture.write_text(source.replace(marker, operation + marker, 1))
        self.fx.player()
        self.fx.prepare_input('owned-input', 'parent', 'Complete owned input.\nλ🙂\n',
                              kind='guidance')
        self.fx.coord('message', 'foreign-input', 'parent', 'root', 'report',
                      'Complete foreign report.\n')

    def reads(self):
        with sqlite3.connect(f'{self.fx.db.as_uri()}?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                'SELECT attempt,message,recipient,native,identity,handled '
                'FROM message_reads ORDER BY attempt,message')]

    def start(self):
        child = self.fx.spawn(*self.fx.receive_args('parent'))
        stream, started = self.fx.accept_child(child, 'parent')
        self.fx.eventually(lambda: self.fx.coord('session', 'parent')['native'] ==
                          started['native'], 'native identity was not recorded')
        return child, stream, started

    def action(self, stream, *arguments, output_file=None):
        operation = {'agent_action': list(arguments)}
        if output_file is not None:
            operation['output_file'] = str(output_file)
        self.fx.action(stream, **operation)
        result = json.loads(stream.readline())
        self.assertEqual(result['arguments'], list(arguments))
        return result

    def end(self, child, stream, *, failed=False, complete_task=False):
        self.fx.action(stream, body='Controlled native result.', ack=False,
                       complete_task=complete_task, fail=failed)
        return self.fx.finish(child, ok=not failed)

    def test_success_handles_exact_owned_full_read_and_retains_first_receipt(self):
        self.fx.prepare_input('already-handled', 'parent', 'Earlier handled input.\n',
                              kind='task')
        self.fx.coord('ack', 'already-handled', 'parent', 'earliest receipt')
        child, stream, started = self.start()
        result = self.action(stream, 'read', 'owned-input', 'foreign-input',
                             'absent-input', 'already-handled')
        self.assertEqual(result['code'], 0, result)
        body = json.loads(result['stdout'])
        self.assertEqual([row['id'] for row in body],
                         ['owned-input', 'foreign-input', 'absent-input',
                          'already-handled'])
        self.assertEqual(body[0]['delivery']['body'], 'Complete owned input.\nλ🙂\n')
        before = self.reads()
        self.assertEqual({row['message'] for row in before},
                         {'owned-input', 'already-handled'})
        self.assertTrue(all(row['recipient'] == 'parent' and
                            row['native'] == started['native'] and row['identity'] and
                            row['handled'] is None for row in before))
        repeated = self.action(stream, 'read', 'owned-input')
        self.assertEqual(repeated['code'], 0, repeated)
        self.assertEqual(self.reads(), before)
        self.assertEqual(json.loads(repeated['stdout'])[0]['nativeInputStatus']['read'],
                         'recorded')
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])
        self.assertIsNone(self.fx.coord('delivery', 'foreign-input')['receipt'])
        # The controlled coordinator exchange explicitly confirms its task.
        # Routine message handling does not produce that confirmation.
        self.end(child, stream, complete_task=True)
        after = self.reads()
        receipt = 'native-turn:' + after[0]['attempt']
        self.assertTrue(all(row['handled'] == receipt for row in after))
        self.assertEqual(self.fx.coord('delivery', 'owned-input')['receipt'], receipt)
        self.assertEqual(self.fx.coord('delivery', 'already-handled')['receipt'],
                         'earliest receipt')
        self.assertIsNone(self.fx.coord('delivery', 'foreign-input')['receipt'])
        self.fx.shutdown_idle_database_owner('successful input observer did not settle')

    def test_full_inbox_records_its_owned_items(self):
        self.fx.coord('message', 'second-owned-input', 'root', 'parent', 'guidance',
                      'Second complete input.\n')
        child, stream, _ = self.start()
        result = self.action(stream, 'inbox')
        self.assertEqual(result['code'], 0, result)
        self.assertEqual({row['id'] for row in json.loads(result['stdout'])},
                         {'owned-input', 'second-owned-input'})
        self.assertEqual({row['message'] for row in self.reads()},
                         {'owned-input', 'second-owned-input'})
        self.end(child, stream, complete_task=True)
        self.assertTrue(all(row['handled'] for row in self.reads()))
        self.fx.shutdown_idle_database_owner('full inbox observer did not settle')

    def test_failed_native_turn_retains_reads_without_handling(self):
        self.fx.prepare_input('open-assignment', 'parent', 'Keep this assignment open.',
                              kind='task')
        child, stream, _ = self.start()
        result = self.action(stream, 'read', 'owned-input')
        self.assertEqual(result['code'], 0, result)
        self.end(child, stream, failed=True)
        self.assertEqual(len(self.reads()), 1)
        self.assertIsNone(self.reads()[0]['handled'])
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])
        self.assertTrue(self.fx.coord('session', 'parent')['taskCompletion']['open'])

    def test_missing_terminal_retains_reads_without_handling(self):
        child, stream, _ = self.start()
        self.assertEqual(self.action(stream, 'read', 'owned-input')['code'], 0)
        self.fx.action(stream, stdout_fragment='{"type":')
        self.assertEqual(json.loads(stream.readline()), {'fragment_written': '{"type":'})
        self.fx.action(stream, exit_fixture=True)
        self.fx.finish(child, ok=False)
        self.assertEqual(len(self.reads()), 1)
        self.assertIsNone(self.reads()[0]['handled'])
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])

    def test_unavailable_status_preserves_successful_exposure_without_handling(self):
        child, stream, _ = self.start()
        with sqlite3.connect(f'{self.fx.db.as_uri()}?mode=ro', uri=True) as database:
            directory = pathlib.Path(database.execute(
                "SELECT directory FROM executions WHERE session='parent'"
            ).fetchone()[0])
        self.assertTrue(directory.is_relative_to(self.fx.directory))
        status = directory / 'status'
        status.symlink_to('status')
        self.addCleanup(status.unlink, missing_ok=True)
        result = self.action(stream, 'read', 'owned-input')
        self.assertEqual(result['code'], 0, result)
        self.assertEqual(json.loads(result['stdout'])[0]['delivery']['body'],
                         'Complete owned input.\nλ🙂\n')
        self.assertEqual(len(self.reads()), 1)
        self.assertIsNone(self.reads()[0]['handled'])
        # The controlled status path also prevents the keeper's exclusive
        # terminal write. Its natural observer failure cannot handle the read.
        self.fx.action(stream, body='Controlled native result.', ack=False,
                       complete_task=False)
        self.fx.finish(child, ok=False)
        self.assertEqual(len(self.reads()), 1)
        self.assertIsNone(self.reads()[0]['handled'])
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])

    def test_operator_stop_preserves_read_with_incomplete_handling(self):
        child, stream, _ = self.start()
        self.assertEqual(self.action(stream, 'read', 'owned-input')['code'], 0)
        self.fx.coord('stop', 'parent', 'input-status-stop',
                      'Preserve this controlled operator stop.')
        self.fx.finish(child, ok=False)
        self.assertEqual(len(self.reads()), 1)
        self.assertIsNone(self.reads()[0]['handled'])
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])
        self.assertEqual(self.fx.coord('session', 'parent')['stop']['id'],
                         'input-status-stop')

    @unittest.skipUnless(pathlib.Path('/dev/full').exists(), 'requires /dev/full')
    def test_failed_action_output_records_no_read(self):
        child, stream, _ = self.start()
        result = self.action(stream, 'read', 'owned-input', output_file='/dev/full')
        self.assertNotEqual(result['code'], 0, result)
        self.assertTrue(result['stderr'], result)
        self.assertEqual(self.reads(), [])
        self.end(child, stream, failed=True)
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])

    def test_administrative_and_foreign_reads_preserve_observations(self):
        self.fx.coord('as', 'parent', 'read', 'owned-input')
        self.fx.coord('as', 'root', 'read', 'owned-input')
        self.fx.coord('delivery', 'owned-input')
        self.assertEqual(self.reads(), [])
        self.assertIsNone(self.fx.coord('delivery', 'owned-input')['receipt'])
        child, stream, _ = self.start()
        result = self.action(stream, 'read', 'foreign-input')
        self.assertEqual(result['code'], 0, result)
        self.assertEqual(self.reads(), [])
        self.end(child, stream, failed=True)
        self.assertIsNone(self.fx.coord('delivery', 'foreign-input')['receipt'])


if __name__ == '__main__':
    unittest.main()
