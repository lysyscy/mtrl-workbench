import { createContext, useContext, useEffect, useLayoutEffect, useMemo, useRef, type Dispatch, type RefObject, type SetStateAction } from 'react';
import Button from 'antd/es/button';
import type { ColDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import type { useAmountComparator } from '@/shared/api/use-amount-comparator';
import { fixedWidth } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import type { WidthMeasure } from '@/shared/grid/grid-content-widths';
import { createDomCellRenderer, syncEllipsisSpan, syncNativeButton, syncStatusTag } from '@/shared/grid/grid-cell-dom';
import { ReadModeCell } from '@/shared/grid/read-mode-cell';
import { archiveLabel, categories, cents, decimal, live, money, moneyKeys, selectable, total } from './notices-api';
import type { MoneyKey, NoticeRow } from './notices-api';
import { noticeAmountKey } from './notice-cell-save';
import { hasStatisticsOverride } from './notice-statistics';
import type { Draft } from './notice-maintenance';
import { paymentValue, amount } from './notice-payment';
import { isDraftRow } from './notice-types';
import type { CategoryEditor, NoticeRenderState, PickedNotices, StatCells } from './notice-types';

export const noticeRowId = (row: NoticeRow) => String(row.notice_id);

const amountNames: Record<MoneyKey, string> = {
  amount_approved: '审批金额', pay_amount: '付款金额', amount_paid: '已付金额',
  stat_settle: '统计结算金额', stat_paid: '统计付款金额',
};
const adjustStatistics = '调整统计口径';
const statisticsOverride = '已调统计';

export const noticeMeasurement = {
  fixedHeight: ['pick', 'doc_date', 'bill_no', 'project_display', 'category_label', 'bill_name', 'biz_type', 'payee', 'jc_supplier', 'input_by', 'approve_status', 'pay_status', 'actions', ...moneyKeys],
};
export const defaultNoticeColumn: ColDef<NoticeRow> = {
  cellDataType: false, sortable: true, resizable: true, suppressMovable: true, wrapHeaderText: false,
};
export const categoryOptions = Object.entries(categories).map(([value, label]) => ({ value, label }));
const categoryTones: Record<string, string> = { material: 'blue', mechanical: 'ochre', jc: 'purple' };
const noticeDraftFields: Partial<Record<string, keyof Draft>> = {
  doc_date: 'doc_date', bill_no: 'bill_no', project_display: 'ownership_id', category_label: 'category', bill_name: 'bill_name',
  biz_type: 'biz_type', payee: 'payee', amount_approved: 'amount_approved', stat_settle: 'stat_settle', stat_paid: 'stat_paid', approve_status: 'approve_status',
};
const linkLabel = (row: NoticeRow) => !row.has_link ? '未关联合同' : row.link_count > 1 ? `已关联 ${row.link_count} 份合同` : '已关联合同';
const revocationHint = (row: NoticeRow) => row.is_revoked && (row.has_link || cents(row.amount_paid) > 0n) ? '请先撤销付款 / 解绑关联' : '';

function noticeCell(sync: Parameters<typeof createDomCellRenderer<NoticeRow>>[0]['render']) {
  return createDomCellRenderer<NoticeRow>({ render: sync, update: sync });
}

function noticeElement<K extends keyof HTMLElementTagNameMap>(parent: HTMLElement, tag: K, index = 0): HTMLElementTagNameMap[K] {
  const existing = parent.children[index];
  if (existing?.localName === tag) return existing as HTMLElementTagNameMap[K];
  const element = parent.ownerDocument.createElement(tag);
  if (existing) existing.replaceWith(element);
  else parent.append(element);
  return element;
}

const NoticeText = noticeCell((gui, { value, node }) => {
  if (!node.rowPinned) syncEllipsisSpan(noticeElement(gui, 'span'), { text: String(value ?? '') });
});

const NoticePayee = noticeCell((gui, { data: row, value, node }) => {
  if (node.rowPinned) return;
  syncEllipsisSpan(noticeElement(gui, 'span'), { text: String(value ?? '') });
  if (row?.jc_contract_warning) {
    const tag = noticeElement(gui, 'span', 1);
    tag.className = 'notice-tag rule';
    tag.textContent = '疑挂集采合同';
    tag.title = row.jc_contract_warning;
  } else gui.children[1]?.remove();
});

function noticePaidCell(published: () => ReadonlyMap<number, NoticeRow>) {
  return noticeCell((gui, { data, node, value }) => {
    const row = data && (published().get(data.notice_id) ?? data);
    const label = noticeElement(gui, 'span'), text = money(String(row?.amount_paid ?? value ?? '0'));
    if (label.firstChild instanceof Text) label.firstChild.data = text;
    else label.prepend(text);
    if (row?.is_overpaid && !node.rowPinned) {
      const tag = noticeElement(label, 'span');
      tag.className = 'notice-tag rule';
      tag.textContent = '超付';
    } else label.firstElementChild?.remove();
  });
}

const NoticeStatus = (positive: string) => noticeCell((gui, { node, value }) => {
  if (!node.rowPinned) syncStatusTag(noticeElement(gui, 'span'), {
    text: String(value || '—'), className: value === positive ? 'status-positive' : 'status-pending',
  });
});

function noticeCategoryCell(control: () => NoticeRenderState, activate: (editor: CategoryEditor) => void) {
  return noticeCell((gui, { data: row, node }, lifetime) => {
    if (!row || node.rowPinned) return;
    const label = archiveLabel(row);
    if (label) {
      const archive = noticeElement(gui, 'span');
      const hint = revocationHint(row);
      archive.className = 'notice-category-archive';
      archive.title = [label, hint].filter(Boolean).join(' · ');
      const tag = noticeElement(archive, 'span');
      tag.className = `notice-tag ${row.is_excluded ? row.exclude_source : 'revoked'}`;
      tag.title = row.exclude_rule_hint;
      tag.textContent = label;
      if (hint) {
        const detail = noticeElement(archive, 'span', 1);
        detail.className = 'notice-tag rule notice-revoke-hint';
        detail.textContent = hint;
      } else {
        archive.children[1]?.remove();
      }
      return;
    }
    const button = noticeElement(gui, 'button');
    button.type = 'button';
    button.className = 'notice-category-select notice-category-trigger';
    button.setAttribute('role', 'combobox');
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-label', `${row.bill_no}分类`);
    button.disabled = control().unavailable;
    const start = (open: boolean) => {
      if (!control().unavailable) activate({ host: gui, signal: lifetime.signal, id: row.notice_id, open });
    };
    button.onfocus = () => { if (button.matches(':focus-visible')) start(false); };
    button.onpointerdown = event => {
      if (event.pointerType === 'mouse' && event.button === 0) { event.preventDefault(); start(true); }
    };
    button.onclick = () => start(true);
    button.onkeydown = event => {
      if (event.key === 'ArrowDown') { event.preventDefault(); start(true); }
    };
    const tone = categoryTones[row.category];
    const tag = noticeElement(button, 'span');
    tag.className = `ant-tag enum-tag${tone ? ` category-${tone}` : ''}`;
    tag.textContent = categories[row.category] || '—';
  });
}

interface NoticeAmountsContextValue {
  cells: StatCells;
  published: ReadonlyMap<number, NoticeRow>;
  canAdjust: boolean;
  toggleStatistics: (id: number, trigger: HTMLButtonElement) => void;
}

export const NoticeAmounts = createContext<NoticeAmountsContextValue>(null!);

function NoticeApprovedAmount({ data, valueFormatted }: ICellRendererParams<NoticeRow>) {
  const { cells, published, canAdjust, toggleStatistics } = useContext(NoticeAmounts);
  const row = data && (published.get(data.notice_id) ?? data);
  if (!row) return valueFormatted;
  const marker = hasStatisticsOverride(row);
  const editable = row.is_manual && !row.is_excluded && !row.is_revoked;
  if (!editable && !marker) return valueFormatted;
  const key = noticeAmountKey(row.notice_id, 'amount_approved');
  return <span className="notice-approved-amount">
    {editable ? <ReadModeCell cellKey={key} label={`${row.bill_no}审批金额`} value={row.amount_approved} saves={cells}
      compactRead allowEditWhileSaving disabled={cells.disabled} inputMode="decimal" renderRead={(value, draft) => draft ? value : money(value)}
      onChange={value => cells.change(row, 'amount_approved', value)} onCancel={() => cells.cancel(key)} /> : money(row.amount_approved)}
    {marker && <button type="button" className="notice-statistics-marker" aria-haspopup="dialog"
      disabled={!canAdjust || row.is_excluded || row.is_revoked}
      aria-label={`${row.bill_no}${statisticsOverride}，${adjustStatistics}`}
      onClick={event => toggleStatistics(row.notice_id, event.currentTarget)}>{statisticsOverride}</button>}
  </span>;
}

function noticePayCell(control: () => NoticeRenderState) {
  return noticeCell((gui, { data: row }) => {
    if (!row) return;
    const state = control();
    const wrap = noticeElement(gui, 'span');
    const input = noticeElement(wrap, 'input');
    input.dataset.payNotice = String(row.notice_id);
    input.setAttribute('aria-label', `${row.bill_no}付款金额`);
    input.inputMode = 'decimal';
    input.title = '仅本次会话有效；清空恢复审批金额减已付金额';
    input.disabled = state.unavailable || !live(row);
    const shown = () => paymentValue(row, control().payOverrides);
    const basis = `${row.amount_approved}:${row.amount_paid}`;
    const draft = state.payDrafts[row.notice_id];
    const value = draft?.basis === basis ? draft.value : shown();
    const showError = (error: boolean) => {
      input.setAttribute('aria-invalid', String(error));
      if (error) {
        const alert = noticeElement(wrap, 'small', 1);
        alert.id = `notice-pay-error-${row.notice_id}`;
        alert.setAttribute('role', 'alert');
        alert.textContent = '金额不合法，请修改';
        input.setAttribute('aria-describedby', alert.id);
      } else {
        wrap.children[1]?.remove();
        input.removeAttribute('aria-describedby');
      }
    };
    if (input.value !== value || !input.hasAttribute('aria-invalid')) {
      input.value = value;
      showError(false);
    }
    const commit = () => {
      const parsed = input.value.trim() ? amount(input.value) : decimal(cents(row.amount_approved) - cents(row.amount_paid));
      showError(parsed === null);
      if (parsed === null) return;
      input.value = parsed;
      control().editPay(row, null);
      if (parsed !== shown()) control().setPay(row, parsed);
    };
    input.oninput = () => { showError(false); control().editPay(row, input.value); };
    input.onblur = commit;
    input.onkeydown = event => {
      if (event.isComposing) return;
      if (event.key === 'Enter') { event.preventDefault(); commit(); }
      if (event.key === 'Escape') { input.value = shown(); showError(false); control().editPay(row, null); }
    };
  });
}

export function noticeSummary(rows: NoticeRow[]): NoticeRow[] {
  const liveRows = rows.filter(live);
  return liveRows.length ? [{ notice_id: -1, bill_no: '合计', ...Object.fromEntries(moneyKeys.map(key => [key, total(liveRows, key)])) } as NoticeRow] : [];
}

export function noticeTotalSamples(rows: NoticeRow[]) {
  const sum = noticeSummary(rows)[0];
  if (!sum) return [];
  const lower = { ...sum }, upper = { ...sum };
  for (const key of moneyKeys) {
    let negative = 0n, positive = 0n;
    for (const row of rows) {
      if (!live(row)) continue;
      const value = cents(row[key]);
      if (value < 0n) negative += value;
      else positive += value;
    }
    lower[key] = decimal(negative);
    upper[key] = decimal(positive);
  }
  return [lower, upper];
}

const noticeTagWidth = (text: string, measure: WidthMeasure) => measure.text(text, { size: 12 }) + measure.px(8.4);
const noticeButtonWidth = (labels: readonly string[], measure: WidthMeasure) =>
  measure.buttons(labels, { scalePadding: false });
const noticeAmountWidth = (key: MoneyKey) => contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
  const display = measure.text(money(row[key]), { tabular: true, weight: pinned ? 600 : 400 });
  if (pinned) return display;
  if (key === 'amount_paid') return display + (row.is_overpaid ? noticeTagWidth('超付', measure) : 0);
  const editable = key === 'pay_amount' || key === 'amount_approved' && row.is_manual;
  const marker = key === 'amount_approved' ? noticeTagWidth(statisticsOverride, measure) + measure.px(8) : 0;
  if (!editable) return display + marker;
  return Math.max(display, measure.text(row[key], { tabular: true, weight: key === 'pay_amount' ? 500 : 400 }) + measure.px(20) + 2) + marker;
});

