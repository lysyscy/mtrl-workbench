import { useId, useLayoutEffect, useRef } from 'react';
import { noticeAmountKey } from './notice-cell-save';
import type { useNoticeCellSaves } from './notice-cell-save';
import { money, noticeAmountLabels } from './notices-api';
import type { NoticeRow } from './notices-api';

type Cells = ReturnType<typeof useNoticeCellSaves>['cells'];
const fields = ['stat_settle', 'stat_paid'] as const;

export function hasStatisticsOverride(row: NoticeRow) {
  return fields.some(field => row.edited_fields.includes(field));
}

export function NoticeStatistics({ row, trigger, cells, close }: {
  row: NoticeRow; trigger: HTMLButtonElement; cells: Cells; close: () => void;
}) {
  const popup = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const panel = popup.current;
    if (!panel || !trigger.isConnected) return;
    panel.showPopover({ source: trigger });
    trigger.setAttribute('aria-expanded', 'true');
    return () => {
      if (panel.matches(':popover-open')) panel.hidePopover();
      trigger.setAttribute('aria-expanded', 'false');
    };
  }, [trigger]);

  return <div ref={popup} popover="auto" role="dialog" aria-labelledby={titleId} className="notice-statistics-popover"
    onToggle={event => { if (event.newState === 'closed') close(); }}>
    <div className="notice-statistics-heading">
      <strong id={titleId}>调整统计口径</strong>
      <button type="button" className="row-button" onClick={() => popup.current?.hidePopover()}>关闭</button>
    </div>
    <p>{row.bill_no}，审批金额 {money(row.amount_approved)} 元</p>
    {fields.map(field => {
      const label = noticeAmountLabels[field];
      if (row.category === 'jc' && field === 'stat_settle') return <div key={field} className="notice-statistics-field">
        <span>{label}</span><span>不参与统计</span>
      </div>;
      const key = noticeAmountKey(row.notice_id, field);
      const draft = cells.drafts[key];
      const error = !cells.uncertain && draft?.error;
      const inputId = `${titleId}-${field}`;
      const source = field === 'stat_settle' ? '审批金额' : '有效流水';
      const overridden = row.edited_fields.includes(field);
      return <div key={field} className="notice-statistics-field">
        <label htmlFor={inputId}>{label}</label>
        <input id={inputId} aria-label={`${row.bill_no}${label}`} inputMode="decimal"
          aria-invalid={Boolean(error)} aria-describedby={`${inputId}-source${error ? ` ${inputId}-error` : ''}`}
          disabled={cells.disabled || cells.uncertain} value={draft?.value ?? row[field]}
          onChange={event => cells.change(row, field, event.currentTarget.value)} onBlur={() => cells.save(key)}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === 'Enter') { event.preventDefault(); cells.save(key, true); }
            if (event.key === 'Escape' && draft) { event.preventDefault(); cells.cancel(key); }
          }} />
        <div id={`${inputId}-source`} className="notice-statistics-source">
          {overridden ? `人工覆盖，自动口径随${source}` : `随${source}`}
        </div>
        {error && <div className="notice-statistics-error" role="alert" id={`${inputId}-error`}>
          <span>{error}</span>
          <button type="button" className="row-button" disabled={cells.busy || cells.disabled} onClick={() => cells.save(key, true)}>重试</button>
          <button type="button" className="row-button" disabled={cells.busy} onClick={() => cells.cancel(key)}>取消</button>
        </div>}
      </div>;
    })}
  </div>;
}
