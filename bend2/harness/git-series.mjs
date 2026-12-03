#!/usr/bin/env node
// Series-scoped Git environment and GitHub App HTTPS credential helper.
import { constants as cryptoConstants, sign } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { accessSync, constants, lstatSync, readFileSync, realpathSync, statSync } from 'node:fs';
import https from 'node:https';
import { homedir } from 'node:os';
import { delimiter, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const REPOSITORY_PATTERN = /^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/;
export const PERMISSIONS = { contents: 'write', pull_requests: 'write', metadata: 'read' };
export const WORKFLOW_PERMISSIONS = { ...PERMISSIONS, workflows: 'write' };
// One gh command needs the permissions its own operation uses. A read needs
// repository read access: metadata read plus issues or pull-requests read
// access (a write grant includes read access). Each write needs the write
// permission of the resource it changes. The token still carries the
// installation's full grant, so GitHub decides resource-specific access on
// private repositories with everything the installation holds.
export const GH_READ_PERMISSIONS = { metadata: 'read' };
export const GH_READ_ACCESS = [['issues', 'read'], ['pull_requests', 'read']];
export const GH_ISSUE_WRITE_PERMISSIONS = { metadata: 'read', issues: 'write' };
export const GH_PULL_REQUEST_WRITE_PERMISSIONS = { metadata: 'read', pull_requests: 'write' };
export const GH_ACTIONS_WRITE_PERMISSIONS = { metadata: 'read', actions: 'write' };
export const GH_CONTENTS_WRITE_PERMISSIONS = { metadata: 'read', contents: 'write' };
export const GH_CHECKS_WRITE_PERMISSIONS = { metadata: 'read', checks: 'write' };
export const GH_STATUSES_WRITE_PERMISSIONS = { metadata: 'read', statuses: 'write' };
export const GH_COMMENT_ACCESS = [['issues', 'write'], ['pull_requests', 'write']];
export const API_ROOT = 'https://api.github.com';
export const SERIES = ['gpt', 'muse', 'deepseek', 'claude', 'glm', 'kimi'];
export const SERIES_LABELS = { gpt: 'GPT', muse: 'Muse', deepseek: 'DeepSeek',
  claude: 'Claude', glm: 'GLM', kimi: 'Kimi' };
const GH_BIN = fileURLToPath(new URL('./git-series-bin/', import.meta.url));

export class Refusal extends Error {}
// GitHub answered 404 for the requested resource.
export class Missing extends Refusal {}
// A repository lookup supplied GitHub's numeric canonical resource path.
export class Moved extends Refusal {
  constructor(api_path) {
    super('GitHub authentication responses must not redirect.');
    this.api_path = api_path;
  }
}

function require(condition, message) {
  if (!condition) throw new Refusal(message);
}

export function repository_path(value) {
  require(typeof value === 'string' && REPOSITORY_PATTERN.test(value) && !value.endsWith('.git'),
    'The repository must be an owner/name GitHub repository.');
  return value;
}

export function same_repository(left, right) {
  return left.toLowerCase() === right.toLowerCase();
}

function object(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function profile_permissions(profile = 'git', repository = null) {
  require(['git', 'workflow-write'].includes(profile), 'Select the git or workflow-write permission profile.');
  if (profile === 'workflow-write') {
    require(repository !== null, 'The workflow-write profile requires --repository OWNER/NAME.');
    repository_path(repository);
    return WORKFLOW_PERMISSIONS;
  }
  return PERMISSIONS;
}

function minimum_permissions(granted, source, permissions = PERMISSIONS) {
  for (const [permission, level] of Object.entries(permissions)) {
    require(object(granted) && Object.hasOwn(granted, permission)
      && (granted[permission] === level || (level === 'read' && granted[permission] === 'write')),
    `${source} requires ${permission}:${level} permission.`);
  }
}

function any_permission(granted, source, alternatives) {
  require(object(granted) && alternatives.some(([permission, level]) =>
    granted[permission] === level || (level === 'read' && granted[permission] === 'write')),
  `${source} requires ${alternatives.map(([permission, level]) => permission + ':' + level).join(' or ')} permission.`);
}

function installation_source(installation, owner) {
  return `The GitHub installation ${installation.id} (${installation.app_slug} for ${owner})`;
}

function path(value) {
  const expanded = value === '~' ? homedir() : value.startsWith('~/') ? join(homedir(), value.slice(2)) : value;
  return realpathSync(resolve(expanded));
}

export function public_json(filename) {
  const info = lstatSync(filename);
  require(info.isFile() && info.uid === process.geteuid() && !(info.mode & 0o022),
    'Public identity metadata must be an owned regular file.');
  return JSON.parse(readFileSync(filename, 'utf8'));
}

function edit_distance(left, right) {
  let previous = Array.from({ length: right.length + 1 }, (_, index) => index);
  for (let i = 1; i <= left.length; i++) {
    const current = [i];
    for (let j = 1; j <= right.length; j++) {
      current[j] = Math.min(previous[j] + 1, current[j - 1] + 1,
        previous[j - 1] + (left[i - 1] === right[j - 1] ? 0 : 1));
    }
    previous = current;
  }
  return previous[right.length];
}

// The registered model keys closest to an unregistered one: keys that contain it
// or that it contains first, then keys within a small edit distance.
export function nearest_models(models, model_key, limit = 3) {
  const wanted = model_key.toLowerCase();
  const bound = Math.max(2, Math.floor(wanted.length / 3));
  return Object.keys(models)
    .map((key) => {
      const name = key.toLowerCase();
      return [name.includes(wanted) || wanted.includes(name) ? 0 : edit_distance(wanted, name), key];
    })
    .filter(([score]) => score <= bound)
    .sort((left, right) => left[0] - right[0] || left[1].localeCompare(right[1]))
    .slice(0, limit)
    .map(([, key]) => key);
}

// The refusal for a model key the registry does not map names the file, the key
// to add and the registered models of each series, with the nearest names.
export function unregistered_model(registry_path, models, model_key) {
  const listed = SERIES
    .map((series) => [series, Object.keys(models).filter((key) => models[key] === series).sort()])
    .filter(([, keys]) => keys.length)
    .map(([series, keys]) => series + ': ' + keys.join(', '));
  const nearest = nearest_models(models, model_key);
  return 'The series registry ' + registry_path + ' maps no model ' + JSON.stringify(model_key) + '. '
    + 'Add ' + JSON.stringify(model_key) + ': "SERIES" to its "models" object, where SERIES is one of '
    + SERIES.join(', ') + ' (claude for Claude Code models), or select a registered model. '
    + 'Registered models by series: ' + (listed.length ? listed.join('; ') : 'none') + '.'
    + (nearest.length ? ' Nearest registered names: ' + nearest.join(', ') + '.' : '');
}

export function selected_identity(registry_path, model_key = null, series_key = null,
  profile = 'git', repository = null) {
  const permissions = profile_permissions(profile, repository);
  const registry = public_json(registry_path);
  require(object(registry) && object(registry.models) && object(registry.series),
    'The series registry is incomplete.');
  if (model_key !== null) require(typeof model_key === 'string' && model_key && !/[\r\n\0]/.test(model_key),
    'The exact model key is invalid.');
  const configured = model_key !== null && Object.hasOwn(registry.models, model_key);
  const mapped = configured ? registry.models[model_key] : null;
  if (configured && mapped === null) require(false,
    'The model ' + model_key + ' is registered without a GitHub identity series.');
  if (configured) require(SERIES.includes(mapped),
    'The exact-model mapping names an invalid series.');
  if (model_key !== null && !configured && series_key === null) {
    require(false, unregistered_model(registry_path, registry.models, model_key));
  }
  series_key ??= mapped;
  require(SERIES.includes(series_key), 'Select an explicitly configured model mapping or registered series.');
  require(mapped === null || mapped === series_key,
    'The explicit series differs from the configured exact-model mapping.');
  require(Object.hasOwn(registry.series, series_key), 'The series registry has no ' + series_key + ' route.');
  const entry = registry.series[series_key];
  require(typeof entry === 'string' && entry, 'The series registry entry must name a directory.');
  const directory = path(entry);
  const identity = public_json(join(directory, 'identity-series.json'));
  require(identity.seriesKey === series_key, 'The selected identity belongs to another series.');
  require(identity.displaySeries === SERIES_LABELS[series_key],
    'The public displaySeries must match its selected series label.');
  const github = identity.github ?? {};
  for (const field of ['appId', 'botId']) {
    require(Number.isSafeInteger(github[field]) && github[field] > 0,
      'The public identity requires verified positive numeric GitHub IDs.');
  }
  for (const field of ['clientId', 'slug', 'botLogin', 'commitEmail']) {
    require(typeof github[field] === 'string' && github[field] && !/[\r\n\0]/.test(github[field]),
      'The public identity requires verified GitHub names and email.');
  }
  require(/^[A-Za-z0-9-]+$/.test(github.slug), 'The App slug is invalid.');
  require(github.botLogin === github.slug + '[bot]', 'The bot login differs from the App slug.');
  require(github.commitEmail === `${github.botId}+${github.botLogin}@users.noreply.github.com`,
    'The commit email differs from the verified bot identity.');
  minimum_permissions(github.permissions, 'The App identity', permissions);
  let author_name = 'Flip Baton - ' + SERIES_LABELS[series_key];
  let author_email = Object.hasOwn(identity, 'authorEmail') ? identity.authorEmail : github.commitEmail;
  if (Object.hasOwn(registry, 'attribution')) {
    const attribution = registry.attribution;
    require(object(attribution), 'The registry attribution must contain a name and email.');
    author_name = attribution.name;
    author_email = attribution.email;
    require(typeof author_name === 'string' && author_name.length > 0
      && author_name === author_name.trim() && !/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}<>]/u.test(author_name),
    'The commit attribution requires a nonempty plain name.');
  }
  require(typeof author_email === 'string' && !/[\s\p{Cc}<>,;()"\\]/u.test(author_email)
    && /^[^@]+@[^@]+\.[^@]+$/.test(author_email),
  'The commit attribution requires a plain email address.');
  return [series_key, directory, github, author_email, author_name];
}

function credential_config(key) {
  const lower = key.toLowerCase();
  return lower.startsWith('credential.') || lower === 'core.askpass'
    || (lower.startsWith('http.') && lower.endsWith('.extraheader'));
}

export function shell_quote(value) {
  return value && /^[A-Za-z0-9_@%+=:,./-]+$/.test(value) ? value : "'" + value.replaceAll("'", "'\"'\"'") + "'";
}

export function shell_split(value) {
  const words = [];
  let word = '', quote = null, started = false;
  for (let index = 0; index < value.length; index++) {
    const char = value[index];
    if (quote === "'") {
      if (char === quote) quote = null;
      else word += char;
    } else if (char === '\\') {
      require(index + 1 < value.length, 'An inherited Git configuration parameter is invalid.');
      const next = value[++index];
      word += quote && next !== quote && next !== '\\' ? '\\' + next : next;
      started = true;
    } else if (quote) {
      if (char === quote) quote = null;
      else word += char;
    } else if (char === '"' || char === "'") {
      quote = char;
      started = true;
    } else if (' \t\r\n'.includes(char)) {
      if (started) words.push(word);
      word = '';
      started = false;
    } else {
      word += char;
      started = true;
    }
  }
  require(!quote, 'An inherited Git configuration parameter is invalid.');
  if (started) words.push(word);
  return words;
}

export function runtime_pairs(environment) {
  const count = environment.GIT_CONFIG_COUNT || '0';
  require(/^[0-9]+$/.test(count), 'GIT_CONFIG_COUNT is invalid.');
  const pairs = [];
  for (let index = 0; index < Number(count); index++) {
    const key = environment[`GIT_CONFIG_KEY_${index}`], value = environment[`GIT_CONFIG_VALUE_${index}`];
    require(key !== undefined && value !== undefined, 'An inherited Git configuration pair is incomplete.');
    if (!credential_config(key)) pairs.push([key, value]);
  }
  for (const parameter of shell_split(environment.GIT_CONFIG_PARAMETERS || '')) {
    const separator = parameter.indexOf('=');
    require(separator !== -1, 'An inherited Git configuration parameter is invalid.');
    const key = parameter.slice(0, separator), value = parameter.slice(separator + 1);
    if (!credential_config(key)) pairs.push([key, value]);
  }
  return pairs;
}

// Git credential requests select repositories by path. The workflow-write profile
// remains restricted to the selected repository.
export function scoped_environment(registry_path, series_key, github, inherited,
  author_email = github.commitEmail, author_name = 'Flip Baton - ' + SERIES_LABELS[series_key],
  repository = null, profile = 'git') {
  profile_permissions(profile, repository);
  const selected = repository === null ? null : repository_path(repository);
  const environment = { ...inherited }, pairs = runtime_pairs(environment);
  for (const key of Object.keys(environment)) {
    if (/^GIT_CONFIG_(KEY|VALUE)_[0-9]+$/.test(key)) delete environment[key];
  }
  for (const key of ['GIT_CONFIG_PARAMETERS', 'GH_TOKEN', 'GITHUB_TOKEN']) delete environment[key];
  Object.assign(environment, { GIT_AUTHOR_NAME: author_name, GIT_AUTHOR_EMAIL: author_email,
    GIT_COMMITTER_NAME: author_name, GIT_COMMITTER_EMAIL: author_email });
  const scope = selected === null ? [] : ['--repository', selected];
  if (profile !== 'git') scope.push('--profile', profile);
  const helper = '!' + [process.execPath, fileURLToPath(import.meta.url), 'helper',
    '--registry', registry_path, '--series-key', series_key, ...scope].map(shell_quote).join(' ');
  const contexts = selected !== null && profile === 'workflow-write'
    ? ['https://github.com/' + selected, 'https://github.com/' + selected + '.git']
    : ['https://github.com'];
  pairs.push(['credential.helper', ''], ['credential.interactive', 'false'],
    ['http.extraHeader', ''], ['http.https://github.com/.extraHeader', '']);
  for (const repository_context of contexts) {
    pairs.push([`credential.${repository_context}.helper`, helper],
      [`credential.${repository_context}.useHttpPath`, 'true'],
      [`credential.${repository_context}.username`, 'x-access-token'],
      [`http.${repository_context}.extraHeader`, '']);
  }
  environment.GIT_CONFIG_COUNT = String(pairs.length);
  pairs.forEach(([key, value], index) => {
    environment[`GIT_CONFIG_KEY_${index}`] = key;
    environment[`GIT_CONFIG_VALUE_${index}`] = value;
  });
  environment.GIT_TERMINAL_PROMPT = '0';
  environment.GIT_ASKPASS = 'false';
  return environment;
}

function exec_command(program, command, environment) {
  require(typeof process.execve === 'function', 'The Git launcher requires Node 22.15 or later on a POSIX host.');
  const candidates = program.includes('/') ? [program]
    : (environment.PATH ?? '/bin:/usr/bin').split(delimiter).map(directory => join(directory || '.', program));
  for (const filename of candidates) {
    try {
      accessSync(filename, constants.X_OK);
      if (!statSync(filename).isFile()) continue;
    } catch { continue; }
    process.execve(filename, command, environment);
  }
  throw new Refusal('The selected command is not executable.');
}

export function launch(args, inherited = process.env, execute = exec_command) {
  const command = args.command[0] === '--' ? args.command.slice(1) : args.command;
  require(command.length, 'The launcher requires a command.');
  const registry_path = path(args.registry);
  if (args.native_model) {
    require(args.model_key, 'Native validation requires an explicit exact model key.');
    const observed = [];
    for (let index = 1; index < command.length; index++) {
      if (['--model', '-m'].includes(command[index])) {
        require(index + 1 < command.length, 'The native model option requires a value.');
        observed.push(command[index + 1]);
      } else if (command[index].startsWith('--model=')) observed.push(command[index].slice(8));
    }
    require(observed.length && observed.every(model => model === args.model_key),
      'The native model option differs from the explicit exact model key.');
  }
  const profile = args.profile ?? 'git';
  const [series_key, , github, author_email, author_name] = selected_identity(registry_path,
    args.model_key, args.series_key, profile, args.repository ?? null);
  const environment = scoped_environment(registry_path, series_key, github, inherited,
    author_email, author_name, args.repository, profile);
  environment.PATH = GH_BIN + delimiter + (environment.PATH ?? '/bin:/usr/bin');
  environment.BATON2_GH_REGISTRY = registry_path;
  environment.BATON2_GH_SERIES = series_key;
  if (series_key === 'gpt') {
    delete environment.OPENAI_API_KEY;
    delete environment.CODEX_API_KEY;
  }
  execute(command[0], command, environment);
}

// Resolve the configured series identity and optional repository installation
// before the coordinator stores an endpoint or launches a native turn.
export async function check(args, jwt = app_jwt, request = api) {
  const [, directory, github] = selected_identity(path(args.registry), args.model_key, null,
    args.profile ?? 'git', args.repository ?? null);
  if (args.repository !== null && args.repository !== undefined) {
    const permissions = profile_permissions(args.profile ?? 'git', args.repository);
    await repository_installation(directory, github, args.repository, permissions, jwt, request,
      args.profile === 'workflow-write' ? permissions : null);
  }
}

// The registry model keys whose exact mapping selects a valid series identity,
// as launch and check select it. This reads the public registry and identity
// files only.
export function launchable(registry_path) {
  const registry = public_json(registry_path);
  require(object(registry) && object(registry.models), 'The series registry is incomplete.');
  return Object.keys(registry.models).filter(model_key => {
    try {
      selected_identity(registry_path, model_key);
      return true;
    } catch {
      return false;
    }
  });
}

export async function api(api_path, authorization, body = null, request = https.request) {
  require(api_path.startsWith('/') && !api_path.startsWith('//'), 'The GitHub API path is invalid.');
  return new Promise((accept, refuse) => {
    const method = body === null ? 'GET' : 'POST';
    const failed = error => refuse(new Refusal(`GitHub API ${method} ${api_path} failed`
      + (error?.message ? `: ${error.message}` : ' during request or response verification.')));
    try {
      const outgoing = request(API_ROOT + api_path, {
        method,
        headers: { Authorization: 'Bearer ' + authorization, Accept: 'application/vnd.github+json',
          'X-GitHub-Api-Version': '2026-03-10', 'Content-Type': 'application/json', 'User-Agent': 'Baton2-series-git' },
      }, incoming => {
        if (incoming.statusCode >= 300 && incoming.statusCode < 400) {
          const source = /^\/repos\/[^/]+\/[^/]+(\/installation)?$/.exec(api_path);
          const target = typeof incoming.headers.location === 'string'
            && /^https:\/\/api\.github\.com(\/repositories\/[1-9][0-9]*(\/installation)?)$/.exec(incoming.headers.location);
          refuse(incoming.statusCode === 301 && body === null && source && target
            && (source[1] ?? '') === (target[2] ?? '') ? new Moved(target[1])
            : new Refusal('GitHub authentication responses must not redirect.'));
          incoming.resume();
          return;
        }
        if (incoming.statusCode < 200 || incoming.statusCode >= 300) {
          const chunks = [];
          incoming.on('error', failed);
          incoming.on('aborted', failed);
          incoming.on('data', chunk => chunks.push(Buffer.from(chunk)));
          incoming.on('end', () => {
            let detail = '';
            try { detail = JSON.parse(Buffer.concat(chunks).toString('utf8')).message ?? ''; } catch {}
            const message = `GitHub API ${method} ${api_path} returned HTTP ${incoming.statusCode}`
              + (detail ? `: ${detail}` : '.');
            refuse(incoming.statusCode === 404 ? new Missing(message) : new Refusal(message));
          });
          return;
        }
        const chunks = [];
        incoming.on('error', failed);
        incoming.on('aborted', failed);
        incoming.on('data', chunk => chunks.push(Buffer.from(chunk)));
        incoming.on('end', () => {
          try { accept(JSON.parse(Buffer.concat(chunks).toString('utf8'))); } catch { failed(); }
        });
      });
      outgoing.on('error', failed);
      outgoing.end(body === null ? undefined : JSON.stringify(body));
    } catch { failed(); }
  });
}

export function app_jwt(directory, github, now = Math.floor(Date.now() / 1000)) {
  const key = join(directory, 'private-key.pem'), info = lstatSync(key);
  require(info.isFile() && info.uid === process.geteuid() && (info.mode & 0o7777) === 0o600,
    'The App private key must be an owned regular file with mode 0600.');
  const header = Buffer.from(JSON.stringify({ alg: 'RS256', typ: 'JWT' })).toString('base64url');
  const payload = Buffer.from(JSON.stringify({ iat: now - 60, exp: now + 600,
    iss: github.clientId })).toString('base64url');
  const unsigned = header + '.' + payload;
  const signature = sign('RSA-SHA256', Buffer.from(unsigned),
    { key: readFileSync(key), padding: cryptoConstants.RSA_PKCS1_PADDING });
  return unsigned + '.' + signature.toString('base64url');
}

function verify_installation(installation, github, owner, permissions, any_of = null) {
  require(Number.isSafeInteger(installation.id) && installation.id > 0 && installation.app_id === github.appId
    && installation.app_slug === github.slug,
    'The GitHub installation differs from the selected App identity.');
  require(typeof installation.account?.login === 'string'
    && same_repository(installation.account.login, owner)
    && (installation.suspended_at ?? null) === null,
    'The GitHub installation account is incorrect or suspended.');
  const source = installation_source(installation, installation.account.login);
  minimum_permissions(installation.permissions, source, permissions);
  if (any_of !== null) any_permission(installation.permissions, source, any_of);
}

async function repository_installation(directory, github, repository, permissions, jwt, request,
  registration_permissions = null, any_of = null) {
  const requested = repository_path(repository);
  const owner = requested.split('/')[0];
  const signed = jwt(directory, github), app = await request('/app', signed);
  require(app.id === github.appId && app.slug === github.slug,
    'The signing key authenticated another GitHub App.');
  if (Object.hasOwn(app, 'client_id')) require(app.client_id === github.clientId, 'The GitHub App client ID differs.');
  if (registration_permissions !== null) {
    minimum_permissions(app.permissions, 'The GitHub App registration', registration_permissions);
  }
  let installation, canonical = requested;
  try {
    installation = await request('/repos/' + repository + '/installation', signed);
  } catch (error) {
    let metadata;
    if (error instanceof Missing) {
      try { metadata = await renamed_repository(github, signed, requested, request, permissions); }
      catch (resolve_error) {
        if (resolve_error instanceof Missing) throw new Refusal(`${github.slug} cannot access ${requested}; checked `
          + `the App installation for account ${owner}. ${resolve_error.message}`);
        throw resolve_error;
      }
      installation = await request('/repositories/' + metadata.id + '/installation', signed);
    } else if (error instanceof Moved) {
      const moved = /^\/repositories\/([1-9][0-9]*)\/installation$/.exec(error.api_path);
      require(moved, 'The canonical installation path is invalid.');
      installation = await request(error.api_path, signed);
      verify_installation(installation, github, installation.account?.login ?? '', permissions, any_of);
      const token = await issued_token(installation, signed, request, PERMISSIONS);
      metadata = await repository_metadata('/repositories/' + moved[1], token, request);
    } else throw error;
    canonical = metadata.full_name;
  }
  verify_installation(installation, github, canonical.split('/')[0], permissions, any_of);
  return { installation, signed, repository: canonical };
}

function valid_expiration(value) {
  if (typeof value !== 'string') return false;
  const fields = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|([+-])(\d{2}):(\d{2}))$/.exec(value);
  if (!fields) return false;
  const [, year, month, day, hour, minute, second, , offset_hour, offset_minute] = fields.map((value, index) =>
    index === 0 || index === 7 || value === undefined ? value : Number(value));
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return year > 0 && month >= 1 && month <= 12 && day >= 1 && day <= days[month - 1]
    && hour < 24 && minute < 60 && second < 60
    && (offset_hour === undefined || (offset_hour < 24 && offset_minute < 60))
    && Date.parse(value) > Date.now();
}

