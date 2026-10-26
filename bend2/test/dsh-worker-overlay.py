"""Load the literal-source worker overlay with the installed DSH schema.

Discover the pinned DSH package through Node resolution or DSH_CLI / dsh on
PATH. BATON_DSH_MODULES and NODE can select an explicit installation.
The native generator and custody require dsh-worker-native.
"""
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
NODE = os.environ.get('NODE', 'node')

DEPENDENCIES = r'''import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
const require = createRequire(process.argv[2]);
const manifest = require.resolve('@deepseek-ai/dsh/package.json');
const pkg = JSON.parse(readFileSync(manifest, 'utf8'));
if (pkg.version !== '0.2.1-rc.2') throw new Error(`Expected @deepseek-ai/dsh@0.2.1-rc.2; found ${pkg.version}`);
const installed = createRequire(manifest);
console.log(JSON.stringify({node: process.version, manifest, version: pkg.version,
  packages: Object.fromEntries(['cordis', 'dsh-app-boot', 'cordis-plugin-loader'].map(
    name => [name, installed.resolve('@deepseek-ai/' + name)]))}));
'''

PIPELINE = r'''import assert from 'node:assert/strict';
import { Context } from CORDIS;
import { loadOverlayPatches } from BOOT;
import { interpolate } from LOADER;
const root = new Context();
try {
  const patches = loadOverlayPatches('worker-overlay-fixture', process.env.OVERLAY);
  const row = patches.flatMap(p => p.insert ?? []).find(p => p.id === 'baton-worker');
  assert.ok(row);
  assert.equal(interpolate(root, row.disabled), false);
  const config = interpolate(root, row.config);
  assert.equal(config.serverName, 'baton-worker');
  assert.equal(config.transport, 'stdio');
  assert.deepEqual(config.args, [process.env.BATON_DSH_WORKER_BRIDGE]);
  assert.deepEqual(Object.keys(config.env).sort(),
    Object.keys(process.env).filter(key => /^GIT_CONFIG_KEY_[0-9]+$/.test(key)).sort());
  delete process.env.BATON_DSH_WORKER_BRIDGE;
  assert.equal(interpolate(root, row.disabled), true);
  console.log(JSON.stringify({serverName: config.serverName, forwardedNames: Object.keys(config.env)}));
} finally { await root.fiber.dispose(); }
'''


class WorkerOverlay(unittest.TestCase):
    def test_source_overlay_loads_and_uses_recorded_worker_environment(self):
        retained = pathlib.Path(os.environ.get('BATON_WORKER_EVIDENCE', ROOT / '.scratch/dsh-worker-overlay'))
        retained.mkdir(parents=True, exist_ok=True)
        directory = pathlib.Path(tempfile.mkdtemp(dir=retained))
        modules = os.environ.get('BATON_DSH_MODULES')
        cli = os.environ.get('DSH_CLI') or shutil.which('dsh')
        anchor = (pathlib.Path(modules) / 'package.json' if modules else
                  pathlib.Path(cli) if cli else ROOT / 'package.json').resolve()
        resolver = directory / 'dependencies.mjs'
        resolver.write_text(DEPENDENCIES)
        argv = [NODE, str(resolver), str(anchor)]
        child = subprocess.Popen(argv, cwd=ROOT, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = child.communicate()
        result = {'argv': argv, 'cwd': str(ROOT), 'pid': child.pid,
                  'exit_code': child.returncode, 'stdout': stdout, 'stderr': stderr}
        (directory / 'dependencies.json').write_text(json.dumps(result, indent=2) + '\n')
        self.assertEqual(child.returncode, 0,
                         'Install @deepseek-ai/dsh@0.2.1-rc.2 as described in '
                         'docs/bend2/harness-setup.md and expose dsh on PATH, or use '
                         'Node package resolution (including NODE_PATH). ' + str(result))
        packages = json.loads(stdout)['packages']
        source = (ROOT / 'bend2/src/harness/dsh-player.bend').read_text()
        start = source.index('def tool_patch() -> String:')
        prefix = r'Tx.join("\n",'
        start = source.index(prefix, start) + len(prefix)
        lines, _ = json.JSONDecoder().raw_decode(source[start:].lstrip())
        self.assertIsInstance(lines, list)
        self.assertTrue(all(isinstance(line, str) for line in lines))
        overlay = directory / 'tools.patch.yml'
        overlay.write_text('\n'.join(lines))
        pipeline = PIPELINE
        for label, package in [('CORDIS', 'cordis'), ('BOOT', 'dsh-app-boot'),
                               ('LOADER', 'cordis-plugin-loader')]:
            pipeline = pipeline.replace('from ' + label + ';', 'from ' + json.dumps(
                pathlib.Path(packages[package]).as_uri()) + ';')
        script = directory / 'overlay.mjs'
        script.write_text(pipeline)
        env = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL') if key in os.environ}
        env.update(HOME=str(directory), OVERLAY=str(overlay),
                   BATON_DSH_WORKER_BRIDGE=str(directory / 'worker.mjs'), GIT_CONFIG_COUNT='8',
                   FIXTURE_PROVIDER_SECRET='synthetic-value-excluded-from-config')
        for index in range(8):
            env[f'GIT_CONFIG_KEY_{index}'] = 'core.quotePath'
            env[f'GIT_CONFIG_VALUE_{index}'] = 'false'
        argv = [NODE, str(script)]
        child = subprocess.Popen(argv, cwd=directory, env=env, text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = child.communicate()
        result = {'argv': argv, 'cwd': str(directory), 'pid': child.pid,
                  'exit_code': child.returncode, 'stdout': stdout, 'stderr': stderr}
        (directory / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        self.assertEqual(child.returncode, 0, result)


if __name__ == '__main__':
    unittest.main()
