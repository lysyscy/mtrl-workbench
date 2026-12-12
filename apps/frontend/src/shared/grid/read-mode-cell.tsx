import { useId, useLayoutEffect, useRef, useState } from 'react';
import type { InputHTMLAttributes, ReactNode } from 'react';
import { flushSync } from 'react-dom';
import type { useCellSaveQueue } from '@/shared/api/use-cell-save';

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

export function MissingRowDrafts<D>({ drafts, rowKeys, draftRowKey, label, disabled, cancel }: {
  drafts: Record<string, D>; rowKeys: ReadonlySet<string> | undefined; draftRowKey: (draft: D) => string;
  label: (draft: D) => string; disabled: boolean; cancel: (key: string, draft: D) => void;
}) {
  if (!rowKeys) return null;
  return Object.entries(drafts).filter(([, draft]) => !rowKeys.has(draftRowKey(draft))).map(([key, draft]) => {
    const name = label(draft);
    return <p key={key} className="notice" role="alert">{name}的原记录已不在表中，输入需要处理。
      <button type="button" className="row-button" aria-label={`取消${name}的输入`} disabled={disabled} onClick={() => cancel(key, draft)}>取消本格输入</button>
    </p>;
  });
}

export interface ReadModeCellEditor {
  value: string;
  label: string;
  invalid: boolean;
  change: (value: string) => void;
  commit: (value?: string) => void;
  cancel: () => void;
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

export function ReadModeCell<D extends Draft>({ saves, onSave, onCancel, ...props }: ReadModeCellProps<D>) {
  const draft = saves.drafts[props.cellKey];
  return <Cell key={props.cellKey} {...props} draft={draft} busy={saves.busy} state={readModeCellState(saves, draft)}
    save={onSave ?? (retry => saves.save(props.cellKey, retry))}
    discard={onCancel ?? (() => saves.update(drafts => discardReadModeCellDraft(drafts, props.cellKey)))} />;
}

export function ReadModeTextCell({ label, value, shown, disabled, invalid, inputMode, change, save }: {
  label: string; value: string; shown: string; disabled: boolean; invalid: boolean;
  inputMode?: InputHTMLAttributes<HTMLInputElement>['inputMode']; change: (value: string) => void; save: () => void;
}) {
  const initial = useRef(value);
  return <Cell label={label} value={value} draft={undefined}
    state={{ kind: 'ready' }} busy={false} compactRead disabled={disabled} externalInvalid={invalid} inputMode={inputMode}
    beforeActivate={() => { initial.current = value; return true; }} renderRead={() => shown} onChange={change} save={save}
    discard={() => { if (initial.current !== value) change(initial.current); }} />;
}

type CellProps = Omit<ReadModeCellProps<Draft>, 'cellKey' | 'saves' | 'onSave' | 'onCancel'> & {
  draft: Draft | undefined; state: CellState; busy: boolean; externalInvalid?: boolean;
  save: (retry: boolean) => void; discard: () => void;
};

function Cell({ label, value, draft, state, busy, externalInvalid, onChange, save, discard, disabled,
  allowEditWhileSaving, allowCancelWhileUnknown, compactRead,
  inputMode, placeholder, readDescription, openDatePickerOnClick, beforeActivate, renderRead, renderEditor }: CellProps) {
  const locked = disabled || state.kind === 'unknown';
  const waiting = state.kind === 'saving' && !allowEditWhileSaving;
  const [editing, setEditing] = useState(false);
  const active = editing && !locked;
  const session = useRef<ReturnType<typeof createReadModeCellSession>>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const editor = useRef<HTMLSpanElement>(null);
  const descriptionId = useId();
  const restoreFocus = useRef(false);
  const composing = useRef(false);

  useLayoutEffect(() => () => { session.current?.reset(); }, []);
  useLayoutEffect(() => {
    if (!locked) return;
    session.current?.reset();
    setEditing(false);
  }, [locked]);
  useLayoutEffect(() => {
    if (active) {
      composing.current = false;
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

  const raw = draft?.value ?? value;
  const readValue = active ? value : raw;
  const invalid = state.kind === 'error' || Boolean(externalInvalid);
  const statusText = waiting && !active ? '保存中'
    : state.kind === 'error' || state.kind === 'unknown' && draft ? state.reason : '';
  const canRecover = !locked && !busy;
  const canDiscardUnknown = allowCancelWhileUnknown && state.kind === 'unknown' && draft && !disabled && !busy;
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
      if (event.key === 'Enter' || event.key === ' ') event.stopPropagation();
    }}>
    {renderRead ? renderRead(readValue, !active && Boolean(draft)) : readValue}
    {readDescription && <span id={descriptionId} hidden>{readDescription}</span>}
  </button>;
  if (compactRead && !active && !statusText && !invalid) return readTrigger;

  return <span className="read-mode-cell" data-status={state.kind} onBlur={event => {
    const next = event.relatedTarget;
    if (!composing.current && !(next instanceof Element && event.currentTarget.contains(next))) finish('commit', false);
  }}>
    <span className="read-mode-cell-slot">
      {readTrigger}
      {active && <span ref={editor} className="read-mode-cell-editor"
        onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
        onKeyDown={event => {
          if (event.key !== 'Tab') event.stopPropagation();
          if (event.defaultPrevented) return;
          const action = readModeEditorKey(event.key, {
            active: composing.current, isComposing: event.nativeEvent.isComposing, keyCode: event.keyCode,
          });
          if (!action) return;
          event.preventDefault();
          finish(action, true);
        }}>
        {renderEditor ? renderEditor({ value: raw, label, invalid, change: onChange,
          commit: next => finish('commit', true, next), cancel: () => finish('cancel', true),
        }) : <input type="text" size={1} data-read-mode-select aria-label={label} aria-invalid={invalid || undefined}
          title={state.kind === 'error' ? state.reason : undefined} value={raw}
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
