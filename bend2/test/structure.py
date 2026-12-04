"""Exercise the structure read (co-change matrix, partition cost, overlap) through the Baton CLI."""
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
EXE = Path(os.environ.get('BATON2_EXE', ROOT / '.scratch/bend2/baton2')).absolute()
GIT_ENV = {'GIT_AUTHOR_NAME': 'structure test', 'GIT_AUTHOR_EMAIL': 'structure-test',
           'GIT_COMMITTER_NAME': 'structure test', 'GIT_COMMITTER_EMAIL': 'structure-test',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}

A1, A2, A3 = 'alpha/a1', 'alpha/a2', 'alpha/a3'
B1, B2, B3 = 'beta/b1', 'beta/b2', 'beta/naïve b3.md'
C = 'c.txt'
GONE = 'gone/old.txt'

# The history of the constructed repository, oldest first. GONE is deleted at
# the end, so it is not in HEAD's tree and is never counted.
HISTORY = [
    ['README.md'],
    [A2, A3],
    [A2, A3],
    [A1, A2, GONE],
    [A1, A2, A3],
    [B1, B2, B3],
    [B1, B2, B3],
    [A3, B1],
    [C],
    [A1, A2, A3, B1, B2, C],
]
SIDE = [B2, B3]
MAIN_AFTER = ['README.md']


def counted(history):
    tree = {A1, A2, A3, B1, B2, B3, C, 'README.md'}
    return [sorted(set(files) & tree) for files in history]


def expected_pairs(history):
    pairs = {}
    for files in counted(history):
        n = len(files)
        for a, b in itertools.combinations(files, 2):
            commits, weight = pairs.get((a, b), (0, 0.0))
            pairs[(a, b)] = (commits + 1, weight + 2.0 / (n * (n - 1)))
    return pairs


def modularity(pairs, clusters):
    total = sum(w for _, w in pairs.values())
    degree = {}
    for (a, b), (_, w) in pairs.items():
        degree[a] = degree.get(a, 0.0) + w
        degree[b] = degree.get(b, 0.0) + w
    q = 0.0
    for members in clusters:
        inside = sum(w for (a, b), (_, w) in pairs.items() if a in members and b in members)
        ends = sum(degree.get(f, 0.0) for f in members)
        q += inside / total - (ends / (2 * total)) ** 2
    return q


