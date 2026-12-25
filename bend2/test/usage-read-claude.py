#!/usr/bin/env python3
"""Exercise Claude renewal, the client locks, and the atomic credentials update."""
import base64
import http.server
import json
import os
from pathlib import Path
import secrets
import shlex
import socket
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
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(
            dir=os.environ.get("TMPDIR", ROOT / ".scratch/bend2"))))
        self.profile = self.work / "profile"
        self.profile.mkdir()
        self.path = self.profile / ".credentials.json"
        self.stage = self.profile / ".credentials.json.baton-renewal"
        self.locks = [self.profile / ".oauth_refresh.lock", self.profile.with_suffix(".lock"),
                      self.profile / ".storage-write.lock"]
        self.expired, self.refresh, self.renewed, self.rotated = (
            secrets.token_hex(24) for _ in range(4))
        self.encoded_refresh = base64.b64encode(self.refresh.encode()).decode()
        self.before = {"claudeAiOauth": {
            "accessToken": self.expired, "refreshToken": self.refresh, "expiresAt": 1,
            "scopes": ["user:profile", "user:inference"]}, "other": "retained"}
        self.before_bytes = json.dumps(self.before).encode()
        self.path.write_bytes(self.before_bytes)
        self.path.chmod(0o600)
        self.old_inode = self.path.stat().st_ino
        self.requests = []
        self.token_response = self.send_login
        self.usage = USAGE
        self.env = self.start_service()

    def start_service(self):
        fixture = self

        class Service(http.server.BaseHTTPRequestHandler):
            def answer(self, status, body):
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                matching = (request.get("refresh_token") == fixture.refresh and
                            request.get("grant_type") == "refresh_token" and
                            request.get("scope") == "user:profile user:inference")
                fixture.requests.append((self.path, matching, all(p.is_dir() for p in fixture.locks)))
                fixture.token_response(self)

            def do_GET(self):
                matching = self.headers.get("Authorization") == "Bearer " + fixture.renewed
                fixture.requests.append((self.path, matching, False))
                self.answer(200 if matching else 401, fixture.usage if matching else "{}")

            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        shim = self.work / "usage-read-http-redirect.so"
        subprocess.run([*shlex.split(os.environ.get("CC", "clang")), "-O1", "-shared", "-fPIC",
                        str(ROOT / "bend2/test/usage-read-http-redirect.c"), "-ldl", "-o", str(shim)],
                       check=True)
        return dict(os.environ, LD_PRELOAD=str(shim), CLAUDE_CONFIG_DIR=str(self.profile),
                    BATON2_TEST_HTTP_FROM="https://api.anthropic.com/",
                    BATON2_TEST_HTTP_FROM_ALT="https://platform.claude.com/",
                    BATON2_TEST_HTTP_TO=f"http://127.0.0.1:{server.server_port}/")

    def send_login(self, service):
        service.answer(200, json.dumps({"access_token": self.renewed, "refresh_token": self.rotated,
                                       "expires_in": 600, "scope": "user:profile user:inference"}))

    def read(self):
        result = subprocess.run([HELPER, "claude", "claude-oauth:"], env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(all(value not in result.stdout + result.stderr
                            for value in (self.expired, self.refresh, self.renewed,
                                          self.rotated, self.encoded_refresh)))
        return json.loads(result.stdout)

    def check_original(self):
        self.assertFalse(self.path.is_symlink())
        self.assertTrue(self.path.read_bytes() == self.before_bytes)
        self.assertEqual(self.path.stat().st_ino, self.old_inode)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.stage.exists())

    def check_failed_exchange(self, expected, uncertain=True):
        document = self.read()
        self.assertEqual(document["state"], "unreadable")
        self.assertIn(expected, document["reason"])
        self.assertEqual("may have already rotated" in document["reason"], uncertain)
        self.assertIn("claude auth login", document["reason"])
        self.assertNotIn("retry", document["reason"])
        self.assertNotIn("credential", document)
        self.assertEqual(self.requests, [("/v1/oauth/token", True, True)])
        self.check_original()

    def test_expired_login(self):
        old_reader = self.enterContext(self.path.open())
        reads = set()
        errors = []
        stop = threading.Event()
        reading = threading.Event()
        saw_renewed = threading.Event()

        def concurrent_reader():
            while not stop.is_set():
                try:
                    token = json.loads(self.path.read_text())["claudeAiOauth"]["accessToken"]
                    if token == self.renewed:
                        saw_renewed.set()
                    reads.add(token)
                    reading.set()
                except (OSError, ValueError, KeyError):
                    errors.append("credentials were incomplete")

        reader = threading.Thread(target=concurrent_reader)
        reader.start()
        self.addCleanup(reader.join)
        self.addCleanup(stop.set)
        reading.wait()
        document = self.read()
        self.assertEqual(document["state"], "read", document.get("reason"))
        self.assertEqual(document["rawResponse"], USAGE)
        self.assertEqual(document["windows"][2],
                         {"window": "7-day:opus", "usedPercent": 100,
                          "resetsAt": 1796173261000, "exhausted": True})
        self.assertEqual(self.requests, [("/v1/oauth/token", True, True),
                                         ("/api/oauth/usage", True, False)])
        self.assertFalse(any(lock.exists() for lock in self.locks))
        after = json.loads(self.path.read_text())
        self.assertTrue(after["claudeAiOauth"]["accessToken"] == self.renewed)
        self.assertTrue(after["claudeAiOauth"]["refreshToken"] == self.rotated)
        self.assertGreater(after["claudeAiOauth"]["expiresAt"], time.time() * 1000)
        self.assertEqual(after["other"], "retained")
        saw_renewed.wait()
        stop.set()
        reader.join()
        self.assertEqual(errors, [])
        self.assertTrue(reads == {self.expired, self.renewed})
        self.assertTrue(json.load(old_reader) == self.before)
        self.assertNotEqual(self.path.stat().st_ino, self.old_inode)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.read()["state"], "read")
        self.assertEqual([request[0] for request in self.requests].count("/v1/oauth/token"), 1)

    def test_rejected_grant(self):
        self.token_response = lambda service: service.answer(400, json.dumps({
            "error": "invalid_grant", "refresh_token": self.refresh}))
        self.check_failed_exchange("HTTP 400", uncertain=False)
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_grant_reply_lost(self):
        def drop(service):
            service.connection.shutdown(socket.SHUT_RDWR)

        self.token_response = drop
        self.check_failed_exchange("could not finish reading")
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_invalid_token_response(self):
        self.token_response = lambda service: service.answer(200, json.dumps({
            "access_token": self.renewed, "refresh_token": self.rotated, "expires_in": "invalid"}))
        self.check_failed_exchange("invalid token response")
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_failed_atomic_save(self):
        self.env["BATON2_TEST_FAIL_RENAME"] = str(self.path)
        self.check_failed_exchange("could not save")
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_fresh_competing_lock(self):
        for lock in self.locks:
            with self.subTest(lock=lock.name):
                lock.mkdir()
                before = lock.stat()
                document = self.read()
                self.assertEqual(document["state"], "unreadable")
                self.assertIn("retry", document["reason"])
                self.assertNotIn("credential", document)
                self.assertEqual(self.requests, [])
                self.assertEqual(lock.stat().st_ino, before.st_ino)
                self.assertEqual(sum(path.exists() for path in self.locks), 1)
                lock.rmdir()
        self.check_original()

    def test_interrupted_writer(self):
        then = time.time() - 90
        for lock in self.locks:
            lock.mkdir()
            os.utime(lock, (then, then))
        self.stage.write_text(self.rotated)
        self.stage.chmod(0o600)
        self.assertEqual(self.read()["state"], "read")
        self.assertFalse(self.stage.exists())
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_reclaimed_lock(self):
        storage = self.locks[2]
        abandoned = storage.with_name("reclaimed")

        def reclaim(service):
            then = time.time() - 30
            os.utime(storage, (then, then))
            storage.rename(abandoned)
            storage.mkdir()
            self.send_login(service)

        self.token_response = reclaim
        self.check_failed_exchange("could not save")
        self.assertTrue(storage.is_dir())
        self.assertTrue(abandoned.is_dir())
        self.assertFalse(any(lock.exists() for lock in self.locks[:2]))

    def check_credential(self, expected):
        document = self.read()
        self.assertEqual(document["state"], "unreadable")
        self.assertEqual(document["credential"], expected)
        self.assertIn("claude auth login", document["reason"])
        self.assertEqual(self.requests, [])
        self.assertFalse(any(lock.exists() for lock in self.locks))

    def test_missing_credentials_file(self):
        self.path.unlink()
        self.check_credential("missing")

    def test_missing_profile_directory(self):
        self.env["CLAUDE_CONFIG_DIR"] = str(self.work / "no-such-profile")
        self.check_credential("missing")

    def test_expired_login_without_refresh_token(self):
        login = dict(self.before)
        login["claudeAiOauth"] = {key: value for key, value in self.before["claudeAiOauth"].items()
                                  if key != "refreshToken"}
        self.path.write_text(json.dumps(login))
        self.check_credential("loginRequired")

    def test_symlink_credentials(self):
        target = self.work / ".credentials.json"
        self.path.rename(target)
        self.path.symlink_to(target)
        document = self.read()
        self.assertEqual(document["state"], "unreadable")
        self.assertIn("actual credentials file", document["reason"])
        self.assertNotIn("credential", document)
        self.assertEqual(self.requests, [])
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(self.path.readlink(), target)
        self.assertTrue(target.read_bytes() == self.before_bytes)

    def test_usage_fields_with_credential_echoes(self):
        response = json.loads(USAGE)
        response["debug"] = {"refresh_token": self.refresh}
        response["five_hour"]["resets_at"] = "2026-11-30T01:01:01Z"
        response["five_hour"]["message"] = self.encoded_refresh
        response["seven_day"][self.renewed] = "unexpected key"
        self.usage = json.dumps(response)
        document = self.read()
        self.assertEqual(document["state"], "read", document.get("reason"))
        self.assertEqual(json.loads(document["rawResponse"]), json.loads(USAGE))


if __name__ == "__main__":
    unittest.main()
