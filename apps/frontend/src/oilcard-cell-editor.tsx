import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';

export function commitOilCellOnEnter(event: KeyboardEvent<HTMLInputElement>) {
  if (event.key !== 'Enter' || event.nativeEvent.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  event.currentTarget.blur();
}

export function OilCellEditor({ label, value, disabled, invalid, save, children, popupOnActivate = false }: {
  label: string;
  value: string;
  disabled: boolean;
  invalid?: boolean;
  popupOnActivate?: boolean;
  save?: () => void;
  children: (popupChanged: (open: boolean) => void) => ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const popup = useRef(false);
  useEffect(() => {
    if (disabled) {
      popup.current = false;
      setEditing(false);
    }
  }, [disabled]);
  const finish = () => {
    save?.();
    setEditing(false);
  };
  if (editing && !disabled) return <div className="oilcard-active-editor" onBlur={event => {
    const next = event.relatedTarget;
    if (popup.current || next instanceof Element && (event.currentTarget.contains(next) || next.closest('.oilcard-cell-popup'))) return;
    finish();
  }}>{children(open => {
    popup.current = open;
    if (!open) finish();
  })}</div>;
  if (disabled) return <span className="oilcard-cell-value" title={value}>{value || '—'}</span>;
  return <button type="button" className="oilcard-cell-value oilcard-edit-trigger" aria-label={`编辑${label}`}
    aria-invalid={invalid || undefined} title={value} onClick={event => {
      const selection = window.getSelection();
      if (selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)) return;
      popup.current = popupOnActivate;
      setEditing(true);
    }}>
    {value || '—'}
  </button>;
}
