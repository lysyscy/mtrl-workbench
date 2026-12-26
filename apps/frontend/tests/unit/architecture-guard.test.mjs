import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { parseAst } from 'vite';

const srcDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../src');

function listSourceModules() {
  return fs.readdirSync(srcDir, { recursive: true })
    .map(name => String(name).replaceAll('\\', '/'))
    .filter(name => /\.(?:ts|tsx)$/.test(name) && !name.endsWith('.d.ts'))
    .sort();
}

function resolveImportTarget(fromRel, specifier, moduleSet) {
  if (!specifier || (!specifier.startsWith('.') && !specifier.startsWith('@/'))) return null;
  if (specifier.endsWith('.css')) return null;
  const raw = specifier.startsWith('@/')
    ? specifier.slice(2)
    : path.posix.normalize(path.posix.join(path.posix.dirname(fromRel), specifier));
  const candidates = [raw, `${raw}.ts`, `${raw}.tsx`, `${raw}/index.ts`, `${raw}/index.tsx`];
  for (const candidate of candidates) {
    if (moduleSet.has(candidate)) return candidate;
  }
  return null;
}

function collectSpecifiers(source, relPath) {
  const ast = parseAst(source, { lang: relPath.endsWith('.tsx') ? 'tsx' : 'ts' });
  const specifiers = [];
  let hasExportAll = false;

  const visit = node => {
    if (!node || typeof node !== 'object') return;
    if (node.type === 'ImportDeclaration' && typeof node.source?.value === 'string') {
      specifiers.push(node.source.value);
    } else if (node.type === 'ExportNamedDeclaration' && typeof node.source?.value === 'string') {
      specifiers.push(node.source.value);
    } else if (node.type === 'ExportAllDeclaration') {
      hasExportAll = true;
      if (typeof node.source?.value === 'string') specifiers.push(node.source.value);
    } else if (node.type === 'ImportExpression' && node.source?.type === 'Literal' && typeof node.source.value === 'string') {
      specifiers.push(node.source.value);
    }
    for (const value of Object.values(node)) {
      if (Array.isArray(value)) {
        for (const item of value) visit(item);
      } else if (value && typeof value === 'object' && 'type' in value) {
        visit(value);
      }
    }
  };
  visit(ast);
  return { specifiers, hasExportAll };
}

function findStronglyConnectedComponents(graph) {
  let index = 0;
  const indices = new Map();
  const lowlink = new Map();
  const stack = [];
  const onStack = new Set();
  const cycles = [];

  function strongConnect(node) {
    indices.set(node, index);
    lowlink.set(node, index);
    index += 1;
    stack.push(node);
    onStack.add(node);

    for (const next of graph.get(node) ?? []) {
      if (!indices.has(next)) {
        strongConnect(next);
        lowlink.set(node, Math.min(lowlink.get(node), lowlink.get(next)));
      } else if (onStack.has(next)) {
        lowlink.set(node, Math.min(lowlink.get(node), indices.get(next)));
      }
    }

    if (lowlink.get(node) === indices.get(node)) {
      const component = [];
      let member;
      do {
        member = stack.pop();
        onStack.delete(member);
        component.push(member);
      } while (member !== node);
      if (component.length > 1 || (graph.get(node)?.has(node) ?? false)) {
        cycles.push(component.sort());
      }
    }
  }

  for (const node of graph.keys()) {
    if (!indices.has(node)) strongConnect(node);
  }
  return cycles;
}

const modules = listSourceModules();
const moduleSet = new Set(modules);
const graph = new Map();
const exportAllFiles = [];

for (const rel of modules) {
  const source = fs.readFileSync(path.join(srcDir, rel), 'utf8');
  const { specifiers, hasExportAll } = collectSpecifiers(source, rel);
  if (hasExportAll) exportAllFiles.push(rel);
  const targets = new Set();
  for (const spec of specifiers) {
    const resolved = resolveImportTarget(rel, spec, moduleSet);
    if (resolved) targets.add(resolved);
  }
  graph.set(rel, targets);
}

test('architecture guard: no flat business files remain at src root', () => {
  const rootBusinessFiles = fs.readdirSync(srcDir, { withFileTypes: true })
    .filter(entry => entry.isFile() && !entry.name.endsWith('.d.ts'))
    .map(entry => entry.name)
    .sort();
  assert.deepEqual(rootBusinessFiles, []);
});

test('architecture guard: no wildcard export * barrels exist', () => {
  assert.deepEqual(exportAllFiles, [], `Forbidden export * barrel found in: ${exportAllFiles.join(', ')}`);
});

test('architecture guard: shared/ never imports features/ or app/', () => {
  const violations = [];
  for (const [from, targets] of graph.entries()) {
    if (!from.startsWith('shared/')) continue;
    for (const target of targets) {
      if (target.startsWith('features/') || target.startsWith('app/')) {
        violations.push(`${from} -> ${target}`);
      }
    }
  }
  assert.deepEqual(violations, [], `Forbidden shared outward imports:\n${violations.join('\n')}`);
});

test('architecture guard: features/ never imports app/ and cross-feature imports go only through public.ts', () => {
  const violations = [];
  for (const [from, targets] of graph.entries()) {
    if (!from.startsWith('features/')) continue;
    const fromDomain = from.split('/')[1];
    for (const target of targets) {
      if (target.startsWith('app/')) {
        violations.push(`${from} -> ${target} (features must not import app)`);
        continue;
      }
      if (target.startsWith('features/')) {
        const targetDomain = target.split('/')[1];
        if (targetDomain !== fromDomain && target !== `features/${targetDomain}/public.ts`) {
          violations.push(`${from} -> ${target} (must import via features/${targetDomain}/public.ts)`);
        }
      }
    }
  }
  assert.deepEqual(violations, [], `Forbidden feature boundary crossings:\n${violations.join('\n')}`);
});

test('architecture guard: module dependency graph has zero cycles', () => {
  const cycles = findStronglyConnectedComponents(graph);
  assert.deepEqual(cycles, [], `Found circular dependency SCCs:\n${cycles.map(c => c.join(' <-> ')).join('\n')}`);
});

test('architecture guard: notices.tsx stays within 400 lines after hotspot split', () => {
  const noticesPath = path.join(srcDir, 'features/notices/notices.tsx');
  const lines = fs.readFileSync(noticesPath, 'utf8').split(/\r?\n/).length;
  assert.ok(lines <= 400, `notices.tsx has ${lines} lines (limit: 400)`);
});

test('architecture guard: every src module is reachable from app/main.tsx', () => {
  const entry = 'app/main.tsx';
  assert.ok(moduleSet.has(entry), `Missing frontend entry module: ${entry}`);
  const reachable = new Set([entry]);
  const queue = [entry];
  while (queue.length > 0) {
    const current = queue.shift();
    for (const next of graph.get(current) ?? []) {
      if (!reachable.has(next)) {
        reachable.add(next);
        queue.push(next);
      }
    }
  }
  const unreachable = modules.filter(rel => !reachable.has(rel));
  assert.deepEqual(
    unreachable,
    [],
    `Unreachable frontend modules (wire into app/main.tsx graph or delete dead files/scaffolds):\n${unreachable.join('\n')}`,
  );
});
