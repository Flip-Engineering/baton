// Read the generic project policy through the retained owner-worktree custody reader.
// A present project settings document supplies the policy for the whole project,
// including linked worktrees. A present malformed settings document refuses.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRetainedWorktreeCapture } from './context-worktree-capture.mjs';

// One helper source resolves in both layouts: the source tree keeps it at
// bend2/harness/project-settings.mjs while the installed package stages the
// same bytes beside this script. The source path stays primary. A partial
// staging without the helper keeps the legacy reader: settings authority
// needs the decoder, so the settings branch stays unselected.
const settingsModule = await import('../harness/project-settings.mjs').catch(() => import('./project-settings.mjs').catch(() => null));
const decodeSettings = settingsModule?.decodeSettings ?? null;
const resolveProjectKey = settingsModule?.resolveProjectKey ?? null;
const settingsPathFor = settingsModule?.settingsPathFor ?? null;

const POLICY_RELATIVE_PATH = '.baton/context.json';

function refusal(reason, detail = null) {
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

export function decodePolicy(bytes) {
  let value;
  try {
    value = JSON.parse(bytes);
  } catch (error) {
    return refusal('projectPolicyMalformed', error.message);
  }
  if (hasDuplicateObjectKeys(bytes) || value === null || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).sort().join('\0') !== ['disabled', 'preferred', 'schema'].join('\0')
      || value.schema !== 'baton2-context-project-v1'
      || !Array.isArray(value.disabled) || !Array.isArray(value.preferred)) {
    return refusal('projectPolicyMalformed');
  }
  for (const entries of [value.disabled, value.preferred]) {
    if (entries.some((entry) => typeof entry !== 'string' || entry.length === 0)
        || new Set(entries).size !== entries.length) return refusal('projectPolicyMalformed');
  }
  return Object.freeze({ status: 'decoded', disabled: Object.freeze(value.disabled),
    preferred: Object.freeze(value.preferred) });
}

// The common project settings policy. Null selects the worktree
// .baton/context.json reader. A present settings document is authoritative;
// a present malformed one refuses instead of falling back. A present valid
// document is read through the retained capture, so the sealed descriptors
// identify the admitted common settings file for the owner and project,
// including linked worktrees.
export function observeSettingsPolicy({ owner, worktree } = {}) {
  if (resolveProjectKey === null) return null;
  let key;
  try {
    key = resolveProjectKey(worktree);
  } catch {
    return null;
  }
  const path = settingsPathFor(key);
  let bytes;
  try {
    bytes = readFileSync(path);
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    return refusal('projectPolicySettingsUnavailable', error.message);
  }
  let text;
  try {
    text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch (error) {
    return Object.freeze({ ...refusal('projectSettingsMalformed', error.message), path });
  }
  const decoded = decodeSettings(text);
  if (decoded.status !== 'decoded') {
    return Object.freeze({ ...refusal(decoded.reason, decoded.detail), path });
  }
  const digest = createHash('sha256').update(bytes).digest('hex');
  const retained = createRetainedWorktreeCapture({ owner, worktree,
    packages: [{ id: 'project-settings', path: key,
      artifacts: [{ path: 'baton2/settings.json', sha256: digest }] }] });
  if (retained.status !== 'ready') return refusal(retained.reason, retained.detail);
  const acquisition = retained.capture.forOwner(owner);
  const resolved = acquisition.resolve(path);
  if (resolved.status !== 'resolved' || !resolved.exists) {
    return Object.freeze({ ...refusal('projectSettingsCaptureFailed', resolved.reason ?? null), path });
  }
  const captured = acquisition.read(path);
  if (captured.status !== 'captured') {
    return Object.freeze({ ...refusal('projectSettingsCaptureFailed', captured.reason ?? null), path });
  }
  const sealed = retained.capture.seal(owner);
  if (sealed.status !== 'sealed') return refusal('projectPolicyCaptureFailed', sealed.reason ?? null);
  let retainedText;
  try {
    retainedText = new TextDecoder('utf-8', { fatal: true }).decode(captured.bytes);
  } catch (error) {
    return Object.freeze({ ...refusal('projectSettingsMalformed', error.message), path });
  }
  const retainedDecoded = decodeSettings(retainedText);
  if (retainedDecoded.status !== 'decoded') {
    return Object.freeze({ ...refusal(retainedDecoded.reason, retainedDecoded.detail), path });
  }
  const context = retainedDecoded.value.context;
  return Object.freeze({ status: 'present', owner, worktree: retained.roots[0].path,
    path, sha256: captured.sha256, bytes: retainedText,
    disabled: Object.freeze([...context.disabled]), preferred: Object.freeze([...context.preferred]),
    retainedReadSet: sealed, settings: true });
}

export function observeProjectPolicy({ owner, worktree } = {}) {
  if (typeof owner !== 'string' || owner.length === 0
      || typeof worktree !== 'string' || worktree.length === 0) {
    return refusal('projectPolicyAuthorityMissing');
  }
  const fromSettings = observeSettingsPolicy({ owner, worktree });
  if (fromSettings !== null) return fromSettings;
  const retained = createRetainedWorktreeCapture({ owner, worktree });
  if (retained.status !== 'ready') return refusal(retained.reason, retained.detail);

  const reader = retained.capture.forOwner(owner);
  const requested = `${retained.roots[0].path}/${POLICY_RELATIVE_PATH}`;
  const resolved = reader.resolve(requested);
  if (resolved.status !== 'resolved') {
    retained.capture.seal(owner);
    return refusal('projectPolicyPathUnavailable', resolved.reason ?? null);
  }
  if (resolved.exists !== true) {
    const sealed = retained.capture.seal(owner);
    if (sealed.status !== 'sealed') return refusal('projectPolicyCaptureFailed', sealed.reason ?? null);
    return Object.freeze({ status: 'absent', owner, worktree: retained.roots[0].path,
      path: resolved.identity, marker: 'absent', disabled: Object.freeze([]),
      preferred: Object.freeze([]), retainedReadSet: sealed });
  }

  const captured = reader.read(resolved.identity);
  if (captured.status !== 'captured') {
    retained.capture.seal(owner);
    return refusal('projectPolicyReadFailed', captured.reason ?? null);
  }
  let bytes;
  try {
    bytes = new TextDecoder('utf-8', { fatal: true }).decode(captured.bytes);
  } catch (error) {
    retained.capture.seal(owner);
    return refusal('projectPolicyEncodingInvalid', error.message);
  }
  const sealed = retained.capture.seal(owner);
  if (sealed.status !== 'sealed') return refusal('projectPolicyCaptureFailed', sealed.reason ?? null);
  const policy = decodePolicy(bytes);
  if (policy.status !== 'decoded') return policy;
  return Object.freeze({ status: 'present', owner, worktree: retained.roots[0].path,
    path: captured.identity, sha256: captured.sha256, bytes,
    disabled: policy.disabled, preferred: policy.preferred, retainedReadSet: sealed });
}
