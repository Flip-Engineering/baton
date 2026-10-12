#!/usr/bin/env node
// Project settings document for Baton2 issue #703.
//
// One JSON document per project at <project-key>/baton2/settings.json holds
// named route defaults, context module policy and ordered subscription
// profile defaults. Validation is strict: malformed documents, duplicate
// keys, duplicate names and invalid scalar or list values refuse without
// touching the prior file. Saves create a same-directory temporary regular
// file exclusively and rename it over the document; only the owned temporary
// file is ever removed. Subscription entries carry only the accepted #702
// fields harness, label and external store reference. Route entries may name
// a profile label and never carry credentials.

import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { closeSync, mkdirSync, openSync, readFileSync, realpathSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';

export const SETTINGS_SCHEMA = 'baton2-project-settings-v1';
export const SETTINGS_RELATIVE_PATH = 'baton2/settings.json';

const ROUTE_HARNESSES = new Set(['codex', 'omp', 'muse', 'claude-code']);
const SUBSCRIPTION_HARNESSES = new Set(['codex', 'omp', 'muse', 'claude-code', 'claude']);

function refused(reason, detail = null) {
  return Object.freeze({ status: 'refused', reason, detail });
}

function hasDuplicateObjectKeys(text) {
  const stack = [];
  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];
    if (char === '{') {
      stack.push({ object: true, keys: new Set(), expectKey: true });
    } else if (char === '[') {
      stack.push({ object: false });
    } else if (char === '}' || char === ']') {
      stack.pop();
    } else if (char === ',' && stack.at(-1)?.object) {
      stack.at(-1).expectKey = true;
    } else if (char === '"') {
      const start = index;
      index += 1;
      while (index < text.length) {
        if (text[index] === '\\') index += 2;
        else if (text[index] === '"') break;
        else index += 1;
      }
      if (index >= text.length) return true;
      const parent = stack.at(-1);
      if (parent?.object && parent.expectKey) {
        let key;
        try {
          key = JSON.parse(text.slice(start, index + 1));
        } catch {
          return true;
        }
        if (parent.keys.has(key)) return true;
        parent.keys.add(key);
        parent.expectKey = false;
      }
    }
  }
  return false;
}

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// Control bytes are never valid inside stored settings strings. Labels
// additionally exclude every whitespace character, while stores allow
// spaces but no other whitespace. Lone surrogates are rejected as well so
// no consumer silently replaces invalid bytes when writing UTF-8.
const CONTROL_BYTES = (() => {
  const bytes = [];
  for (let code = 0; code < 32; code += 1) bytes.push(String.fromCharCode(code));
  bytes.push(String.fromCharCode(127));
  for (let code = 128; code < 160; code += 1) bytes.push(String.fromCharCode(code));
  return Object.freeze(bytes);
})();

function hasControlBytes(value) {
  return CONTROL_BYTES.some((byte) => value.includes(byte));
}

function hasLoneSurrogate(value) {
  for (let index = 0; index < value.length; index += 1) {
    const unit = value.charCodeAt(index);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = value.charCodeAt(index + 1);
      if (Number.isNaN(next) || next < 0xdc00 || next > 0xdfff) return true;
      index += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return true;
    }
  }
  return false;
}

function exactKeys(value, names) {
  if (!isPlainObject(value)) return false;
  return JSON.stringify(Object.keys(value).sort()) === JSON.stringify([...names].sort());
}

function validToken(value) {
  return typeof value === 'string' && value.length > 0
    && !hasControlBytes(value) && !hasLoneSurrogate(value);
}

function validLabel(value) {
  return typeof value === 'string' && /^\S+$/.test(value)
    && !hasControlBytes(value) && !hasLoneSurrogate(value);
}

function validStore(value) {
  return typeof value === 'string' && value.length > 0
    && !hasControlBytes(value) && !hasLoneSurrogate(value);
}

