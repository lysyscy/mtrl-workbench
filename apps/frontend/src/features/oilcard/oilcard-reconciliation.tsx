import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { Project } from '@/shared/api/api';
import { cents, decimal, money, projectLabel } from '@/shared/api/api';
import type { Identity } from '@/shared/api/api';
import { getOilReconciliation } from './oilcard-ledger-api';
import type { OilReconciliationRow } from './oilcard-ledger-api';
import { getOilInvoices } from './oilcard-invoice-api';
import { OilLedgerSheet } from './oilcard-ledger';
import { receiptRelations } from './oilcard-receive-detail';
import type { OilAccount, OilArchives, OilCard } from './oilcard-api';
import { accountOrder, primaryOrder, useOilArchiveOrder } from './oilcard-order';
import type { OilOrderScope, SaveOilOrder } from './oilcard-order';
import { ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';
import type { OilScope as Scope, OilScopeFilter } from './oilcard-scope-types';
export type { OilScopeFilter } from './oilcard-scope-types';
type AccountLine = { account: OilAccount; card: OilCard | undefined; row: OilReconciliationRow; project: string };
const allScope: Scope = { kind: 'all' };
const tail = (card?: OilCard) => card?.card_no ? `尾号 ${card.card_no.slice(-4)}` : card ? `卡号待补 #${card.id}` : '未关联卡片';
const primaryLabel = (card?: OilCard) => card ? `主卡 · ${tail(card)}` : '未关联主卡';
const matchesScope = (a: Scope, b: Scope) => a.kind === b.kind && ('id' in a ? 'id' in b && a.id === b.id : true);
const metrics = [
  { key: 'recharge', label: '累计充值' },
  { key: 'invoiced', label: '累计已开票' },
  { key: 'difference', label: '未开票差额' },
  { key: 'pending', label: '待核对发票数' },
] as const;
type Metrics = Record<typeof metrics[number]['key'], bigint>;

export function OilCardWorkbench({ me, archives, projects, active, blocked, scale, archiveLocked, orderDisabled, reorder, onWriteLock, onUncertain }: {
  me: Identity | null; archives: OilArchives; projects: Project[]; active: boolean; blocked: boolean;
  scale: number; archiveLocked: boolean; onWriteLock: (locked: boolean) => void; onUncertain: (uncertain: boolean) => void;
  orderDisabled: boolean; reorder: SaveOilOrder;
}) {
  const [scope, setScope] = useState<Scope>(allScope);
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<'active' | 'archived' | 'all'>('active');
  const [expanded, setExpanded] = useState(false);
  const keyword = search.trim().toLowerCase();
  const drag = useOilArchiveOrder(archives, active && !orderDisabled, Boolean(keyword), reorder);
  const reconciliation = useQuery({ queryKey: ['oilcard-reconciliation'], enabled: active && !blocked, queryFn: ({ signal }) => getOilReconciliation(signal) });
  const invoices = useQuery({ queryKey: ['oilcard-invoices'], enabled: active && !blocked, queryFn: ({ signal }) => getOilInvoices(signal) });
  const directory = useMemo(() => {
    const cards = new Map(archives.cards.map(card => [card.id, card]));
    const cardsByNumber = new Map(archives.cards.filter(card => card.card_no).map(card => [card.card_no, card]));
    const accounts = new Map(archives.accounts.map(account => [account.id, account]));
    const accountOrder = new Map(archives.accounts.map((account, index) => [account.id, index]));
    return { cards, cardsByNumber, accounts, accountOrder };
  }, [archives]);
  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, projectLabel(project)])), [projects]);
  const selectedScope = scope.kind === 'account' && !directory.accounts.has(scope.id) ||
    scope.kind === 'primary' && scope.id !== null && !directory.cards.has(scope.id) ? allScope : scope;
  const accounting = useMemo(() => {
    const pending = (invoices.data?.invoices ?? []).filter(invoice => invoice.status === 'pending');
    const pendingCards = new Map(pending.map(invoice => [invoice.id, directory.cardsByNumber.get(invoice.card_no)]));
    const pendingAccount = new Map<number, number>();
    for (const invoice of pending) {
      const { candidates } = receiptRelations(archives, invoice.card_no);
      if (candidates.length === 1 && candidates[0]) pendingAccount.set(invoice.id, candidates[0].id);
    }
    const primaryId = (card: OilCard | undefined) => card?.kind === 'primary' ? card.id : card?.parent_card_id ?? null;
    function filter(scope: Scope): OilScopeFilter {
      const account = scope.kind === 'account' ? directory.accounts.get(scope.id) : undefined;
      const record: OilScopeFilter['record'] = row => {
        if (scope.kind === 'all') return true;
        if (scope.kind === 'account') return row.account_id === scope.id;
        return primaryId(row.card_id === null ? undefined : directory.cards.get(row.card_id)) === scope.id;
      };
      return { ...scope, account, record, invoice: row => {
        if (scope.kind === 'all' || row.allocations.some(record)) return true;
        if (row.status !== 'pending' || row.allocations.length) return false;
        const card = pendingCards.get(row.id);
        if (!card) return false;
        if (scope.kind === 'primary') return primaryId(card) === scope.id;
        return pendingAccount.get(row.id) === scope.id;
      } };
    }
    function summarize(scope: Scope, rows: OilReconciliationRow[]): Metrics {
      const value = rows.reduce((total, row) => {
        total.recharge += cents(row.total_amount);
        total.invoiced += cents(row.invoiced_amount);
        total.difference += cents(row.difference_amount);
        return total;
      }, { recharge: 0n, invoiced: 0n, difference: 0n });
      return { ...value, pending: BigInt(pending.filter(filter(scope).invoice).length) };
    }
    return { filter, summarize, pending };
  }, [archives, directory, invoices.data]);
  const scopeFilter = useMemo(() => accounting.filter(selectedScope), [accounting, selectedScope]);
  const rows = reconciliation.data?.rows;
  const allTotals = accounting.summarize(allScope, rows ?? []);
  const scopedTotals = selectedScope.kind === 'all' ? allTotals : accounting.summarize(selectedScope, (rows ?? []).filter(scopeFilter.record));
  const selectedName = selectedScope.kind === 'all' ? '全部账户总览' : selectedScope.kind === 'account' ? scopeFilter.account?.name
    : primaryLabel(selectedScope.id === null ? undefined : directory.cards.get(selectedScope.id));
  const accountCardId = scopeFilter.account?.card_id;
  const selectedPrimaryId = selectedScope.kind === 'primary' ? selectedScope.id :
    accountCardId ? directory.cards.get(accountCardId)?.parent_card_id : null;
  const selectedHolder = selectedPrimaryId ? directory.cards.get(selectedPrimaryId)?.holder : undefined;
  const groups = useMemo(() => {
    const groups = new Map<number | null, Map<number, AccountLine[]>>();
    for (const card of archives.cards) if (card.kind === 'primary') groups.set(card.id, new Map());
    for (const row of rows ?? []) {
      const account = directory.accounts.get(row.account_id);
      if (!account || status !== 'all' && account.status !== status) continue;
      const group = groups.get(row.primary_card_id) ?? new Map<number, AccountLine[]>();
      const lines = group.get(account.id) ?? [];
      lines.push({ account, card: row.card_id === null ? undefined : directory.cards.get(row.card_id), row,
        project: projectNames.get(row.project_id) ?? `项目 #${row.project_id}` });
      group.set(account.id, lines);
      groups.set(row.primary_card_id, group);
    }
    return groups;
  }, [archives.cards, directory, projectNames, rows, status]);
  const visibleGroups = [...groups].flatMap(([id, group]) => {
    const primary = id === null ? undefined : directory.cards.get(id);
    const matchesPrimary = !keyword || [primary?.card_no, primary?.holder].some(value => value?.toLowerCase().includes(keyword));
    const lines = [...group]
      .filter(([, lines]) => matchesPrimary || lines.some(line =>
        [line.account.name, line.project, line.card?.card_no].some(value => value?.toLowerCase().includes(keyword))))
      .sort(([a], [b]) => (directory.accountOrder.get(a) ?? 0) - (directory.accountOrder.get(b) ?? 0))
      .map(([, lines]) => lines);
    const emptyPrimary = group.size === 0 && primary && (status === 'all' || status === primary.status) && matchesPrimary;
    return lines.length || emptyPrimary ? [{ id, primary, matchesPrimary, lines }] : [];
  });
  const primaryIds = visibleGroups.flatMap(({ primary }) => primary ? [primary.id] : []);
  const count = accounting.pending.length;
  const reconciliationPhase = readPhase(reconciliation);
  const showMetric = (key: keyof Metrics, value: bigint) =>
    (key === 'pending' ? !invoices.data : !rows) ? '—' : key === 'pending' ? String(value) : money(decimal(value));
  function choose(next: Scope) {
    setScope(next);
    setExpanded(false);
  }
  return <div className="oilcard-workbench">
    <aside className="oilcard-account-picker" aria-label="油卡账户范围" data-expanded={expanded}>
      <button type="button" className="oilcard-picker-toggle" aria-expanded={expanded} aria-controls="oilcard-account-queue"
        onClick={() => setExpanded(!expanded)}>
        <strong>选择主卡或账户</strong>
        <span>{expanded ? '收起' : '展开'}</span>
      </button>
      <div id="oilcard-account-queue" className="oilcard-account-queue">
        <div className="oilcard-queue-header"><h2>主卡与账户</h2>
          <span className="oilcard-save-receipt" aria-live="polite">{drag.receipt && <span title={drag.receipt}>顺序已保存<span className="oilcard-sr-only">，{drag.receipt}</span></span>}</span>
        </div>
        <div className="oilcard-queue-tools">
          <Input aria-label="搜索油卡账户" placeholder="项目、账户、持卡人或卡尾号" value={search} onChange={event => setSearch(event.target.value)} allowClear />
          <Select aria-label="核对账户状态" value={status} onChange={setStatus} options={[{ value: 'active', label: '在用' }, { value: 'archived', label: '归档' }, { value: 'all', label: '全部' }]} />
        </div>
        <div className="oilcard-queue-list">
          <button type="button" className="oilcard-scope-option oilcard-scope-overview" aria-pressed={selectedScope.kind === 'all'} onClick={() => choose(allScope)}>
            <strong>全部账户总览</strong>
            <span className="oilcard-queue-metrics">
              {metrics.map(({ key, label }) => <span key={key}><small>{label}</small><b>{showMetric(key, allTotals[key])}</b></span>)}
            </span>
          </button>
          {!rows && <div className="oilcard-read-reserve read-reserve" aria-hidden="true">
            <ReadPlaceholder rows={4} quiet={reconciliation.isError} />
          </div>}
          {rows && visibleGroups.length === 0 && <p className="state">没有符合搜索和状态筛选的账户。</p>}
          <div className="oilcard-card-groups">{visibleGroups.map(({ id, primary, matchesPrimary, lines: groupLines }) => {
            const groupScope: Scope = { kind: 'primary', id };
            const groupPending = accounting.pending.filter(accounting.filter(groupScope).invoice).length;
            const primaryItem = primary && { scope: primaryOrder, id: primary.id, siblings: primaryIds, label: primaryLabel(primary) };
            const secondaryOrder = { kind: 'secondary', parentId: id } satisfies OilOrderScope;
            const secondaryGroups = new Map<number | null, { card: OilCard | undefined; lines: AccountLine[][] }>();
            for (const card of archives.cards) {
              if (card.kind !== 'secondary' || card.parent_card_id !== id) continue;
              if ((status === 'all' || status === card.status) && (matchesPrimary || card.card_no?.toLowerCase().includes(keyword))) {
                secondaryGroups.set(card.id, { card, lines: [] });
              }
            }
            for (const lines of groupLines) {
              const first = lines.find(line => line.row.current) ?? lines[0];
              if (!first) continue;
              const card = first.card, key = card?.id ?? null;
              const group = secondaryGroups.get(key) ?? { card, lines: [] };
              group.lines.push(lines);
              secondaryGroups.set(key, group);
            }
            const secondaryIds = archives.cards.filter(card => secondaryGroups.has(card.id)).map(card => card.id);
            const subgroups = [...secondaryIds.map(key => secondaryGroups.get(key)!), ...(secondaryGroups.has(null) ? [secondaryGroups.get(null)!] : [])];
            return <div className="oilcard-card-group" key={id ?? 'unassigned'}>
              <div className="oilcard-order-row" {...(primaryItem && drag.row(primaryItem))}>
                {primaryItem && drag.handle(primaryItem)}
                <button type="button" className="oilcard-scope-option oilcard-scope-primary" data-oil-primary={id ?? 'unassigned'} aria-pressed={matchesScope(selectedScope, groupScope)} onClick={() => choose(groupScope)}>
                  <span className="oilcard-primary-label">
                    <strong>{primaryLabel(primary)}</strong>
                    {primary?.holder && <small className="oilcard-primary-holder" title={`持卡人：${primary.holder}`}>持卡人：{primary.holder}</small>}
                  </span>
                  {groupPending > 0 && <span className="oilcard-pending-badge">待核 {groupPending}</span>}
                </button>
              </div>
              {subgroups.map(({ card, lines: subgroup }) => {
                const secondaryItem = card && { scope: secondaryOrder, id: card.id, siblings: secondaryIds, label: `副卡 ${tail(card)}` };
                const accountIds = subgroup.flatMap(lines => lines[0] ? [lines[0].account.id] : []);
                return <div className="oilcard-secondary-queue" key={card?.id ?? 'unbound'}>
                  {secondaryItem && (secondaryIds.length > 1 || subgroup.length === 0 || keyword) && <div className="oilcard-order-row oilcard-secondary-order" {...drag.row(secondaryItem)}>
                    {drag.handle(secondaryItem)}<span>{secondaryItem.label}</span>
                  </div>}
                  {subgroup.map(lines => {
                const first = lines.find(line => line.row.current) ?? lines[0]!;
                const accountScope: Scope = { kind: 'account', id: first.account.id };
                const projects = [...new Set(lines.map(line => line.project).filter(name => name !== first.account.name))].join('、');
                const cards = [...new Set(lines.map(line => tail(line.card)))].join('、');
                const totals = accounting.summarize(accountScope, lines.map(line => line.row));
                const item = { scope: accountOrder, id: first.account.id, siblings: accountIds, label: first.account.name };
                return <div className="oilcard-order-row" key={first.account.id} {...drag.row(item)}>
                  {drag.handle(item)}
                  <button type="button" className="oilcard-scope-option oilcard-scope-account" data-oil-account={first.account.id}
                  aria-pressed={matchesScope(selectedScope, accountScope)} onClick={() => choose(accountScope)}>
                    <strong title={first.account.name}>{first.account.name}</strong><small className="oilcard-account-tail" title={cards}>{tail(first.card)}</small>
                    {(projects || !first.row.current) && <small className="oilcard-account-project" title={projects}>{[projects, !first.row.current && '历史关联'].filter(Boolean).join(' · ')}</small>}
                    <span className="oilcard-account-amounts">
                      <span><small>累计充值</small><b>{showMetric('recharge', totals.recharge)}</b></span>
                      <span><small>累计开票</small><b>{showMetric('invoiced', totals.invoiced)}</b></span>
                      <span><small>差额</small><b>{showMetric('difference', totals.difference)}</b></span>
                    </span>
                    {totals.pending > 0n && <span className="oilcard-pending-badge">待核 {showMetric('pending', totals.pending)}</span>}
                  </button>
                </div>;
                  })}
                </div>;
              })}
            </div>;
          })}</div>
        </div>
      </div>
    </aside>
    <section className="oilcard-main-stage" aria-label="油卡账务明细">
      <div className="oilcard-scope-summary">
        <div className="oilcard-scope-heading">
          <h2>{selectedName}</h2>
          {selectedHolder && <span className="oilcard-scope-holder">持卡人：{selectedHolder}</span>}
          {selectedScope.kind !== 'all' && <Button size="small" onClick={() => choose(allScope)}>查看全部</Button>}
        </div>
        <dl className="oilcard-kpis">
          {metrics.map(({ key, label }) => <div key={key} className={key === 'pending' && scopedTotals.pending > 0n || key === 'difference' && scopedTotals.difference !== 0n ? 'oilcard-kpi-attention' : ''}>
            <dt>{label}</dt><dd>{showMetric(key, scopedTotals[key])}</dd>
          </div>)}
        </dl>
      </div>
      <ReadStatusLane phase={reconciliationPhase} announce="正在读取卡片与账户累计…">
        {reconciliation.isError && <p role="alert" className="notice">{rows && '更新未成功，保留上次结果。'}{reconciliation.error.message}
          <Button disabled={blocked} onClick={() => void reconciliation.refetch()}>重读账户累计</Button></p>}
      </ReadStatusLane>
      <OilLedgerSheet me={me} archives={archives} projects={projects} active={active} blocked={blocked} scale={scale}
        archiveLocked={archiveLocked} scope={scopeFilter} invoiceQuery={invoices} pendingCount={count}
        onWriteLock={onWriteLock} onUncertain={onUncertain} />
    </section>
  </div>;
}
