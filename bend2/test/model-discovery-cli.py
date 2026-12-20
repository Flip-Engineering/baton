"""Check project-wide model discovery through the CLI and native action."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get("BATON2_EXE", ROOT / ".scratch/bend2/baton2")).resolve()


class ModelDiscoveryCLI(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / ".scratch/bend2"
        scratch.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.database = self.workspace / "state.db"
        self.env = os.environ.copy()
        for field in ("BATON_DATABASE", "BATON_SESSION", "CODEX_THREAD_ID"):
            self.env.pop(field, None)
        subprocess.run(["git", "init", "-q", self.workspace], check=True, env=self.env)
        self.call(self.database, "project", self.workspace)

    def call(self, *args, **kwargs):
        result = subprocess.run([EXE, *args], cwd=self.workspace, env=self.env,
                                text=True, capture_output=True, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_discovery_without_current_seat(self):
        actions = next(line for line in self.call("--help").splitlines()
                       if line.startswith("Actions: "))
        self.assertIn("models", actions.removeprefix("Actions: ").rstrip(".").split(", "))
        self.assertIn("remaining allowance", self.call("help", "models"))
        native = self.call(self.database, "agent-contextual-input", "operator",
                           input='["models"]')
        for output in (self.call("models"), self.call(self.database, "models"), native):
            answer = json.loads(output)
            self.assertEqual(answer["schema"], "baton2-models-v1")
            self.assertEqual(answer["subscriptions"], [])
            self.assertEqual(answer["routes"], [])

    def test_explicit_session_catalog(self):
        self.call(self.database, "attach", "operator", "operator", "fixture", "")
        result = json.loads(self.call(self.database, "as", "operator",
                                      "models", "--session", "operator"))
        inspection = json.loads(result[0]["stdout"])
        self.assertEqual(inspection["session"], "operator")
        self.assertEqual(inspection["schema"], "baton2-model-discovery-v1")


if __name__ == "__main__":
    unittest.main()
