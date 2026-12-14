import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { parseAst } from 'vite';

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../..');
const mainPath = path.join(repoRoot, 'apps/frontend/src/app/main.tsx');
const featuresDir = path.join(repoRoot, '.agents/skills/verify-mtrl-workbench/features');
const readmePath = path.join(featuresDir, 'README.md');
const frontendTestsDir = path.join(repoRoot, 'apps/frontend/tests');

function extractMainRoutes(source) {
  const program = parseAst(source, { lang: 'tsx' });
  const registry = program.body.flatMap(node => node.declarations ?? []).find(node => node.id?.name === 'pages');
  assert.equal(registry?.init?.type, 'ArrayExpression', 'Could not locate pages registry in apps/frontend/src/app/main.tsx');
  return registry.init.elements.map(entry => {
    const prop = entry.properties.find(item => item.key?.name === 'path');
    return prop?.value?.value;
  }).filter(Boolean).sort();
}

function parseFeatureMap(markdown) {
  const entries = [];
  for (const line of markdown.split(/\r?\n/)) {
    const match = line.match(/^\|\s*\[[^\]]+\]\(([^)]+\.md)\)\s*\|\s*`([^`]+)`\s*\|\s*([^|]+?)\s*\|$/);
    if (!match) continue;
    const [, docFile, rawRoute, rawTests] = match;
    const route = rawRoute.split('?')[0];
    const testFiles = [...rawTests.matchAll(/`([^`]+\.py)`/g)].map(item => item[1]);
    entries.push({ docFile, route, testFiles });
  }
  return entries;
}

function validateVerifyMap({ mainRoutes, mapEntries, siblingDocs, existingTestFiles }) {
  const errors = [];
  const mappedRoutes = new Set(mapEntries.map(entry => entry.route));
  const mainRouteSet = new Set(mainRoutes);

  for (const route of mainRoutes) {
    if (!mappedRoutes.has(route)) {
      errors.push(
        `Route "${route}" in apps/frontend/src/app/main.tsx is missing from .agents/skills/verify-mtrl-workbench/features/README.md — add a table row and sibling features/<name>.md.`,
      );
    }
  }
  for (const entry of mapEntries) {
    if (!mainRouteSet.has(entry.route)) {
      errors.push(
        `Route "${entry.route}" in .agents/skills/verify-mtrl-workbench/features/README.md does not exist in apps/frontend/src/app/main.tsx.`,
      );
    }
    if (!siblingDocs.has(entry.docFile)) {
      errors.push(
        `Doc "${entry.docFile}" linked in .agents/skills/verify-mtrl-workbench/features/README.md is missing under .agents/skills/verify-mtrl-workbench/features/.`,
      );
    }
    for (const testFile of entry.testFiles) {
      if (!existingTestFiles.has(testFile)) {
        errors.push(
          `Browser test "${testFile}" in .agents/skills/verify-mtrl-workbench/features/README.md does not exist under apps/frontend/tests/.`,
        );
      }
    }
  }

  const listedDocs = new Set(mapEntries.map(entry => entry.docFile));
  for (const doc of siblingDocs) {
    if (!listedDocs.has(doc)) {
      errors.push(
        `Sibling feature doc "${doc}" under .agents/skills/verify-mtrl-workbench/features/ is not indexed in features/README.md.`,
      );
    }
  }
  return errors;
}

test('verify-mtrl-workbench feature map stays 1:1 with main.tsx routes, sibling docs, and browser pytest files', () => {
  const mainRoutes = extractMainRoutes(fs.readFileSync(mainPath, 'utf8'));
  const mapEntries = parseFeatureMap(fs.readFileSync(readmePath, 'utf8'));
  const siblingDocs = new Set(
    fs.readdirSync(featuresDir).filter(name => name.endsWith('.md') && name !== 'README.md'),
  );
  const existingTestFiles = new Set(
    fs.readdirSync(frontendTestsDir).filter(name => name.endsWith('.py')),
  );

  const errors = validateVerifyMap({ mainRoutes, mapEntries, siblingDocs, existingTestFiles });
  assert.deepEqual(errors, [], errors.join('\n'));
});

test('verify-mtrl-workbench map guard catches real past drift (unmapped routes and missing test files)', () => {
  const errors = validateVerifyMap({
    mainRoutes: ['/', '/i8', '/users'],
    mapEntries: [{ docFile: 'home-todos.md', route: '/', testFiles: ['test_home.py', 'test_missing.py'] }],
    siblingDocs: new Set(['home-todos.md', 'orphan.md']),
    existingTestFiles: new Set(['test_home.py']),
  });
  assert.ok(errors.some(msg => msg.includes('"/i8"') && msg.includes('features/README.md')));
  assert.ok(errors.some(msg => msg.includes('"/users"') && msg.includes('features/README.md')));
  assert.ok(errors.some(msg => msg.includes('test_missing.py')));
  assert.ok(errors.some(msg => msg.includes('orphan.md')));
});