function checkRoute(entry, index, seen) {
  if (!isPlainObject(entry)) return `routes[${index}] must be an object`;
  const keys = Object.keys(entry);
  for (const key of ['name', 'harness', 'model', 'effort']) {
    if (!keys.includes(key)) return `routes[${index}] is missing ${key}`;
  }
  for (const key of keys) {
    if (!['name', 'harness', 'model', 'effort', 'profile'].includes(key)) {
      return `routes[${index}] carries an unknown key ${key}`;
    }
  }
  if (!validToken(entry.name)) return `routes[${index}].name must be a nonempty string`;
  if (seen.has(entry.name)) return `routes[${index}].name duplicates ${entry.name}`;
  seen.add(entry.name);
  if (!ROUTE_HARNESSES.has(entry.harness)) {
    return `routes[${index}].harness names an unsupported harness`;
  }
  if (!validToken(entry.model)) return `routes[${index}].model must be a nonempty string`;
  if (!validToken(entry.effort)) return `routes[${index}].effort must be a nonempty string`;
  if (entry.profile !== undefined && !validToken(entry.profile)) {
    return `routes[${index}].profile must be a nonempty string`;
  }
  return null;
}

function checkStringList(entries, field) {
  if (!Array.isArray(entries)) return `${field} must be an array`;
  const seen = new Set();
  for (let index = 0; index < entries.length; index += 1) {
    const entry = entries[index];
    if (!validToken(entry)) return `${field}[${index}] must be a nonempty string`;
    if (seen.has(entry)) return `${field}[${index}] duplicates ${entry}`;
    seen.add(entry);
  }
  return null;
}

function checkSubscription(entry, index, seen) {
  if (!exactKeys(entry, ['harness', 'label', 'store'])) {
    return `subscriptions[${index}] must hold exactly harness, label and store`;
  }
  if (!SUBSCRIPTION_HARNESSES.has(entry.harness)) {
    return `subscriptions[${index}].harness names an unsupported harness`;
  }
  if (!validLabel(entry.label)) return `subscriptions[${index}].label must be a nonempty token`;
  if (!validStore(entry.store)) return `subscriptions[${index}].store must be a nonempty path`;
  const key = `${entry.harness} ${entry.label}`;
  if (seen.has(key)) return `subscriptions[${index}] duplicates ${entry.harness} ${entry.label}`;
  seen.add(key);
  return null;
}

// One strict decoder for every consumer. It never throws: every malformed
// input, including malformed escapes and unterminated keys, becomes a
// structured projectSettingsMalformed refusal.
export function decodeSettings(text) {
  try {
    if (hasDuplicateObjectKeys(text)) {
      return refused('projectSettingsMalformed', 'duplicate object key');
    }
    let value;
    try {
      value = JSON.parse(text);
    } catch (error) {
      return refused('projectSettingsMalformed', error.message);
    }
    if (!exactKeys(value, ['schema', 'routes', 'context', 'subscriptions'])) {
      return refused('projectSettingsMalformed', 'top-level keys must be schema, routes, context and subscriptions');
    }
    if (value.schema !== SETTINGS_SCHEMA) {
      return refused('projectSettingsMalformed', 'schema must be baton2-project-settings-v1');
    }
    if (!Array.isArray(value.routes)) return refused('projectSettingsMalformed', 'routes must be an array');
    const names = new Set();
    for (let index = 0; index < value.routes.length; index += 1) {
      const fault = checkRoute(value.routes[index], index, names);
      if (fault !== null) return refused('projectSettingsMalformed', fault);
    }
    if (!exactKeys(value.context, ['disabled', 'preferred'])) {
      return refused('projectSettingsMalformed', 'context must hold exactly disabled and preferred');
    }
    for (const field of ['disabled', 'preferred']) {
      const fault = checkStringList(value.context[field], `context.${field}`);
      if (fault !== null) return refused('projectSettingsMalformed', fault);
    }
    if (!Array.isArray(value.subscriptions)) {
      return refused('projectSettingsMalformed', 'subscriptions must be an array');
    }
    const labels = new Set();
    for (let index = 0; index < value.subscriptions.length; index += 1) {
      const fault = checkSubscription(value.subscriptions[index], index, labels);
      if (fault !== null) return refused('projectSettingsMalformed', fault);
    }
    return Object.freeze({ status: 'decoded', value });
  } catch (error) {
    return refused('projectSettingsMalformed', error.message);
  }
}

export function settingsPathFor(key) {
  return join(key, SETTINGS_RELATIVE_PATH);
}

// The project key mirrors the coordinator: the canonical Git common
// directory, or the canonical path itself outside Git.
export function resolveProjectKey(worktree) {
  const canonical = realpathSync(worktree);
  try {
    const common = execFileSync(
      'git', ['-C', canonical, 'rev-parse', '--path-format=absolute', '--git-common-dir'],
      { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] },
    ).trim();
    if (!common) return canonical;
    return realpathSync(common);
  } catch {
    return canonical;
  }
}

