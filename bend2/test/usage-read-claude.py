#!/usr/bin/env python3
"""Exercise Claude renewal, the client locks, and the atomic credentials update."""
import http.server
import json
import os
from pathlib import Path
import secrets
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = Path(sys.argv.pop(1)).resolve()
USAGE = '{"five_hour":{"utilization":9,"resets_at":"2026-11-30T01:01:01Z"},' \
        '"seven_day":{"utilization":40,"resets_at":"2026-12-03T01:01:01Z"},' \
        '"seven_day_opus":{"utilization":100,"resets_at":"2026-12-02T01:01:01Z"}}'


class UsageRead(unittest.TestCase):
    def test_expired_login(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", ROOT / ".scratch/bend2")) as work:
            profile = Path(work) / "profile"
            profile.mkdir()
            path = profile / ".credentials.json"
            expired, refresh, renewed, rotated = (secrets.token_hex(24) for _ in range(4))
            before = {"claudeAiOauth": {"accessToken": expired, "refreshToken": refresh,
                                       "expiresAt": 1, "scopes": ["user:profile", "user:inference"]},
                      "other": "retained"}
            path.write_text(json.dumps(before))
            path.chmod(0o600)
            old_reader = path.open()
            self.addCleanup(old_reader.close)
            old_inode = path.stat().st_ino
            reads = set()
            errors = []
            stop = threading.Event()
            reading = threading.Event()
            saw_renewed = threading.Event()

            def concurrent_reader():
                while not stop.is_set():
                    try:
                        token = json.loads(path.read_text())["claudeAiOauth"]["accessToken"]
                        if token == renewed:
                            saw_renewed.set()
                        reads.add(token)
                        reading.set()
                    except (OSError, ValueError, KeyError):
                        errors.append("credentials were incomplete")

            reader = threading.Thread(target=concurrent_reader)
            reader.start()
            self.addCleanup(reader.join)
            self.addCleanup(stop.set)
            requests = []
            locks = [profile / ".oauth_refresh.lock", profile.with_suffix(".lock"),
                     profile / ".storage-write.lock"]

            class Service(http.server.BaseHTTPRequestHandler):
                def answer(self, status, body):
                    data = body.encode()
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                def do_POST(self):
                    request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    matching = (request.get("refresh_token") == refresh and
                                request.get("grant_type") == "refresh_token" and
                                request.get("scope") == "user:profile user:inference")
                    requests.append((self.path, matching, all(lock.is_dir() for lock in locks)))
                    reading.wait()
                    self.answer(200, json.dumps({"access_token": renewed, "refresh_token": rotated,
                                                 "expires_in": 600, "scope": "user:profile user:inference"}))

                def do_GET(self):
                    matching = self.headers.get("Authorization") == "Bearer " + renewed
                    requests.append((self.path, matching, any(lock.exists() for lock in locks)))
                    self.answer(200 if matching else 401, USAGE if matching else "{}")

                def log_message(self, *arguments):
                    pass

            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Service)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            shim = Path(work) / "usage-read-http-redirect.so"
            subprocess.run([*shlex.split(os.environ.get("CC", "clang")), "-O1", "-shared", "-fPIC",
                            str(ROOT / "bend2/test/usage-read-http-redirect.c"), "-ldl", "-o", str(shim)],
                           check=True)
            env = dict(os.environ, LD_PRELOAD=str(shim), CLAUDE_CONFIG_DIR=str(profile),
                       BATON2_TEST_HTTP_FROM="https://api.anthropic.com/",
                       BATON2_TEST_HTTP_FROM_ALT="https://platform.claude.com/",
                       BATON2_TEST_HTTP_TO=f"http://127.0.0.1:{server.server_port}/")

            def read():
                result = subprocess.run([HELPER, "claude", "claude-oauth:"], env=env,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0)
                self.assertTrue(all(value not in result.stdout + result.stderr
                                    for value in (expired, refresh, renewed, rotated)))
                return json.loads(result.stdout)

            locks[0].mkdir()
            contended = read()
            self.assertEqual(contended["state"], "unreadable")
            self.assertIn("retry", contended["reason"])
            self.assertEqual(requests, [])
            locks[0].rmdir()

            document = read()
            self.assertEqual(document["state"], "read", document.get("reason"))
            self.assertEqual(document["rawResponse"], USAGE)
            self.assertEqual(document["windows"][2],
                             {"window": "7-day:opus", "usedPercent": 100,
                              "resetsAt": 1796173261000, "exhausted": True})
            self.assertEqual(requests, [("/v1/oauth/token", True, True),
                                        ("/api/oauth/usage", True, False)])
            after = json.loads(path.read_text())
            self.assertTrue(after["claudeAiOauth"]["accessToken"] == renewed)
            self.assertTrue(after["claudeAiOauth"]["refreshToken"] == rotated)
            self.assertGreater(after["claudeAiOauth"]["expiresAt"], time.time() * 1000)
            self.assertEqual(after["other"], "retained")
            saw_renewed.wait()
            stop.set()
            reader.join()
            self.assertEqual(errors, [])
            self.assertTrue(reads == {expired, renewed})
            self.assertTrue(json.load(old_reader) == before)
            self.assertNotEqual(path.stat().st_ino, old_inode)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(read()["state"], "read")
            self.assertEqual([request[0] for request in requests].count("/v1/oauth/token"), 1)


if __name__ == "__main__":
    unittest.main()