async function issued_token(installation, signed, request, permissions, body,
  profile = 'git', repository = null, any_of = null) {
  const issued = await request(`/app/installations/${installation.id}/access_tokens`, signed, body)
    .catch(error => {
      if (error instanceof Missing || !(error instanceof Refusal)) throw error;
      throw new Refusal(`${error.message} The token request serves ${repository}.`);
    });
  const source = `The issued token for installation ${installation.id} (${installation.app_slug})`;
  minimum_permissions(issued.permissions, source, permissions);
  if (any_of !== null) any_permission(issued.permissions, source, any_of);
  if (profile === 'workflow-write') {
    require(issued.repository_selection === 'selected' && Array.isArray(issued.repositories)
      && issued.repositories.length === 1 && typeof issued.repositories[0]?.full_name === 'string'
      && same_repository(issued.repositories[0].full_name, repository),
    'The issued workflow-write token must be restricted to ' + repository + '.');
  }
  require(typeof issued.token === 'string' && issued.token && !/[\r\n\0]/.test(issued.token),
    'GitHub returned an invalid installation token.');
  require(valid_expiration(issued.expires_at), 'GitHub returned an expired installation token.');
  return issued.token;
}

async function repository_metadata(api_path, token, request) {
  let resolved = api_path, metadata;
  try { metadata = await request(api_path, token); }
  catch (error) {
    if (!(error instanceof Moved)) throw error;
    require(/^\/repositories\/[1-9][0-9]*$/.test(error.api_path),
      'The canonical repository path is invalid.');
    resolved = error.api_path;
    metadata = await request(resolved, token);
  }
  const full_name = repository_path(metadata.full_name);
  require(Number.isSafeInteger(metadata.id) && metadata.id > 0
    && typeof metadata.owner?.login === 'string'
    && same_repository(metadata.owner.login, full_name.split('/')[0])
    && (!resolved.startsWith('/repositories/') || resolved === '/repositories/' + metadata.id),
  'The canonical repository identity is invalid.');
  return { ...metadata, full_name };
}