export const NoticeSelectionContext = createContext<NoticeRenderState>(null!);

function NoticeSelectionHeader() {
  const current = useContext(NoticeSelectionContext);
  const ids = current.shown.filter(selectable).map(row => row.notice_id);
  const count = ids.filter(id => current.picked.has(id)).length;
  const checked = ids.length > 0 && count === ids.length;
  return <button type="button" role="checkbox" className="notice-pick-box" aria-label="全选当前筛选结果"
    aria-checked={count > 0 && !checked ? 'mixed' : checked} disabled={current.unavailable || current.searchBusy || !ids.length}
    onKeyDown={event => { if (event.key === ' ' || event.key === 'Enter') event.stopPropagation(); }}
    onClick={() => current.chooseAll(!checked)} />;
}

export function useNoticeColumns({
  scale,
  compareAmounts,
  ledgerHref,
  statisticsVisible,
  current,
  amounts,
  setCategoryEditor,
}: {
  scale: number;
  compareAmounts: ReturnType<typeof useAmountComparator>;
  ledgerHref: string;
  statisticsVisible: boolean;
  current: RefObject<NoticeRenderState>;
  amounts: RefObject<NoticeAmountsContextValue>;
  setCategoryEditor: (editor: CategoryEditor) => void;
}) {
  const selectionColumn = useMemo<ColDef<NoticeRow>>(() => ({
    colId: 'pick', headerName: '', pinned: 'left', lockPosition: 'left', lockVisible: true, ...fixedWidth(36, scale), sortable: false,
    headerComponent: NoticeSelectionHeader,
    cellRenderer: noticeCell((gui, { data: row, node }) => {
      if (!row) return;
      const state = current.current;
      if (isDraftRow(row, state.draft)) {
        const tag = noticeElement(gui, 'span');
        tag.className = 'notice-tag';
        tag.textContent = '草稿';
      } else if (!node.rowPinned) {
        const button = noticeElement(gui, 'button');
        button.type = 'button';
        button.className = 'notice-pick-box';
        button.setAttribute('role', 'checkbox');
        button.setAttribute('aria-label', `勾选${row.bill_no}`);
        button.setAttribute('aria-checked', String(state.picked.has(row.notice_id)));
        button.disabled = state.unavailable || !selectable(row);
        button.onkeydown = event => { if (event.key === ' ' || event.key === 'Enter') event.stopPropagation(); };
        button.onclick = () => current.current.pick(row.notice_id, !current.current.picked.has(row.notice_id));
      }
    }),
  }), [scale, current]);

  const DraftCell = useMemo(() => function DraftCellRenderer({ data: row, colDef }: ICellRendererParams<NoticeRow>) {
    if (!row || !colDef || !isDraftRow(row, current.current.draft)) return null;
    if (colDef.colId === 'actions') return <div className="notice-row-actions">
      <Button htmlType="button" disabled={current.current.unavailable} onClick={() => void current.current.saveDraft()}>保存</Button>
      <Button htmlType="button" disabled={current.current.unavailable} onClick={current.current.cancelDraft}>取消</Button>
    </div>;
    const field = colDef.field && noticeDraftFields[colDef.field];
    return field ? current.current.draftCell(row, field, colDef.headerName ?? '') : '—';
  }, [current]);

  return useMemo<ColDef<NoticeRow>[]>(() => ([
    selectionColumn,
    { field: 'doc_date', headerName: '单据日期', pinned: 'left', wrapText: false,
      ...contentColumn('bounded', undefined, measure => measure.text('0000-00-00', { size: 12, tabular: true }) + measure.px(16)) },
    { field: 'bill_no', tooltipField: 'bill_no', headerName: '单据编码', pinned: 'left', wrapText: false,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? measure.text('合计', { weight: 600 }) : measure.text(row.bill_no) + (row.is_manual ? measure.px(20) + 2 : 0) + (row.missing_in_i8 ? noticeTagWidth('i8已消失', measure) + 4 : 0)),
      cellRenderer: noticeCell((gui, { data: row, node, value }) => {
        if (node.rowPinned) { gui.textContent = String(value ?? ''); return; }
        syncEllipsisSpan(noticeElement(gui, 'span'), { text: String(value ?? '') });
        if (row?.missing_in_i8) {
          const tag = noticeElement(gui, 'span', 1);
          tag.className = 'notice-tag missing';
          tag.textContent = 'i8已消失';
          tag.title = '该通知书在最近一次 i8 抓取中已消失，数据已保留，请核对';
        } else {
          gui.children[1]?.remove();
        }
      }) },
    { field: 'project_display', headerName: '付款项目',
      ...contentColumn<NoticeRow>('demand', (row, measure, pinned) => pinned ? 0 : row.ownership_id ? measure.text(row.project_display) : noticeButtonWidth(['待指定归属'], measure)),
      cellRenderer: noticeCell((gui, { data: row, node }) => {
        if (!row || node.rowPinned) return;
        if (row.ownership_id) {
          syncEllipsisSpan(noticeElement(gui, 'span'), { text: row.project_display, fullText: row.project_name || row.project_display });
        } else {
          syncNativeButton(noticeElement(gui, 'button'), { text: '待指定归属', className: 'project-link', disabled: current.current.unavailable,
            onClick: () => current.current.open('ownership', row) });
        }
      }) },
    { field: 'category_label', headerName: '分类', wrapText: true,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
        const label = pinned ? '' : archiveLabel(row);
        if (!label) return 0;
        const hint = revocationHint(row);
        return noticeTagWidth(label, measure) + (hint ? noticeTagWidth(hint, measure) : 0);
      }, measure => Math.max(...Object.values(categories).map(label => noticeTagWidth(label, measure))) + measure.px(28)),
      cellRenderer: noticeCategoryCell(() => current.current, setCategoryEditor) },
    ...(['bill_name', 'biz_type', 'payee', 'jc_supplier', 'input_by'] as const).map((key, index): ColDef<NoticeRow> => ({
      field: key, headerName: ['单据名称', '业务类型', '收款单位', '集采实际供应商', '录入人'][index]!,
      ...(key === 'jc_supplier' ? contentColumn<NoticeRow>('demand', (row, measure, pinned) => {
        if (pinned || (row.category !== 'jc' || row.is_excluded || row.is_revoked) && !row.has_link) return measure.text('—');
        return measure.text(row.jc_supplier || '选择供应商与合同', { size: 12 }) + measure.text(linkLabel(row), { size: 12 }) + measure.px(18) + 2 + (row.jc_link_warning ? noticeTagWidth('待核对分配', measure) : 0);
      }) : contentColumn(key === 'biz_type' || key === 'input_by' ? 'bounded' : 'demand')),
      ...(key === 'jc_supplier' ? { cellRenderer: noticeCell((gui, { data: row, node }) => {
        if (!row || node.rowPinned || ((row.category !== 'jc' || row.is_excluded || row.is_revoked) && !row.has_link)) {
          if (gui.textContent !== '—') gui.textContent = '—';
          return;
        }
        if (gui.firstChild instanceof Text) gui.firstChild.remove();
        const text = row.jc_supplier || '选择供应商与合同';
        const button = syncNativeButton(noticeElement(gui, 'button'), {
          text, className: 'notice-association-trigger', ariaLabel: `${row.bill_no}供应商与合同关联`,
          dataAttrs: { 'contract-notice': row.notice_id }, disabled: current.current.unavailable,
          onClick: () => current.current.open('link', row),
        });
        if (button.firstElementChild instanceof HTMLSpanElement) syncEllipsisSpan(button.firstElementChild, { text });
        noticeElement(button, 'small', 1).textContent = linkLabel(row);
        if (row.jc_link_warning) {
          const tag = noticeElement(button, 'span', 2);
          tag.className = 'notice-tag rule';
          tag.textContent = '待核对分配';
          tag.title = row.jc_link_warning;
        } else button.children[2]?.remove();
      }) } : key === 'payee' ? { cellRenderer: NoticePayee } : key === 'bill_name' ? { cellRenderer: NoticeText } : {}),
    })),
    ...moneyKeys.map((key): ColDef<NoticeRow> => {
      const column: ColDef<NoticeRow> = {
        field: key, headerName: amountNames[key], ...noticeAmountWidth(key),
        cellClass: 'money', comparator: compareAmounts, valueFormatter: ({ value }) => value == null ? '' : money(String(value)),
      };
      if (key === 'amount_paid') return { ...column, cellRenderer: noticePaidCell(() => amounts.current.published) };
      if (key === 'amount_approved') return { ...column, cellRendererSelector: ({ data, node }) =>
        data && !node.rowPinned ? { component: NoticeApprovedAmount } : undefined };
      if (key === 'pay_amount') {
        const component = noticePayCell(() => current.current);
        return { ...column, cellRendererSelector: ({ data, node }) =>
          data && !node.rowPinned && !data.is_excluded && !data.is_revoked ? { component } : undefined };
      }
      return { ...column, hide: !statisticsVisible };
    }),
    { field: 'approve_status', headerName: '审批状态',
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? 0 : noticeTagWidth(row.approve_status || '—', measure)),
      cellRenderer: NoticeStatus('已批') },
    { field: 'pay_status', headerName: '付款状态',
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => pinned ? 0 : noticeTagWidth(row.pay_status || '—', measure)),
      cellRenderer: NoticeStatus('已付清') },
    { colId: 'actions', headerName: '操作', sortable: false,
      ...contentColumn<NoticeRow>('bounded', (row, measure, pinned) => {
        if (pinned) return 0;
        const labels = [...(row.has_any_flow ? ['查看流水'] : []), ...(cents(row.amount_paid) > 0n ? ['撤销付款'] : []),
          ...(row.is_manual ? ['编辑', '删除'] : []), ...(!row.is_excluded && !row.is_revoked ? [adjustStatistics] : [])];
        return noticeButtonWidth(labels, measure) + (row.is_manual ? noticeTagWidth('手动', measure) + 4 : 0);
      }, measure => noticeButtonWidth(['保存', '取消'], measure)),
      cellRenderer: noticeCell((gui, { data: row, node }) => {
        if (!row || node.rowPinned) return;
        const wrap = noticeElement(gui, 'div');
        wrap.className = 'notice-row-actions';
        const state = current.current, disabled = state.unavailable || Boolean(state.draft);
        let index = 0;
        if (row.has_any_flow) syncNativeButton(noticeElement(wrap, 'button', index++), {
          text: '查看流水', disabled: state.unavailable, onClick: () => current.current.viewFlows(row),
        });
        if (cents(row.amount_paid) > 0n) {
          const path = `/ledger?notice=${row.notice_id}`;
          const link = noticeElement(wrap, 'a', index++);
          link.className = 'row-button danger';
          link.href = `${ledgerHref}?notice=${row.notice_id}`;
          link.textContent = '撤销付款';
          link.onclick = event => {
            if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
            event.preventDefault();
            current.current.openLedger(path);
          };
        }
        if (row.is_manual) {
          const tag = noticeElement(wrap, 'span', index++);
          tag.className = 'notice-tag';
          tag.textContent = '手动';
          syncNativeButton(noticeElement(wrap, 'button', index++), { text: '编辑', disabled, onClick: () => current.current.begin(row) });
          syncNativeButton(noticeElement(wrap, 'button', index++), { text: '删除', disabled, danger: true, onClick: () => current.current.open('delete', row) });
        }
        if (!row.is_excluded && !row.is_revoked) {
          const button = syncNativeButton(noticeElement(wrap, 'button', index++), {
            text: adjustStatistics, ariaLabel: `${row.bill_no}${adjustStatistics}`, className: 'notice-statistics-action',
            disabled: !amounts.current.canAdjust, onClick: () => {
              if (amounts.current.canAdjust) amounts.current.toggleStatistics(row.notice_id, button);
            },
          });
          button.setAttribute('aria-haspopup', 'dialog');
        }
        while (wrap.children.length > index) wrap.lastElementChild?.remove();
      }) },
  ] as ColDef<NoticeRow>[]).map(column => {
    if (column.colId === 'pick') return column;
    const original = column.cellRendererSelector;
    return { ...column, wrapText: false, wrapHeaderText: false, suppressAutoSize: true,
      cellRendererSelector: p => isDraftRow(p.data, current.current.draft) ? { component: DraftCell } : original?.(p) };
  }), [selectionColumn, compareAmounts, ledgerHref, statisticsVisible, current, amounts, setCategoryEditor, DraftCell]);
}

