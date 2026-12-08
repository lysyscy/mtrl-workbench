import { useEffectEvent, useId, useLayoutEffect, useRef, useState } from 'react';
import type { InputHTMLAttributes, ReactNode } from 'react';
import { flushSync } from 'react-dom';
import type { useCellSaveQueue } from './use-cell-save';

type Draft = { value: string; error: string };
type Saves<D extends Draft> = Pick<ReturnType<typeof useCellSaveQueue<D, unknown>>,
  'drafts' | 'busy' | 'uncertain' | 'error' | 'save' | 'update'>;

type CellState = { kind: 'ready' | 'saving' } | { kind: 'error' | 'unknown'; reason: string };

export function readModeCellState(saves: Pick<Saves<Draft>, 'busy' | 'uncertain' | 'error'>, draft?: Draft): CellState {
  if (saves.uncertain) return { kind: 'unknown', reason: saves.error || '保存结果待核实，请先重读核对。' };
  if (draft?.error) return { kind: 'error', reason: draft.error };
  return { kind: saves.busy && draft ? 'saving' : 'ready' };
}

export function readModeEditorKey(key: string, composition: { active: boolean; isComposing: boolean; keyCode: number }) {
  if (composition.active || composition.isComposing || composition.keyCode === 229) return;
  if (key === 'Enter') return 'commit';
  if (key === 'Escape') return 'cancel';
}

const overlaySelector = '.ant-select-dropdown, .ant-picker-dropdown, .ant-popover, [data-read-mode-cell-popup]';

export function readModeCellKeepsFocus(cell: Element, relatedTarget: Element | null, pointerTarget: Element | null) {
  // constraint: Clicking a non-focusable popup surface can blur the editor with no relatedTarget.
  const target = relatedTarget ?? pointerTarget;
  return target !== null && (cell.contains(target) || target.closest(overlaySelector) !== null);
}

export function createReadModeCellSession(onActivate: () => void) {
  let phase: 'read' | 'editing' | symbol = 'read';
  return {
    activate(beforeActivate?: () => boolean | Promise<boolean>) {
      if (phase !== 'read') return;
      const request = Symbol();
      phase = request;
      const settle = (approved: boolean) => {
        if (phase !== request) return;
        phase = approved ? 'editing' : 'read';
        if (approved) onActivate();
      };
      try {
        const approval = beforeActivate?.() ?? true;
        if (typeof approval === 'boolean') settle(approval);
        else void approval.then(settle, () => settle(false));
      } catch {
        settle(false);
      }
    },
    finish() {
      if (phase !== 'editing') return false;
      phase = 'read';
      return true;
    },
    reset() { phase = 'read'; },
  };
}

export function discardReadModeCellDraft<D>(drafts: Record<string, D>, cellKey: string) {
  if (!Object.hasOwn(drafts, cellKey)) return drafts;
  const next = { ...drafts };
  delete next[cellKey];
  return next;
}

export interface ReadModeCellEditor {
  value: string;
  label: string;
  invalid: boolean;
  change: (value: string) => void;
  commit: (value?: string) => void;
  cancel: () => void;
  popupOpenChanged: (open: boolean) => void;
}

export interface ReadModeCellProps<D extends Draft> {
  cellKey: string;
  label: string;
  value: string;
  saves: Saves<D>;
  onChange: (value: string) => void;
  onSave?: (retry: boolean) => void;
  onCancel?: () => void;
  disabled?: boolean;
  allowEditWhileSaving?: boolean;
  allowCancelWhileUnknown?: boolean;
  compactRead?: boolean;
  inputMode?: InputHTMLAttributes<HTMLInputElement>['inputMode'];
  placeholder?: string;
  readDescription?: string | undefined;
  openDatePickerOnClick?: boolean;
  beforeActivate?: () => boolean | Promise<boolean>;
  renderRead?: (value: string, hasDraft: boolean) => ReactNode;
  renderEditor?: ((editor: ReadModeCellEditor) => ReactNode) | undefined;
}

