import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

const root = new URL('../../', import.meta.url).pathname;
const oxlint = new URL('../../node_modules/oxlint/bin/oxlint', import.meta.url);

function lint(name, source) {
  const dir = mkdtempSync(join(tmpdir(), 'object-string-'));
  const file = join(dir, name);
  writeFileSync(file, source);
  const result = spawnSync(process.execPath, [oxlint.pathname, '--deny-warnings', '--config', '.oxlintrc.json', '--', file], {
    cwd: root, encoding: 'utf8',
  });
  rmSync(dir, { recursive: true, force: true });
  return result;
}

const historical = `
export function label(value: unknown): unknown {
  const label = typeof value === 'object' && value !== null || typeof value === 'function' ? String(value) : value ?? '';
  return label;
}
`;

const repaired = `
export function label(value: unknown): string {
  const label = typeof value === 'object' && value !== null || typeof value === 'function' ? '' : String(value ?? '');
  return label;
}
`;

const guarded = `
export function params(value: unknown): string {
  if (typeof value === 'object' || typeof value === 'function') throw new Error('查询参数格式不正确。');
  return String(value);
}
`;

const braced = `
export function label(value: unknown): string {
  if (typeof value === 'object' && value !== null || typeof value === 'function') return String(value);
  return '';
}
`;

test('object stringification lint rejects the column measurement regression', () => {
  const result = lint('historical.ts', historical);
  assert.equal(result.status, 1);
  assert.match(result.stdout, /no-object-stringification/);
  assert.match(result.stdout, /String\(\) on an object or function/);
});

test('object stringification lint allows an empty object branch and a prior rejection', () => {
  for (const source of [repaired, guarded]) {
    const result = lint('allowed.ts', source);
    assert.equal(result.status, 0, result.stdout + result.stderr);
  }
});

test('object stringification lint rejects the same conversion inside a block', () => {
  const result = lint('braced.ts', braced);
  assert.equal(result.status, 1);
  assert.match(result.stdout, /no-object-stringification/);
});
