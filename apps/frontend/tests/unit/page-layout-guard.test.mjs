import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import test from 'node:test';
import { parseAst } from 'vite';

const src = new URL('../../src/', import.meta.url);
const allFiles = readdirSync(src, { recursive: true }).map(file => String(file).replaceAll('\\', '/'));
const read = file => readFileSync(new URL(file, src), 'utf8');
const css = file => read(file).replace(/\/\*[\s\S]*?\*\//g, '');

test('ui.css leaves page fill layout to shared classes', () => {
  assert.doesNotMatch(css('shared/ui/ui.css'), /\.(?:process-page|inventory-page|notices-page)(?![\w-])/);
});

test('page-layout.css owns BoundedGrid styles and loads immediately after ui.css', () => {
  const boundedGrid = /\.bounded-grid(?![\w-])/;
  assert.doesNotMatch(css('shared/ui/business-modal.css'), boundedGrid);
  assert.match(css('app/page-layout.css'), boundedGrid);

  const imports = [...css('app/styles.css').matchAll(/@import\s+['"]([^'"]+)['"]/g)].map(match => match[1]);
  const layout = imports.indexOf('./page-layout.css');
  assert.ok(layout > 0 && imports[layout - 1] === '../shared/ui/ui.css');
  assert.ok(imports.indexOf('../shared/ui/business-modal.css') > layout);
});

function assertPageShell(source, label) {
  const root = source.match(/<(?:div|section|main|article)\b[^<>]*\bdata-page-layout=("\w+"|\{\w+\})[^<>]*>/)?.[0];
  assert.ok(root, `${label} must declare data-page-layout`);
  assert.match(root, /\bclassName=(?:"|\{`)[^"`]*\bpage-shell\s/, label);

  const literal = root.match(/\bdata-page-layout="(\w+)"/)?.[1];
  if (literal) {
    assert.match(literal, /^(?:flow|fill|split)$/, label);
    assert.match(root, new RegExp(`\\bpage-shell--${literal}(?![\\w-])`), label);
    return;
  }

  const mode = root.match(/\bdata-page-layout=\{(\w+)\}/)[1];
  assert.ok(root.includes(`page-shell--\${${mode}}`), `${label} must use the same mode in class and attribute`);
  const layoutMode = "['\"](?:flow|fill|split)['\"]";
  assert.match(source, new RegExp(`\\bconst\\s+${mode}\\s*=\\s*[^;]+\\?\\s*${layoutMode}\\s*:\\s*${layoutMode}\\s*;`), label);
}

test('registered pages and the catch-all explicitly declare their page layout', () => {
  const main = read('app/main.tsx');
  const program = parseAst(main, { lang: 'tsx' });
  const registry = program.body.flatMap(node => node.declarations ?? []).find(node => node.id.name === 'pages');
  assert.equal(registry?.init.type, 'ArrayExpression', 'Could not locate the page registry');
  const entries = registry.init.elements;
  assert.ok(entries.length > 0);

  const entryWrappers = {
    HomeEntry: ['features/home/home', 'HomePage'],
    NoticeEntry: ['features/notices/notices', 'NoticesPage'],
  };
  for (const entry of entries) {
    const route = entry.properties.find(prop => prop.key?.name === 'path')?.value.value;
    const component = entry.properties.find(prop => prop.key?.name === 'component')?.value;
    assert.ok(route && component, 'Each registered page needs a path and component');
    const expression = main.slice(component.start, component.end);
    const lazy = expression.match(/import\(\s*['"](?:\.\/|@\/)([^'"]+)['"]\s*,?\s*\)[\s\S]*?\bdefault:\s*module\.(\w+)/);
    const target = lazy ? lazy.slice(1) : entryWrappers[component.name];
    assert.ok(target, `Could not resolve the registered component for ${route}`);
    const [module, name] = target;
    const source = read(`${module}.tsx`);
    const start = source.indexOf(`export function ${name}(`);
    assert.notEqual(start, -1, `Could not locate ${name} for ${route}`);
    const definition = source.slice(start).split(/\r?\n(?:export )?function \w+\(/)[0];
    assertPageShell(definition, `${route} (${name})`);
  }

  const fallback = main.match(/<Route\s+path="\*"[\s\S]*?\/\s*>/)?.[0];
  assert.ok(fallback?.includes('className="page-view"'), 'The catch-all must use page-view spacing');
  assertPageShell(fallback, 'catch-all route');
});

test('bounded page tables use BoundedGrid and keep scrolling inside the grid', () => {
  const tables = {
    'features/rules/rules.tsx': ['exclusion-rules'],
    'features/rules/jc-rules.tsx': ['jc-ignore-rules'],
    'features/users/users.tsx': ['users'],
    'features/i8/i8.tsx': ['i8-records'],
    'features/oilcard/oilcard-openings.tsx': ['oilcard-openings'],
    'features/mechanical/mechanical-work.tsx': ['mechanical-i6'],
  };
  for (const [file, keys] of Object.entries(tables)) {
    const grids = [...read(file).matchAll(/<([A-Z]\w*)\b[^<>]*?\btable="([^"]+)"/g)];
    for (const key of keys) {
      const renderers = grids.filter(match => match[2] === key).map(match => match[1]);
      assert.deepEqual(renderers, ['BoundedGrid'], `${file}: ${key} must use BoundedGrid`);
    }
  }

  const wrapper = /(?:\.(?:rules-table|users-table|i8-records|oilcard-openings|mechanical-work-table)|#oilcard-opening-details)(?![\w-])/;
  for (const file of allFiles.filter(name => name.endsWith('.css'))) {
    for (const [, selector, declarations] of css(file).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!wrapper.test(selector)) continue;
      assert.doesNotMatch(declarations, /\b(?:max-height|max-block-size)\s*:|\boverflow(?:-y|-block)?\s*:\s*(?:auto|scroll)\b/, `${file}: ${selector.trim()} caps or scrolls the outer table`);
    }
  }
});

test('process matrices use the page height budget without subtracting assumed chrome', () => {
  assert.doesNotMatch(css('features/process/process.css'), /100dvh\s*-\s*104px/);
});

test('split panes stack when the content container reaches 780px', () => {
  const layout = css('app/page-layout.css');
  assert.match(layout, /\.page-shell--split\s*\{[^{}]*container-type:\s*inline-size/);
  assert.match(layout, /@container\s*\(\s*max-width:\s*780px\s*\)\s*\{\s*\.page-split-panels\s+\.wb-split-grid\s*\{[^{}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/);
});

test('native table markup opts into sticky column headers', () => {
  const tableCounts = new Map([
    ['features/equipment/equipment-dialogs.tsx', 1],
    ['shared/history/history-details.tsx', 1],
    ['features/mechanical/mechanical-months.tsx', 3],
    ['features/mechanical/mechanical-project-desk.tsx', 1],
    ['features/oilcard/oilcard-receive-detail.tsx', 2],
  ]);
  for (const file of allFiles.filter(name => name.endsWith('.tsx'))) {
    const tables = [...read(file).matchAll(/<table\b[^>]*>/g)];
    assert.equal(tables.length, tableCounts.get(file) ?? 0, file);
    for (const [tag] of tables) assert.match(tag, /\bclassName="[^"]*\bwb-native-table\b/, file);
  }
  assert.match(css('app/style.css'), /\.wb-native-table thead th\s*\{[^{}]*position:\s*sticky/);
});

test('autoHeight business grids do not trap vertical wheel scrolling', () => {
  const layout = css('app/page-layout.css');
  assert.match(layout, /\.ag-layout-auto-height[^{}]*\{[^{}]*overscroll-behavior-y:\s*auto/);
});

test('length-limited differences have a virtual viewport and short reports retain natural height', () => {
  const process = read('features/process/process.tsx');
  assert.match(process, /autoHeightDiffLimit = 100/);
  assert.match(process, /matrix\?\.diffs\.length \?\? 0\) <= autoHeightDiffLimit \? 'flow' : 'fill'/);
  assert.match(process, /scroll = diffRows\.length > autoHeightDiffLimit/);
  assert.match(process, /scroll \? 'process-grid page-fill-stage' : 'process-grid'/);
  assert.match(process, /domLayout:scroll \? 'normal' : 'autoHeight'/);
});


test('mechanical notice reconciliation keeps matched records in a closed disclosure', () => {
  const months = read('features/mechanical/mechanical-months.tsx');
  assert.match(months, /<details className="recon-section recon-notice-matched">\s*<summary>/);
  const styles = css('features/mechanical/mechanical.css');
  assert.match(styles, /\.recon-notice-tables\s*\{[^{}]*grid-template-columns:\s*repeat\(auto-fit, minmax\(min\(100%, 23rem\), 1fr\)\)/);
});
