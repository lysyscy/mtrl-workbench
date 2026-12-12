import assert from 'node:assert/strict';
import test from 'node:test';
import { createDomCellRenderer, syncEllipsisSpan, syncNativeButton, syncNativeCheckbox, syncStatusTag } from '../../src/shared/grid/grid-cell-dom.ts';

class Element extends EventTarget {
  attributes = new Map();
  children = [];
  className = '';
  textContent = '';
  type = '';
  disabled = false;
  checked = false;
  constructor(tagName) {
    super();
    this.tagName = tagName;
  }
  ownerDocument = { createElement: tagName => new Element(tagName) };
  get firstElementChild() { return this.children[0] ?? null; }
  contains(node) { return this === node || this.children.some(child => child.contains(node)); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  click() { if (!this.disabled) this.onclick?.(new Event('click')); }
}

test('native button refresh preserves nodes and removes stale callback, data, title and accessibility state', () => {
  const events = [];
  const sync = (button, row) => syncNativeButton(button, {
    text: row.label, ...(row.id === 1 ? { title: '提示', ariaLabel: '操作一', dataAttrs: { id: 1, 'data-location': 'grid' }, danger: true } : {}),
    small: true, disabled: row.disabled, onClick: () => events.push(row.id),
  });
  const Renderer = createDomCellRenderer({
    render(gui, {data}) { gui.replaceChildren(sync(gui.ownerDocument.createElement('button'), data)); },
    update(gui, {data}) { sync(gui.firstElementChild, data); },
  });
  const eGridCell = new Element('div');
  const renderer = new Renderer();
  renderer.init({ eGridCell, data: { id: 1, label: '删除' } });
  const gui = renderer.getGui(), button = gui.firstElementChild, label = button.firstElementChild;
  assert.match(button.className, /ant-btn-default.*ant-btn-dangerous.*ant-btn-sm/);
  assert.equal(button.type, 'button');
  assert.equal(button.getAttribute('aria-label'), '操作一');
  assert.equal(button.getAttribute('title'), '提示');
  assert.equal(button.getAttribute('data-id'), '1');
  button.click();
  assert.equal(renderer.refresh({ eGridCell, data: {id: 2, label: '恢复', disabled: true} }), true);
  assert.equal(renderer.getGui(), gui);
  assert.equal(gui.firstElementChild, button);
  assert.equal(button.firstElementChild, label);
  assert.equal(label.textContent, '恢复');
  assert.doesNotMatch(button.className, /ant-btn-dangerous/);
  assert.equal(button.getAttribute('data-id'), null);
  assert.equal(button.getAttribute('data-location'), null);
  assert.equal(button.getAttribute('aria-label'), null);
  assert.equal(button.getAttribute('title'), null);
  button.click();
  renderer.refresh({ eGridCell, data: {id: 3, label: '启用', disabled: false} });
  button.click();
  renderer.destroy();
  button.click();
  assert.deepEqual(events, [1, 3]);
});

test('render-only refresh resets child state and disposes scoped event listeners', () => {
  const counts = [];
  const Renderer = createDomCellRenderer({
    render(gui, {value}, {signal}) {
      gui.addEventListener('click', () => counts.push(value), {signal});
      gui.replaceChildren(syncNativeButton(gui.ownerDocument.createElement('button'), {text: value, onClick: () => counts.push(value)}));
    },
  });
  const renderer = new Renderer(), eGridCell = new Element('div');
  renderer.init({ eGridCell, value: 'first' });
  const gui = renderer.getGui(), old = gui.firstElementChild;
  gui.dispatchEvent(new Event('click'));
  assert.equal(renderer.refresh({ eGridCell, value: 'second' }), true);
  assert.equal(renderer.getGui(), gui);
  old.click();
  assert.equal(gui.firstElementChild.firstElementChild.textContent, 'second');
  gui.dispatchEvent(new Event('click'));
  renderer.destroy();
  gui.dispatchEvent(new Event('click'));
  assert.deepEqual(counts, ['first', 'second']);
});

test('each replaced button is released while the active button keeps working', () => {
  const calls = [];
  function replace(gui, {value}) {
    gui.replaceChildren(syncNativeButton(gui.ownerDocument.createElement('button'), {
      text: String(value), onClick: () => calls.push(value),
    }));
  }
  const Renderer = createDomCellRenderer({render: replace, update: replace});
  const renderer = new Renderer(), eGridCell = new Element('div'), detached = [];
  renderer.init({eGridCell, value: 0});
  const reusedHandler = () => {};
  for (let value = 1; value <= 100; value++) {
    const previous = renderer.getGui().firstElementChild;
    renderer.refresh({eGridCell, value});
    assert.equal(previous.onclick, null);
    previous.click();
    renderer.getGui().firstElementChild.click();
    previous.onclick = reusedHandler;
    detached.push(previous);
  }
  assert.deepEqual(calls, Array.from({length: 100}, (_, index) => index + 1));
  renderer.destroy();
  assert.equal(renderer.getGui().firstElementChild.onclick, null);
  assert.ok(detached.every(button => button.onclick === reusedHandler));
});

test('checkbox uses native checked state and accessible name, and status tags update their classes', () => {
  const checkbox = new Element('input'), changes = [];
  syncNativeCheckbox(checkbox, { checked: true, ariaLabel: '勾选合计', onChange: checked => changes.push(checked) });
  assert.equal(checkbox.type, 'checkbox');
  assert.equal(checkbox.getAttribute('role'), 'checkbox');
  assert.equal(checkbox.getAttribute('aria-label'), '勾选合计');
  assert.equal(checkbox.checked, true);
  checkbox.checked = false;
  checkbox.onchange(new Event('change'));
  assert.deepEqual(changes, [false]);
  syncNativeCheckbox(checkbox, { checked: true, disabled: true, ariaLabel: '勾选新行' });
  assert.equal(checkbox.disabled, true);
  assert.equal(checkbox.checked, true);
  assert.equal(checkbox.onchange, null);
  assert.equal(checkbox.getAttribute('aria-label'), '勾选新行');

  const tag = new Element('span');
  syncStatusTag(tag, { text: '待处理', className: 'status-pending', title: '需要确认' });
  assert.equal(tag.className, 'ant-tag status-tag status-pending');
  assert.equal(tag.getAttribute('title'), '需要确认');
  syncStatusTag(tag, { text: '完成', className: 'status-positive' });
  assert.equal(tag.className, 'ant-tag status-tag status-positive');
  assert.equal(tag.getAttribute('title'), null);
  assert.equal(tag.textContent, '完成');
});

test('ellipsis checks overflow on hover and clears tooltip when content fits or changes', t => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'HTMLSpanElement');
  Object.defineProperty(globalThis, 'HTMLSpanElement', { value: Element, configurable: true });
  t.after(() => { if (descriptor) Object.defineProperty(globalThis, 'HTMLSpanElement', descriptor); else delete globalThis.HTMLSpanElement; });
  const span = new Element('span');
  let reads = 0;
  span.clientWidth = 50;
  Object.defineProperty(span, 'scrollWidth', { get: () => { reads++; return 100; } });
  syncEllipsisSpan(span, { text: '可见文字', fullText: '完整原文', className: 'detail' });
  assert.equal(reads, 0);
  assert.equal(span.className, 'grid-ellipsis detail');
  span.onpointerenter({ currentTarget: span });
  assert.equal(span.getAttribute('title'), '完整原文');
  span.onpointerleave({ currentTarget: span });
  assert.equal(span.getAttribute('title'), null);
  span.clientWidth = 101;
  span.onpointerenter({ currentTarget: span });
  assert.equal(span.getAttribute('title'), null);
  syncEllipsisSpan(span, { text: '更新后' });
  assert.equal(span.textContent, '更新后');
  assert.equal(reads, 2);
});
