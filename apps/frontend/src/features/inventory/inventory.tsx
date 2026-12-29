import { useAmountComparator } from '@/shared/api/use-amount-comparator';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Select from 'antd/es/select';
import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ColDef, GridApi, ICellRendererParams, ModelUpdatedEvent } from 'ag-grid-community';
import { readProjects, requestJson } from '@/shared/api/api';
import type { Identity } from '@/shared/api/api';
import { ProjectPicker, reportMonth } from '@/shared/ui/ledger-controls';
import { TimePicker } from '@/shared/ui/time-picker';
import { gridTheme } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { createDomCellRenderer, syncNativeButton } from '@/shared/grid/grid-cell-dom';
import { money } from '@/shared/api/api';
import { coarseRows, effectiveValues, fields, inventoryAdjustment, inventoryQuery, reloadInventory, sumRows } from './inventory-api';
import type { Field, InventoryRow } from './inventory-api';
import { InventoryAdjust } from './inventory-adjust';
import { I8ReportFetch, useReportFetchPending } from '@/shared/i8/i8-report-fetch';
import { SettlementExport } from '@/features/settlement/public';
import { PreparedGrid, useGridPresentation } from '@/shared/grid/grid-presentation';
import { valueFilterColumn } from '@/shared/grid/grid-value-filter';
import { compareFilterValues, normalizeDateFilterValue } from '@/shared/grid/grid-value-filter-model';
import { ReadFailure, ReadPlaceholder, ReadStatusLane, readPhase } from '@/shared/ui/read-region';

type InventoryGridRow = InventoryRow & { located?: true };
interface FilteredView {
  source: InventoryGridRow[];
  model: string;
  rows: InventoryGridRow[];
}

const defaultColumn: ColDef<InventoryGridRow> = {resizable:true,suppressMovable:true,wrapHeaderText:true};
const inventoryRowId = (row: InventoryRow) => String(row.id);
const formatFilterAmount = (value: unknown) => money(String(value));
const emptyResult = '当前筛选条件下没有库存单据';
const demandFields = new Set<Field>(['material','spec','vendor','warehouse','wbs_name','cbs_name']);
// constraint: AG Grid resets a column filter when its handler changes.
const filterColumns = fields.map(([field, headerName, type]) => ({
  field, type,
  definition: valueFilterColumn<InventoryGridRow>({
    field, headerName,
    ...contentColumn<InventoryGridRow>(demandFields.has(field)?'demand':'bounded',type === 'num' ? (row,measure,pinned) => {
      const value = row[field];
      const formatted = value ? formatFilterAmount(value) : '';
      return measure.text(formatted.replace(/\d/g, '0'),{tabular:true,weight:pinned?600:400});
    } : undefined,measure=>measure.text(headerName,{size:12,weight:500})+measure.px(26),{compact:true}),
    ...(field === 'doc_date' ? { comparator: (a, b) => compareFilterValues(a, b, 'date') } : {}),
  }, {
    kind: field === 'doc_date' ? 'date' : type === 'num' ? 'number' : 'text',
    value: row => field === 'doc_date' ? normalizeDateFilterValue(row.doc_date) : row[field],
    keepVisible: (row: InventoryGridRow) => row.located === true,
    ...(type === 'num' ? { format: formatFilterAmount } : {}),
  }),
}));
const layoutColumns = [
  ...fields.map(([id,,type]) => ({ id, text: (row: InventoryRow) => type === 'num' ? row[id] ? money(row[id]) : '' : row[id] ?? '', wrap: type !== 'num' && !['doc_no','doc_date','biz_type'].includes(id), className: 'inventory-cell-text' })),
  { id: 'actions', text: () => '', wrap: false, fixedHeight: true },
];
type AdjustmentControls = { unavailable: boolean; pendingId: number | null };
function canAdjust(row: InventoryRow, {unavailable, pendingId}: AdjustmentControls) {
  return !unavailable && (pendingId === null || pendingId === row.id);
}
const totalsOf = (rows: InventoryRow[]) => rows.length ? [{id:-1,doc_no:'合计',qty:sumRows(rows,'qty'),amount:sumRows(rows,'amount'),adj_amount:sumRows(rows,'adj_amount'),tax_total:sumRows(rows,'tax_total')}] : [];

