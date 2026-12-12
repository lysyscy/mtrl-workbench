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

test('style contract: sections and sticky table headers require explicit classes', () => {
  for (const file of ['app/style.css', 'app/ui-theme.css']) {
    for (const [, selectors, declarations] of rules(file)) {
      for (const selector of selectors.split(',').map(value => value.trim())) {
        assert.doesNotMatch(selector, /(?:^|[\s>+~])section$/, file + ' styles an unclassed section');
        if (/(?:^|\s)th$/.test(selector) && /\bposition\s*:\s*sticky\b/.test(declarations)) {
          assert.equal(selector, '.wb-native-table thead th');
        }
      }
    }
  }
});

test('style contract: deferred and mounted contract payment methods share control and tag geometry', () => {
  const controls = ['.contracts-grid .contract-scroll-method', '.contracts-grid .contract-inline-select'];
  const sheet = rules('features/contracts/contracts.css');
  for (const [suffix, required] of [
    ['', ['height:var(--control-sm)', 'min-height:var(--control-sm)', 'padding-inline:calc(4px * var(--fscale))',
      'line-height:1.5', 'align-items:center', 'box-sizing:border-box']],
    [' .enum-tag', ['margin:0', 'padding:0 0.25em', 'line-height:1.4']],
  ]) {
    const shared = sheet.find(([, names]) => {
      const selectors = names.split(',').map(name => name.trim().replace(/\s+/g, ' '));
      return controls.every(control => selectors.includes(control + suffix));
    });
    assert.ok(shared, `Missing shared payment method rule for ${suffix.trim() || 'control'}`);
    const declarations = shared[2].trim().split(/\s*;\s*/).map(value =>
      value.replace(/\s*:\s*/, ':').replace(/\s+/g, ' ').replace(/(?<=[: ])\.(?=\d)/g, '0.'));
    for (const declaration of required) assert.ok(declarations.includes(declaration), declaration);
  }
});

test('style contract: domain classes have one owner', () => {
  const owners = {
    'contract-selection': [],
    'contract-inline-editor': ['features/contracts/contract-subtables.css'],
    'flow-revoke': ['shared/ui/business-modal.css'],
    'jc-bulk-selection': ['features/contracts/contracts.css'],
    'notice-contract-summary': ['features/notices/notice-contract.css'],
  };
  for (const [className, expected] of Object.entries(owners)) {
    const selector = new RegExp('\\.' + className + '(?![\\w-])');
    assert.deepEqual(sheets.filter(file => rules(file).some(([, names]) => selector.test(names))), expected, className);
  }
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
