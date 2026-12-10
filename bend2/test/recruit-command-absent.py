"""recruit names a harness command that PATH does not hold (#1645).

recruit resolves the harness command on PATH to record the session's wake
endpoint. The refusal names the command, and a second recruit of the same
session records the endpoint once the command is on PATH.
"""
import os
import unittest

import receive


class RecruitCommandAbsent(unittest.TestCase):
    def setUp(self):
        self.fx = receive.Receive()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def recruit(self, ok=True, environment=None):
        return self.fx.coord('recruit', 'worker', 'root', 'dsh', 'worker', 'low', str(self.fx.repo),
                             'worker-branch', str(self.fx.checkouts / 'worker'), self.fx.base,
                             ok=ok, environment=environment)

    def test_refusal_names_the_command_and_a_second_recruit_records_the_endpoint(self):
        held = [entry for entry in os.environ['PATH'].split(os.pathsep)
                if not os.access(os.path.join(entry or '.', 'dsh'), os.X_OK)]
        refused = self.recruit(ok=False, environment=dict(os.environ, PATH=os.pathsep.join(held)))
        self.assertEqual(refused.returncode, 2, refused.stderr)
        self.assertEqual(refused.stderr.splitlines()[-1],
                         'The native command dsh is not an executable file on PATH.')
        self.assertNotIn('Native control setup failed', refused.stderr)
        self.assertFalse(self.fx.coord('session', 'worker').get('endpoint'))

        (self.fx.directory / 'dsh').symlink_to(self.fx.fixture)
        self.recruit()
        endpoint = self.fx.coord('session', 'worker')['endpointArgv']
        # The receiver arguments end the endpoint; a configured series identity puts its launcher before them.
        self.assertEqual(endpoint[-7:-4], ['receive', 'worker', str(self.fx.fixture.resolve())])


if __name__ == '__main__':
    unittest.main()
