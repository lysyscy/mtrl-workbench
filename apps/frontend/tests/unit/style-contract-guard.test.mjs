import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';

const src = new URL('../../src/', import.meta.url);
const files = readdirSync(src, { recursive: true }).map(file => file.replaceAll('\\', '/')).sort();
const read = file => readFileSync(new URL(file, src), 'utf8');
const css = file => read(file).replace(/\/\*[\s\S]*?\*\//g, '');
const sheets = files.filter(file => file.endsWith('.css'));
const rules = file => [...css(file).matchAll(/([^{}]+)\{([^{}]*)\}/g)];

test('style contract: colors are supplied by theme variables', () => {
  const literals = /#[\da-f]{3,8}(?![\w-])|(?<![\w-])(?:rgba?\s*\(|white(?![\w-]))/gi;
  const hits = [];
  for (const file of sheets) {
    for (const [rule, , declarations] of rules(file)) {
      hits.push(...Array.from(declarations.matchAll(literals), () => [file, rule.trim()]));
    }
  }

  assert.deepEqual(hits, []);
});

test('style contract: styles.css loads every component sheet and only main imports CSS', () => {
  const stylesDir = new URL('app/', src);
  const imports = [...css('app/styles.css').matchAll(/@import\s+['"]([^'"]+)['"]/g)].map(match =>
    new URL(match[1], stylesDir).pathname.slice(src.pathname.length),
  );
  assert.deepEqual(imports.sort(), sheets.filter(file => file !== 'app/styles.css'));

  const componentImports = [];
  for (const file of files.filter(name => /\.tsx?$/.test(name))) {
    for (const [, path] of read(file).matchAll(/\b(?:from\s+|import\s*(?:\(\s*)?)['"]([^'"]+\.css(?:\?[^'"]*)?)['"]/g)) {
      componentImports.push([file, path]);
    }
  }
  assert.deepEqual(componentImports, [['app/main.tsx', './styles.css']]);
});