async function renamed_repository(github, signed, repository, request, permissions) {
  for (let page = 1; ; page++) {
    const installations = await request(`/app/installations?per_page=100&page=${page}`, signed);
    require(Array.isArray(installations), 'GitHub returned an invalid installation list.');
    for (const installation of installations) {
      if (installation.suspended_at) continue;
      const owner = installation.account?.login ?? '';
      verify_installation(installation, github, owner, PERMISSIONS);
      const token = await issued_token(installation, signed, request, PERMISSIONS,
        { permissions: PERMISSIONS });
      try { return await repository_metadata('/repos/' + repository, token, request); }
      catch (error) { if (!(error instanceof Missing)) throw error; }
    }
    if (installations.length < 100) {
      throw new Missing(`GitHub API GET /repos/${repository} returned HTTP 404: Not Found.`);
    }
  }
}

async function repository_token(directory, github, repository, permissions, body, jwt, request, profile = 'git', any_of = null) {
  minimum_permissions(github.permissions, 'The App identity', profile === 'gh' ? PERMISSIONS : permissions);
  const { installation, signed, repository: canonical } = await repository_installation(directory, github, repository,
    permissions, jwt, request, profile === 'workflow-write' ? permissions : null, any_of);
  if (profile === 'workflow-write') body = { ...body, repositories: [canonical.split('/')[1]] };
  return issued_token(installation, signed, request, permissions, body, profile, canonical, any_of);
}

