import { layoutCallback } from './grid-layout-callback';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, ColGroupDef, GridApi, ICellRendererParams } from 'ag-grid-community';
import { ApiError, cents, decimal, money, projectLabel, requestJson } from './api';
import type { Identity, Project } from './api';
import { createDomCellRenderer, syncNativeButton } from './grid-cell-dom';
import { BusinessGrid } from './business-grid';
import { contentWidth, fullTextWidth } from './grid';
import { readHistory } from './history';
import { reportMonth } from './ledger-controls';
import { TimePicker } from './time-picker';
import { useCellSaveQueue } from './use-cell-save';
import { OilCellEditor, commitOilCellOnEnter } from './oilcard-cell-editor';
import { enableOilBigLinkage, enableOilFeeLinkage, getOilLinkage, saveOilBigCustom, saveOilFeeCustom } from './oilcard-linkage-api';
import type { OilFeeMonth, OilLinkage } from './oilcard-linkage-api';
import type { OilAccount } from './oilcard-api';
import { FirstReadRegion, ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';

type Field = 'custom_amount' | 'remark' | 'big_amount' | 'big_remark';
type Draft = { projectId: number; ym: string; field: Field; original: string; value: string; error: string };
const labels: Record<Field, string> = { custom_amount: '特殊费用自定义额', remark: '特殊费用用油备注', big_amount: '大表额外自定义额', big_remark: '大表用油独立备注' };
const isBig = (field: Field) => field === 'big_amount' || field === 'big_remark';
const valueOf = (row: OilFeeMonth, field: Field) => (field === 'big_amount' ? row.big.extra_amount : field === 'big_remark' ? row.big.remark : row[field]) ?? '';
const keyOf = (row: OilFeeMonth, field: string) => `${row.project_id}:${row.ym}:${field}`;
const bigAutoAmount = (row: OilFeeMonth) => decimal(cents(row.big.recharge_amount) + cents(row.big.fee_custom_amount));
function bigSourceLabel(row: OilFeeMonth) {
  const source = row.big.source_ym;
  return source === row.ym ? '本月' : source ? `沿用 ${source}` : '';
}
function linkageMoneyWidth(rows: OilFeeMonth[], value: (row: OilFeeMonth) => string | null, scale: number) {
  const amounts = rows.map(value).filter(amount => amount !== null);
  const { minWidth } = fullTextWidth(amounts.map(money), scale);
  return contentWidth(Math.max(108, minWidth / scale), 200, scale, 0.8);
}
interface Cells { rows: ReadonlyMap<number, OilFeeMonth>; projectNames: ReadonlyMap<number, string>; drafts: Record<string, Draft>; disabled: boolean; change: (row: OilFeeMonth, field: Field, value: string) => void; save: (key: string) => void }
const LinkageCells = createContext<Cells | null>(null);
function Editor({ data: rendered, editField: field }: ICellRendererParams<OilFeeMonth> & { editField: Field }) {
  const state = useContext(LinkageCells);
  const row = rendered && state?.rows.get(rendered.project_id);
  if (!state || !row) return null;
  const key = keyOf(row, field), draft = state.drafts[key], original = valueOf(row, field), numeric = field === 'custom_amount' || field === 'big_amount';
  const label = `${row.ym} ${state.projectNames.get(row.project_id) ?? `项目 #${row.project_id}`} ${labels[field]}`;
  if (!(isBig(field) ? row.big.enabled : row.enabled)) return <span className="muted">—</span>;
  const value = draft?.value ?? (numeric && original ? money(original) : original);
  const source = field === 'big_amount' ? bigSourceLabel(row) : '';
  return <div className={numeric ? 'oilcard-linkage-cell oilcard-amount' : 'oilcard-linkage-cell'}>
    <OilCellEditor key={key} label={label} value={value} disabled={state.disabled} invalid={Boolean(draft?.error)} save={() => state.save(key)}>
      {() => <Input aria-label={label} value={draft?.value ?? original} autoFocus
        className={numeric ? 'record-value oilcard-amount' : 'record-value'} status={draft?.error ? 'error' : ''}
        onChange={e => state.change(row, field, e.target.value)} onKeyDown={commitOilCellOnEnter} />}
    </OilCellEditor>
    {source && <span className="big-origin" title="清空本月额外值恢复更早快照；填0终止旧值沿用">{source}</span>}
    {draft?.error && <p role="alert" className="oilcard-cell-error">{draft.error}</p>}</div>;
}
const editCell = (editField: Field) => ({
  cellRendererSelector: () => ({ component: Editor, params: { editField } }),
});

type LinkageActions = { disabled: boolean; enable: (row: OilFeeMonth, big: boolean) => void };
function syncLinkageState(gui: HTMLDivElement, { data: row, colDef, context }: ICellRendererParams<OilFeeMonth, unknown, LinkageActions>) {
  if (!row) { gui.replaceChildren(); return; }
  const big = colDef?.colId === 'big_state', value = big ? row.big : row;
  gui.className = value.enabled || value.can_enable ? 'grid-dom-cell' : 'grid-dom-cell muted';
  if (value.enabled || !value.can_enable) {
    gui.textContent = value.enabled ? '已启用' : big && !row.enabled ? '先接续费用' : '待接续核对';
    return;
  }
  const child = gui.firstElementChild;
  const button = child instanceof HTMLButtonElement ? child : document.createElement('button');
  if (button !== child) gui.replaceChildren(button);
  syncNativeButton(button, { text: big ? '启用大表联动' : '启用用油联动', small: true,
    disabled: context.disabled, onClick: () => context.enable(row, big) });
}
const LinkageState = createDomCellRenderer({ render: syncLinkageState, update: syncLinkageState });

export function OilLinkageSheet({ me, projects, accounts, active, blocked, scale, otherLocked, onWriteLock, onUncertain }: {
  me: Identity | null; projects: Project[]; accounts: OilAccount[]; active: boolean; blocked: boolean; scale: number; otherLocked: boolean;
  onWriteLock: (value: boolean) => void; onUncertain: (value: boolean) => void;
}) {
  const [ym, setYm] = useState(reportMonth), client = useQueryClient(), queryKey = ['oilcard-linkage', ym];
  const [status, setStatus] = useState('active');
  const query = useQuery({ queryKey, enabled: active && !blocked, queryFn: ({ signal }) => getOilLinkage(ym, signal) });
  const grid = useRef<GridApi<OilFeeMonth>>(null);
  const projectNames = useMemo(() => new Map(projects.map(project => [project.id, projectLabel(project)])), [projects]);
  const current = useRef(query.data); current.current = query.data;
  const saves = useCellSaveQueue<Draft, OilLinkage>({ enabled: active && !blocked && Boolean(me), canWrite: Boolean(query.data && !query.isError && !otherLocked),
    read: reload, write: async (draft, signal) => {
      const row = current.current?.rows.find(item => item.project_id === draft.projectId && item.ym === draft.ym);
      if (!row || !(isBig(draft.field) ? row.big.enabled : row.enabled) || valueOf(row, draft.field) !== draft.original) throw new ApiError('这个项目的当月字段已变化，请重读核对后处理保留输入。', 409);
      if (isBig(draft.field)) {
        const amount = draft.field === 'big_amount' ? draft.value.trim() ? decimal(cents(draft.value)) : null : row.big.extra_amount ?? '0';
        await saveOilBigCustom(row, { amount, remark: amount === null ? '' : draft.field === 'big_remark' ? draft.value : row.big.remark }, signal);
      } else await saveOilFeeCustom(row, { amount: draft.field === 'custom_amount' ? draft.value.trim() ? decimal(cents(draft.value)) : null : row.custom_amount,
        remark: draft.field === 'remark' ? draft.value : row.remark }, signal);
    }, acknowledge: (present, submitted) => { if (present.value === submitted.value) return undefined; const row = current.current?.rows.find(row => row.project_id === submitted.projectId); return row ? { ...present, original: valueOf(row, submitted.field) } : present; },
    saved: () => '', validate: draft => { if (!['custom_amount', 'big_amount'].includes(draft.field) || !draft.value.trim()) return ''; try { cents(draft.value); return ''; } catch { return '请填写有效金额，允许正数、负数和零。'; } },
  }, { key: 'oilcard-linkage', label: '用油联动' });
  async function reload() {
    await client.invalidateQueries({ refetchType: 'none' });
    await client.cancelQueries({ queryKey, exact: true });
    const result = await client.fetchQuery({ queryKey, staleTime: 0, queryFn: ({ signal }) => getOilLinkage(ym, signal) });
    current.current = result;
    if (me) await client.fetchQuery({ queryKey: ['history', `${me.id}:${me.account}`], staleTime: 0, queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })) });
    return result;
  }
  const { drafts, busy, uncertain, verified, error } = saves, dirty = Object.keys(drafts).length > 0;
  useEffect(() => { onWriteLock(busy || uncertain); }, [busy, uncertain, onWriteLock]);
  useEffect(() => { onUncertain(uncertain); }, [uncertain, onUncertain]);
  const disabled = blocked || !active || !me || uncertain || otherLocked || !query.data || query.isError;
  const rows = useMemo(() => query.data?.rows ?? [], [query.data]);
  const rowsByProject = useMemo(() => new Map(rows.map(row => [row.project_id, row])), [rows]);
  const structuralDisabled = disabled || busy || dirty || query.isFetching;
  const { run } = saves;
  const actions = useMemo<LinkageActions>(() => ({ disabled: structuralDisabled, enable: (row, big) => {
    void run(signal => (big ? enableOilBigLinkage : enableOilFeeLinkage)(row.project_id, signal), () => '', big ? '启用大表联动：' : '启用用油联动：');
  } }), [run, structuralDisabled]);
  useEffect(() => {
    if (grid.current && !grid.current.isDestroyed()) grid.current.refreshCells({ columns: ['linkage_state', 'big_state'], force: true });
  }, [actions, rows]);
  const measurement = useMemo(() => {
    const multiline = new Set(Object.values(drafts).filter(draft => draft.error).map(draft => draft.field));
    return { fixedHeight: ['linkage_state', 'big_state', ...(['custom_amount', 'remark', 'big_remark'] as const).filter(field => !multiline.has(field))],
      signature: (row: OilFeeMonth, column: string) => JSON.stringify([row.enabled, row.big.enabled, row.big.source_ym, drafts[keyOf(row, column)]?.error]) };
  }, [drafts]);
  const visibleRows = useMemo(() => {
    if (status === 'all') return rows;
    const withAccount = new Set(accounts.map(account => account.project_id));
    const inUse = new Set(accounts.filter(account => account.status === 'active').map(account => account.project_id));
    return rows.filter(row => status === 'active' ? inUse.has(row.project_id) : withAccount.has(row.project_id) && !inUse.has(row.project_id));
  }, [accounts, rows, status]);
  const columns = useMemo<(ColDef<OilFeeMonth> | ColGroupDef<OilFeeMonth>)[]>(() => [
    { colId: 'project', headerName: '项目', pinned: 'left', valueGetter: layoutCallback(p => p.data ? projectNames.get(p.data.project_id) ?? `项目 #${p.data.project_id}` : ''), ...contentWidth(124, 240, scale, 1) },
    { headerName: '当月特殊费用', marryChildren: true, children: [
      { colId: 'linkage_state', headerName: '联动状态', cellRenderer: LinkageState, ...contentWidth(104, 140, scale) },
      { field: 'recharge_amount', headerName: '当月充值', cellClass: 'money', valueFormatter: p => money(p.value), ...linkageMoneyWidth(rows, row => row.recharge_amount, scale) },
      { field: 'custom_amount', headerName: '特殊费用自定义额', ...editCell('custom_amount'), ...linkageMoneyWidth(rows, row => row.custom_amount, scale) },
      { field: 'remark', headerName: '特殊费用用油备注', ...editCell('remark'), ...contentWidth(140, 340, scale, 1.4) },
      { field: 'fee_amount', headerName: '特殊费用用油', cellClass: 'money', valueFormatter: p => p.data?.enabled ? money(p.value) : '待接续核对', ...linkageMoneyWidth(rows, row => row.fee_amount, scale) },
    ] },
    { headerName: '截至月会议大表', marryChildren: true, children: [
      { colId: 'big_state', headerName: '联动状态', cellRenderer: LinkageState, ...contentWidth(104, 140, scale) },
      { colId: 'big_auto', headerName: '累计自动金额', cellClass: 'money', valueGetter: layoutCallback(p => p.data ? bigAutoAmount(p.data) : ''),
        tooltipValueGetter: p => p.data ? `累计充值 ${money(p.data.big.recharge_amount)}＋累计特殊费用自定义额 ${money(p.data.big.fee_custom_amount)}` : '', valueFormatter: p => money(p.value), ...linkageMoneyWidth(rows, bigAutoAmount, scale) },
      { colId: 'big_amount', headerName: '额外自定义额', autoHeight: true, ...editCell('big_amount'), valueGetter: layoutCallback(p => p.data?.big.extra_amount),
        valueFormatter: ({ data, value }) => data && value != null ? `${money(value)} ${bigSourceLabel(data)}` : '',
        ...linkageMoneyWidth(rows, row => row.big.extra_amount, scale) },
      { colId: 'big_remark', headerName: '独立备注', ...editCell('big_remark'), valueGetter: layoutCallback(p => p.data?.big.remark), ...contentWidth(140, 340, scale, 1.4) },
      { colId: 'big_total', headerName: '大表工程用油', cellClass: 'money', valueGetter: layoutCallback(p => p.data?.big.amount), valueFormatter: p => p.data?.big.enabled ? money(p.value) : '待接续核对', ...linkageMoneyWidth(rows, row => row.big.amount, scale) },
    ] },
  ], [projectNames, rows, scale]);
  const readState = readPhase(query);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';
  return <section className="oilcard-flow-sheet" aria-label="用油联动"><div data-page-chrome className="oilcard-toolbar"><label>核算月<TimePicker label="用油联动核算月" modes={['月']} value={ym} onChange={setYm} disabled={blocked || busy || dirty || uncertain} /></label>
    <label>账户状态<Select aria-label="用油联动账户状态" value={status} onChange={setStatus} disabled={blocked || busy || dirty || uncertain} options={[{ value: 'active', label: '在用' }, { value: 'archived', label: '归档' }, { value: 'all', label: '全部' }]} /></label></div>
    <p className="muted oilcard-linkage-hint">新建正式项目自动启用两项联动。历史未启用项目需核对后手动启用。选择「全部」可查看尚无用卡账户的项目。</p>
    {visibleRows.some(row => !row.enabled || !row.big.enabled) && <p className="muted oilcard-linkage-hint">待接续项目仍按旧记录出报表，核对旧用油总额后再启用。</p>}
    {error && <p role="alert" className="notice">{error}<Button disabled={blocked || busy || !active} onClick={() => void saves.reread()}>重读核对</Button></p>}
    {uncertain && <p role="alert" className="notice">核对刚才的用油自定义额后再继续。<Button disabled={blocked || busy || !verified} onClick={() => saves.confirm()}>已核对，保留输入继续</Button></p>}
    {Object.entries(drafts).filter(([, draft]) => draft.error).map(([key, draft]) => <p key={key} className="oilcard-draft-error">{draft.ym} {labels[draft.field]}：{draft.error}<Button size="small" disabled={disabled || busy} onMouseDown={e => e.preventDefault()} onClick={() => saves.save(key, true)}>重试保存</Button><Button size="small" disabled={blocked || busy || uncertain} onMouseDown={e => e.preventDefault()} onClick={() => saves.update(ds => { const next = { ...ds }; delete next[key]; return next; })}>还原该字段</Button></p>)}
    <ReadStatusLane phase={readState} announce="正在读取用油联动…">
      {query.isError && <p className="notice" role="alert"><span className="read-failure-text">{query.data && '更新未成功，保留上次结果。'}{query.error.message}</span><Button disabled={blocked || busy || !active} onClick={() => void saves.reread()}>重读核对</Button></p>}
    </ReadStatusLane>
    <FirstReadRegion phase={query.data ? 'content' : readState === 'error' ? 'error' : 'pending'} placeholder={<div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState === 'error'} /></div>}>
    {query.data ? <LinkageCells.Provider value={{ rows: rowsByProject, projectNames, drafts, disabled, save: saves.save,
      change: (row, field, value) => { if (disabled) return; const key = keyOf(row, field); saves.update((previous, writing) => { const next = { ...previous }, original = previous[key]?.original ?? valueOf(row, field); if (value === original && !writing) delete next[key]; else next[key] = { projectId: row.project_id, ym: row.ym, field, original, value, error: '' }; return next; }); } }}>
      {!visibleRows.length ? <p className="state">没有符合当前账户状态的项目。</p> : <BusinessGrid table="oilcard-linkage" context={actions} measurement={measurement} grid={{ onGridReady: event => { grid.current = event.api; } }} label="用油联动项目月表" rows={visibleRows} columns={columns} rowId={row => String(row.project_id)} scale={scale} domLayout="autoHeight" />}
    </LinkageCells.Provider> : placeheld && <div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={readState === 'error'} /></div>}</FirstReadRegion></section>;
}
