"""Equal-priority compile queue requests start in ticket order among the eligible (#1407).

Set BATON2_COMPILE_QUEUE_BIN to the candidate native queue. Each test uses a private state
root, a fake compiler that records when it starts, and a state/meminfo override so that
memory-aware admission is on and memory is plentiful. Requests of different options are
different history groups. Under the retained-peak rules of #1501 an unmeasured request of
a new group is bounded by the largest recorded peak of its kind, so a test that needs
waiting requests either starts before any peak is recorded, or removes the retained
evidence between rounds, or lowers available memory below the retained bound.

* The oldest of several equal-priority waiters starts first when the running claim ends,
  although a newer waiter polls more often than an older one that has backed off.
* An older waiter that is not eligible does not block a newer waiter that is.
* A request of higher priority still starts before older waiters of lower priority.
* A dead older ticket, a live ticket without a token field, and live tickets whose tokens do not
  parse do not block a request.
* A live ticket whose token is numerically older blocks an eligible request until it goes, and
  one that is numerically newer does not, whatever the text order of the tokens (18 and 21
  digits against the 19 of a current token). Equal timestamps are ordered by pid and token text
  in compile-queue-admission-laws.bend, because a native test cannot fix the token of a request.
"""
import fcntl
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

# Fixture directories whose teardown reported a straggler supervisor (#1520).
# The directories are mkdtemp creations with no interpreter-shutdown cleanup:
# they are removed only by an explicit rmtree, so a record of a preserved path
# stays valid after the test process exits.
PRESERVED = []

EXIT_CHILD = '''
import pathlib, subprocess, sys, tempfile
directory = sys.argv[1]
sys.path.insert(0, directory)
import test_compile_queue_equal_priority as fixture
root = pathlib.Path(tempfile.mkdtemp(prefix="queue-equal-priority-exit-"))
state = root / "state"
state.mkdir(mode=0o2770)
straggler = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)",
                              str(state)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    fixture.teardown_state_directory(state, root, settle_seconds=2.0)
except AssertionError:
    print(root)
    print(straggler.pid)
    sys.exit(0)
straggler.kill()
straggler.wait()
sys.exit(1)
'''


def state_processes(state):
    """Every live process whose command line carries this state root."""
    wanted = str(state).encode()
    alive = []
    for entry in pathlib.Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if wanted in (entry / "cmdline").read_bytes():
                alive.append(entry.name)
        except OSError:
            continue
    return alive


def teardown_state_directory(state, root, settle_seconds=15.0):
    """Remove root once no process of the state root remains (#1520).

    A supervisor can outlive its client: after the result is published it still
    removes its tickets and claim. Teardown waits a bounded interval for every
    such process to leave, then removes the fixture directory. A straggler past
    the bound is an explicit failure naming the surviving processes and the
    preserved directory, which no later automatic cleanup removes."""
    deadline = time.monotonic() + settle_seconds
    while time.monotonic() < deadline:
        if not state_processes(state):
            shutil.rmtree(root)
            return
        time.sleep(0.05)
    alive = state_processes(state)
    PRESERVED.append(str(root))
    raise AssertionError(
        "supervisors still hold the fixture state after teardown: %s; "
        "fixture directory preserved at %s" % (alive, root))

COMPILER = '''#!{python}
import pathlib, sys, time

import os

args = sys.argv[1:]
source = pathlib.Path(os.environ["QUEUE_TEST_SETTINGS"]).read_text()
output = args[args.index("-o") + 1]
settings = dict(line.split("=", 1) for line in source.splitlines() if "=" in line)
memory = bytes(b"x") * (int(settings.get("mb", "64")) * 1024 * 1024)
with open(settings["log"], "a") as log:
    log.write("allocated %s %d\\n" % (settings["name"], len(memory)))
hold = pathlib.Path(settings["hold"])
deadline = time.monotonic() + 120
while not hold.exists() and time.monotonic() < deadline:
    time.sleep(0.05)
pathlib.Path(output).write_text("complete " + settings["name"] + "\\n")
with open(settings["log"], "a") as log:
    log.write("end %s\\n" % settings["name"])
'''


def fields(path):
    # A record can be replaced or removed between listing and reading it.
    try:
        text = pathlib.Path(path).read_text()
    except FileNotFoundError:
        return {}
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


class EqualPriorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candidate = os.environ.get("BATON2_COMPILE_QUEUE_BIN")
        if not cls.candidate:
            raise unittest.SkipTest("BATON2_COMPILE_QUEUE_BIN is required")

    def setUp(self):
        # mkdtemp owns nothing: the directory is removed only by this fixture
        # (release_all), so a preserved straggler directory also survives
        # interpreter shutdown (#1520).
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="queue-equal-priority-"))
        self.state = self.root / "state"
        self.state.mkdir(mode=0o2770)
        self.state.chmod(0o2770)
        self.state.joinpath("meminfo").write_text("total_kb=230946084\navailable_kb=155203664\n")
        self.log = self.root / "log"
        self.compiler = self.root / "fake-compiler"
        self.compiler.write_text(COMPILER.format(python=sys.executable))
        self.compiler.chmod(0o755)
        self.holds = {}
        self.children = []
        self.addCleanup(self.release_all)

    def release_all(self):
        for hold in self.holds.values():
            hold.touch()
        for child in self.children:
            try:
                child.wait(timeout=60)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        teardown_state_directory(self.state, self.root)

    def state_processes(self):
        return state_processes(self.state)

    def until(self, what, test, seconds=60):
        # This deadline detects a broken fixture; it does not bound a compiler.
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if test():
                return
            time.sleep(0.05)
        self.fail(what)

    def started(self):
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [line.split()[1] for line in lines if line.startswith("allocated ")]

    def request(self, name, group=None, priority=0, mb=64):
        """Start a request; requests of one group share a history group. Returns the process.

        Each request has its own C input, so concurrent requests have different keys, and its
        settings reach the fake compiler through the environment, so every command line of a
        group is the same."""
        hold = self.root / ("hold-" + name)
        self.holds[name] = hold
        source = self.root / ("main-" + name + ".c")
        source.write_text("int %s;\n" % name)
        settings = self.root / ("settings-" + name)
        settings.write_text("mb=%d\nname=%s\nlog=%s\nhold=%s\n" % (mb, name, self.log, hold))
        output = self.root / ("output-" + name)
        argv = [self.candidate, "--", "run", "--token", name, "--kind", "cc",
                "--priority", str(priority), "--state-root", str(self.state), "--cwd", str(self.root),
                "--root", str(self.root), "--source-root", str(self.root), "--compiler", str(self.compiler),
                "--linker", "/usr/bin/ld", "--version", "fake-equal-priority-v1",
                "--artifact", "output=" + str(output), "--input", str(source),
                "--option", "group=" + (group or name),
                "--", str(self.compiler), "-o", str(output)]
        child = subprocess.Popen(argv, env=dict(os.environ, BATON_COMPILE_QUEUE_ROOT=str(self.state),
                                                QUEUE_TEST_SETTINGS=str(settings)),
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.children.append(child)
        return child

    def waiting(self):
        """The requests (owner tokens) whose supervisors hold an admission ticket."""
        names = set()
        waiting = self.state / "admission" / "waiting"
        for ticket in (waiting.iterdir() if waiting.is_dir() else []):
            key = fields(ticket).get("key")
            owners = self.state / "keys" / key / "owners" if key else None
            if owners is not None and owners.is_dir():
                names.update(p.name for p in owners.iterdir())
        return names

    def claim(self, name):
        running = self.state / "admission" / "running"
        claims = [fields(p) for p in running.iterdir()] if running.is_dir() else []
        mine = [c for c in claims if c.get("key") and
                (self.state / "keys" / c["key"] / "owners" / name).exists()]
        return mine[0] if mine else None

    def finish(self, *names):
        for name in names:
            self.holds[name].touch()
        for child in self.children:
            out, err = child.communicate(timeout=60)
            self.assertEqual(child.returncode, 0, out + err)

    def note_admissions(self, names, admitted):
        """Record when the queue wrote the claim of each request that holds one."""
        for path in (self.state / "admission" / "running").iterdir():
            key = fields(path).get("key")
            for name in names:
                if key and name not in admitted and (self.state / "keys" / key / "owners" / name).exists():
                    admitted[name] = path.stat().st_mtime_ns

    def drain_in_start_order(self, names):
        """Release each request once it runs; returns the order in which the queue admitted them.

        The queue can admit two requests one directly after the other. Their compilers then
        write to the log in either order, so the claims tell the order and not the log."""
        admitted = {}
        released = set()
        while len(released) < len(names):
            def running():
                return [name for name in self.started() if name in names and name not in released]
            self.until("the next of %s started" % names, running)
            # The sampler needs a moment to observe the peak before the claim may end.
            time.sleep(1.5)
            # A request keeps its claim until its hold is released.
            self.note_admissions(names, admitted)
            name = running()[0]
            self.holds[name].touch()
            released.add(name)
        return sorted(names, key=admitted.__getitem__)

    def wait_for_sampler(self, name):
        # The retained watcher publishes its observation before releasing the heavy descriptor.
        def observation_published():
            with (self.state / "heavy.lock").open("rb") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                fcntl.flock(lock, fcntl.LOCK_UN)
                return True
        self.until("%s sampler released its descriptor" % name, observation_published)

    def clear_retained_peaks(self):
        """Remove the recorded peaks and finished keys of an earlier round.

        Under #1501 an unmeasured request is bounded by the largest recorded
        peak of its kind, so retained peaks from an earlier round admit the
        next round's requests immediately and no waiter ever queues. Each
        round measures ordering among equal-priority unmeasured requests, so
        the retained evidence is removed between rounds."""
        history = self.state / "history"
        if history.is_dir():
            for record in history.iterdir():
                record.unlink()
        keys = self.state / "keys"
        if keys.is_dir():
            for key in keys.iterdir():
                shutil.rmtree(key, ignore_errors=True)

    def test_the_oldest_equal_priority_waiter_starts_first(self):
        for round_number in range(3):
            with self.subTest(round=round_number):
                self.log.unlink(missing_ok=True)
                first = len(self.children)
                names = ["%s%d" % (letter, round_number) for letter in "abcd"]
                blocker = "blocker%d" % round_number
                self.request(blocker)
                self.until("blocker started", lambda: blocker in self.started())
                self.request(names[0])
                self.until("oldest waiting", lambda: names[0] in self.waiting())
                # The oldest waiter backs off to polling once a second.
                time.sleep(4)
                for name in names[1:]:
                    self.request(name)
                    self.until("%s waiting" % name, lambda: name in self.waiting())
                self.until("all waiting", lambda: all(name in self.waiting() for name in names))
                time.sleep(1.5)
                self.holds[blocker].touch()
                order = self.drain_in_start_order(names)
                for child in self.children[first:]:
                    out, err = child.communicate(timeout=240)
                    self.assertEqual(child.returncode, 0, out + err)
                # A supervisor can publish its result long after its compiler
                # finished under a loaded host; until every process of this
                # state root is gone a straggler watcher can still write a
                # retained peak that would admit the next round immediately.
                self.until("the round settled", lambda: not self.state_processes(),
                           seconds=120)
                self.wait_for_sampler(blocker)
                self.assertEqual(order, names)
                self.clear_retained_peaks()

    def test_an_older_waiter_that_is_not_eligible_does_not_block_an_eligible_one(self):
        # Measure a large group and a small group while memory is plentiful.
        # Under #1501 an unmeasured request of a new group is bounded by the
        # largest recorded peak of its kind: with available memory below that
        # bound the older waiter is ineligible, while a request of the measured
        # small group is bounded by its own smaller peak and starts beside the
        # running claim.
        self.request("large", group="large", mb=512)
        self.until("large started", lambda: "large" in self.started())
        time.sleep(1.5)
        self.holds["large"].touch()
        self.until("the large measurement is recorded",
                   lambda: (self.state / "history").is_dir() and any((self.state / "history").iterdir()))
        self.wait_for_sampler("large")
        self.request("small", group="small", mb=8)
        self.until("small started", lambda: "small" in self.started())
        time.sleep(1.5)
        self.holds["small"].touch()
        self.until("the small measurement is recorded",
                   lambda: len(list((self.state / "history").iterdir())) >= 2)
        self.wait_for_sampler("small")
        self.state.joinpath("meminfo").write_text(
            "total_kb=230946084\navailable_kb=131072\n")
        self.request("running", group="small", mb=8)
        self.until("running has a claim", lambda: self.claim("running") is not None)
        time.sleep(2)
        self.request("older", group="fresh", mb=8)
        self.until("older waiting", lambda: "older" in self.waiting())
        time.sleep(1)
        self.request("newer", group="small", mb=8)
        self.until("the newer measured request started beside the running claim",
                   lambda: "newer" in self.started())
        self.assertNotIn("older", self.started())
        # Restore plentiful memory so the waiting older request is admitted and
        # the cleanup does not wait on an ineligible waiter.
        self.state.joinpath("meminfo").write_text(
            "total_kb=230946084\navailable_kb=155203664\n")
        self.finish(*self.holds)

    def test_a_higher_priority_request_still_starts_before_older_waiters(self):
        self.request("blocker")
        self.until("blocker started", lambda: "blocker" in self.started())
        self.request("older")
        self.until("older waiting", lambda: "older" in self.waiting())
        time.sleep(1)
        self.request("urgent", priority=9)
        self.until("both waiting", lambda: {"older", "urgent"} <= set(self.waiting()))
        self.holds["blocker"].touch()
        self.assertEqual(self.drain_in_start_order(["older", "urgent"]), ["urgent", "older"])
        self.finish(*self.holds)

    def ticket(self, name, pid, starttime, token, priority=0):
        directory = self.state / "waiters" / "cc"
        directory.mkdir(mode=0o2770, parents=True, exist_ok=True)
        directory.chmod(0o2770)
        text = "priority=%d\npid=%d\nstarttime=%s\nkey=%s\nhistory_group=%s\nkind=cc\ngroup=%s\n" % (
            priority, pid, starttime, name, name, name)
        if token is not None:
            text += "token=%s\n" % token
        path = directory / name
        path.write_text(text)
        return path

    def test_a_dead_older_ticket_does_not_block(self):
        stale = self.ticket("0000000000000000001-dead", 999999, "1", "0000000000000000001-999999")
        self.request("alive")
        self.until("alive started", lambda: "alive" in self.started())
        self.assertFalse(stale.exists(), "the scan reaps a ticket whose process is gone")
        self.finish(*self.holds)

    def live_ticket(self, name, token, priority=0):
        """A ticket of this live process, so the scan counts it; it fits because its group is unmeasured."""
        with open("/proc/self/stat") as stat:
            starttime = stat.read().rsplit(")", 1)[1].split()[19]
        return self.ticket(name, os.getpid(), starttime, token, priority)

    def test_a_live_ticket_without_a_token_does_not_block(self):
        self.live_ticket("tokenless", None)
        self.request("alive")
        self.until("alive started beside a live ticket without a token", lambda: "alive" in self.started())
        self.finish(*self.holds)

    def test_malformed_live_tickets_do_not_block(self):
        for number, token in enumerate(["garbage", "1-", "-1", "1a-2", "1-2-3", "12", "1 -2", ""]):
            self.live_ticket("malformed%d" % number, token)
        self.request("alive")
        self.until("alive started beside live tickets whose tokens do not parse", lambda: "alive" in self.started())
        self.finish(*self.holds)

    def test_a_numerically_older_live_ticket_blocks_an_eligible_request_until_it_goes(self):
        # 18 digits is older than the 19 digits of every current token as a number, and later as text.
        ticket = self.live_ticket("older-number", "999999999999999999-1")
        self.request("waits")
        self.until("waits has a ticket", lambda: "waits" in self.waiting())
        time.sleep(4)
        self.assertNotIn("waits", self.started())
        ticket.unlink()
        self.until("waits started once the older ticket was removed", lambda: "waits" in self.started())
        self.finish(*self.holds)

    def test_a_numerically_newer_live_ticket_does_not_block(self):
        # 21 digits is newer than every current token as a number, and earlier as text.
        self.live_ticket("newer-number", "100000000000000000000-1")
        self.request("alive")
        self.until("alive started beside a numerically newer ticket", lambda: "alive" in self.started())
        self.finish(*self.holds)

    def test_a_higher_priority_live_ticket_blocks_an_eligible_request_until_it_goes(self):
        ticket = self.live_ticket("urgent", "100000000000000000000-1", priority=5)
        self.request("waits")
        self.until("waits has a ticket", lambda: "waits" in self.waiting())
        time.sleep(3)
        self.assertNotIn("waits", self.started())
        ticket.unlink()
        self.until("waits started once the higher ticket was removed", lambda: "waits" in self.started())
        self.finish(*self.holds)

    def test_teardown_reports_and_preserves_when_a_supervisor_straggles(self):
        # #1520: teardown either completes, or reports a bounded explicit
        # failure and preserves the fixture directory. A live process whose
        # command line carries the state root plays the straggler supervisor.
        straggler = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)", str(self.state)])
        self.addCleanup(lambda: (straggler.kill(), straggler.wait()))
        with self.assertRaises(AssertionError) as caught:
            self.release_all()
        self.assertIn("still hold the fixture state", str(caught.exception))
        self.assertIn(str(self.root), str(caught.exception))
        self.assertTrue(self.root.exists(),
                        "the fixture directory is preserved where the straggler left it")

    def test_a_preserved_fixture_directory_survives_the_test_process(self):
        # #1520: the fixture directory is a mkdtemp creation removed only by
        # this fixture, so a straggler's directory also survives the exit of
        # the test process that reported it. A child process runs the real
        # teardown with a straggler present and exits; the directory must
        # still exist afterwards, with the straggler still holding it.
        child = subprocess.Popen(
            [sys.executable, "-c", EXIT_CHILD, str(pathlib.Path(__file__).resolve().parent)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        output, _ = child.communicate(timeout=60)
        self.assertEqual(child.returncode, 0, output)
        preserved_path, straggler_pid = output.splitlines()[-2:]
        preserved = pathlib.Path(preserved_path)
        try:
            self.assertTrue(preserved.exists(),
                            "the preserved directory outlived the test process")
            self.assertTrue(pathlib.Path("/proc", straggler_pid).exists(),
                            "the straggler still holds the preserved directory")
        finally:
            # The straggler was the exiting child's process and has been
            # reparented; killing it lets the reaper finish the cleanup.
            os.kill(int(straggler_pid), signal.SIGKILL)
            try:
                os.waitpid(int(straggler_pid), 0)
            except ChildProcessError:
                pass
            shutil.rmtree(preserved, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