export function ReadModeCell<D extends Draft>(props: ReadModeCellProps<D>) {
  return <Cell key={props.cellKey} {...props} />;
}

function Cell<D extends Draft>({ cellKey, label, value, saves, onChange, onSave, onCancel, disabled,
  allowEditWhileSaving, allowCancelWhileUnknown, compactRead,
  inputMode, placeholder, readDescription, openDatePickerOnClick, beforeActivate, renderRead, renderEditor }: ReadModeCellProps<D>) {
  const draft = saves.drafts[cellKey];
  const state = readModeCellState(saves, draft);
  const locked = disabled || state.kind === 'unknown';
  const waiting = state.kind === 'saving' && !allowEditWhileSaving;
  const [editing, setEditing] = useState(false);
  const active = editing && !locked;
  const session = useRef<ReturnType<typeof createReadModeCellSession>>(null);
  const root = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const editor = useRef<HTMLSpanElement>(null);
  const descriptionId = useId();
  const restoreFocus = useRef(false);
  const composing = useRef(false);
  const popupOpen = useRef(false);
  const popupKey = useRef<Event | null>(null);
  const pointerTarget = useRef<Element | null>(null);

  useLayoutEffect(() => () => { session.current?.reset(); }, []);
  useLayoutEffect(() => {
    if (!locked) return;
    session.current?.reset();
    setEditing(false);
  }, [locked]);
  useLayoutEffect(() => {
    if (active) {
      composing.current = false;
      popupOpen.current = false;
      const target = editor.current?.querySelector<HTMLElement>('[data-read-mode-focus]')
        ?? editor.current?.querySelector<HTMLElement>('input:not([type=hidden]):not(:disabled), select, textarea, button, [tabindex="0"]');
      target?.focus({ preventScroll: true });
      if (target instanceof HTMLInputElement && target.hasAttribute('data-read-mode-select')) target.select();
    } else if (restoreFocus.current) {
      restoreFocus.current = false;
      trigger.current?.focus({ preventScroll: true });
    }
  }, [active]);

  function activate() {
    if (locked || waiting) return;
    session.current ??= createReadModeCellSession(() => setEditing(true));
    session.current.activate(beforeActivate);
  }

  function save(retry: boolean) {
    if (onSave) onSave(retry);
    else saves.save(cellKey, retry);
  }

  function discard() {
    if (onCancel) onCancel();
    else saves.update(drafts => discardReadModeCellDraft(drafts, cellKey));
  }

  function finish(action: 'commit' | 'retry' | 'cancel', focusTrigger: boolean, nextValue?: string) {
    if (!active || !session.current?.finish()) return;
    restoreFocus.current = focusTrigger;
    setEditing(false);
    if (action === 'cancel') discard();
    else {
      if (nextValue !== undefined) onChange(nextValue);
      save(action === 'retry');
    }
  }

  const pointerDown = useEffectEvent((event: PointerEvent) => {
    const cell = root.current;
    if (!cell) return;
    pointerTarget.current = event.target instanceof Element ? event.target : null;
    // constraint: After focus leaves for a popup, an outside click may have no editor blur to handle.
    if (!cell.contains(cell.ownerDocument.activeElement) && !composing.current
        && !readModeCellKeepsFocus(cell, null, pointerTarget.current)) finish('commit', false);
  });
  useLayoutEffect(() => {
    if (!active) return;
    const document = root.current?.ownerDocument;
    const clearPointer = () => { pointerTarget.current = null; };
    document?.addEventListener('pointerdown', pointerDown, true);
    document?.addEventListener('pointerup', clearPointer, true);
    document?.addEventListener('pointercancel', clearPointer, true);
    return () => {
      clearPointer();
      document?.removeEventListener('pointerdown', pointerDown, true);
      document?.removeEventListener('pointerup', clearPointer, true);
      document?.removeEventListener('pointercancel', clearPointer, true);
    };
  }, [active]);

  const raw = draft?.value ?? value;
  const readValue = active ? value : raw;
  const invalid = state.kind === 'error';
  const statusText = waiting && !active ? '保存中'
    : state.kind === 'error' || state.kind === 'unknown' && draft ? state.reason : '';
  const canRecover = !locked && !saves.busy;
  const canDiscardUnknown = allowCancelWhileUnknown && state.kind === 'unknown' && draft && !disabled && !saves.busy;
  const readTrigger = <button ref={trigger} type="button" className="read-mode-cell-trigger" aria-label={`编辑${label} ${readValue}`.trimEnd()}
    aria-describedby={readDescription ? descriptionId : undefined}
    title={state.kind === 'unknown' ? state.reason : readValue} aria-invalid={invalid || undefined}
    disabled={locked} aria-disabled={waiting || undefined} data-editing={active || undefined} data-status={compactRead ? state.kind : undefined}
    onClick={event => {
      if (!openDatePickerOnClick || event.detail === 0) { activate(); return; }
      flushSync(activate);
      const input = editor.current?.querySelector('input[type="date"]');
      if (input instanceof HTMLInputElement) input.showPicker?.();
    }} onKeyDown={event => {
      if (!['Enter', ' ', 'F2'].includes(event.key)) return;
      event.stopPropagation();
      if (event.key === 'F2') { event.preventDefault(); activate(); }
    }}>
    {renderRead ? renderRead(readValue, !active && Boolean(draft)) : readValue}
    {readDescription && <span id={descriptionId} hidden>{readDescription}</span>}
  </button>;
  if (compactRead && !active && !statusText && !invalid) return readTrigger;

  return <span ref={root} className="read-mode-cell" data-status={state.kind} onBlur={event => {
    const next = event.relatedTarget instanceof Element ? event.relatedTarget : null;
    if (!composing.current && !readModeCellKeepsFocus(event.currentTarget, next, pointerTarget.current)) finish('commit', false);
  }}>
    <span className="read-mode-cell-slot">
      {readTrigger}
      {active && <span ref={editor} className="read-mode-cell-editor"
        onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
        onKeyDownCapture={event => { popupKey.current = popupOpen.current ? event.nativeEvent : null; }}
        onKeyDown={event => {
          if (event.key !== 'Tab') event.stopPropagation();
          if (event.defaultPrevented || popupKey.current === event.nativeEvent) return;
          const action = readModeEditorKey(event.key, {
            active: composing.current, isComposing: event.nativeEvent.isComposing, keyCode: event.keyCode,
          });
          if (!action) return;
          event.preventDefault();
          finish(action, true);
        }}>
        {renderEditor ? renderEditor({ value: raw, label, invalid, change: onChange,
          commit: next => finish('commit', true, next), cancel: () => finish('cancel', true),
          popupOpenChanged: open => { popupOpen.current = open; },
        }) : <input type="text" size={1} data-read-mode-select aria-label={label} aria-invalid={invalid || undefined}
          title={invalid ? state.reason : undefined} value={raw}
          inputMode={inputMode} placeholder={placeholder} onChange={event => onChange(event.currentTarget.value)} />}
      </span>}
      {statusText && <span className="read-mode-cell-feedback" role={invalid ? 'alert' : 'status'} title={statusText}>{statusText}</span>}
    </span>
    {(state.kind === 'error' || canDiscardUnknown) && <span className="read-mode-cell-recovery">
      {state.kind === 'error' && <button type="button" disabled={!canRecover} onClick={() => active ? finish('retry', true) : save(true)}>重试</button>}
      <button type="button" disabled={!canRecover && !canDiscardUnknown} onClick={() => {
        if (active) finish('cancel', true);
        else { trigger.current?.focus({ preventScroll: true }); discard(); }
      }}>取消</button>
    </span>}
  </span>;
}
