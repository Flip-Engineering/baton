#!/usr/bin/env python3
"""Verify and exercise a native archive using an external controlled OMP fixture.

The caller retains and relocates its owned build clone before this command. This
command verifies the advertised archive digest and manifest, extracts a fresh
prefix, and uses the installed public CLI from a separate working directory.
All output, repository work, command results and process records remain in OUTPUT.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import select
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def archive_digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def record(path, root):
    return {'path': str(path.relative_to(root))}


class Commands:
    def __init__(self, output, cwd, environment, actor):
        self.output, self.cwd, self.environment, self.actor = output, cwd, environment, actor
        self.number = 0
        self.last_record = None
        self.last_record_path = None

    def call(self, name, argv, expected=0, input_data=None, record_environment=False):
        self.number += 1
        prefix = self.output / 'commands' / f'{self.actor}-{os.getpid()}-{self.number}-{name}'
        row = {'argv': list(map(str, argv)), 'cwd': str(self.cwd),
               'expected_exit_code': expected if isinstance(expected, int) else list(expected),
               'started_unix': time.time()}
        if record_environment:
            row['environment'] = dict(sorted(self.environment.items()))
        if input_data is not None:
            prefix.with_suffix('.stdin').write_text(input_data)
            row['stdin'] = record(prefix.with_suffix('.stdin'), self.output)
        with prefix.with_suffix('.stdout').open('wb') as stdout, prefix.with_suffix('.stderr').open('wb') as stderr:
            child = subprocess.Popen(row['argv'], cwd=self.cwd, env=self.environment,
                                     stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                                     stdout=stdout, stderr=stderr)
            if input_data is not None:
                child.communicate(input_data.encode())
            row['pid'], row['exit_code'] = child.pid, child.wait()
        row['ended_unix'] = time.time()
        row.update({stream: record(prefix.with_suffix('.' + stream), self.output)
                    for stream in ('stdout', 'stderr')})
        save(prefix.with_suffix('.json'), row)
        self.last_record, self.last_record_path = row, prefix.with_suffix('.json')
        reported = '\n'.join(prefix.with_suffix(suffix).read_text(errors='replace').strip()
                             for suffix in ('.stderr', '.stdout')).strip()
        require(row['exit_code'] in expected if isinstance(expected, tuple) else row['exit_code'] == expected,
                f'{name} exited {row["exit_code"]}: {reported}\ncomplete streams: {prefix}.stdout and {prefix}.stderr')
        return prefix.with_suffix('.stdout').read_text()


def isolated_claude_usage_report(message):
    return (message['id'].startswith('usage-read:') and message['kind'] == 'report'
            and message['sender'] == message['recipient'] == 'root'
            and message['body'].startswith('usage read unreadable for provider claude,'))


def fixture(kind, config_path, arguments):
    if kind == 'native' and arguments[:1] == ['usage']:
        require(arguments == ['usage', '--json', '--redact', '--no-extensions', '--provider', 'fixture'],
                'Unexpected usage query for the controlled OMP fixture')
        now = int(time.time() * 1000)
        limit = {'id': 'session', 'scope': {}, 'status': 'ok',
                 'window': {'id': '5h', 'resetsAt': now + 18_000_000},
                 'amount': {'unit': 'requests', 'used': 0, 'limit': 10}}
        print(json.dumps({'reports': [{'provider': 'fixture', 'fetchedAt': now, 'limits': [limit]}]}))
        return
    config = json.loads(config_path.read_text())
    output = Path(config['output'])
    commands = Commands(output, Path.cwd(), os.environ.copy(), kind)
    cli = lambda name, *args: json.loads(commands.call(name, [config['exe'], config['db'], *args]))
    if kind == 'parent':
        message = cli('delivered-message', 'delivery', arguments[0])
        if isolated_claude_usage_report(message):
            print(json.dumps({'received': message['id']}))
            return
        if message['kind'] == 'completion-request':
            require(message['id'] == config['completion_request']
                    and message['sender'] == 'worker' and message['recipient'] == 'root'
                    and message['body'] == config['report'], 'Parent received another completion request')
            worker = cli('worker', 'player', 'worker')
            require(worker['parent'] == 'root', 'Completion review lost the recorded parent')
            workspace = Path(worker['workspace'])
            commit = commands.call('review-head', [config['git'], '-C', workspace, 'rev-parse', 'HEAD']).strip()
            work = commands.call('review-work', [config['git'], '-C', workspace, 'show', 'HEAD:native-work.txt'])
            dirty = commands.call('review-status', [config['git'], '-C', workspace, 'status', '--porcelain'])
            require(commit != worker['base'] and work == config['work'] and not dirty,
                    'The completion request does not contain committed fixture work')
            cli('read-completion', 'as', 'root', 'read', message['id'])
            confirmation = cli('confirm-completion', 'message', config['completion_confirmation'], 'root', 'worker',
                'completion-confirmed', message['id'])
            save(output / 'parent-completion-review.json', {
                'pid': os.getpid(), 'message': message, 'workspace': str(workspace),
                'commit': commit, 'work': work, 'confirmation': confirmation,
                'receipt': 'artifact-parent-completion-reviewed',
            })
            print(json.dumps({'received': message['id']}))
            return
        require(message['body'] == config['report'], 'Parent received a different report body')
        cli('read-report', 'as', 'root', 'read', message['id'])
        save(output / 'parent-delivery.json', {'pid': os.getpid(), 'message': message,
                                              'receipt': 'artifact-parent-reviewed'})
        print(json.dumps({'received': message['id']}))
        return

    interrupt = json.loads(sys.stdin.readline())
    require(interrupt.get('type') == 'set_interrupt_mode', f'Unexpected interrupt setup: {interrupt}')
    request = json.loads(sys.stdin.readline())
    selection = 'absent'
    if request.get('type') == 'set_event_filter':
        selection = config.get('event_filter', 'delta')
        if selection == 'delta':
            require(request.get('messageUpdates') == 'delta',
                    'The setup filter request lost the documented delta selection')
            print(json.dumps({'type': 'response', 'id': request.get('id'), 'command': 'set_event_filter',
                              'success': True, 'data': {'events': request.get('events'), 'messageUpdates': 'delta'}}), flush=True)
        else:
            print(json.dumps({'type': 'response', 'id': request.get('id'), 'command': 'set_event_filter',
                              'success': False, 'error': 'Unknown request type set_event_filter'}), flush=True)
        state = json.loads(sys.stdin.readline())
        task = json.loads(sys.stdin.readline())
    else:
        state, task = request, json.loads(sys.stdin.readline())
    require(state.get('type') == 'get_state' and task.get('type') == 'prompt', 'Unexpected native startup requests')
    require(config['task'] in task['message'], 'The native prompt lost the task body')
    parent = commands.call('parent-identity', [config['ps'], '-ww', '-p', str(os.getppid()),
                                              '-o', 'pid=,ppid=,lstart=,command='])
    require(config['exe'] in parent and '--instance-owner' in parent,
            'Native parent did not use the staged shared instance owner')
    save(output / 'native-start.json', {'pid': os.getpid(), 'ppid': os.getppid(),
                                       'cwd': os.getcwd(), 'parent_identity': parent,
                                       'event_filter': selection})
    print(json.dumps({'id': state['id'], 'type': 'response', 'command': 'get_state', 'success': True,
                      'data': {'sessionId': config['native'], 'model': {'provider': 'fixture', 'id': 'artifact'},
                               'thinkingLevel': 'low'}}), flush=True)
    Path('native-work.txt').write_text(config['work'])
    commands.call('git-add', [config['git'], 'add', 'native-work.txt'])
    commands.call('git-commit', [config['git'], 'commit', '-q', '-m', 'Add controlled artifact work'])
    reviewed = cli('request-completion', 'message', config['completion_request'], 'worker', 'root',
        'completion-request', config['report'])
    for expected in ('artifact-task', config['completion_confirmation']):
        frame = json.loads(sys.stdin.readline())
        require(frame.get('type') == 'steer' and frame['id'] in (expected, config['completion_confirmation']),
                f'Unexpected worker input: {frame}')
        print(json.dumps({'type': 'response', 'id': frame['id'], 'command': 'steer', 'success': True}), flush=True)
        if frame['id'] == config['completion_confirmation']:
            require(config['completion_request'] in frame['message'], 'Confirmation lost the request identity')
            break
        require(config['task'] in frame['message'], 'Forwarded assignment lost the task body')
    confirmation = cli('completion-confirmation-delivery', 'delivery', config['completion_confirmation'])
    require(cli('read-check', 'input', reviewed['id'])['handling']['status'] == 'read',
            'The recorded parent has not read the completion request')
    require(confirmation['sender'] == 'root' and confirmation['recipient'] == 'worker'
            and confirmation['kind'] == 'completion-confirmed'
            and confirmation['body'] == config['completion_request'],
            'The worker received another completion confirmation')
    cli('read-confirmation', 'as', 'worker', 'read', confirmation['id'])
    save(output / 'native-completion-confirmation.json', {
        'pid': os.getpid(), 'request': reviewed,
        'confirmation': cli('handled-confirmation', 'delivery', confirmation['id']),
    })
    print(json.dumps({'type': 'agent_end', 'isTerminal': True,
                      'messages': [{'role': 'assistant', 'content': [{'type': 'text', 'text': config['report']}]}]}), flush=True)
    require(sys.stdin.read() == '', 'Native stdin did not close after its terminal event')
    save(output / 'native-complete.json', {'pid': os.getpid(), 'stdin_eof': True})


def extract(archive, manifest_path, destination):
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    require(manifest.get('schema') == 'baton2-native-artifact-v2', 'Unsupported artifact manifest schema')
    name = manifest['archive_root']
    require(PurePosixPath(name).parts == (name,) and name not in ('', '.', '..') and '\\' not in name,
            'Archive root must be one directory name')
    seen, manifest_found = set(), False
    with tarfile.open(archive, 'r:*') as packed:
        for member in packed:
            path = PurePosixPath(member.name)
            require(not path.is_absolute() and '..' not in path.parts and '\\' not in member.name
                    and path.parts and path.parts[0] == name, f'Unsafe archive path: {member.name}')
            require(path not in seen and (member.isdir() or member.isfile()),
                    f'Duplicate or unsupported archive member: {member.name}')
            seen.add(path)
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            relative = str(PurePosixPath(*path.parts[1:]))
            target.parent.mkdir(parents=True, exist_ok=True)
            with packed.extractfile(member) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output)
            target.chmod(member.mode & 0o777)
            if relative == 'manifest.json':
                manifest_found = True
    require(manifest_found, 'Archive does not contain manifest.json')
    prefix = destination / name
    require((prefix / 'manifest.json').read_bytes() == manifest_bytes,
            'Archive manifest differs from supplied manifest')
    binaries = manifest.get('binaries')
    require(isinstance(binaries, list) and len(binaries) == 3,
            'The receiver archive must declare the focused receiver, full router and recovery helper')
    expected = {'focused-facade': ('bin/baton-focused', None),
                'full-cli': ('bin/baton', 'bin/baton2'),
                'recovery-helper': ('bin/baton-recovery', None)}
    seen = set()
    full = None
    for record in binaries:
        role = record.get('role')
        require(role in expected and role not in seen, 'Archive binary role is unknown or repeated')
        seen.add(role)
        path, alias_name = expected[role]
        require(record.get('path') == path, 'Archive binary is installed at an unexpected path')
        installed = prefix / path
        require(installed.is_file() and not installed.is_symlink() and os.access(installed, os.X_OK),
                'Archive ' + role + ' binary is missing or not executable')
        require(archive_digest(installed) == record.get('sha256'),
                'Archive ' + role + ' binary differs from its manifest hash')
        if alias_name:
            require(record.get('alias') == alias_name, record['role'] + ' must declare its ' + alias_name + ' alias')
        aliases = record.get('aliases', [])
        require(aliases == (['bin/baton2', 'bin/baton-full'] if role == 'full-cli' else []),
                record['role'] + ' aliases differ from the package layout')
        for alias_name in aliases:
            alias = prefix / alias_name
            require(alias.is_file() and not alias.is_symlink() and os.access(alias, os.X_OK),
                    'Staged ' + alias_name + ' alias is not an executable regular file')
            require(archive_digest(alias) == archive_digest(installed),
                    'Staged ' + alias_name + ' alias differs from its binary')
        if not alias_name:
            require(record.get('alias') is None, 'Unexpected binary alias in the archive')
        if role == 'full-cli':
            full = record
    require(seen == set(expected), 'Archive is missing a required package role')
    binary = manifest['binary']
    require(binary.get('path') == full['path'] and binary.get('alias') == full['alias']
            and binary.get('sha256') == full['sha256'],
            'Compatibility binary record does not match the public full CLI')
    return prefix, manifest


def wait_exit(pid, expected_path, commands, ps):
    current = commands.call('process-before-exit', [ps, '-ww', '-p', str(pid), '-o', 'pid=,command='], (0, 1))
    if not current:
        return
    require(str(expected_path) in current, f'PID {pid} no longer names the captured process; inspect its identity')
    if hasattr(os, 'pidfd_open'):
        try:
            descriptor = os.pidfd_open(pid)
        except ProcessLookupError:
            return
        try:
            select.select([descriptor], [], [])
        finally:
            os.close(descriptor)
    else:
        queue = select.kqueue()
        try:
            event = select.kevent(pid, filter=select.KQ_FILTER_PROC,
                                  flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT, fflags=select.KQ_NOTE_EXIT)
            try:
                queue.control([event], 0, 0)
            except ProcessLookupError:
                return
            queue.control(None, 1, None)
        finally:
            queue.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--unavailable-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    unavailable = args.unavailable_source.resolve()
    require(not unavailable.exists(), 'Relocate only the owned build clone before running the smoke check')
    require(hasattr(os, 'pidfd_open') or hasattr(select, 'kqueue'), 'Process-exit observation requires Linux or macOS/BSD')
    require(archive_digest(args.archive) == args.sha256.lower(), 'Archive does not match the advertised SHA256')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / 'commands').mkdir()
    result = {'archive': str(args.archive.resolve()), 'archive_sha256': args.sha256.lower(),
              'started_unix': time.time(),
              'unavailable_source': str(unavailable), 'status': 'failed'}
    try:
        prefix, manifest = extract(args.archive, args.manifest, output / 'extracted')
        require(Path(manifest['source']['directory']).resolve() == unavailable,
                'Unavailable source path differs from recorded build source')
        binary = prefix / 'bin/baton'
        working = output / 'separate working directory λ'
        working.mkdir()
        repo, db = working / 'repository', working / 'state.db'
        git, ps = shutil.which('git'), shutil.which('ps')
        require(git and ps, 'Git and ps must be installed')
        fixture_bin = output / 'fixture-bin'
        fixture_bin.mkdir()
        environment = os.environ.copy()
        for key in list(environment):
            if key == 'BEND' or key.startswith('BEND_') or key in ('CC', 'OPENAI_API_KEY', 'CODEX_API_KEY'):
                environment.pop(key)
        environment['CLAUDE_CONFIG_DIR'] = str(output / 'claude-profile')
        environment.update(PATH=os.pathsep.join([str(fixture_bin), str(binary.parent), str(Path(git).parent), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
                           GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        commands = Commands(output, working, environment, 'smoke')
        cli = lambda name, *args: json.loads(commands.call(name, ['baton2', str(db), *args]))
        require('usage:' in commands.call('baton-alias-help', ['baton', 'help']),
                'Installed baton alias did not answer help')
        require('--stdin' in commands.call('baton-task-help', ['baton', 'task', '--help']),
                'Installed task operation did not load its packaged input helper')
        commands.call('usage', ['baton2'], 2)
        commands.call('git-init', [git, 'init', '-q', '-b', 'main', str(repo)])
        for key, value in [('user.name', 'Native artifact fixture'), ('user.email', 'fixture@example.invalid')]:
            commands.call('git-config', [git, '-C', repo, 'config', key, value])
        (repo / 'initial.txt').write_text('base\n')
        commands.call('git-add', [git, '-C', repo, 'add', 'initial.txt'])
        commands.call('git-commit', [git, '-C', repo, 'commit', '-q', '-m', 'Create artifact fixture'])
        base = commands.call('git-base', [git, '-C', repo, 'rev-parse', 'HEAD']).strip()
        helper = output / 'controlled-fixture.py'
        shutil.copyfile(Path(__file__).resolve(), helper)
        config_path = output / 'fixture.json'
        config = {'output': str(output), 'exe': str(binary), 'db': str(db), 'git': git, 'ps': ps,
                  'task': 'Exercise installed retained receive λ\nKeep the complete task body.\n',
                  'report': 'Complete installed native report λ\nFull second line.\n',
                  'work': 'Retained installed Player work λ\n', 'native': 'artifact-native',
                  'event_filter': 'delta', 'completion_request': 'artifact-completion-request',
                  'completion_confirmation': 'artifact-completion-confirmed'}
        save(config_path, config)
        native = output / 'controlled-native'
        native.write_text('#!/bin/sh\nexec ' + shlex.join([sys.executable, str(helper), '--fixture-native', str(config_path)]) + ' "$@"\n')
        native.chmod(0o755)
        (fixture_bin / 'omp').symlink_to(native)
        endpoint = json.dumps([sys.executable, str(helper), '--fixture-parent', str(config_path)])
        cli('attach', 'attach', 'root', 'claude-code', 'artifact-root', endpoint)
        cli('role', 'role', 'root', 'principal-conductor')
        player = cli('recruit', 'recruit', 'worker', 'root', 'omp', 'fixture/artifact', 'low', repo,
                     'artifact-worker', 'worker tree', base)
        workspace = Path(player['workspace'])
        require(workspace.parent == repo and player['base'] == base, 'Recruit returned another workspace or base')
        adapters = prefix / 'libexec/baton2'
        node = shutil.which('node')
        require(node is not None, 'The extracted Conductor control smoke requires Node 22 or later')
        require(all((adapters / (harness + '-' + suffix + '.mjs')).is_file()
                    for harness in ('codex', 'omp', 'mcp') for suffix in ('conductor', 'root')),
                'The archive must contain canonical Conductor adapters and stored-endpoint compatibility entries')
        tools = [
            ('agent-inbox', 'baton2_action', {'action': 'inbox'}),
            ('agent-read', 'baton2_action', {'action': 'read', 'arguments': ['absent-artifact-message']}),
            ('player', 'baton2_player', {'player': 'worker'}),
            ('players', 'baton2_players', {}),
            ('role', 'baton2_role', {'session': 'root'}),
            ('ensemble', 'baton2_ensemble', {'ensemble': 'artifact-ensemble', 'coupling': 'loose'}),
            ('ensemble-member', 'baton2_ensemble_member', {'ensemble': 'artifact-ensemble', 'player': 'worker', 'action': 'add'}),
            ('section', 'baton2_section', {'ensemble': 'artifact-ensemble', 'section': 'git', 'capability': 'repository changes'}),
            ('section-member', 'baton2_section_member', {'ensemble': 'artifact-ensemble', 'section': 'git', 'player': 'worker', 'action': 'add'}),
            ('orchestra', 'baton2_orchestra', {}),
        ]
        requests = [{'jsonrpc': '2.0', 'id': 'initialize', 'method': 'initialize', 'params': {}},
                    {'jsonrpc': '2.0', 'id': 'tools', 'method': 'tools/list'}]
        requests.extend({'jsonrpc': '2.0', 'id': label, 'method': 'tools/call',
                         'params': {'name': tool, 'arguments': args}} for label, tool, args in tools)
        replies = [json.loads(line) for line in commands.call('mcp-conductor-controls',
            [node, adapters / 'mcp-conductor.mjs', db, '--session', 'root'],
            input_data=''.join(json.dumps(request) + '\n' for request in requests)).splitlines()]
        responses = {reply['id']: reply for reply in replies}
        require(set(responses) == {request['id'] for request in requests}, 'MCP control replies lost a request')
        require(all('error' not in reply and not reply['result'].get('isError') for reply in replies),
                'A staged Conductor control refused the declared configuration')
        require(responses['initialize']['result']['serverInfo']['name'] == 'baton-conductor',
                'The staged adapter did not advertise its canonical Conductor identity')
        controls = {label: json.loads(responses[label]['result']['content'][0]['text']) for label, _, _ in tools}
        require(controls['agent-inbox'] == [], 'The new attached root has unexpected input')
        require(len(controls['agent-read']) == 1
                and controls['agent-read'][0]['id'] == 'absent-artifact-message'
                and controls['agent-read'][0]['status'] == 'absent',
                'Packaged contextual read did not retain the missing item outcome')
        require(controls['player']['role'] == 'player' and controls['player']['kind'] == 'player',
                'The staged Player inspection lost its runtime responsibility')
        require({entry['id'] for entry in controls['players']} == {'root', 'worker'}, 'The Player roster lost a Conductor or Player')
        require(controls['role']['role'] == 'principal-conductor', 'The Principal Conductor tier was not recorded')
        section = cli('section-read', 'section', 'artifact-ensemble', 'git')
        require(section == {'ensemble': 'artifact-ensemble', 'id': 'git', 'capability': 'repository changes', 'members': ['worker']},
                'The declared Section lost its capability or membership')
        require(controls['orchestra']['ensembles'][0]['sections'] == [section], 'The Orchestra lost its nested Section')
        save(output / 'conductor-controls.json', {'adapter': record(adapters / 'mcp-conductor.mjs', output),
                                                'responses': responses, 'section': section})
        task = cli('message', 'message', 'artifact-task', 'root', 'worker', 'task', config['task'])
        require(task['recipient'] == 'worker' and task['body'] == config['task'], 'Stored task changed')
        received = cli('receive', 'receive', 'worker', native, '', '', '', working / 'native.jsonl', 'artifact-task')
        require(received['receive'] == 'accepted' and received['session'] == 'worker' and received['attempt']
                and received['state'] == 'exited' and received['pending'] == 0 and not received['error'],
                f'Worker did not complete its receive: {received}')
        parent = json.loads((output / 'parent-delivery.json').read_text())
        report = cli('report-delivery', 'delivery', parent['message']['id'])
        require(report['kind'] == 'report' and report['body'] == config['report'], 'Stored report changed')
        session = cli('player', 'player', 'worker')
        require(session['native'] == config['native'] and session['observedModel'] == 'fixture/artifact',
                'Recorded native identity or observed route differs')
        notices = cli('parent-notices', 'inbox', 'root')
        require(all(isolated_claude_usage_report(item) for item in notices), f'Unexpected unread parent input: {notices}')
        require(cli('player-inbox', 'inbox', 'worker') == [] and cli('parent-inbox', 'inbox', 'root') == [],
                'Task or parent report remains unread')
        require(cli('task-read', 'input', 'artifact-task')['handling']['status'] == 'read',
                'The task read was not retained')
        require(cli('report-read', 'input', report['id'])['handling']['status'] == 'read',
                'The parent report read was not retained')
        requested = cli('completion-request-delivery', 'delivery', config['completion_request'])
        confirmed = cli('completion-confirmation-delivery', 'delivery', config['completion_confirmation'])
        require(requested['sender'] == 'worker' and requested['recipient'] == 'root'
                and requested['kind'] == 'completion-request' and requested['body'] == config['report']
                and cli('request-read', 'input', requested['id'])['handling']['status'] == 'read',
                'The parent completion read was not retained')
        require(confirmed['sender'] == 'root' and confirmed['recipient'] == 'worker'
                and confirmed['kind'] == 'completion-confirmed'
                and confirmed['body'] == requested['id']
                and cli('confirmation-read', 'input', confirmed['id'])['handling']['status'] == 'read',
                'The worker completion read was not retained')
        completion = cli('completion-state', 'session', 'worker')['taskCompletion']
        require(completion == {'assignmentId': 'artifact-task', 'coordinator': 'root',
                               'requestId': requested['id'], 'confirmed': True, 'open': False, 'ended': True},
                'The fixture assignment remains open')
        require((workspace / 'native-work.txt').read_text() == config['work'], 'Native work was not preserved')
        land = cli('land', 'land', 'worker', repo, 'main')
        require(land['status'] == 'landed', 'Public land did not advance the target')
        require(commands.call('landed-head', [git, '-C', repo, 'rev-parse', 'main']).strip() == land['commit'],
                'Target ref differs from the landing result')
        require(commands.call('landed-file', [git, '-C', repo, 'show', 'main:native-work.txt']) == config['work'],
                'Landed tree lost native work')
        cli('status', 'status')
        start = json.loads((output / 'native-start.json').read_text())
        complete = json.loads((output / 'native-complete.json').read_text())
        require(start.get('event_filter') == config.get('event_filter', 'delta'),
                'The controlled fixture negotiated a different event-filter selection')
        review = json.loads((output / 'parent-completion-review.json').read_text())
        handled = json.loads((output / 'native-completion-confirmation.json').read_text())
        message_fields = ('id', 'sender', 'recipient', 'kind', 'body')
        require(handled['pid'] == start['pid']
                and all(handled['confirmation'][key] == confirmed[key] for key in message_fields),
                'The original native did not handle its parent confirmation')
        require(review['message']['id'] == requested['id'] and review['commit'] == land['commit'],
                'The parent reviewed another request or commit')
        require(complete['pid'] == start['pid'] and complete['stdin_eof'], 'Native completion record differs')
        require(parent['message']['body'] == config['report'], 'Parent report body differs')
        for pid, path in [(start['pid'], helper), (parent['pid'], helper), (review['pid'], helper)]:
            wait_exit(pid, path, commands, ps)
        commands.call('instance-shutdown', [binary, '--instance-shutdown', db])
        wait_exit(start['ppid'], binary, commands, ps)
        records = [json.loads(p.read_text()) for p in (output / 'commands').glob('*.json')]
        pids = sorted({r['pid'] for r in records} | {start['pid'], start['ppid'], parent['pid'], review['pid']})
        remaining = commands.call('process-closure', [ps, '-ww', '-p', ','.join(map(str, pids)),
                                                     '-o', 'pid=,ppid=,stat=,lstart=,command='], (0, 1))
        require(not remaining, 'Captured process PIDs remain; inspect the closure command output')
        require(not unavailable.exists(), 'Original build source path became available during the smoke check')
        package_ui = prefix / 'libexec/baton2/ui'
        require((package_ui / 'server.mjs').is_file()
                and (package_ui / 'native-owner-subscription.mjs').is_file(),
                'The extracted artifact must contain the Orchestra server and native owner adapter')
        view_test_name = 'view CLI streams native commits and returns to the original project session'
        view_test_path = Path(__file__).resolve().parent.parent / 'test/ui-orchestra-server.test.mjs'
        require(view_test_path.is_file(), f'Public native view test is missing: {view_test_path}')
        view_binary = prefix / 'bin/baton2'
        view_environment = {
            'PATH': environment['PATH'],
            'BATON2_REQUIRE_NATIVE_VIEW': '1',
            'BATON2_NATIVE_BINARY': str(view_binary),
            'BATON2_PACKAGE_ROOT': str(prefix),
            'GIT_CONFIG_GLOBAL': os.devnull,
            'GIT_CONFIG_NOSYSTEM': '1',
        }
        view_commands = Commands(output, working, view_environment, 'public-native-view')
        node_version = view_commands.call('node-version', [node, '--version'], record_environment=True).strip()
        version = re.match(r'^v([0-9]+)\.', node_version)
        require(version is not None and int(version.group(1)) >= 22,
                f'Public native view requires Node 22 or later; found {node_version!r}')
        view_tap = view_commands.call('committed-message-sse', [
            node, '--test', '--test-reporter=tap',
            f'--test-name-pattern=^{view_test_name}$', str(view_test_path),
        ], record_environment=True)
        passed_target = re.search(rf'^ok [0-9]+ - {re.escape(view_test_name)}$', view_tap, re.MULTILINE)
        require(passed_target is not None,
                'The committed-message public view test did not report an exact TAP pass')
        require(re.search(r'^# pass 1$', view_tap, re.MULTILINE)
                and re.search(r'^# fail 0$', view_tap, re.MULTILINE),
                'The public view TAP result must contain exactly one pass and zero failures')
        view_source = {'path': str(view_test_path)}
        public_view = {
            'status': 'passed', 'test_name': view_test_name, 'pass_count': 1,
            'node_version': node_version, 'test_source': view_source,
            'package_binary': record(view_binary, output), 'package_root': str(prefix),
            'command_record': record(view_commands.last_record_path, output),
        }
        result.update(status='passed', source=manifest['source'],
                      extracted_prefix=str(prefix), runtime_cwd=str(working), runtime_PATH=environment['PATH'],
                      BEND_present='BEND' in environment, native_self_reexec_verified=True,
                      native_id=session['native'], observed_model=session['observedModel'],
                      full_task_and_report_equal=True, both_inboxes_empty=True, git_landing=land,
                      recorded_pids=pids, matching_pids=[], direct_subprocesses_waited=True,
                      native_wait_statuses=None,
                      fixture_python={'path':sys.executable},
                      public_native_view=public_view, public_native_view_passed=True,
                      scope='Extracted native artifact on this host with system libraries, Git and an external controlled Python fixture. Public land is exercised; no selected landing checks or real provider is run.')
    except Exception as error:
        result['error'] = repr(error)
        raise
    finally:
        result['ended_unix'] = time.time()
        save(output / 'summary.json', result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('--fixture-native', '--fixture-parent'):
        fixture(sys.argv[1].removeprefix('--fixture-'), Path(sys.argv[2]), sys.argv[3:])
    else:
        main()