// Each account owner has its own installation. The workflow-write profile
// requests a token restricted to the selected repository.
export function installation_token(directory, github, repository, jwt = app_jwt, request = api, profile = 'git') {
  const permissions = profile_permissions(profile, repository);
  const body = { permissions };
  if (profile === 'workflow-write') body.repositories = [repository.split('/')[1]];
  return repository_token(directory, github, repository, permissions, body, jwt, request, profile);
}

function gh_read_requirement() {
  return { permissions: GH_READ_PERMISSIONS, any_of: GH_READ_ACCESS };
}

function gh_write_requirement(permissions, any_of = null) {
  return { permissions, any_of };
}

function gh_api_requirement(command) {
  const value_flags = new Set(['-H', '--header', '-q', '--jq', '-t', '--template',
    '--hostname', '--preview', '--cache']);
  const field_flags = new Set(['-f', '-F', '--field', '--raw-field', '--input']);
  let method = null, has_fields = false, endpoint = null;
  for (let index = 1; index < command.length; index++) {
    const argument = command[index];
    if (argument === '--') { endpoint ??= command[index + 1] ?? null; break; }
    if (!argument.startsWith('-')) { endpoint ??= argument; continue; }
    if (argument === '-X' || argument === '--method') method = command[++index] ?? '';
    else if (argument.startsWith('--method=')) method = argument.slice(9);
    else if (argument.startsWith('-X')) method = argument.slice(2);
    else if (field_flags.has(argument)) { has_fields = true; index++; }
    else if (argument.startsWith('--field=') || argument.startsWith('--raw-field=')
      || argument.startsWith('--input=') || /^-[fF]/.test(argument)) has_fields = true;
    else if (value_flags.has(argument)) index++;
  }
  method = (method ?? (has_fields ? 'POST' : 'GET')).toUpperCase();
  if (method === 'GET' || method === 'HEAD') return gh_read_requirement();
  const route = (endpoint ?? '').replace(/^\//, '').split('?')[0];
  if (/(^|\/)pulls(\/|$)/.test(route)) return gh_write_requirement(GH_PULL_REQUEST_WRITE_PERMISSIONS);
  if (/issues\/[^/]+\/comments(\/|$)/.test(route)) {
    return gh_write_requirement(GH_READ_PERMISSIONS, GH_COMMENT_ACCESS);
  }
  if (/(^|\/)issues(\/|$)/.test(route)) return gh_write_requirement(GH_ISSUE_WRITE_PERMISSIONS);
  if (/(^|\/)actions\//.test(route)) return gh_write_requirement(GH_ACTIONS_WRITE_PERMISSIONS);
  if (/(^|\/)(check-runs|check-suites)(\/|$)/.test(route)) return gh_write_requirement(GH_CHECKS_WRITE_PERMISSIONS);
  if (/(^|\/)statuses\//.test(route)) return gh_write_requirement(GH_STATUSES_WRITE_PERMISSIONS);
  if (/(^|\/)(releases|contents|git|branches|merges|forks|dispatches|pages)(\/|$)/.test(route)) {
    return gh_write_requirement(GH_CONTENTS_WRITE_PERMISSIONS);
  }
  return gh_write_requirement(PERMISSIONS);
}

// The permission requirement of one gh command, or null for a command that
// only reads local state and runs with no wrapper token. An unlisted write
// operation keeps the base Git permissions and GitHub decides the rest with
// the issued full-grant token.
export function gh_permissions(command) {
  if (!Array.isArray(command) || command.length === 0) return null;
  const verb = command[0];
  if (['--help', '-h', 'help', '--version', 'version', 'completion',
    'config', 'alias', 'extension'].includes(verb)) return null;
  for (const argument of command) {
    if (argument === '--') break;
    if (argument === '--help' || (argument === '-h' && verb !== 'api')) return null;
  }
  const sub = command[1] && !command[1].startsWith('-') ? command[1] : '';
  const read = (...names) => names.includes(sub) ? gh_read_requirement() : null;
  switch (verb) {
    case 'api': return gh_api_requirement(command);
    case 'search': case 'browse': case 'status': return gh_read_requirement();
    case 'issue': return read('view', 'list', 'status') ?? gh_write_requirement(GH_ISSUE_WRITE_PERMISSIONS);
    case 'pr': return read('view', 'list', 'checks', 'status', 'diff', 'checkout')
      ?? gh_write_requirement(GH_PULL_REQUEST_WRITE_PERMISSIONS);
    case 'run': return read('view', 'list', 'watch', 'download') ?? gh_write_requirement(GH_ACTIONS_WRITE_PERMISSIONS);
    case 'workflow': return read('view', 'list') ?? gh_write_requirement(GH_ACTIONS_WRITE_PERMISSIONS);
    case 'release': return read('view', 'list', 'download', 'verify', 'verify-asset')
      ?? gh_write_requirement(GH_CONTENTS_WRITE_PERMISSIONS);
    case 'repo': return read('view', 'list', 'set-default', 'clone', 'license')
      ?? gh_write_requirement(PERMISSIONS);
    case 'label': return read('list') ?? gh_write_requirement(GH_ISSUE_WRITE_PERMISSIONS);
    case 'auth': return read('status', 'token') ?? gh_write_requirement(PERMISSIONS);
    case 'cache': return read('list', 'view') ?? gh_write_requirement(GH_ACTIONS_WRITE_PERMISSIONS);
    case 'secret': case 'variable': return read('list', 'get') ?? gh_write_requirement(PERMISSIONS);
    default: return gh_write_requirement(PERMISSIONS);
  }
}

// Each gh command receives the installation's full grant for its target owner.
// The installation and the issued token must hold the command's own
// requirement; the default requirement is a read.
export function gh_installation_token(directory, github, repository, jwt = app_jwt, request = api,
  requirement = gh_read_requirement()) {
  return repository_token(directory, github, repository, requirement.permissions, {}, jwt, request, 'gh',
    requirement.any_of ?? null);
}

function origin_repository(environment) {
  try {
    const remote = execFileSync('git', ['remote', 'get-url', 'origin'],
      { env: environment, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
    const match = /^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([^/]+\/[^/]+?)\/?$/.exec(remote);
    return match ? match[1].replace(/\.git$/, '') : null;
  } catch { return null; }
}

export function gh_repository(command, environment, origin = origin_repository) {
  let selected = null;
  for (let index = 0; index < command.length && command[index] !== '--'; index++) {
    const option = command[index];
    if (option === '-R' || option === '--repo') {
      selected = command[++index];
      require(selected !== undefined, 'The gh repository option requires OWNER/NAME.');
    } else if (option.startsWith('--repo=')) selected = option.slice(7);
    else if (option.startsWith('-R')) selected = option.slice(2);
  }
  selected ??= environment.GH_REPO ?? origin(environment);
  require(selected !== null && selected !== undefined,
    'The gh repository owner could not be resolved; set -R/--repo OWNER/NAME, GH_REPO or a GitHub origin remote.');
  return repository_path(selected);
}

function real_gh(environment) {
  for (const directory of (environment.PATH ?? '/bin:/usr/bin').split(delimiter)) {
    const filename = resolve(directory || '.', 'gh');
    try {
      accessSync(filename, constants.X_OK);
      if (statSync(filename).isFile() && !realpathSync(filename).endsWith('/git-series-bin/gh')) return filename;
    } catch {}
  }
  throw new Refusal('The gh wrapper requires an executable gh on the inherited PATH.');
}

export async function gh(command, inherited = process.env, execute = exec_command,
  issue = gh_installation_token, origin = origin_repository) {
  const requirement = gh_permissions(command);
  const program = real_gh(inherited);
  if (requirement === null) {
    execute(program, [program, ...command], { ...inherited });
    return;
  }
  const repository = gh_repository(command, inherited, origin);
  require(inherited.BATON2_GH_REGISTRY && inherited.BATON2_GH_SERIES,
    'The gh wrapper requires a series launch environment.');
  const [, directory, github] = selected_identity(path(inherited.BATON2_GH_REGISTRY), null, inherited.BATON2_GH_SERIES);
  const environment = { ...inherited };
  delete environment.GITHUB_TOKEN;
  environment.GH_TOKEN = await issue(directory, github, repository,
    undefined, undefined, requirement);
  execute(program, [program, ...command], environment);
}

function credential_fields(input) {
  const fields = new Map();
  for (const line of input.split('\n')) {
    if (!line) break;
    const separator = line.indexOf('=');
    require(separator !== -1 && !/[\r\0]/.test(line), 'Git supplied an invalid credential request.');
    const key = line.slice(0, separator), value = line.slice(separator + 1);
    if (key.endsWith('[]')) continue;
    require(!fields.has(key), 'Git supplied an ambiguous credential request.');
    fields.set(key, value);
  }
  require(fields.get('protocol') === 'https' && fields.get('host') === 'github.com'
    && (fields.get('username') ?? 'x-access-token') === 'x-access-token',
    'Git credentials are restricted to the approved HTTPS host and username.');
  return fields;
}

// The request path names the repository as OWNER/NAME or OWNER/NAME.git.
function credential_path(fields, fallback = null) {
  const value = fields.get('path') || fallback || '';
  return repository_path(value.endsWith('.git') ? value.slice(0, -4) : value);
}

export function credential_context(input, repository = null) {
  const fields = credential_fields(input);
  credential_path(fields, repository);
}

export async function helper(args, input = process.stdin, output = process.stdout, issue = installation_token) {
  if (['store', 'erase'].includes(args.operation)) return;
  let context = '';
  input.setEncoding('utf8');
  for await (const chunk of input.iterator({ destroyOnReturn: false })) {
    context += chunk;
    if (context.startsWith('\n') || context.includes('\n\n')) break;
  }
  input.pause();
  const fields = credential_fields(context), assigned = args.repository ?? null;
  const profile = args.profile ?? 'git';
  profile_permissions(profile, assigned);
  const repository = credential_path(fields, assigned);
  if (profile === 'workflow-write' && assigned !== null) {
    require(same_repository(repository, assigned),
      'Workflow-write credentials are restricted to the assigned HTTPS repository.');
  }
  const [, directory, github] = selected_identity(path(args.registry), null, args.series_key, profile, assigned);
  const token = await issue(directory, github, repository, undefined, undefined, profile);
  output.write('username=x-access-token\npassword=' + token + '\n\n');
}

export function parse(argv) {
  const [verb, ...options] = argv;
  if (['--help', '-h'].includes(verb)) return { help: true };
  require(['launch', 'helper', 'deny-askpass', 'check', 'launchable'].includes(verb),
    'Select launch, helper, deny-askpass, check or launchable.');
  const args = { verb, model_key: null, series_key: null, repository: null, profile: 'git', native_model: false, command: [] };
  if (verb === 'deny-askpass') return args;
  for (let index = 0; index < options.length; index++) {
    const option = options[index], separator = option.indexOf('='), name = option.split('=')[0];
    if (['--help', '-h'].includes(option)) return { help: true };
    if (['--registry', '--model-key', '--series-key', '--repository', '--profile'].includes(name)) {
      require(verb === 'launch' || verb === 'check' || ['--registry', '--series-key', '--repository', '--profile'].includes(name),
        'The helper does not take an exact model option.');
      const value = separator === -1 ? options[++index] : option.slice(separator + 1);
      require(value !== undefined, 'The selected option requires a value.');
      args[name.slice(2).replaceAll('-', '_')] = value;
    } else if (verb === 'launch' && option === '--native-model') args.native_model = true;
    else if (verb === 'launch' && (option === '--' || !option.startsWith('-'))) {
      args.command = options.slice(index);
      break;
    } else {
      require(verb === 'helper' && ['get', 'store', 'erase'].includes(option) && !args.operation,
        'The selected operation or option is invalid.');
      args.operation = option;
    }
  }
  require(args.registry !== undefined, 'The registry option is required.');
  if (args.repository !== null) repository_path(args.repository);
  profile_permissions(args.profile, args.repository);
  if (args.series_key !== null) require(SERIES.includes(args.series_key), 'The selected series is invalid.');
  if (verb === 'helper') require(args.series_key !== null && args.operation, 'The helper requires a series and operation.');
  if (verb === 'check') require(args.model_key !== null && args.series_key === null,
    'The check takes an exact model key and no series option.');
  if (verb === 'launchable') require(args.model_key === null && args.series_key === null
    && args.repository === null && args.profile === 'git', 'The launchable list takes only the registry option.');
  return args;
}

export async function main(argv = process.argv.slice(2)) {
  try {
    if (argv[0] === 'gh') {
      await gh(argv.slice(1));
      return 0;
    }
    const args = parse(argv);
    if (args.help) {
      process.stdout.write('git-series.mjs launch --registry FILE [--model-key MODEL] [--series-key SERIES] [--repository OWNER/REPO] [--profile git|workflow-write] [--native-model] -- COMMAND...\n'
        + 'git-series.mjs check --registry FILE --model-key MODEL [--repository OWNER/REPO] [--profile git|workflow-write]\n'
        + 'git-series.mjs launchable --registry FILE\n'
        + 'git-series.mjs helper --registry FILE --series-key SERIES [--repository OWNER/REPO] [--profile git|workflow-write] get|store|erase\n');
    } else if (args.verb === 'launch') launch(args);
    else if (args.verb === 'check') await check(args);
    else if (args.verb === 'launchable') process.stdout.write(JSON.stringify(launchable(path(args.registry))) + '\n');
    else if (args.verb === 'helper') await helper(args);
    else return 1;
    return 0;
  } catch (error) {
    process.stderr.write(error instanceof Refusal ? 'Series Git operation refused: ' + error.message + '\n'
      : 'Series Git configuration, signing or response parsing failed.\n');
    return 1;
  }
}

let direct = false;
try { direct = process.argv[1] && realpathSync(resolve(process.argv[1])) === fileURLToPath(import.meta.url); } catch {}
if (direct) {
  process.exitCode = await main();
}