class Structure(unittest.TestCase):
    def setUp(self):
        work = ROOT / '.scratch/bend2'
        work.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=work, prefix='structure-')
        self.addCleanup(temp.cleanup)
        self.dir = Path(os.path.realpath(temp.name))
        self.db = self.dir / 'state.db'
        self.repo = self.dir / 'repo'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('BATON')}
        self.env.update(BATON_DATABASE=str(self.db), BATON_SESSION='lead')
        self.addCleanup(self.shutdown)
        for actor in ('operator', 'lead'):
            self.call('attach', actor, 'claude-code', '', '')
        self.call('role', 'operator', 'operator')
        self.call('role', 'lead', 'principal-conductor')
        self.build_repository()
        self.sql('UPDATE sessions SET workspace=? WHERE id=?', (str(self.repo), 'lead'))

    def git(self, *args, cwd=None):
        result = subprocess.run(['git', *map(str, args)], cwd=cwd or self.repo,
                                env={**os.environ, **GIT_ENV}, text=True, capture_output=True)
        return result

    def git_ok(self, *args, cwd=None):
        result = self.git(*args, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def commit(self, files, label, cwd=None):
        cwd = cwd or self.repo
        for name in files:
            path = Path(cwd) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'a', encoding='utf-8') as handle:
                handle.write(label + '\n')
        self.git_ok('add', '--', *files, cwd=cwd)
        self.git_ok('commit', '-q', '-m', label, cwd=cwd)
        return self.git_ok('rev-parse', 'HEAD', cwd=cwd)

    def build_repository(self):
        self.repo.mkdir()
        self.git_ok('init', '-q', '-b', 'main')
        self.hashes = [self.commit(files, 'c%d' % i) for i, files in enumerate(HISTORY)]
        self.git_ok('rm', '-q', GONE)
        self.git_ok('commit', '-q', '-m', 'remove')
        self.git_ok('checkout', '-q', '-b', 'side')
        self.commit(SIDE, 'side')
        self.git_ok('checkout', '-q', 'main')
        self.commit(MAIN_AFTER, 'main after')
        self.git_ok('merge', '-q', '--no-ff', '-m', 'merge side', 'side')

    def run_coord(self, *args, **kwargs):
        return subprocess.run([str(EXE), *map(str, args)], env=self.env,
                              text=True, capture_output=True, **kwargs)

    def call(self, *args, **kwargs):
        result = self.run_coord(self.db, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def owners(self):
        suffix = ' --instance-owner ' + str(self.db)
        listed = subprocess.run(['ps', '-axo', 'pid=,stat=,args='], capture_output=True, text=True).stdout
        return {fields[0] for fields in (line.split(None, 2) for line in listed.splitlines())
                if len(fields) == 3 and not fields[1].startswith('Z') and fields[2].endswith(suffix)}

    def shutdown(self):
        # The owner writes the database while it exits, and --instance-shutdown
        # can answer before that exit, so the directory is removed only after
        # the owner processes seen before the shutdown are gone.
        if self.db.exists():
            owners = self.owners()
            for flag in ('--instance-shutdown', '--instance-wait'):
                self.run_coord(flag, self.db)
            while owners & self.owners():
                time.sleep(0.05)

    def sql(self, statement, params=()):
        with sqlite3.connect(self.db) as db:
            return db.execute(statement, params).fetchall()

    def structure(self, *args):
        return self.call('as', 'lead', 'structure', *args)

    def test_pairs_count_commits_and_weight_each_commit_one_unit(self):
        view = self.structure('cochange')
        history = HISTORY + [SIDE, MAIN_AFTER]
        pairs = expected_pairs(history)
        got = {(row['a'], row['b']): (row['commits'], row['weight']) for row in view['pairs']}
        self.assertEqual(set(got), set(pairs))
        for key, (commits, weight) in pairs.items():
            self.assertEqual(got[key][0], commits, key)
            self.assertAlmostEqual(got[key][1], weight, places=5, msg=key)
        # A merge commit is not read: the side branch's commit counts once.
        self.assertEqual(got[(B2, B3)][0], 3)
        # A path that is not in HEAD's tree is not counted.
        self.assertFalse(any(GONE in key for key in got))
        paired = sum(1 for files in counted(history) if len(files) > 1)
        # The root commit (HISTORY[0]) has no parent and is not read; the
        # commit that removes GONE is read and changes no counted file.
        self.assertEqual(view['commits'], len(history))
        self.assertEqual(view['pairedCommits'], paired)
        self.assertAlmostEqual(view['totalWeight'], paired, places=5)
        self.assertAlmostEqual(sum(row['weight'] for row in view['pairs']), paired, places=4)
        files = {row['path']: row['commits'] for row in view['files']}
        self.assertEqual(files[A1], sum(A1 in f for f in counted(history)))
        self.assertEqual(files[B3], sum(B3 in f for f in counted(history)))
        self.assertEqual(files['README.md'], 1)
        self.assertEqual(view['repository'], str(self.repo))
        self.assertIsNone(view['since'])

    def test_clusters_maximize_modularity_greedily(self):
        view = self.structure('cochange')
        pairs = expected_pairs(HISTORY + [SIDE, MAIN_AFTER])
        clusters = [set(row['files']) for row in view['clusters']]
        self.assertEqual(sorted(map(sorted, clusters)),
                         sorted([sorted([A1, A2, A3, C]), sorted([B1, B2, B3])]))
        self.assertEqual([row['cluster'] for row in view['clusters']], [1, 2])
        self.assertEqual(clusters[0], {A1, A2, A3, C})
        q = modularity(pairs, clusters)
        self.assertAlmostEqual(view['modularity'], q, places=5)
        # The agglomeration stopped where no merge of two clusters raises modularity.
        for i, j in itertools.combinations(range(len(clusters)), 2):
            merged = [c for k, c in enumerate(clusters) if k not in (i, j)] + [clusters[i] | clusters[j]]
            self.assertLessEqual(modularity(pairs, merged), q + 1e-9)
        for row in view['clusters']:
            members = set(row['files'])
            inside = sum(w for (a, b), (_, w) in pairs.items() if a in members and b in members)
            self.assertAlmostEqual(row['weight'], inside, places=5)

    def test_since_reads_only_later_commits(self):
        since = self.hashes[6]
        view = self.structure('cochange', '--since', since)
        later = HISTORY[7:] + [SIDE, MAIN_AFTER]
        pairs = expected_pairs(later)
        got = {(row['a'], row['b']): row['commits'] for row in view['pairs']}
        self.assertEqual(got, {key: commits for key, (commits, _) in pairs.items()})
        self.assertEqual(view['since'], since)
        self.assertEqual(view['commits'], len(later) + 1)

    def test_partition_weighs_inside_crossing_and_unowned(self):
        view = self.structure('partition', 'A=alpha/', 'B=beta/b1,beta/b2')
        pairs = expected_pairs(HISTORY + [SIDE, MAIN_AFTER])
        owner = {A1: 'A', A2: 'A', A3: 'A', B1: 'B', B2: 'B'}
        inside = {'A': 0.0, 'B': 0.0}
        crossing = 0.0
        unowned_weight = 0.0
        for (a, b), (_, w) in pairs.items():
            if a not in owner or b not in owner:
                unowned_weight += w
            elif owner[a] == owner[b]:
                inside[owner[a]] += w
            else:
                crossing += w
        rows = {row['name']: row for row in view['assignments']}
        self.assertEqual([row['name'] for row in view['assignments']], ['A', 'B'])
        self.assertEqual(rows['A']['paths'], ['alpha/'])
        self.assertEqual(rows['B']['paths'], ['beta/b1', 'beta/b2'])
        self.assertEqual((rows['A']['files'], rows['B']['files']), (3, 2))
        self.assertAlmostEqual(rows['A']['weight'], inside['A'], places=5)
        self.assertAlmostEqual(rows['B']['weight'], inside['B'], places=5)
        cross, = view['crossing']
        self.assertEqual((cross['a'], cross['b']), ('A', 'B'))
        self.assertAlmostEqual(cross['weight'], crossing, places=5)
        both = [f for f in counted(HISTORY + [SIDE, MAIN_AFTER])
                if {owner.get(x) for x in f} >= {'A', 'B'}]
        self.assertEqual(cross['commits'], len(both))
        self.assertAlmostEqual(view['crossingWeight'], crossing, places=5)
        self.assertAlmostEqual(view['insideWeight'], inside['A'] + inside['B'], places=5)
        self.assertAlmostEqual(view['crossingShare'], crossing / (crossing + inside['A'] + inside['B']), places=5)
        self.assertAlmostEqual(view['unownedWeight'], unowned_weight, places=5)
        self.assertEqual(view['unowned'], sorted(['README.md', B3, C]))

    def test_the_longest_prefix_owns_a_file_and_names_combine(self):
        view = self.structure('partition', 'A=alpha/', 'X=alpha/a3', 'A=c.txt')
        rows = {row['name']: row for row in view['assignments']}
        self.assertEqual([row['name'] for row in view['assignments']], ['A', 'X'])
        self.assertEqual(rows['A']['paths'], ['alpha/', 'c.txt'])
        self.assertEqual((rows['A']['files'], rows['X']['files']), (3, 1))

    def test_partition_by_clusters_has_the_same_form(self):
        cochange = self.structure('cochange')
        view = self.structure('partition', '--clusters')
        names = ['cluster-%d' % row['cluster'] for row in cochange['clusters']]
        self.assertEqual([row['name'] for row in view['assignments']], names)
        for row, cluster in zip(view['assignments'], cochange['clusters']):
            self.assertEqual(row['paths'], cluster['files'])
            self.assertEqual(row['files'], len(cluster['files']))
            self.assertAlmostEqual(row['weight'], cluster['weight'], places=5)
        self.assertAlmostEqual(view['insideWeight'] + view['crossingWeight'], cochange['totalWeight'], places=4)
        self.assertAlmostEqual(view['unownedWeight'], 0.0, places=6)
        self.assertEqual(view['unowned'], ['README.md'])

    def test_a_shallow_clone_reads_only_commits_with_a_parent(self):
        # The clone holds the side branch to depth 3: the side commit, the
        # commit that removes GONE, and HISTORY[9] as the boundary commit,
        # whose parent Git hides. Git lists the boundary commit with every file
        # of its tree, so the read leaves it out like a root commit.
        clone = self.dir / 'shallow'
        result = subprocess.run(['git', 'clone', '-q', '--depth', '3', '--branch', 'side',
                                 'file://' + str(self.repo), str(clone)],
                                env={**os.environ, **GIT_ENV}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.git_ok('rev-parse', '--is-shallow-repository', cwd=clone), 'true')
        self.sql('UPDATE sessions SET workspace=? WHERE id=?', (str(clone), 'lead'))
        view = self.structure('cochange')
        self.assertEqual(view['commits'], 2)
        self.assertEqual(view['pairedCommits'], 1)
        self.assertAlmostEqual(view['totalWeight'], 1.0, places=6)
        self.assertEqual([(row['a'], row['b'], row['commits']) for row in view['pairs']], [(B2, B3, 1)])
        self.assertAlmostEqual(view['pairs'][0]['weight'], 1.0, places=6)
        self.assertEqual({row['path']: row['commits'] for row in view['files']}, {B2: 1, B3: 1})
        self.assertEqual([row['files'] for row in view['clusters']], [sorted([B2, B3])])

    def test_malformed_partitions_are_refused(self):
        for args in (['partition'], ['partition', 'A'], ['partition', '=alpha/'], ['partition', 'A=,'],
                     ['partition', '--clusters', 'A=alpha/'], ['cochange', 'extra'], ['unknown'], []):
            result = self.run_coord(self.db, 'as', 'lead', 'structure', *args)
            self.assertEqual(result.returncode, 2, (args, result.stdout, result.stderr))

    def test_an_unknown_revision_is_refused(self):
        result = self.run_coord(self.db, 'as', 'lead', 'structure', 'cochange', '--since', 'no-such-revision')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def player(self, session, workspace='', branch='', base=''):
        self.call('attach', session, 'claude-code', '', '')
        self.sql('UPDATE sessions SET parent=?, workspace=?, branch=?, base=? WHERE id=?',
                 ('lead', str(workspace), branch, base, session))

    def worktree(self, path, *options, start=None):
        self.git_ok('worktree', 'add', '-q', *options, str(path), *([start] if start else []))
        return Path(path)

    def test_overlap_reads_changed_paths_shared_paths_and_landing_conflicts(self):
        base = self.git_ok('rev-parse', 'HEAD')
        w1 = self.worktree(self.dir / 'w1', '-b', 'player-1')
        self.commit([A1, A2], 'player one', cwd=w1)
        w2 = self.worktree(self.dir / 'w2', '-b', 'player-2')
        self.commit([A2, B1], 'player two', cwd=w2)
        w4 = self.worktree(self.dir / 'w4', '-b', 'player-4')
        self.commit([C], 'player four', cwd=w4)
        self.git_ok('worktree', 'remove', str(w4))
        self.player('p1', w1, 'player-1', base)
        self.player('p2', w2, 'player-2', base)
        self.player('p3')
        self.player('p4', w4, 'player-4', base)

        scratch = self.repo / '.scratch'
        conflicted = self.worktree(scratch / 'bend2-land-p1-0123456789ABCDEF', '--detach', start='player-1')
        merged = self.git('merge', '--squash', 'player-2', cwd=conflicted)
        self.assertNotEqual(merged.returncode, 0)
        target = self.worktree(scratch / 'bend2-land-p1-0123456789ABCDEF-target', '--detach', start='player-2')
        other = self.worktree(scratch / 'bend2-land-p1-x-0123456789ABCDEF', '--detach', start='player-1')
        self.assertNotEqual(self.git('merge', '--squash', 'player-2', cwd=other).returncode, 0)
        self.assertTrue(target.exists())

        view = self.structure('overlap')
        players = {row['id']: row for row in view['players']}
        self.assertEqual(sorted(players), ['p1', 'p2', 'p3', 'p4'])
        self.assertEqual(players['p1']['paths'], [A1, A2])
        self.assertEqual(players['p2']['paths'], [A2, B1])
        self.assertEqual(players['p4']['paths'], [C])
        self.assertEqual((players['p1']['base'], players['p1']['branch']), (base, 'player-1'))
        self.assertIsNone(players['p1']['cause'])
        self.assertIsNone(players['p3']['paths'])
        self.assertEqual(players['p3']['cause'], 'no recorded branch and base')
        self.assertEqual(view['shared'], [{'path': A2, 'players': ['p1', 'p2']}])
        self.assertEqual(view['conflicts'], [{'player': 'p1', 'worktree': str(conflicted), 'paths': [A2]}])

    def test_overlap_without_players_is_empty(self):
        view = self.structure('overlap')
        self.assertEqual(view, {'players': [], 'shared': [], 'conflicts': []})

    def test_the_contextual_input_form_reads_the_same_matrix(self):
        direct = self.structure('cochange')
        contextual = self.call('agent-contextual-input', 'lead', input=json.dumps(['structure', 'cochange']))
        self.assertEqual(contextual, direct)

    def test_the_read_changes_no_record_and_leaves_no_file(self):
        before = self.sql('SELECT count(*), max(change_id) FROM native_changes')
        self.structure('cochange')
        self.structure('partition', '--clusters')
        self.structure('overlap')
        self.assertEqual(self.sql('SELECT count(*), max(change_id) FROM native_changes'), before)
        self.assertEqual([name for name in os.listdir(self.dir) if '.structure-' in name], [])


if __name__ == '__main__':
    unittest.main()
