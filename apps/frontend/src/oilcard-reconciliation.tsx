import { layoutCallback } from './grid-layout-callback';
import Button from 'antd/es/button';
import Select from 'antd/es/select';
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { ColDef, ICellRendererParams } from 'ag-grid-community';
import type { Project } from './api';
import { cents, decimal, money, projectLabel } from './api';
import { createDomCellRenderer, syncNativeButton } from './grid-cell-dom';
import { BusinessGrid } from './business-grid';
import { contentWidth, fullTextWidth } from './grid';
import { getOilReconciliation } from './oilcard-ledger-api';
import type { OilReconciliationRow } from './oilcard-ledger-api';
import type { OilAccount, OilArchives, OilCard } from './oilcard-api';
import { oilArchiveOrder } from './oilcard-api';
import { FirstReadRegion, ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';
import { rowsInOrder, useGridRowDrag } from './use-grid-row-drag';

type Row = { key: string; group: string; kind: 'primary' | 'account' | 'total'; title: string; collapsed?: boolean; account?: OilAccount; card?: OilCard; primary?: OilCard; allocation?: OilReconciliationRow; amount: string | null; invoiced?: string; difference?: string };

export function OilReconciliationSheet({ archives, dependencyPhase, projects, active, blocked, scale, remark, remarkError, sortDisabled, movePrimary }: {
  archives: OilArchives | undefined; dependencyPhase: 'pending' | 'content' | 'error'; projects: Project[]; active: boolean; blocked: boolean; scale: number;
  remark: (kind: 'card' | 'account', row: OilCard | OilAccount) => ReactNode;
  remarkError: (kind: 'card' | 'account', id: number) => string;
  sortDisabled: boolean; movePrimary: (previous: number[], order: number[]) => Promise<unknown>;
}) {
  const query = useQuery({ queryKey: ['oilcard-reconciliation'], enabled: active && !blocked, queryFn: ({ signal }) => getOilReconciliation(signal) });
  const [status, setStatus] = useState('active'), [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const drag = useGridRowDrag<Row>({
    disabled: sortDisabled || !active,
    sourceId: row => row.primary?.id ?? null,
    targetId: (_, row) => row.group === 'unassigned' ? null : Number(row.group),
    orderFor: () => archives ? oilArchiveOrder(archives, 'primary', null) : [],
    save: (_, previous, order) => movePrimary(previous, order),
  });
  const previewOrder = drag.preview?.order;
  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, projectLabel(project)])), [projects]);
  const accounts = useMemo(() => new Map(archives?.accounts.map(account => [account.id, account])), [archives?.accounts]);
  const included = useMemo(() => (query.data?.rows ?? []).filter(row => status === 'all' || accounts.get(row.account_id)?.status === status),
    [accounts, query.data, status]);
  const rows = useMemo<Row[]>(() => {
    const cards = new Map(archives?.cards.map(card => [card.id, card]));
    const accountOrder = new Map((archives?.accounts ?? []).map((account, index) => [account.id, index]));
    const groups = new Map<string, { primary?: OilCard; children: Row[] }>();
    const primaries = (archives?.cards ?? []).filter(card => card.kind === 'primary');
    for (const card of rowsInOrder(primaries, previewOrder, row => row.id)) groups.set(String(card.id), { primary: card, children: [] });
    for (const allocation of included) {
      const account = accounts.get(allocation.account_id); if (!account) continue;
      const card = allocation.card_id ? cards.get(allocation.card_id) : undefined, group = String(allocation.primary_card_id ?? 'unassigned');
      if (!groups.has(group)) groups.set(group, { children: [] });
      groups.get(group)!.children.push({ key: `account:${account.id}:${allocation.project_id}:${allocation.card_id}`, group, kind: 'account', account, ...(card ? { card } : {}), allocation,
        title: projectNames.get(allocation.project_id) ?? `项目 #${allocation.project_id}`, amount: allocation.total_amount, invoiced: allocation.invoiced_amount, difference: allocation.difference_amount });
    }
    return [...groups]
      .filter(([, value]) => value.children.length > 0)
      .flatMap(([group, value]) => [{ key: `primary:${group}`, group, kind: 'primary' as const,
        title: value.primary ? '主卡' : '未关联主卡', collapsed: collapsed.has(group), amount: null, ...(value.primary ? { primary: value.primary } : {}) },
        ...(collapsed.has(group) ? [] : value.children.sort((a, b) => accountOrder.get(a.account!.id)! - accountOrder.get(b.account!.id)!))]);
  }, [archives, accounts, included, projectNames, collapsed, previewOrder]);
  const sums = useMemo(() => {
    let amount = 0n, invoiced = 0n, difference = 0n;
    for (const row of included) {
      amount += cents(row.total_amount);
      invoiced += cents(row.invoiced_amount);
      difference += cents(row.difference_amount);
    }
    return { amount: decimal(amount), invoiced: decimal(invoiced), difference: decimal(difference) };
  }, [included]);
  const { amount } = sums;
  const measurement = useMemo(() => ({
    textOnly: ['project'],
    signature(row: Row, column: string) {
      if (column === 'account') return JSON.stringify([row.account?.name, row.allocation?.current]);
      if (row.primary) return 'input:' + remarkError('card', row.primary.id);
      if (row.account) return 'input:' + remarkError('account', row.account.id);
      return '';
    },
  }), [remarkError]);
  const amountWidth = fullTextWidth([money(amount), ...rows.map(row => row.amount === null ? '' : money(row.amount))], scale).minWidth;
  const projectRenderer = useMemo(() => {
    function sync(gui: HTMLDivElement, { data }: ICellRendererParams<Row>) {
      if (data?.kind !== 'primary') {
        gui.className = 'grid-dom-cell';
        gui.textContent = data?.title ?? '';
        return;
      }
      gui.className = 'oilcard-primary';
      if (!(gui.firstElementChild instanceof HTMLButtonElement)) {
        gui.replaceChildren(document.createElement('button'), document.createElement('strong'));
      }
      const button = gui.firstElementChild as HTMLButtonElement;
      const closed = data.collapsed;
      const text = closed ? '展开' : '收起';
      syncNativeButton(button, { small: true, text, ariaLabel: `${text} ${data.primary?.card_no || data.title}`,
        onClick: () => setCollapsed(old => {
          const next = new Set(old);
          if (next.has(data.group)) next.delete(data.group); else next.add(data.group);
          return next;
        }) });
      button.setAttribute('aria-expanded', String(!closed));
      gui.lastElementChild!.textContent = data.title;
    }
    return createDomCellRenderer<Row>({ render: sync, update: sync });
  }, []);
  const columns = useMemo<ColDef<Row>[]>(() => [
    { colId: 'project', headerName: '项目', rowDrag: p => Boolean(p.data?.primary), ...contentWidth(200, 420, scale, 1), valueGetter: layoutCallback(p => p.data), valueFormatter: p => p.data?.title ?? '', cellRenderer: projectRenderer },
    { colId: 'account', headerName: '用卡账户', ...contentWidth(160, 320, scale, 1), valueGetter: layoutCallback(p => p.data?.account?.name ?? ''), cellRenderer: ({ data }: ICellRendererParams<Row>) => data?.account && <span>{data.account.name}{data.allocation?.current === false && <small className="muted">（历史关联）</small>}</span> },
    { colId: 'card', headerName: '卡号', ...contentWidth(200, 350, scale, 1), valueGetter: layoutCallback(({ data }) => {
      const card = data?.primary ?? data?.card;
      return card ? card.card_no || `卡号待补 #${card.id}` : data?.kind === 'account' ? '未关联卡片' : '';
    }) },
    { field: 'amount', headerName: '充值累计', cellClass: 'money', ...contentWidth(Math.max(130, amountWidth / scale), 240, scale), valueFormatter: p => p.value === null || p.value === undefined ? '' : money(p.value) },
    { field: 'invoiced', headerName: '开票累计', cellClass: 'money', ...contentWidth(Math.max(130, fullTextWidth([money(sums.invoiced), ...rows.map(r => money(r.invoiced || '0.00'))], scale).minWidth / scale), 240, scale), valueFormatter: p => p.value === undefined ? '' : money(p.value) },
    { field: 'difference', headerName: '差额', cellClass: 'money', ...contentWidth(Math.max(130, fullTextWidth([money(sums.difference), ...rows.map(r => money(r.difference || '0.00'))], scale).minWidth / scale), 240, scale), valueFormatter: p => p.value === undefined ? '' : money(p.value) },
    { colId: 'remark', headerName: '备注', ...contentWidth(200, 500, scale, 2), cellRenderer: ({ data }: ICellRendererParams<Row>) => data?.primary ? remark('card', data.primary) : data?.account ? remark('account', data.account) : '' },
  ], [scale, amountWidth, projectRenderer, remark, rows, sums]);
  const totals = useMemo<Row[]>(() => [{ key: 'total', group: '', kind: 'total', title: '合计', ...sums }], [sums]);
  const readState = readPhase(query);
  const phase = dependencyPhase === 'error' || (!query.data && readState === 'error') ? 'error' : dependencyPhase === 'content' && query.data ? 'content' : 'pending';
  const placeheld = phase !== 'content';
  return <section className="oilcard-flow-sheet" aria-label="账户充值与开票核对"><div data-page-chrome className="oilcard-toolbar"><h2>充值与开票核对</h2><label>账户状态<Select aria-label="核对账户状态" value={status} onChange={setStatus} options={[{ value: 'active', label: '在用' }, { value: 'archived', label: '归档' }, { value: 'all', label: '全部' }]} /></label></div>
    <ReadStatusLane phase={readState} announce="正在核对充值累计…">
      {query.isError && <p className="notice" role="alert"><span className="read-failure-text">{query.data && '更新未成功，保留上次结果。'}{query.error.message}</span><Button disabled={blocked} onClick={() => void query.refetch()}>重读账户累计</Button></p>}
    </ReadStatusLane>
    <FirstReadRegion phase={phase} placeholder={<div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={5} quiet={phase === 'error'} /></div>}>
    {query.data && dependencyPhase === 'content' ? (rows.length ? <BusinessGrid table="oilcard-reconciliation" measurement={measurement} rows={rows} columns={columns} totals={totals} rowId={row => row.key} scale={scale} label="账户充值累计" domLayout="autoHeight" grid={{
      ...drag.grid, rowClassRules: { 'oilcard-primary-row': p => p.data?.kind === 'primary', 'grid-row-dragging': p => p.node.id === drag.rowId },
    }} /> : <p className="state">尚无符合条件的用卡账户。可在“账户与油卡”中建档。</p>) : placeheld && <div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={5} quiet={phase === 'error'} /></div>}
    </FirstReadRegion>
  </section>;
}