export function readSettingsFile(path) {
  const bytes = readFileSync(path);
  let text;
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (error) {
    return { status: 'refused', reason: 'projectSettingsMalformed', detail: error.message, path };
  }
  const decoded = decodeSettings(text);
  if (decoded.status !== 'decoded') return { ...decoded, path };
  return Object.freeze({ status: 'decoded', path, value: decoded.value });
}

export function subscriptionLines(value) {
  return value.subscriptions.map((entry) => `${entry.harness} ${entry.label} ${entry.store}`);
}

export function routeByName(value, name) {
  return value.routes.find((entry) => entry.name === name) ?? null;
}

// The external store bound to a route profile label for one harness, or
// null when the authoritative subscriptions name no such label.
export function resolveRouteProfile(value, harness, label) {
  const found = value.subscriptions.find(
    (entry) => entry.harness === harness && entry.label === label,
  ) ?? null;
  return found === null ? null : found.store;
}

// Legacy compatibility readers used only while settings.json is absent.
// The profile parser matches the coordinator exactly: fields split on every
// space with empty fields kept and no trailing empty field, the first two
// fields name harness and label, and the store is the rest of the line, so
// consecutive spaces inside a store survive. The context parser reuses the
// full legacy project policy decoder.
function splitSpaces(line) {
  const fields = [];
  let current = '';
  for (const char of line) {
    if (char === ' ') {
      fields.push(current);
      current = '';
    } else {
      current += char;
    }
  }
  if (current !== '') fields.push(current);
  return fields;
}

export function decodeLegacyProfiles(text) {
  const carriage = String.fromCharCode(13);
  const newline = String.fromCharCode(10);
  const entries = [];
  for (const raw of text.split(newline)) {
    const line = raw.endsWith(carriage) ? raw.slice(0, -1) : raw;
    const fields = splitSpaces(line);
    if (fields.length < 2) continue;
    const [harness, label, ...store] = fields;
    const storePath = store.join(' ');
    if (!harness || !label || !storePath) continue;
    entries.push({ harness, label, store: storePath });
  }
  return entries;
}

// Faithful local copy of the baton2-context-project-v1 decoder owned by
// context-project-policy.mjs. It lives here too so the helper imports only
// node builtins and loads identically from the source tree and the installed
// package; the shared acceptance vectors pin both copies to the same
// outcomes. It never throws: every malformed input becomes a refusal.
function decodeLegacyPolicy(text) {
  let value;
  try {
    value = JSON.parse(text);
  } catch (error) {
    return refused('projectPolicyMalformed', error.message);
  }
  const separator = String.fromCharCode(0);
  if (hasDuplicateObjectKeys(text) || value === null || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).sort().join(separator) !== ['disabled', 'preferred', 'schema'].join(separator)
      || value.schema !== 'baton2-context-project-v1'
      || !Array.isArray(value.disabled) || !Array.isArray(value.preferred)) {
    return refused('projectPolicyMalformed');
  }
  for (const entries of [value.disabled, value.preferred]) {
    if (entries.some((entry) => typeof entry !== 'string' || entry.length === 0)
        || new Set(entries).size !== entries.length) return refused('projectPolicyMalformed');
  }
  return Object.freeze({ status: 'decoded', disabled: Object.freeze(value.disabled),
    preferred: Object.freeze(value.preferred) });
}

export function decodeLegacyContext(text) {
  const parsed = decodeLegacyPolicy(text);
  if (parsed.status === 'decoded') {
    return { status: 'present', disabled: parsed.disabled, preferred: parsed.preferred };
  }
  return { status: 'malformed', reason: parsed.reason ?? 'projectPolicyMalformed', detail: parsed.detail ?? null };
}

function readOptionalText(path) {
  try {
    return { found: true, text: new TextDecoder('utf-8', { fatal: true }).decode(readFileSync(path)) };
  } catch (error) {
    if (error.code === 'ENOENT') return { found: false, text: '' };
    throw error;
  }
}