export function useNoticeGridSync({
  api,
  gridRoot,
  active,
  publishedNotices,
  categoryEditor,
  setCategoryEditor,
  categoryRow,
  unavailable,
  draft,
  sourceRows,
  canAdjust,
  picked,
}: {
  api: RefObject<GridApi<NoticeRow> | null>;
  gridRoot: RefObject<HTMLDivElement | null>;
  active: boolean;
  publishedNotices: ReadonlyMap<number, NoticeRow>;
  categoryEditor: CategoryEditor | null;
  setCategoryEditor: Dispatch<SetStateAction<CategoryEditor | null>>;
  categoryRow: NoticeRow | null | undefined;
  unavailable: boolean;
  draft: Draft | null;
  sourceRows: NoticeRow[];
  canAdjust: boolean;
  picked: PickedNotices;
}) {
  const appliedNotices = useRef(publishedNotices);
  useLayoutEffect(() => {
    const grid = api.current;
    const previous = appliedNotices.current;
    appliedNotices.current = publishedNotices;
    if (!grid || grid.isDestroyed() || previous === publishedNotices) return;
    const rowNodes = grid.getRenderedNodes().filter(({ data }) => data &&
      previous.get(data.notice_id)?.is_overpaid !== publishedNotices.get(data.notice_id)?.is_overpaid);
    if (rowNodes.length) grid.refreshCells({ columns: ['amount_paid'], rowNodes, force: true });
  }, [api, publishedNotices]);

  useEffect(() => {
    if (!categoryEditor) return;
    const close = () => setCategoryEditor(editor => editor === categoryEditor ? null : editor);
    if (categoryEditor.signal.aborted || unavailable || !categoryRow || !live(categoryRow) || isDraftRow(categoryRow, draft)) { close(); return; }
    categoryEditor.signal.addEventListener('abort', close, { once: true });
    return () => categoryEditor.signal.removeEventListener('abort', close);
  }, [categoryEditor, categoryRow, unavailable, draft, setCategoryEditor]);

  const refreshed = useRef<{ grid: GridApi<NoticeRow>; rows: NoticeRow[]; draft: Draft | null; unavailable: boolean; canAdjust: boolean; picked: PickedNotices } | null>(null);
  useEffect(() => {
    const grid = api.current, root = gridRoot.current;
    if (!active || !grid || !root) { refreshed.current = null; return; }
    const refreshCells = () => {
      if (grid.isDestroyed()) return;
      const prior = refreshed.current;
      if (prior?.grid === grid && prior.rows === sourceRows && prior.draft === draft && prior.unavailable === unavailable && prior.canAdjust === canAdjust) {
        const rowNodes = grid.getRenderedNodes().filter(node => node.data && prior.picked.has(node.data.notice_id) !== picked.has(node.data.notice_id));
        if (rowNodes.length) grid.refreshCells({ columns: ['pick'], rowNodes, force: true });
      } else {
        grid.refreshCells({ columns: ['pick', 'project_display', 'category_label', 'jc_supplier', 'actions', 'pay_amount'], force: true });
        if (prior?.draft !== draft) {
          const rowNodes = grid.getRenderedNodes().filter(({ data: row }) => isDraftRow(row, prior?.draft ?? null) || isDraftRow(row, draft));
          if (rowNodes.length) grid.refreshCells({ rowNodes, force: true });
        }
      }
      refreshed.current = { grid, rows: sourceRows, draft, unavailable, canAdjust, picked };
    };
    const editor = root.contains(document.activeElement) && document.activeElement?.matches('input:not([type="checkbox"]),select,textarea') ? document.activeElement : null;
    if (!editor) { refreshCells(); return; }
    let frame = 0;
    const released = () => { frame = requestAnimationFrame(refreshCells); };
    editor.addEventListener('blur', released, { once: true });
    return () => { cancelAnimationFrame(frame); editor.removeEventListener('blur', released); };
  }, [api, gridRoot, active, picked, sourceRows, unavailable, canAdjust, draft]);
}
