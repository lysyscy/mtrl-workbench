import type { ICellRendererComp, ICellRendererParams } from 'ag-grid-community';

type RendererLifetime = { readonly signal: AbortSignal };
type DomCellRenderer<T, V, C> = {
  render: (gui: HTMLDivElement, params: ICellRendererParams<T, V, C>, lifetime: RendererLifetime) => void;
  update?: (gui: HTMLDivElement, params: ICellRendererParams<T, V, C>, lifetime: RendererLifetime) => void;
};

let activeControls: Set<HTMLElement> | undefined;

function clearControl(control: HTMLElement) {
  control.onclick = null;
  control.onchange = null;
  control.onpointerenter = null;
  control.onpointerleave = null;
}

export function createDomCellRenderer<T, V = unknown, C = unknown>(spec: DomCellRenderer<T, V, C>) {
  return class implements ICellRendererComp<T> {
    private gui!: HTMLDivElement;
    private controller?: AbortController;
    private controls = new Set<HTMLElement>();
    private readonly lifetime: RendererLifetime;

    constructor() {
      const signal = () => (this.controller ??= new AbortController()).signal;
      this.lifetime = { get signal() { return signal(); } };
    }

    init(params: ICellRendererParams<T, V, C>) {
      this.gui = params.eGridCell.ownerDocument.createElement('div');
      this.gui.className = 'grid-dom-cell';
      this.run(spec.render, params);
    }

    getGui() { return this.gui; }

    refresh(params: ICellRendererParams<T, V, C>) {
      if (spec.update) {
        this.run(spec.update, params);
        for (const control of this.controls) {
          if (this.gui.contains(control)) continue;
          clearControl(control);
          this.controls.delete(control);
        }
      } else {
        this.destroy();
        this.gui.replaceChildren();
        this.run(spec.render, params);
      }
      return true;
    }

    destroy() {
      this.controller?.abort();
      delete this.controller;
      for (const control of this.controls) clearControl(control);
      this.controls.clear();
    }

    private run(render: DomCellRenderer<T, V, C>['render'], params: ICellRendererParams<T, V, C>) {
      const previous = activeControls;
      activeControls = this.controls;
      try { render(this.gui, params, this.lifetime); }
      finally { activeControls = previous; }
    }
  };
}

function syncAttribute(element: HTMLElement, name: string, value: string | undefined) {
  if (element.getAttribute(name) === (value ?? null)) return;
  if (value === undefined) element.removeAttribute(name);
  else element.setAttribute(name, value);
}

type NativeButtonOptions = {
  text: string;
  className?: string;
  ariaLabel?: string;
  title?: string;
  disabled?: boolean;
  danger?: boolean;
  small?: boolean;
  dataAttrs?: Readonly<Record<string, string | number | boolean | null | undefined>>;
  onClick?: (event: MouseEvent) => void;
};
const buttonData = new WeakMap<HTMLButtonElement, Set<string>>();

export function syncNativeButton(element: HTMLButtonElement, options: NativeButtonOptions) {
  const className = `grid-native-button ant-btn ant-btn-default ant-btn-variant-outlined ${options.danger ? 'ant-btn-dangerous ant-btn-color-dangerous' : 'ant-btn-color-default'}${options.small ? ' ant-btn-sm' : ''}${options.className ? ' ' + options.className : ''}`;
  if (element.className !== className) element.className = className;
  if (element.type !== 'button') element.type = 'button';
  let label = element.firstElementChild;
  if (!label) {
    label = element.ownerDocument.createElement('span');
    element.replaceChildren(label);
  }
  if (label.textContent !== options.text) label.textContent = options.text;
  if (element.disabled !== Boolean(options.disabled)) element.disabled = Boolean(options.disabled);
  syncAttribute(element, 'aria-label', options.ariaLabel);
  syncAttribute(element, 'title', options.title);
  const previous = buttonData.get(element);
  if (options.dataAttrs || previous) {
    const current = new Set<string>();
    for (const [key, value] of Object.entries(options.dataAttrs ?? {})) {
      const name = key.startsWith('data-') ? key : `data-${key}`;
      if (value == null) continue;
      current.add(name);
      syncAttribute(element, name, String(value));
    }
    for (const name of previous ?? []) if (!current.has(name)) element.removeAttribute(name);
    if (current.size) buttonData.set(element, current);
    else buttonData.delete(element);
  }
  element.onclick = options.onClick ?? null;
  if (options.onClick) activeControls?.add(element);
  return element;
}

export function syncStatusTag(element: HTMLSpanElement, { text, className, title }: { text: string; className?: string; title?: string }) {
  const classes = className ? `ant-tag status-tag ${className}` : 'ant-tag status-tag';
  if (element.className !== classes) element.className = classes;
  if (element.textContent !== text) element.textContent = text;
  syncAttribute(element, 'title', title);
  return element;
}

type NativeCheckboxOptions = {
  checked: boolean;
  disabled?: boolean;
  ariaLabel: string;
  onChange?: (checked: boolean, event: Event) => void;
};

export function syncNativeCheckbox(element: HTMLInputElement, { checked, disabled, ariaLabel, onChange }: NativeCheckboxOptions) {
  if (element.type !== 'checkbox') element.type = 'checkbox';
  if (element.className !== 'grid-native-checkbox ant-checkbox-input') element.className = 'grid-native-checkbox ant-checkbox-input';
  if (element.checked !== checked) element.checked = checked;
  if (element.disabled !== Boolean(disabled)) element.disabled = Boolean(disabled);
  syncAttribute(element, 'role', 'checkbox');
  syncAttribute(element, 'aria-label', ariaLabel);
  element.onchange = onChange ? event => onChange(element.checked, event) : null;
  if (onChange) activeControls?.add(element);
  return element;
}

const ellipsisText = new WeakMap<HTMLSpanElement, string>();
function showFullText(event: PointerEvent) {
  const element = event.currentTarget;
  if (element instanceof HTMLSpanElement) syncAttribute(element, 'title', element.scrollWidth > element.clientWidth + 1 ? ellipsisText.get(element) : undefined);
}
function hideFullText(event: PointerEvent) {
  if (event.currentTarget instanceof HTMLSpanElement) event.currentTarget.removeAttribute('title');
}

export function syncEllipsisSpan(element: HTMLSpanElement, { text, fullText = text, className }: { text: string; fullText?: string; className?: string }) {
  const classes = className ? `grid-ellipsis ${className}` : 'grid-ellipsis';
  if (element.className !== classes) element.className = classes;
  if (element.textContent !== text || ellipsisText.get(element) !== fullText) {
    element.textContent = text;
    ellipsisText.set(element, fullText);
    element.removeAttribute('title');
  }
  element.onpointerenter = showFullText;
  element.onpointerleave = hideFullText;
  activeControls?.add(element);
  return element;
}