export function readEffective({ settingsPath, profilesPath, contextPath, session = null }) {
  let settingsText;
  try {
    settingsText = readOptionalText(settingsPath);
  } catch (error) {
    return { status: 'refused', reason: 'projectSettingsReadFailed', detail: error.message };
  }
  const sessionOverrides = session === null ? null : {
    session: session.id,
    route: { harness: session.harness, model: session.model, effort: session.effort },
    profile: session.label ? { label: session.label, store: session.store } : null,
  };
  if (settingsText.found) {
    let decoded;
    try {
      decoded = decodeSettings(settingsText.text);
    } catch (error) {
      return { status: 'refused', reason: 'projectSettingsMalformed', detail: error.message };
    }
    if (decoded.status !== 'decoded') {
      return { status: 'refused', reason: decoded.reason, detail: decoded.detail };
    }
    const saved = decoded.value;
    return Object.freeze({
      status: 'read',
      path: settingsPath,
      present: true,
      saved,
      effective: { routes: saved.routes, context: saved.context, subscriptions: saved.subscriptions },
      compat: null,
      sessionOverrides,
    });
  }
  let profiles = [];
  let profilesPresent = false;
  try {
    const legacy = readOptionalText(profilesPath);
    profilesPresent = legacy.found;
    if (legacy.found) profiles = decodeLegacyProfiles(legacy.text);
  } catch (error) {
    return { status: 'refused', reason: 'projectSettingsReadFailed', detail: error.message };
  }
  let context = { disabled: [], preferred: [] };
  let contextPresent = false;
  let contextMalformed = null;
  try {
    const legacy = readOptionalText(contextPath);
    contextPresent = legacy.found;
    if (legacy.found) {
      const parsed = decodeLegacyContext(legacy.text);
      if (parsed.status === 'present') {
        context = { disabled: parsed.disabled, preferred: parsed.preferred };
      } else {
        contextMalformed = { reason: parsed.reason, detail: parsed.detail };
      }
    }
  } catch (error) {
    return { status: 'refused', reason: 'projectSettingsReadFailed', detail: error.message };
  }
  return Object.freeze({
    status: 'read',
    path: settingsPath,
    present: false,
    saved: null,
    effective: {
      routes: [],
      context,
      contextMalformed,
      subscriptions: profiles,
    },
    compat: { profiles: profilesPath, context: contextPath, profilesPresent, contextPresent },
    sessionOverrides,
  });
}

export function saveSettings(settingsPath, text) {
  const decoded = decodeSettings(text);
  if (decoded.status !== 'decoded') return { ...decoded };
  mkdirSync(dirname(settingsPath), { recursive: true });
  const temporary = `${settingsPath}.tmp-${process.pid}-${randomBytes(8).toString('hex')}`;
  let created = false;
  let descriptor = null;
  try {
    descriptor = openSync(temporary, 'wx', 0o644);
    created = true;
    writeFileSync(descriptor, text);
    closeSync(descriptor);
    descriptor = null;
    renameSync(temporary, settingsPath);
  } catch (error) {
    if (descriptor !== null) {
      try { closeSync(descriptor); } catch {}
    }
    if (created) {
      try { rmSync(temporary, { force: true }); } catch {}
    }
    return { status: 'failed', reason: 'projectSettingsSaveFailed', detail: error.message };
  }
  return Object.freeze({ status: 'saved', path: settingsPath, saved: decoded.value });
}

function fail(code, message) {
  process.stdout.write(`${message}\n`);
  process.exitCode = code;
}

function readStdin() {
  return new Promise((resolve, reject) => {
    let input = '';
    process.stdin.setEncoding('utf8');
    process.stdin.on('data', (chunk) => { input += chunk; });
    process.stdin.on('end', () => resolve(input));
    process.stdin.on('error', reject);
  });
}

