#!/usr/bin/env python3
"""Exercise the Muse usage refresh handshake with the client schema's window fields."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = Path(sys.argv.pop(1)).resolve()

class MuseUsage(unittest.TestCase):
    def test_subscription_windows(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", ROOT / ".scratch/bend2")) as work:
            profile = Path(work) / "profile"
            fake = Path(work) / "muse"
            fake.write_text("""#!/usr/bin/env python3
import json, os, re, sys
assert sys.argv[1:] == ["serve", "--no-session-log"]
assert os.environ["XDG_CONFIG_HOME"] == os.environ["EXPECTED_PROFILE"]
initialize = json.loads(sys.stdin.readline())
assert initialize["method"] == "initialize"
assert initialize["params"]["capabilities"]["experimentalApi"] is True
# Muse Code 1.5.5 refuses a client name outside this form with error -32602.
assert re.fullmatch("[a-z0-9_]+", initialize["params"]["clientInfo"]["name"])
print(json.dumps({"id": 1, "result": {}}), flush=True)
assert json.loads(sys.stdin.readline())["method"] == "initialized"
assert json.loads(sys.stdin.readline())["method"] == "usage/refresh"
reply = {"id": 2, "result": {"subscriptionActive": False}}
if os.environ["FIXTURE_ACTIVE"] == "yes":
    reply["result"] = {"subscriptionActive": True, "usage": {"tier": os.environ["FIXTURE_REPLY_SECRET"],
        "observedAtMs": 1796000000000,
        "window": {"windowDurationMins": 300, "usedPercent": 100, "resetsAtMs": 1796003600000},
        "weekly": {"usedPercent": 37, "resetsAtMs": 1796518400000}}}
print(json.dumps(reply), flush=True)
assert sys.stdin.read() == ""
""")
            fake.chmod(0o700)

            def read(active):
                secret = secrets.token_hex(24)
                result = subprocess.run([HELPER, "muse", f"muse-home:{profile}", fake],
                                        env=dict(os.environ, FIXTURE_ACTIVE=active, EXPECTED_PROFILE=str(profile),
                                                 FIXTURE_REPLY_SECRET=secret),
                                        capture_output=True, text=True, check=True)
                self.assertTrue(secret not in result.stdout + result.stderr)
                return json.loads(result.stdout)

            document = read("yes")
            self.assertEqual(document["state"], "read", document.get("reason"))
            self.assertEqual(document["windows"], [
                {"window": "5-hour", "usedPercent": 100, "resetsAt": 1796003600000, "exhausted": True},
                {"window": "7-day", "usedPercent": 37, "resetsAt": 1796518400000, "exhausted": False},
            ])
            self.assertEqual(json.loads(document["rawResponse"])["id"], 2)
            missing = read("no")
            self.assertEqual(missing["state"], "unreadable")
            self.assertIn("sign in", missing["reason"])
            self.assertFalse(json.loads(missing["rawResponse"])["result"]["subscriptionActive"])


if __name__ == "__main__":
    unittest.main()
