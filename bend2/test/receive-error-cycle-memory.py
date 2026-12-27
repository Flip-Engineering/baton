"""A retained OMP receive whose native repeats turns that end in a provider error keeps one run's error
identities, and its memory does not grow with the number of cycles beyond a constant part per cycle."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import receive

# The observer that reached 38 GB had read 4,078 of these cycles (#1662). Each cycle has the frames that
# the observer keeps something of when a blocked stop continues into a refused request.
WARM = 50
CYCLES = 120
# One response identity with its quotes and comma is 58 bytes. A checkpoint that keeps the identities of
# earlier runs grows by that much per cycle.
CHECKPOINT_GROWTH = 58
# Resident memory retained per cycle with one run's identities, measured on Linux x86-64 on 5 December
# (#1662). With the identities of every run kept, it rises with the number of cycles already read.
RETAINED = 90_000
ERROR = ('Error Code credit_balance_exhausted: You have no credits remaining. '
         'Add credits to continue using the API.')


def rss_bytes(pid):
    status = pathlib.Path(f'/proc/{pid}/status').read_text()
    return int(next(line.split()[1] for line in status.splitlines()
                    if line.startswith('VmRSS:'))) * 1024


def bytes_read(pid):
    fields = dict(line.split(': ') for line in
                  pathlib.Path(f'/proc/{pid}/io').read_text().splitlines())
    return int(fields['rchar'])


def response(index):
    return 'resp_' + format(index, '050d')


def cycle(index):
    stamp = 1796502338223 + index * 1000
    continuation = {'role': 'custom', 'customType': 'session-stop-continuation',
                    'content': 'Complete the assignment first.', 'display': False,
                    'attribution': 'agent', 'timestamp': stamp}
    usage = {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0, 'totalTokens': 0,
             'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0, 'total': 0}}
    assistant = {'role': 'assistant', 'content': [], 'api': 'openai-responses', 'provider': 'openai',
                 'model': 'fixture', 'usage': usage, 'stopReason': 'error', 'timestamp': stamp + 51,
                 'responseId': response(index), 'errorId': index, 'errorMessage': ERROR,
                 'duration': 1054.02}
    frames = [
        {'type': 'agent_start'},
        {'type': 'message_end', 'message': continuation, 'messageId': f'msg-{2 * index}'},
        {'type': 'message_end', 'message': {**assistant, 'completedAt': stamp + 1108},
         'messageId': f'msg-{2 * index + 1}'},
        {'type': 'turn_end', 'message': assistant, 'toolResults': []},
        {'type': 'agent_end', 'messages': [continuation, assistant], 'isTerminal': False, 'yielded': False},
    ]
    return ''.join(json.dumps(frame) + '\n' for frame in frames)


@unittest.skipUnless(sys.platform.startswith('linux'), 'requires Linux process counters')
class ErrorCycleMemory(receive.Receive):
    def start_observer(self):
        self.player(harness='omp')
        self.prepare_input('assignment', 'parent', kind='task')
        observer = self.spawn(*self.receive_args('parent'))
        control, started = self.accept_child(observer, 'parent')
        self.eventually(lambda: self.coord('player', 'parent')['native'] == started['native'],
                        'The retained startup frame was not observed.')
        return observer, control, pathlib.Path(self.execution('parent')[2])

    def write_cycles(self, control, attempt, first, count):
        """Write the cycles and wait until the checkpoint holds the last one's error identity."""
        for index in range(first, first + count):
            self.action(control, stdout_fragment=cycle(index))
            self.assertIn('fragment_written', json.loads(control.readline()))
        last = response(first + count - 1).encode()
        checkpoint = attempt / 'checkpoint'
        self.eventually(lambda: checkpoint.is_file() and last in checkpoint.read_bytes(),
                        f'The observer did not checkpoint cycle {first + count - 1}.')

    def test_error_cycles_keep_one_run(self):
        observer, control, attempt = self.start_observer()
        # The first cycles populate the heap's free lists. Growth counts from then on.
        self.write_cycles(control, attempt, 0, WARM)
        samples = [(WARM, rss_bytes(observer.pid), bytes_read(observer.pid),
                    (attempt / 'checkpoint').stat().st_size)]
        for part in range(4):
            self.write_cycles(control, attempt, WARM + part * CYCLES // 4, CYCLES // 4)
            samples.append((WARM + (part + 1) * CYCLES // 4, rss_bytes(observer.pid),
                            bytes_read(observer.pid), (attempt / 'checkpoint').stat().st_size))
        growth = samples[-1][1] - samples[0][1]
        print(json.dumps({'test': self.id(), 'cycles': CYCLES, 'rssGrowthBytes': growth,
                          'rssGrowthPerCycle': growth // CYCLES,
                          'samples': [dict(zip(('cycles', 'rss', 'rchar', 'checkpoint'), sample))
                                      for sample in samples]}), flush=True)
        self.assertLess(samples[-1][3] - samples[0][3], CHECKPOINT_GROWTH,
                        'The checkpoint kept the error identities of earlier runs.')
        self.assertLess(growth, CYCLES * RETAINED,
                        'The observer retains more memory per cycle than one run needs.')
        self.action(control, body='Finished.')
        self.finish(observer)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite([
        ErrorCycleMemory('test_error_cycles_keep_one_run'),
    ])


if __name__ == '__main__':
    unittest.main()