if (process.argv[1] !== undefined && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const verb = process.argv[2];
  if (verb === '--read') {
    const [settingsPath, profilesPath, contextPath, id, harness, model, effort, label, store] =
      process.argv.slice(3);
    if (!settingsPath || !profilesPath || !contextPath) {
      fail(1, 'projectSettingsReadFailed: settings, profiles and context paths are required');
    } else {
      const session = !id ? null : {
        id, harness: harness ?? '', model: model ?? '', effort: effort ?? '',
        label: label ?? '', store: store ?? '',
      };
      const result = readEffective({ settingsPath, profilesPath, contextPath, session });
      if (result.status !== 'read') {
        fail(2, `${result.reason}: ${result.detail ?? ''} at ${settingsPath}`);
      } else {
        process.stdout.write(`${JSON.stringify(result)}\n`);
      }
    }
  } else if (verb === '--save') {
    const [settingsPath, inputPath] = process.argv.slice(3);
    if (!settingsPath || !inputPath) {
      fail(1, 'projectSettingsSaveFailed: settings and input paths are required');
    } else {
      let raw;
      try {
        raw = inputPath === '-' ? Buffer.from(await readStdin(), 'utf8') : readFileSync(inputPath);
      } catch (error) {
        fail(1, `projectSettingsSaveFailed: ${error.message} at ${inputPath}`);
        raw = null;
      }
      if (raw !== null) {
        let text;
        try {
          text = new TextDecoder('utf-8', { fatal: true }).decode(raw);
        } catch (error) {
          fail(2, `projectSettingsMalformed: ${error.message} at ${inputPath}`);
          text = null;
        }
        if (text !== null) {
          let result;
          try {
            result = saveSettings(settingsPath, text);
          } catch (error) {
            fail(1, `projectSettingsSaveFailed: ${error.message} at ${settingsPath}`);
            result = null;
          }
          if (result !== null) {
            if (result.status !== 'saved') {
              fail(result.status === 'refused' ? 2 : 1, `${result.reason}: ${result.detail ?? ''} at ${settingsPath}`);
            } else {
              process.stdout.write(`${JSON.stringify(result)}\n`);
            }
          }
        }
      }
    }
  } else if (verb === '--resolve-route') {
    const [settingsPath, name] = process.argv.slice(3);
    if (!settingsPath || !name) {
      fail(1, 'projectSettingsRouteFailed: settings path and route name are required');
    } else {
      let read;
      try {
        read = readSettingsFile(settingsPath);
      } catch (error) {
        if (error.code === 'ENOENT') fail(3, `projectSettingsAbsent at ${settingsPath}`);
        else fail(1, `projectSettingsReadFailed: ${error.message} at ${settingsPath}`);
        read = null;
      }
      if (read !== null) {
        if (read.status !== 'decoded') {
          fail(2, `${read.reason}: ${read.detail ?? ''} at ${settingsPath}`);
        } else {
          const route = routeByName(read.value, name);
          if (route === null) {
            fail(2, `projectSettingsUnknownRoute: ${name} at ${settingsPath}`);
          } else {
            process.stdout.write(`${JSON.stringify({
              name: route.name, harness: route.harness, model: route.model,
              effort: route.effort, profile: route.profile ?? null,
            })}\n`);
          }
        }
      }
    }
  } else if (verb === '--resolve-profile') {
    const [settingsPath, harness, label] = process.argv.slice(3);
    if (!settingsPath || !harness || !label) {
      fail(1, 'projectSettingsProfileFailed: settings path, harness and label are required');
    } else {
      let read;
      try {
        read = readSettingsFile(settingsPath);
      } catch (error) {
        if (error.code === 'ENOENT') fail(3, `projectSettingsAbsent at ${settingsPath}`);
        else fail(1, `projectSettingsReadFailed: ${error.message} at ${settingsPath}`);
        read = null;
      }
      if (read !== null) {
        if (read.status !== 'decoded') {
          fail(2, `${read.reason}: ${read.detail ?? ''} at ${settingsPath}`);
        } else {
          const store = resolveRouteProfile(read.value, harness, label);
          if (store === null) {
            fail(2, `projectSettingsUnknownProfile: ${harness} ${label} at ${settingsPath}`);
          } else {
            process.stdout.write(`${JSON.stringify({ harness, label, store })}\n`);
          }
        }
      }
    }
  } else if (verb === '--subscriptions') {
    const [settingsPath] = process.argv.slice(3);
    if (!settingsPath) {
      fail(1, 'projectSettingsSubscriptionsFailed: settings path is required');
    } else {
      let read;
      try {
        read = readSettingsFile(settingsPath);
      } catch (error) {
        if (error.code === 'ENOENT') fail(3, `projectSettingsAbsent at ${settingsPath}`);
        else fail(1, `projectSettingsReadFailed: ${error.message} at ${settingsPath}`);
        read = null;
      }
      if (read !== null) {
        if (read.status !== 'decoded') {
          fail(2, `${read.reason}: ${read.detail ?? ''} at ${settingsPath}`);
        } else {
          for (const line of subscriptionLines(read.value)) process.stdout.write(`${line}\n`);
        }
      }
    }
  } else {
    fail(1, 'usage: project-settings.mjs --read SETTINGS PROFILES CONTEXT [SESSION HARNESS MODEL EFFORT LABEL STORE] | --save SETTINGS INPUT | --resolve-route SETTINGS NAME | --resolve-profile SETTINGS HARNESS LABEL | --subscriptions SETTINGS');
  }
}
