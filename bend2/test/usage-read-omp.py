#!/usr/bin/env python3
"""Exercise the OMP catalogue reader and the account-store binding."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = Path(sys.argv.pop(1)).resolve()


class OmpUsage(unittest.TestCase):
    def test_selected_store_and_scoped_window(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", ROOT / ".scratch/bend2")) as work:
            store = Path(work) / "account store"
            store.mkdir()
            fake = Path(work) / "omp"
            fake.write_text("""#!/usr/bin/env python3
import json, os, sys
assert sys.argv[1:] == ["usage", "--json", "--redact", "--no-extensions", "--provider", "alibaba-token-plan"]
assert os.environ["PI_CODING_AGENT_DIR"] == os.environ["EXPECTED_STORE"]
report = {"provider": "alibaba-token-plan", "fetchedAt": 1796000000000, "limits": [
    {"id": "session", "scope": {}, "status": "ok",
     "window": {"id": "5h", "resetsAt": 1796003600000},
     "amount": {"unit": "requests", "used": 3, "limit": 10}},
    {"id": "weekly", "scope": {"modelId": "qwen"}, "status": "exhausted",
     "window": {"id": "7d", "resetsAt": 1796518400000},
     "amount": {"unit": "percent", "usedFraction": 1}},
]}
print(json.dumps({"reports": [report] * int(os.environ["REPORTS"])}))
""")
            fake.chmod(0o700)

            def read(reports):
                output = subprocess.run([HELPER, "alibaba-token-plan", store, fake],
                                        env=dict(os.environ, EXPECTED_STORE=str(store), REPORTS=str(reports)),
                                        capture_output=True, text=True, check=True)
                return json.loads(output.stdout)

            document = read(1)
            self.assertEqual(document["state"], "read", document.get("reason"))
            self.assertEqual(document["windows"], [
                {"window": "5-hour", "usedPercent": 30, "resetsAt": 1796003600000, "exhausted": False},
                {"window": "7-day:qwen", "usedPercent": 100, "resetsAt": 1796518400000, "exhausted": True},
            ])
            self.assertEqual(len(json.loads(document["rawResponse"])["reports"]), 1)
            unknown = read(2)
            self.assertEqual(unknown["state"], "unreadable")
            self.assertIn("single selected account", unknown["reason"])


if __name__ == "__main__":
    unittest.main()
