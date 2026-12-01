"""A retained OMP receive forwards guidance once and keeps memory flat on unrelated wakeups."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import receive

# The attempt that reached 21 GB held this journal when it was measured: one line
# for each of 18,152 forwards of an eight-digit message sequence.
JOURNAL_LINES = 18152
NOTICES = 40
# The release this test replaces retained 3.5 MB per notice at this journal size.
# A notice builds query text and rows on the receive's heap, so the limit allows
# one page per notice and refuses growth with the journal.
GROWTH_PER_NOTICE = 4096


def rss_bytes(pid):
    status = pathlib.Path(f'/proc/{pid}/status').read_text()
    return int(next(line.split()[1] for line in status.splitlines()
                    if line.startswith('VmRSS:'))) * 1024


def bytes_read(pid):
    fields = dict(line.split(': ') for line in
                  pathlib.Path(f'/proc/{pid}/io').read_text().splitlines())
    return int(fields['rchar'])


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Linux process counters')
class NoticeMemory(receive.Receive):
    def start_observer(self):
        self.player(harness='omp')
        self.player(name='other', harness='omp')
        self.prepare_input('assignment', 'parent', kind='task')
        observer = self.spawn(*self.receive_args('parent'))
        control, started = self.accept_child(observer, 'parent')
        self.eventually(lambda: self.coord('player', 'parent')['native'] == started['native'],
                        'The retained startup frame was not observed.')
        return observer, control, pathlib.Path(self.execution('parent')[2])

    def unrelated_commit(self, observer, ident):
        """Commit a message to another session and wait for the receive to read after it."""
        before = bytes_read(observer.pid)
        self.coord('message', ident, 'root', 'other', 'guidance', 'Unrelated commit.', ok=False)
        self.eventually(lambda: bytes_read(observer.pid) != before,
                        f'The commit notice for {ident} did not wake the receive.')

    def test_commit_notices_forward_nothing_and_hold_memory_flat(self):
        observer, control, attempt = self.start_observer()
        self.message('guidance', 'parent', 'Guidance forwarded once.')
        steered = []
        while 'guidance' not in steered:
            self.action(control, read_steer=True)
            steered.append(json.loads(control.readline())['steer_received']['id'])
        self.assertEqual(steered.count('guidance'), 1)
        journal = attempt / 'guidance-forwarded'
        self.eventually(lambda: journal.is_file() and len(journal.read_text().splitlines()) == len(steered),
                        'The forwarded guidance was not journaled.')
        sequence = journal.read_text().splitlines()[-1]
        with journal.open('a') as output:
            output.write((sequence.zfill(8) + '\n') * JOURNAL_LINES)
        journal_bytes = journal.stat().st_size

        # The first wakes populate the heap's free lists. Growth counts from then on.
        for index in range(NOTICES):
            self.unrelated_commit(observer, f'warm-{index}')
        start = rss_bytes(observer.pid)
        for index in range(NOTICES):
            self.unrelated_commit(observer, f'unrelated-{index}')
        growth = rss_bytes(observer.pid) - start
        print(json.dumps({'test': self.id(), 'notices': NOTICES, 'journalBytes': journal_bytes,
                          'rssGrowthBytes': growth, 'rssBytes': start + growth}), flush=True)

        self.assertEqual(journal.stat().st_size, journal_bytes,
                         'A commit notice forwarded a message this attempt already forwarded.')
        self.assertLess(growth, NOTICES * GROWTH_PER_NOTICE,
                        'The receive retained memory across commit notices.')
        self.action(control, body='Finished.')
        self.finish(observer)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([
        NoticeMemory('test_commit_notices_forward_nothing_and_hold_memory_flat'),
    ])


if __name__ == '__main__':
    unittest.main()
