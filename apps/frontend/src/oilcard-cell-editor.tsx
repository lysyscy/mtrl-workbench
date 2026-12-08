import { useEffect, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';

export function commitOilCellOnEnter(event: KeyboardEvent<HTMLInputElement>) {
  if (event.key !== 'Enter' || event.nativeEvent.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  event.currentTarget.blur();
}

export function OilCellEditor({ label, value, disabled, invalid, save, children, popupOnActivate = false, popupTrigger }: {
  label: string;
  value: string;
  disabled: boolean;
  invalid?: boolean;
  popupOnActivate?: boolean;
  popupTrigger?: { label: string; icon: ReactNode } | undefined;
  save?: (() => void) | undefined;
  children: (popupChanged: (open: boolean) => void, openPopup: boolean) => ReactNode;
}) {
  const [editing, setEditing] = useState<'text' | 'popup' | null>(null);
  const popup = useRef(false);
  useEffect(() => {
    if (disabled) {
      popup.current = false;
      setEditing(null);
    }
  }, [disabled]);
  const finish = () => {
    save?.();
    setEditing(null);
  };
  if (editing && !disabled) return <div className="oilcard-active-editor" onBlur={event => {
    const next = event.relatedTarget;
    if (popup.current || next instanceof Element && (event.currentTarget.contains(next) || next.closest('.oilcard-cell-popup'))) return;
    finish();
  }}>{children(open => {
    popup.current = open;
    if (!open) finish();
  }, editing === 'popup')}</div>;
  if (disabled) return <span className="oilcard-cell-value" title={value}>{value}</span>;
  const textTrigger = <button type="button" className="oilcard-cell-value oilcard-edit-trigger" aria-label={`编辑${label}`}
    aria-invalid={invalid || undefined} title={value} onClick={event => {
      const selection = window.getSelection();
      if (selection && !selection.isCollapsed && event.currentTarget.contains(selection.anchorNode)) return;
      popup.current = popupOnActivate;
      setEditing(popupOnActivate ? 'popup' : 'text');
    }}>
    {value}
  </button>;
  return popupTrigger ? <div className="oilcard-date-text">
    {textTrigger}
    <button type="button" className="oilcard-calendar-trigger" aria-label={popupTrigger.label} onClick={() => {
      popup.current = true;
      setEditing('popup');
    }}>{popupTrigger.icon}</button>
  </div> : textTrigger;
}
