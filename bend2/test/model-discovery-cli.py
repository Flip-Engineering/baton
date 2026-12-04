"""Check project-wide model discovery through the CLI and native action."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get("BATON2_EXE", ROOT / ".scratch/bend2/baton2")).resolve()
ALIASES = ["mistral-large-4-0", "zai-glm-5-3", "zai-glm-5-3-flash", "deepseek-v4-1-flash-1017"]
LABELS = {"deepseek": "DeepSeek", "glm": "GLM"}


def serve():
    """Answer the Vibe app-server catalog reads for ALIASES; no turn is served."""
    for line in sys.stdin:
        frame = json.loads(line)
        method = frame.get("method")
        if "id" not in frame:
            continue
        if method == "session/start":
            result = {"state": {"session": {"id": "fixture", "model": ALIASES[0], "cwd": os.getcwd()}}}
        elif method == "config/read":
            result = {"config": {"models": [{"alias": alias, "name": alias, "thinkingLevels": ["high"]}
                                            for alias in ALIASES]}}
        elif method == "initialize":
            result = {}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": frame["id"],
                              "error": {"code": "not_implemented", "message": method}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": frame["id"], "result": result}), flush=True)


def identity(directory, series, index):
    directory.mkdir(mode=0o700)
    slug = "fixture-series-" + series
    bot = 9000 + index
    github = {"appId": 1000 + index, "clientId": "fixture-client-" + series, "slug": slug,
              "botLogin": slug + "[bot]", "botId": bot,
              "commitEmail": f"{bot}+{slug}[bot]@users.noreply.github.com",
              "permissions": {"contents": "write", "pull_requests": "write", "metadata": "read"}}
    path = directory / "identity-series.json"
    path.write_text(json.dumps({"seriesKey": series, "displaySeries": LABELS[series], "github": github}))
    path.chmod(0o600)
    return str(directory)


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
            self.assertEqual(answer["diagnostics"], [])
            self.assertEqual(answer["routes"], [])

    def test_explicit_session_catalog(self):
        self.call(self.database, "attach", "operator", "operator", "fixture", "")
        result = json.loads(self.call(self.database, "as", "operator",
                                      "models", "--session", "operator"))
        inspection = json.loads(result[0]["stdout"])
        self.assertEqual(inspection["session"], "operator")
        self.assertEqual(inspection["schema"], "baton2-model-discovery-v1")

    def test_registry_lists_only_launchable_models(self):
        bindir = self.workspace / "bin"
        bindir.mkdir()
        (bindir / "vibe").write_text("#!/bin/sh\nexit 99\n")
        (bindir / "vibe-app-server").write_text(
            "#!/bin/sh\nexec " + shlex.join([sys.executable, str(Path(__file__).resolve()), "server"]) + "\n")
        for program in bindir.iterdir():
            program.chmod(0o755)
        profile = self.workspace / "vibe-profile"
        profile.mkdir()
        Path(str(self.database) + ".profiles").write_text(f"vibe fixture {profile}\n")
        deepseek = identity(self.workspace / "deepseek-identity", "deepseek", 2)
        glm = identity(self.workspace / "glm-identity", "glm", 4)
        registry = self.workspace / "series.json"
        registry.write_text(json.dumps({
            "models": {"deepseek-v4-1-flash-1017": "deepseek", "zai-glm-5-3": "glm",
                       "mistral-large-4-0": "mistral", "zai-glm-5-3-flash": None},
            "series": {"deepseek": deepseek, "glm": deepseek, "mistral": deepseek}}))
        registry.chmod(0o600)
        self.env.pop("MISTRAL_API_KEY", None)
        self.env.update(PATH=str(bindir) + os.pathsep + self.env["PATH"], BATON2_GIT_REGISTRY=str(registry))

        def route():
            answer = json.loads(self.call("models"))
            # The fixture answers no account read, so the Vibe funding is unidentified.
            self.assertEqual(answer["subscriptions"], [])
            self.assertEqual([entry["funding"] for entry in answer["diagnostics"]], ["unknown"])
            vibe = next(entry for entry in answer["routes"] if entry["harness"] == "vibe")
            self.assertEqual(vibe["diagnostic"], answer["diagnostics"][0]["key"])
            self.assertNotIn("subscription", vibe)
            return vibe

        listed = route()
        self.assertEqual([entry["model"] for entry in listed["models"]], ["deepseek-v4-1-flash-1017"])
        self.assertEqual(sorted(listed["unmapped"]), sorted(ALIASES[:3]))
        registry.write_text(registry.read_text().replace(f'"glm": "{deepseek}"', f'"glm": "{glm}"'))
        self.assertEqual(sorted(entry["model"] for entry in route()["models"]),
                         ["deepseek-v4-1-flash-1017", "zai-glm-5-3"])


if __name__ == "__main__":
    if sys.argv[1:] == ["server"]:
        serve()
    else:
        unittest.main()
