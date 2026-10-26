"""Exercise queue memory policy with retained OOM #1068 measurements.

The small C harness compiles the production policy functions through the shared
queue. It runs no Bend compiler and allocates no fixture compiler workload.
Set COMPILE_QUEUE_POLICY_SOURCE to compare the same cases with another revision.
"""
import os
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import compile_queue


SOURCE = pathlib.Path(os.environ.get(
    'COMPILE_QUEUE_POLICY_SOURCE',
    str(pathlib.Path(__file__).resolve().parents[1] / 'src/host/compile-queue-lifecycle.c')))


def function(text, name):
    """Read one file-scope C function for the standalone policy harness."""
    start = 0
    for line in text.splitlines(keepends=True):
        if line.startswith('static ') and name + '(' in line and not line.rstrip().endswith(';'):
            body = text.index('{', start)
            if ';' in text[start:body]:
                start += len(line)
                continue
            depth = 0
            for token in re.finditer(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*|[{}]',
                                     text[body:], re.DOTALL):
                if token.group() == '{':
                    depth += 1
                elif token.group() == '}':
                    depth -= 1
                    if not depth:
                        return text[start:body + token.end()] + '\n'
            raise AssertionError('unterminated C function: ' + name)
        start += len(line)
    raise AssertionError('missing C function: ' + name)


HARNESS = r'''
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int cq_peak_load(const char *path, long long *peak) {
  *peak = -1;
  FILE *stream = fopen(path, "r");
  if (!stream) return errno == ENOENT ? 0 : errno;
  int found = fscanf(stream, "peak_kb=%lld", peak);
  fclose(stream);
  if (found != 1) *peak = -1;
  return 0;
}
'''

MAIN = r'''
int main(int argc, char **argv) {
#ifdef HAVE_ADMISSION_RECORD
  if (argc == 3 && !strcmp(argv[1], "record")) {
    CqClaim root = {.id = "root-claim", .pid = 103311, .root = 103311,
                    .key = "root-key", .expected = 137184188, .current = 122955644,
                    .history = 1};
    CqTicket ticket = {.expected = 137184188, .history = 1, .queued = 123,
                       .kind = "cgen", .shape = "a1e5c4efd11c041a", .mode = "check",
                       .compiler = "compiler-digest"};
    CqAdmission view = {.claims = &root, .claim_count = 1,
                       .tickets = &ticket, .ticket_count = 1,
                       .total = 230946112, .available = 100000000, .reserve = 1000,
                       .memory_known = 1};
    cq_record_admission(argv[2], "key=check-key\nexpected_kb=137184188\nhistory=1\n", &view, 0);
    int backfill;
    printf("%d\n", cq_admit_decision(&view, 0, &backfill));
    return 0;
  }
#endif
  if (argc == 10 && !strcmp(argv[1], "estimate")) {
    long long expected; int history;
    cq_expected(argv[2], argv[3], argv[4], argv[5], argv[6], argv[7], argv[8], argv[9],
                &expected, &history);
    printf("%lld %d\n", expected, history);
    return 0;
  }
  if (argc == 4 && !strcmp(argv[1], "admit")) {
    CqClaim root = {.expected = 137184188, .current = 122955644, .history = 1};
    CqTicket tickets[2] = {{.expected = 137184188, .history = 1},
                          {.expected = atoll(argv[2]), .history = 1}};
    int index = atoi(argv[3]), backfill;
    CqAdmission view = {.claims = &root, .claim_count = 1,
                       .tickets = tickets, .ticket_count = 2,
                       .total = 230946112, .available = 230946112 - root.current,
                       .memory_known = 1};
    if (!index) view.tickets = &tickets[1];
    int admitted = cq_admit_decision(&view, index, &backfill);
    printf("%d\n", admitted);
    return 0;
  }
  if (argc == 2 && !strcmp(argv[1], "idle")) {
    CqTicket ticket = {.expected = 137184188, .history = 1};
    CqAdmission view = {.tickets = &ticket, .ticket_count = 1,
                       .total = 230946112, .available = 230946112,
                       .memory_known = 1};
    int backfill;
    printf("%d\n", cq_admit_decision(&view, 0, &backfill));
    return 0;
  }
  return 2;
}
'''


class QueueMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if compile_queue.queue_entry() is None:
            raise unittest.SkipTest('the shared compile queue executable is unavailable')
        compile_queue.state_root()
        cls.temporary = tempfile.TemporaryDirectory(prefix='queue-memory-policy-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = pathlib.Path(cls.temporary.name)
        text = SOURCE.read_text()
        types = text[text.index('#define CQ_ID '):text.index('typedef struct { int pid, ppid, sid; } CqProc;')]
        functions = '\n'.join(function(text, name) for name in (
            'cq_path', 'cq_fnv', 'cq_entry_key', 'cq_max_ll', 'cq_expected',
            'cq_need', 'cq_admit_decision'))
        cls.has_record = 'static void cq_record_admission(' in text
        if cls.has_record:
            functions += '\n#define HAVE_ADMISSION_RECORD 1\n' + '\n'.join(
                function(text, name) for name in (
                    'cq_write_all_fd', 'cq_write_text', 'cq_text_append', 'cq_record_admission'))
        source = cls.root / 'policy.c'
        source.write_text(HARNESS + types + functions + MAIN)
        cls.binary = cls.root / 'policy'
        compiler = os.environ.get('CC', '/usr/bin/cc')
        result = compile_queue.compile_cc([
            compiler, '-std=c11', '-O0', '-Wall', '-Werror',
            str(source), '-o', str(cls.binary)],
            [source], cls.binary, cls.root, compiler=compiler)
        evidence = os.environ.get('COMPILE_QUEUE_POLICY_EVIDENCE')
        if evidence:
            directory = pathlib.Path(evidence)
            directory.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, directory / 'policy.c')
            shutil.copyfile(cls.binary, directory / 'policy')
            (directory / 'compile.stdout').write_text(result.stdout)
            (directory / 'compile.stderr').write_text(result.stderr)

    def setUp(self):
        self.state_dir = tempfile.TemporaryDirectory(prefix='queue-memory-history-')
        self.addCleanup(self.state_dir.cleanup)
        self.state = pathlib.Path(self.state_dir.name)

    def peak(self, path, value):
        target = self.state / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('peak_kb=%d\n' % value)

    def estimate(self, kind='cgen', entry='bend2/src/coordinator/main.bend'):
        output = subprocess.check_output([
            str(self.binary), 'estimate', str(self.state), 'new-source-key',
            'prior-group', 'prior-shape', entry, 'check', 'compiler', kind], text=True)
        return tuple(map(int, output.split()))

    def test_new_source_check_reserves_entry_high_water(self):
        self.peak('peaks/prior-group', 35133848)
        self.peak('peaks/sh.cgen.prior-shape', 53217848)
        self.peak('peaks/em.cgen.d1db20486b1b3fdd.check', 53217848)
        self.peak('peaks/en.cgen.d1db20486b1b3fdd', 137184188)
        self.assertEqual(self.estimate(), (137184188, 1))

    def test_exact_source_keeps_its_measured_peak(self):
        self.peak('keys/new-source-key/peak', 65284740)
        self.peak('peaks/en.cgen.d1db20486b1b3fdd', 137184188)
        self.assertEqual(self.estimate(), (65284740, 1))

    def test_entry_floor_keeps_a_larger_group_measurement(self):
        self.peak('peaks/prior-group', 140000000)
        self.peak('peaks/en.cgen.d1db20486b1b3fdd', 137184188)
        self.assertEqual(self.estimate(), (140000000, 1))

    def test_cc_retains_its_group_estimate(self):
        self.peak('peaks/prior-group', 1024)
        self.peak('peaks/en.cc.d1db20486b1b3fdd', 2048)
        self.assertEqual(self.estimate(kind='cc'), (1024, 1))

    def test_missing_entry_history_retains_group_estimate(self):
        self.peak('peaks/prior-group', 35133848)
        self.assertEqual(self.estimate(), (35133848, 1))

    def test_unrecorded_job_has_no_history(self):
        self.assertEqual(self.estimate(), (0, 0))

    def test_entry_prediction_waits_beside_root_generation(self):
        # Give admission all physical memory except the root's measured RSS,
        # with zero outside reserve. This is an upper bound on available room,
        # not a reconstruction of the missing pre-admission memory snapshot.
        self.peak('peaks/prior-group', 35133848)
        self.peak('peaks/en.cgen.d1db20486b1b3fdd', 137184188)
        expected, history = self.estimate()
        self.assertEqual(history, 1)
        for position in (0, 1):
            with self.subTest(position=position):
                result = subprocess.check_output([
                    str(self.binary), 'admit', str(expected), str(position)], text=True)
                self.assertEqual(result.strip(), '0')

    def test_small_children_follow_the_admission_decision(self):
        self.peak('peaks/prior-group', 35133848)
        self.peak('peaks/en.cgen.d1db20486b1b3fdd', 137184188)
        expected, _ = self.estimate()
        events = []
        children = []

        def start(tag):
            child = subprocess.Popen([
                sys.executable, '-c',
                'import sys; print("ready", flush=True); sys.stdin.buffer.read()'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            children.append((tag, child))
            self.assertEqual(child.stdout.readline(), 'ready\n')
            events.append(dict(event='started', tag=tag, pid=child.pid, ns=time.time_ns()))
            return child

        def finish(tag, child):
            if child.stdin and not child.stdin.closed:
                child.stdin.close()
            code = child.wait()
            child.stdout.close()
            events.append(dict(event='finished', tag=tag, pid=child.pid,
                               exit=code, ns=time.time_ns()))
            self.assertEqual(code, 0)

        try:
            first = start('root')
            admitted = subprocess.check_output([
                str(self.binary), 'admit', str(expected), '1'], text=True).strip() == '1'
            events.append(dict(event='policy', expected_kb=expected, admitted=admitted))
            second = start('check') if admitted else None
            overlapped = second is not None and first.poll() is None and second.poll() is None
            finish('root', first)
            if second is None:
                self.assertEqual(subprocess.check_output([
                    str(self.binary), 'idle'], text=True).strip(), '1')
                second = start('check')
            finish('check', second)
            self.assertFalse(overlapped, 'the existing policy admitted both small children')
        finally:
            for tag, child in children:
                if child.poll() is None:
                    finish(tag, child)
            evidence = os.environ.get('COMPILE_QUEUE_POLICY_EVIDENCE')
            if evidence:
                (pathlib.Path(evidence) / 'child-processes.json').write_text(
                    json.dumps(events, indent=2) + '\n')

    def test_admission_evidence_retains_the_observed_view(self):
        if not self.has_record:
            self.skipTest('target has no admission evidence writer')
        result = subprocess.run([str(self.binary), 'record', str(self.state)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), '0')
        text = (self.state / 'admission').read_text()
        fields = dict(line.split('=', 1) for line in text.splitlines())
        self.assertEqual(fields['expected_kb'], '137184188')
        self.assertEqual(fields['uid'], str(os.getuid()))
        self.assertEqual(fields['gid'], str(os.getgid()))
        self.assertEqual(fields['queued_ns'], '123')
        self.assertEqual(fields['mode'], 'check')
        self.assertEqual(fields['shape'], 'a1e5c4efd11c041a')
        self.assertEqual(fields['available_kb'], '100000000')
        self.assertEqual(fields['outside_growth_kb'], '1000')
        self.assertIn('key=root-key', fields['running'])
        self.assertIn('expected_kb=137184188\tcurrent_kb=122955644', fields['running'])

    def test_evidence_write_failure_keeps_the_policy_result(self):
        if not self.has_record:
            self.skipTest('target has no admission evidence writer')
        result = subprocess.run([str(self.binary), 'record', str(self.state / 'missing')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), '0')
        self.assertIn('admission evidence: No such file or directory', result.stderr)


if __name__ == '__main__':
    unittest.main()
