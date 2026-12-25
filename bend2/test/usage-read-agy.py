#!/usr/bin/env python3
"""Exercise the Antigravity CLI quota read of the usage-read helper.

The signed-out stderr is the text measured from agy 1.5.22 and 1.5.23. The quota
document uses the field names of the documented statusline quota object.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = Path(sys.argv.pop(1)).resolve()

SIGNED_OUT = ('Error: Please sign in to view account usage. '
              'Launch the CLI without arguments to sign in.\n')

FAKE = """#!/usr/bin/env python3
import os, sys
assert sys.argv[1:] == ["usage", "--json"], sys.argv
with open(os.environ["AGY_CALLS"], "a") as calls:
    calls.write("call\\n")
sys.stdout.write(os.environ.get("AGY_STDOUT", ""))
sys.stderr.write(os.environ.get("AGY_STDERR", ""))
sys.exit(int(os.environ.get("AGY_EXIT", "0")))
"""


class AgyUsage(unittest.TestCase):
    def setUp(self):
        scratch = Path(os.environ.get("TMPDIR", ROOT / ".scratch/bend2"))
        scratch.mkdir(parents=True, exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(work.cleanup)
        self.fake = Path(work.name) / "agy"
        self.calls = Path(work.name) / "calls"
        self.staging = Path(work.name) / "staging"
        self.staging.mkdir()
        self.fake.write_text(FAKE)
        self.fake.chmod(0o700)

    def read(self, reference="", stdout="", stderr="", status=0):
        self.calls.write_text("")
        env = dict(os.environ, AGY_STDOUT=stdout, AGY_STDERR=stderr, AGY_EXIT=str(status),
                   AGY_CALLS=str(self.calls), TMPDIR=str(self.staging))
        output = subprocess.run([HELPER, "antigravity", reference, self.fake], env=env,
                                capture_output=True, text=True, check=True)
        self.assertEqual(list(self.staging.iterdir()), [])
        return json.loads(output.stdout)

    def assert_one_call(self):
        self.assertEqual(self.calls.read_text().splitlines(), ["call"])

    def test_signed_out_requires_a_sign_in(self):
        document = self.read(stderr="Fetching usage...\n" + SIGNED_OUT, status=1)
        self.assertEqual(document["provider"], "antigravity")
        self.assertEqual(document["source"], "agy usage --json")
        self.assertEqual(document["state"], "unreadable")
        self.assertEqual(document["credential"], "loginRequired")
        self.assertNotIn("funding", document)
        self.assert_one_call()

    def test_other_failure_is_unclassified(self):
        document = self.read(stderr="Error: fixture transport failure\n", status=3)
        self.assertEqual(document["state"], "unreadable")
        self.assertNotIn("credential", document)
        self.assertIn("exit 3", document["reason"])
        self.assertNotIn("fixture transport failure", json.dumps(document))
        self.assert_one_call()

    def test_quota_buckets_and_plan(self):
        report = {
            "email": "fixture-person@example.com",
            "plan_tier": "Pro",
            "quota": {
                "gemini-weekly": {"remaining_fraction": 0.9378,
                                  "reset_time": "2100-01-01T00:00:00Z",
                                  "reset_in_seconds": 560580},
                "fixture-amount": {"remaining_amount": 0},
                "fixture-disabled": {"remaining_fraction": 0.5, "disabled": True},
            },
        }
        document = self.read(stdout=json.dumps(report))
        self.assertEqual(document["state"], "read", document.get("reason"))
        self.assertEqual(document["funding"], "subscription")
        self.assertEqual(document["plan"], "Pro")
        self.assertEqual(document["windows"], [
            {"window": "gemini-weekly", "usedPercent": 6.22, "resetsAt": 4102444800000, "exhausted": False},
            {"window": "fixture-amount", "usedPercent": None, "resetsAt": None, "exhausted": True},
        ])
        self.assertNotIn("fixture-person", json.dumps(document))
        raw = json.loads(document["rawResponse"])
        self.assertEqual(raw["quota"]["fixture-amount"], {"remaining_amount": 0})
        self.assert_one_call()

    def test_missing_quota_is_unreadable(self):
        document = self.read(stdout=json.dumps({"plan_tier": "Pro"}))
        self.assertEqual(document["state"], "unreadable")
        self.assertIn("no quota bucket", document["reason"])
        self.assertNotIn("funding", document)

    def test_account_store_is_not_read(self):
        document = self.read(reference="/fixture/store", stdout=json.dumps({"quota": {}}))
        self.assertEqual(document["state"], "unreadable")
        self.assertIn("selects an account store", document["reason"])
        self.assertEqual(self.calls.read_text(), "")


if __name__ == "__main__":
    unittest.main()
