#!/usr/bin/env python3
"""Check that the target build which the workflow records is the one that gets retained."""
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent
ROOT = SCRIPTS.parents[1]
WORKFLOW = ROOT / '.github/workflows/bend2-native.yml'


class TargetHandoff(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_directory = pathlib.Path(temporary.name).resolve()
        self.source = self.run_directory / 'source'
        self.evidence = self.run_directory / 'evidence'
        output = self.source / '.scratch/bend2'
        output.mkdir(parents=True)
        self.evidence.mkdir()
        (self.run_directory / 'generated').mkdir()
        self.production = self.source / 'bend2/src/main.bend'
        self.contract = self.source / 'bend2/test/turn.py'
        for tracked in (self.production, self.contract):
            tracked.parent.mkdir(parents=True)
            tracked.write_text('target\n')
        git = ['git', '-c', 'user.name=fixture', '-c', 'user.email=fixture@localhost', '-c', 'commit.gpgsign=false']
        for command in (['init', '-q'], ['add', 'bend2'], ['commit', '-qm', 'target']):
            subprocess.run([*git, *command], cwd=self.source, check=True)
        self.commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=self.source, text=True).strip()
        (output / 'baton2.c').write_text('int main(void){return 0;}\n')
        (output / 'baton2').write_text('built\n')
        (output / 'baton2').chmod(0o755)
        self.archive = self.run_directory / 'compiler.tar.gz'
        self.archive.write_bytes(b'archive')
        (self.run_directory / 'generated/compiler-selection.json').write_text(json.dumps(
            {'compiler_archive_sha256': hashlib.sha256(b'archive').hexdigest()}))
        for stream in ('stdout', 'stderr'):
            (self.evidence / ('target-build.' + stream)).write_text(stream + '\n')
        recorded = re.search(r"record\('target-build', (\[.*?\])\)\n", WORKFLOW.read_text(), re.S)
        self.argv = eval(recorded[1], {'sys': sys, 'str': str, 'candidate': ROOT,
                                       'target': self.source, 'evidence': self.evidence})

    def retain(self, argv, exit_code=0):
        (self.evidence / 'results.json').write_text(json.dumps([
            {'label': 'target-build', 'argv': argv, 'cwd': str(self.source), 'exit_code': exit_code,
             'stdout': 'target-build.stdout', 'stderr': 'target-build.stderr'}]))
        return subprocess.run(
            [sys.executable, str(SCRIPTS / 'package-native-target-handoff.py'),
             '--source', str(self.source), '--run', str(self.run_directory), '--target-commit', self.commit,
             '--run-id', '1', '--run-attempt', '1', '--compiler', str(self.archive),
             '--compiler-archive', str(self.archive), '--cc', shutil.which('git')],
            text=True, capture_output=True)

    def test_the_recorded_build_is_retained_after_the_candidate_tests_ran_in_its_source(self):
        self.contract.write_text('candidate\n')
        result = self.retain(self.argv)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['target_commit'], self.commit)
        self.assertEqual((self.evidence / 'baseline-build/baton2').read_text(), 'built\n')

    def test_a_failed_or_other_build_is_refused(self):
        for argv, exit_code in ((self.argv, 1), (['sh', 'other.sh'], 0)):
            with self.subTest(argv=argv, exit_code=exit_code):
                result = self.retain(argv, exit_code)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.evidence / 'baseline-build').exists())

    def test_a_source_with_changed_production_code_is_refused(self):
        self.production.write_text('changed\n')
        result = self.retain(self.argv)
        self.assertIn('The target source has tracked changes outside its tests', result.stderr)
        self.assertFalse((self.evidence / 'baseline-build').exists())


if __name__ == '__main__':
    unittest.main()