export function InventoryPage({me,blocked,active}:{me:Identity|null;blocked:boolean;active:boolean}) {
  const location = useLocation(), navigate = useNavigate();
  const rawTarget = active ? new URLSearchParams(location.search).get('row') : null;
  const target = rawTarget && /^\d+$/.test(rawTarget) && Number.isSafeInteger(Number(rawTarget)) && Number(rawTarget) > 0 ? Number(rawTarget) : null;
  function clearLocation() { const params = new URLSearchParams(location.search); params.delete('row'); void navigate({ pathname: location.pathname, search: params.toString() }, { replace: true }); }
  const client = useQueryClient(), root = useRef<HTMLDivElement>(null);
  const [period,setPeriod] = useState(reportMonth), [ids,setIds] = useState<number[]>([]), [direction,setDirection] = useState('全部'), [onlyAdjusted,setOnlyAdjusted] = useState(false), [onlyMissing,setOnlyMissing] = useState(false);
  const [filtered,setFiltered] = useState<FilteredView | null>(null);
  const lastFiltered = useRef<FilteredView | null>(null);
  const [editing,setEditing] = useState<InventoryRow|null>(null), [fetchMonth,setFetchMonth] = useState<string|null>(null);
  const [pending,setPending] = useState<InventoryRow|null>(null);
  const {month:fetchPending, update:updateFetchPending, error:storageError} = useReportFetchPending('inventory', me?.account ?? '');

  const requestPeriod = target !== null || period === '全部' ? '' : period;
  const listQuery = inventoryQuery(requestPeriod), editQuery = inventoryQuery(requestPeriod, editing);
  const query = useQuery({...listQuery, enabled:active && !blocked});
  const editSource = useQuery({...editQuery, enabled:active && !blocked && editQuery.queryKey[1] !== listQuery.queryKey[1]});
  const projects = useQuery({queryKey:['projects','active'],enabled:active && !blocked,queryFn:async({signal}) => readProjects(await requestJson('/api/m01/projects',{signal}))});
  const warehouses = ids.flatMap(id => {
    const project = projects.data?.find(p => p.id === id);
    if (!project?.warehouse_name) return ['__unavailable__'];
    return [project.warehouse_name, ...(project.alias_warehouses ?? [])];
  });
  const warehouseKey = warehouses.join('\0');
  const displayedRows=useMemo(()=>(query.data?.rows??[]).map(row=>{const values=effectiveValues(row);return {...row,...values,amount:row.amount};}),[query.data]);
  const missingCount = useMemo(() => displayedRows.filter(row => row.missing_in_i8).length, [displayedRows]);
  const coarse = useMemo(() => coarseRows(displayedRows,period,warehouses,direction,onlyAdjusted,onlyMissing),[displayedRows,period,warehouseKey,direction,onlyAdjusted,onlyMissing]);
  const gridRows = useMemo<InventoryGridRow[]>(() => {
    if (target === null) return coarse;
    const row = displayedRows.find(row => row.id === target);
    return row ? [{ ...row, located: true }] : [];
  }, [coarse, displayedRows, target]);
  const rows = target === null && filtered?.source === gridRows ? filtered.rows : gridRows;
  const scale = Number(me?.ui_scale_css ?? 1), paused = blocked || !active;
  async function reload(row?: InventoryRow) {
    const data = await reloadInventory(client, requestPeriod, row);
    return data;
  }
  const grid = useRef<GridApi<InventoryGridRow> | null>(null);
  const syncVisibleRows = useCallback(({ api }: ModelUpdatedEvent<InventoryGridRow>) => {
    const source = api.getGridOption('rowData');
    const previous = lastFiltered.current;
    if (!source || !api.isColumnFilterPresent()) {
      if (previous) { lastFiltered.current = null; setFiltered(null); }
      return;
    }
    const model = JSON.stringify(api.getFilterModel());
    if (previous?.source === source && previous.model === model) return;
    const rows: InventoryGridRow[] = [];
    api.forEachNodeAfterFilter(node => { if (node.data) rows.push(node.data); });
    const next = { source, model, rows };
    lastFiltered.current = next;
    setFiltered(next);
  }, []);
  const controls = useRef<AdjustmentControls>({ unavailable: true, pendingId: null });
  const unavailable = paused || query.isError || query.isFetching;
  const pendingId = pending?.id ?? null;
  const coarseTotals = useMemo(() => totalsOf(coarse), [coarse]);
  const totals = useMemo(() => rows === coarse ? coarseTotals : totalsOf(rows), [rows, coarse, coarseTotals]);
  const compareAmounts = useAmountComparator(displayedRows);
  const columns = useMemo<ColDef<InventoryGridRow>[]>(() => {
    function syncAdjustment(gui: HTMLDivElement, {data: row, node}: ICellRendererParams<InventoryGridRow>) {
      if (!row || node.rowPinned) return;
      const button = gui.firstElementChild instanceof HTMLButtonElement ? gui.firstElementChild : gui.appendChild(gui.ownerDocument.createElement('button'));
      syncNativeButton(button, {
        text: row.missing_in_i8 ? 'i8已消失 · 核对' : row.adjusted ? '查看 / 调整' : '办理调整', small: true, disabled: !canAdjust(row, controls.current),
        onClick: () => { if (canAdjust(row, controls.current)) setEditing(row); },
      });
    }
    return [
      ...filterColumns.map(({field,type,definition}):ColDef<InventoryGridRow> => ({...definition,wrapText:type !== 'num' && !['doc_no','doc_date','biz_type'].includes(field),
        ...(type === 'num' ? {cellClass:'money',valueFormatter:(p:{value:unknown}) => p.value === '' || p.value == null ? '' : formatFilterAmount(p.value),comparator:compareAmounts} : {}),
        ...(field === 'doc_no' ? {pinned:'left' as const} : {}),
        ...(['doc_no','doc_date','biz_type'].includes(field)?{cellClass:'inventory-identifier',suppressAutoSize:true}:{}),
      })),
      {colId:'actions',headerName:'调整单',pinned:'right',sortable:false,
        ...contentColumn('bounded',undefined,measure=>Math.max(measure.buttons(['查看 / 调整']),measure.buttons(['办理调整']),measure.buttons(['i8已消失 · 核对']))),
        cellRenderer:createDomCellRenderer<InventoryGridRow>({render: syncAdjustment, update: syncAdjustment})},
    ];
  },[compareAmounts]);
  const contentWidths = useMemo(() => ({rows,totals:totals as InventoryGridRow[],fullRows:gridRows}),[rows,totals,gridRows]);
  const presentation = useGridPresentation<InventoryGridRow>({ table: 'inventory', root, active: active && !blocked && query.data !== undefined, rows, totals: contentWidths.totals, columns, measurement:layoutColumns,
    contentWidths, scope: JSON.stringify([period,[...ids].sort(),direction,onlyAdjusted,onlyMissing,filtered?.model,target]), identity: [...ids].sort().join(','), rowId: inventoryRowId, scale });
  useLayoutEffect(() => {
    if (controls.current.unavailable === unavailable && controls.current.pendingId === pendingId) return;
    controls.current = { unavailable, pendingId };
    if (!grid.current?.isDestroyed()) grid.current?.refreshCells({ force: true, columns: ['actions'] });
  }, [unavailable, pendingId]);
  const edit = editing && inventoryAdjustment(editSource.data, editing.id);
  const readState = readPhase(query, query.data !== undefined && query.data.rows.length === 0);
  const placeheld = readState === 'idle' || readState === 'reading' || readState === 'error';
  const firstRead = placeheld && (!grid.current || grid.current.isDestroyed());
  const singleMonth = /^\d{4}-\d{2}$/.test(period);
  return <section className="wb-surface inventory-page page-shell page-shell--fill" data-page-layout="fill" aria-label="库存单据与调整单">
    <div className="wb-toolbar inventory-toolbar" data-page-chrome>
      <div className="inventory-toolbar-field"><span>核算期间</span><TimePicker singleEntry label="库存核算期间" value={period} modes={['月','跨月','年','全部']} onChange={setPeriod} disabled={paused} /></div>
      <ProjectPicker label="库存项目" projects={(projects.data ?? []).filter(p => query.data?.projects.includes(p.warehouse_name ?? ''))} selected={ids} pick={setIds} multiple emptyLabel="全部项目" disabled={paused || projects.isPending || projects.isError} />
      <label className="inventory-toolbar-field">方向<Select aria-label="库存方向" value={direction} onChange={setDirection} options={['全部','入库','出库'].map(value => ({value,label:value}))} disabled={paused} /></label>
      <Checkbox checked={onlyAdjusted} disabled={paused} onChange={e => setOnlyAdjusted(e.target.checked)}>只看被调整行</Checkbox>
      <span className="inventory-count" aria-live="polite" aria-atomic="true"><span className="inventory-count-feedback" key={`${rows.length}:${query.data?.rows.length ?? 0}`}>{query.data ? `${rows.length} / ${query.data.rows.length} 行` : '尚未读取'}</span></span>
      <div className="wb-toolbar-actions">
        <Button htmlType="button" disabled={paused || !me || Boolean(pending)} onClick={() => setFetchMonth(fetchPending ?? (singleMonth ? period : reportMonth()))}>{fetchPending ? '核对抓取…' : '按月抓取…'}</Button>
        {!singleMonth && <span className="inventory-export-hint">导出请选择单月</span>}
        <SettlementExport url={`/api/m08/inventory/export?${new URLSearchParams({period})}`} scope={`${period} 库存（含数据透视表）`} paused={paused} disabled={query.isPending || query.isError || !singleMonth}>
          <p>按核算期间导出全部项目；不受本页项目、方向和列筛选限制。</p><p>读取最近抓取的源文件，不叠加调整单。包含原单明细、过程资料透视、安全文明施工费透视；没有缓存时请先抓取。</p>
        </SettlementExport>
      </div>
    </div>
    {rawTarget !== null && <p className="inventory-location" role="status">{target === null ? '定位参数无效。' : query.data ? rows.length ? `已定位 ${rows[0]!.doc_no} #${rows[0]!.seq}` : '原行已不在当前库存中，请重读核对。' : '正在定位库存原行…'}<Button htmlType="button" disabled={paused} onClick={clearLocation}>清除定位</Button><span>清除后恢复原筛选</span></p>}
    {missingCount > 0 && <p className="inventory-warning inventory-missing-alert" role="alert"><span>当前有 {missingCount} 条已打调整单的记录在最近一次 i8 抓取中已消失（可能已在 i8 作废），当前仍保留并继续计入汇总，请尽快核对。</span><Button htmlType="button" size="small" disabled={paused} onClick={() => setOnlyMissing(value => !value)}>{onlyMissing ? '显示全部行' : '只看 i8 已消失行'}</Button></p>}
    {pending && <p className="inventory-warning" role="alert">{pending.doc_no} #{pending.seq} 的调整结果待核实。<Button htmlType="button" disabled={paused} onClick={() => setEditing(pending)}>核对这条调整</Button></p>}
    {storageError && <p className="notice" role="alert">{storageError}</p>}
    <ReadStatusLane phase={readState} announce="正在读取库存单据…" className="inventory-read-status">{(readState === 'error' || readState === 'stale') && <ReadFailure read={query} retained={query.data ? '读取更新失败，保留上次读取的内容。' : undefined} />}{projects.isError && <ReadFailure read={projects} label="项目清单" retained="项目清单更新未成功，保留上次结果。" />}</ReadStatusLane>
    {firstRead ? <div className="inventory-grid page-fill-stage inventory-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={8} quiet={readState === 'error'} /></div> : <PreparedGrid presentation={presentation} className="inventory-grid page-fill-stage" errorClassName="notice" grid={{theme:gridTheme,alwaysShowVerticalScroll:true,rowBuffer:20,
      rowData:gridRows,enableFilterHandlers:true,popupParent:document.body,onModelUpdated:syncVisibleRows,
      getRowId:p=>String(p.data.id),rowClassRules:{'inventory-row-missing':p=>Boolean(p.data?.missing_in_i8)},defaultColDef:defaultColumn,suppressScrollOnNewData:true,suppressColumnVirtualisation:true,
      loading: readState === 'reading', suppressOverlays: placeheld ? ['noRows', 'noMatchingRows'] : [],
      localeText:{loadingOoo:'正在读取库存单据…',noRowsToShow:emptyResult,noMatchingRows:emptyResult},onGridReady:e=>{grid.current=e.api;}}} />}
    <DialogPresence>{editing && edit && <InventoryAdjust key={editing.id} row={edit.row ?? editing} properties={editSource.data?.materialProperties??[]} adjustment={edit.adjustment} me={me} paused={paused} close={() => setEditing(null)} reload={reload} unknown={Boolean(pending)} onUnknown={value => setPending(value ? editing : null)} missing={edit.missing} />}</DialogPresence>
    <DialogPresence>{fetchMonth !== null && <I8ReportFetch source="inventory" month={fetchMonth} me={me} paused={paused} close={() => setFetchMonth(null)} refresh={async() => {await reload();}} pending={Boolean(fetchPending)} onPending={updateFetchPending} />}</DialogPresence>
  </section>;
}
