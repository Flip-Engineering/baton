#!/usr/bin/env node
// Project settings document for Baton2 issue #703.
//
// One JSON document per project at <project-key>/baton2/settings.json holds
// named route defaults, context module policy and ordered subscription
// profile defaults. Validation is strict: malformed documents, duplicate
// keys, duplicate names and invalid scalar or list values refuse without
// touching the prior file. Saves write a same-directory temporary regular
// file and rename it over the document. Subscription entries carry only the
// accepted #702 fields harness, label and external store reference. Route
// entries may name a profile label and never carry credentials.

import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, realpathSync, renameSync, rmSync, writeFileSync } from 'node:fs';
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
      const parent = stack.at(-1);
      if (parent?.object && parent.expectKey) {
        const key = JSON.parse(text.slice(start, index + 1));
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

function hasControlChars(value) {
  return /[\u0000-\u0008\u000a-\u001f\u007f]/.test(value);
}

function exactKeys(value, names) {
  if (!isPlainObject(value)) return false;
  return Object.keys(value).sort().join('\0') === [...names].sort().join('\0');
}

function validToken(value) {
  return typeof value === 'string' && value.length > 0 && !hasControlChars(value);
}

function validLabel(value) {
  return typeof value === 'string' && /^\S+$/.test(value);
}

function validStore(value) {
  return typeof value === 'string' && value.length > 0 && !/[\u0000-\u0009\u000a-\u001f\u007f]/.test(value);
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
  const key = `${entry.harness}\0${entry.label}`;
  if (seen.has(key)) return `subscriptions[${index}] duplicates ${entry.harness} ${entry.label}`;
  seen.add(key);
  return null;
}

export function decodeSettings(text) {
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

// Legacy compatibility readers used only while settings.json is absent.
export function decodeLegacyProfiles(text) {
  const entries = [];
  for (const raw of text.split('\n')) {
    const line = raw.replace(/\r$/, '');
    if (line.trim() === '') continue;
    const fields = line.split(/ +/);
    if (fields.length < 3) continue;
    const [harness, label, ...store] = fields;
    const storePath = store.join(' ');
    if (!harness || !label || !storePath) continue;
    entries.push({ harness, label, store: storePath });
  }
  return entries;
}

export function decodeLegacyContext(text) {
  let value;
  try {
    value = JSON.parse(text);
  } catch (error) {
    return { status: 'malformed', reason: 'projectPolicyMalformed', detail: error.message };
  }
  if (!isPlainObject(value) || !Array.isArray(value.disabled) || !Array.isArray(value.preferred)) {
    return { status: 'malformed', reason: 'projectPolicyMalformed', detail: null };
  }
  return { status: 'present', disabled: value.disabled, preferred: value.preferred };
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
  const temporary = `${settingsPath}.tmp-${process.pid}`;
  try {
    writeFileSync(temporary, text);
    renameSync(temporary, settingsPath);
  } finally {
    try { rmSync(temporary, { force: true }); } catch {}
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
              fail(2, `${result.reason}: ${result.detail ?? ''} at ${settingsPath}`);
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
    fail(1, 'usage: project-settings.mjs --read SETTINGS PROFILES CONTEXT [SESSION HARNESS MODEL EFFORT LABEL STORE] | --save SETTINGS INPUT | --resolve-route SETTINGS NAME | --subscriptions SETTINGS');
  }
}
