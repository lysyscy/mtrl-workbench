import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { ColDef, GridApi, GridReadyEvent, ICellRendererParams } from 'ag-grid-community';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { BusinessModal } from '@/shared/ui/business-modal';
import type { BusinessModalLayout } from '@/shared/ui/business-modal';
import { BusinessGrid } from '@/shared/grid/business-grid';
import { numberColumnWidth, pageGridGeometry } from '@/shared/grid/grid';
import { contentColumn } from '@/shared/grid/grid-content-widths';
import { EllipsisText, completeColumnWidth } from '@/shared/grid/grid-text';
import { randomUUID } from '@/shared/api/random-id';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import { mechanicalMoney as money, detailNet, editDetailRow } from './mechanical-api';
import type { Category, DetailRow } from './mechanical-api';
import { activeDetailProject, detailBuckets, detailProject, detailQueue } from './mechanical-detail-model';
import type { ChangeDetailRows, DetailBucket, DetailGroup, DetailProject } from './mechanical-detail-model';

export function mechanicalNumberWidth(values: readonly unknown[], scale: number, control = false, stretch = 0) {
  return numberColumnWidth(values, scale, control, stretch);
}

const fields = {
  zero: [['device','设备名称'],['spec','规格型号'],['unit','单位'],['qty','数量'],['rate','零租单价'],['amount','合价（元）'],['tax','票种／税率'],['net','不含税价'],['date','租赁日期／期间'],['use','用途'],['team','使用班组'],['reviewer','审核人'],['vendor','出租单位'],['plate','车牌号'],['memo','备注']],
  monthly: [['device','设备名称'],['spec','规格型号'],['unit','单位'],['plan','计划月数'],['used','已包月数'],['rate','包月单价'],['amount','合价（元）'],['net','不含税价'],['date','入场日期'],['vendor','出租单位'],['reviewer','审核人'],['tax','票种／税率'],['oil','含油说明'],['plate','车牌号'],['memo','原备注']],
} as const;
type Field = typeof fields[Category][number][0];
const aliases: Partial<Record<Field, string>> = { use: 'usage', vendor: 'lessor', memo: 'note' };
const textColumns: Partial<Record<Field, { minimum: number; flex: number }>> = {
  device: { minimum: 124, flex: 0 },
  spec: { minimum: 88, flex: 1 },
  date: { minimum: 116, flex: 1.3 },
  use: { minimum: 72, flex: 1 },
  team: { minimum: 88, flex: 1 },
  vendor: { minimum: 104, flex: 1.4 },
  oil: { minimum: 82, flex: 1 },
  memo: { minimum: 96, flex: 1.6 },
};
const numericFields = new Set<Field>(['amount', 'rate', 'net', 'qty', 'plan', 'used']);
const emptyRows: DetailRow[] = [];
const actionWidth = 70;
const sequenceWidth = 48;

function exemptPlate(row: DetailRow, oldMonthly: boolean, keywords: string[]) {
  return !row.plate && (oldMonthly || keywords.some(word => String(row.device ?? '').includes(word)));
}

function detailValue(row: DetailRow, field: Field) {
  if (field === 'net') {
    const net = detailNet(row);
    return net === null ? '待补税率' : money(net);
  }
  return String(row[field] ?? row[aliases[field] ?? ''] ?? '');
}

function statusSignals(project: DetailProject) {
  const { draft, problemIds } = project;
  return <>
    {draft && <span className={'status-tag ' + (draft.error || draft.conflicted ? 'status-negative' : 'status-neutral')}>
      {draft.conflicted ? '冲突待核对' : draft.error ? '保存失败' : '未保存'}
    </span>}
    {problemIds.size > 0 && <span className="status-tag status-pending">{problemIds.size}条待补</span>}
  </>;
}

function DetailProjectQueue({ projects, current, choose, query, search, problemsOnly, filter, folded, toggle }: {
  projects: DetailProject[]; current: string; choose: (warehouse: string) => void;
  query: string; search: (query: string) => void; problemsOnly: boolean; filter: (value: boolean) => void;
  folded: DetailBucket[]; toggle: (bucket: DetailBucket) => void;
}) {
  const searching = Boolean(query.trim());
  return <div className="recon-queue detail-project-queue">
    <div className="recon-queue-head"><h2 className="recon-queue-title">项目</h2><small>合价（元）</small></div>
    <div className="recon-queue-filters">
      <Input aria-label="搜索项目" placeholder="搜索项目" allowClear value={query} onChange={event => search(event.target.value)} />
      <Checkbox checked={problemsOnly} onChange={event => filter(event.target.checked)}>仅看待补字段</Checkbox>
    </div>
    {detailBuckets.map(bucket => {
      const list = projects.filter(project => project.bucket === bucket);
      if (!list.length) return null;
      const open = searching || !folded.includes(bucket);
      return <section key={bucket} aria-label={bucket}>
        <Button type="text" className="recon-tier recon-disclose" aria-expanded={open} disabled={searching}
          onClick={() => toggle(bucket)}>{bucket}<span>{list.length}</span></Button>
        {open && list.map(project => <Button key={project.warehouse} type="text" className="recon-project"
          aria-current={current === project.warehouse} onMouseDown={event => event.preventDefault()} onClick={() => choose(project.warehouse)}>
          <span className="recon-project-line"><strong title={project.name}>{project.name}</strong><span className="recon-money">{money(project.gross)}</span></span>
          <span className="detail-project-signals"><span>{project.rows.length} 条</span>{statusSignals(project)}</span>
        </Button>)}
      </section>;
    })}
    {projects.length === 0 && <p className="recon-empty">{problemsOnly && !searching ? '没有待补字段的项目。' : '没有匹配的项目。'}</p>}
  </div>;
}

type DetailEditor = { warehouse: string; id: string; field: Field; baseline: DetailRow[] };
type RowActions = {
  start: (warehouse: string, id: string, field: Field) => void;
  finish: (restoreFocus?: boolean) => void;
  change: (warehouse: string, id: string, field: Field, value: string) => void;
  remove: (warehouse: string, id: string) => void;
};

type DetailGridRow = {
  row: DetailRow; index: number; projectName: string; warehouse: string;
  editing: boolean; writable: boolean; plateExempt: boolean;
};
const detailRowId = (data: DetailGridRow) => data.row.id;
const detailRowSelector = (id: string) => '.ag-row[row-id="' + CSS.escape(id) + '"]';

function detailCell({ data, api }: ICellRendererParams<DetailGridRow>, field: Field, label: string, actions: RowActions) {
  if (!data) return null;
  const { row, index, projectName, warehouse, editing, writable, plateExempt } = data;
  const exempt = field === 'plate' && plateExempt;
  const editable = writable && field !== 'net' && !exempt;
  const value = exempt ? '无需车牌' : detailValue(row, field);
  const inputLabel = projectName + ' 第' + (index + 1) + '行 ' + label;
  if (editing && editable) return <Input aria-label={inputLabel} data-editor-field={field} value={value} maxLength={4000}
    inputMode={numericFields.has(field) ? 'decimal' : 'text'}
    onChange={event => actions.change(warehouse, row.id, field, event.target.value)}
    onFocus={() => api.ensureColumnVisible(field)}
    onKeyDown={event => {
      event.stopPropagation();
      if (event.nativeEvent.isComposing || event.keyCode === 229) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        actions.finish(true);
      }
      if (event.key === 'Tab') {
        const grid = event.currentTarget.closest('.business-grid');
        const inputs = [...(grid?.querySelectorAll<HTMLInputElement>(detailRowSelector(row.id) + ' input') ?? [])];
        const next = inputs[inputs.indexOf(event.currentTarget) + (event.shiftKey ? -1 : 1)];
        if (next) {
          event.preventDefault();
          next.focus({ preventScroll: true });
        }
      }
    }} />;
  const text = value && textColumns[field] ? <EllipsisText text={value} /> : value || '—';
  return editable ? <button type="button" className="detail-cell-edit" tabIndex={field === 'device' ? 0 : -1}
    aria-label={'编辑' + inputLabel} onClick={() => actions.start(warehouse, row.id, field)}>{text}</button> :
    <span className={exempt ? 'muted' : undefined}>{text}</span>;
}

function DetailsTable({ project, category, ym, keywords, scale, writable, editing, problemsOnly, actions, root }: {
  project: DetailProject; category: Category; ym: string; keywords: string[]; scale: number; writable: boolean;
  editing: DetailEditor | null; problemsOnly: boolean; actions: RowActions; root: React.RefObject<HTMLDivElement | null>;
}) {
  const api = useRef<GridApi<DetailGridRow> | null>(null);
  const [scrollbarHeight, setScrollbarHeight] = useState(0);
  const rowCache = useRef(new WeakMap<DetailRow, DetailGridRow>());
  const oldMonthly = category === 'monthly' && ym < '2026-06';
  const widthRows = editing?.baseline ?? project.rows;
  const { name, warehouse } = project;
  const describe = useCallback((row: DetailRow, index: number, active: boolean, canEdit: boolean): DetailGridRow => ({
    row, index, projectName: name, warehouse, editing: active, writable: canEdit, plateExempt: exemptPlate(row, oldMonthly, keywords),
  }), [name, warehouse, oldMonthly, keywords]);
  const contentWidths = useMemo(() => ({
    rows: widthRows.map((row, index) => describe(row, index, false, false)),
    retainBy: detailRowId,
  }), [widthRows, describe]);
  const columns = useMemo<ColDef<DetailGridRow>[]>(() => [
    { colId: 'sequence', headerName: '序号', pinned: 'left', cellClass: 'detail-centered',
      minWidth: sequenceWidth * scale, ...contentColumn<DetailGridRow>('bounded', (data, measure) => measure.text(data.index + 1)),
      valueGetter: ({ data }) => data ? data.index + 1 : '' },
    ...fields[category].map(([field, label]): ColDef<DetailGridRow> => {
      const text = textColumns[field];
      const minWidth = Math.ceil(Math.max((text?.minimum ?? 0) * scale, completeColumnWidth([], label, scale).minWidth));
      const sizing = text ? { initialWidth: minWidth, initialFlex: text.flex, suppressAutoSize: true } :
        contentColumn<DetailGridRow>('bounded', ({ row, plateExempt }, measure) =>
          measure.text(field === 'plate' && plateExempt ? '无需车牌' : detailValue(row, field), { tabular: numericFields.has(field) }));
      return { colId: field, headerName: label, minWidth, ...sizing,
        ...(field === 'device' ? { pinned: 'left' } : {}),
        ...(numericFields.has(field) ? { cellClass: 'money' } : {}),
        cellRenderer: (params: ICellRendererParams<DetailGridRow>) => detailCell(params, field, label, actions) };
    }),
    { colId: 'actions', headerName: '操作', pinned: 'right', cellClass: 'detail-centered',
      minWidth: actionWidth * scale, ...contentColumn<DetailGridRow>('bounded', undefined, measure => measure.buttons(['移除'], { padding: 7 })),
      cellRenderer: ({ data }: ICellRendererParams<DetailGridRow>) => data &&
        <Button danger size="small" disabled={!data.writable} tabIndex={data.editing ? -1 : 0}
          onClick={() => actions.remove(data.warehouse, data.row.id)}>移除</Button> },
  ], [category, scale, actions]);
  const rows = useMemo(() => project.rows.flatMap((row, index) => {
    const active = row.id === editing?.id;
    if (problemsOnly && !active && !project.problemIds.has(row.id)) return [];
    const data = describe(row, index, active, writable);
    const prior = rowCache.current.get(row);
    if (prior && prior.index === index && prior.editing === active && prior.writable === writable &&
        prior.plateExempt === data.plateExempt && prior.warehouse === warehouse && prior.projectName === name) return [prior];
    rowCache.current.set(row, data);
    return [data];
  }), [project.rows, project.problemIds, editing, problemsOnly, writable, describe, warehouse, name]);
  function onGridReady(event: GridReadyEvent<DetailGridRow>) {
    api.current = event.api;
    const scrollbar = root.current?.querySelector<HTMLElement>('.ag-body-horizontal-scroll');
    const observer = new ResizeObserver(() => setScrollbarHeight(scrollbar?.offsetHeight ?? 0));
    if (scrollbar) observer.observe(scrollbar);
    event.api.addEventListener('gridPreDestroyed', () => { api.current = null; observer.disconnect(); });
  }
  useLayoutEffect(() => {
    if (!editing) return;
    let frame = 0;
    let scrolled = false;
    function focusEditor(entry: DetailEditor) {
      const node = api.current?.getRowNode(entry.id);
      const grid = root.current?.querySelector('.business-grid:not([inert])');
      if (node && grid) {
        if (!scrolled) {
          api.current?.ensureNodeVisible(node);
          api.current?.ensureColumnVisible(entry.field);
          scrolled = true;
        }
        const input = grid.querySelector<HTMLInputElement>(detailRowSelector(entry.id) + ' [data-editor-field="' + entry.field + '"]');
        if (input) {
          input.focus({ preventScroll: true });
          if (document.activeElement === input) return;
        }
      }
      frame = requestAnimationFrame(() => focusEditor(entry));
    }
    focusEditor(editing);
    return () => cancelAnimationFrame(frame);
  }, [editing, root]);
  const label = category === 'zero' ? '零租明细' : '包月明细';
  const { rowHeight, headerHeight } = pageGridGeometry(scale);
  const naturalHeight = Math.ceil(headerHeight + rows.length * rowHeight + scrollbarHeight) + 2;
  return <>
    {!rows.length && <p className="recon-empty" role="status">{project.rows.length ? '本项目没有待补字段的明细。' : '本月无明细。'}</p>}
    <div className="mechanical-detail-table" hidden={!rows.length} ref={root} tabIndex={-1} onBlur={event => {
      if (!editing || !(event.target instanceof Element) || !event.target.closest(detailRowSelector(editing.id))) return;
      if (!(event.relatedTarget instanceof Element) || !event.relatedTarget.closest(detailRowSelector(editing.id))) actions.finish();
    }}>
      <BusinessGrid table={'mechanical-details-' + category} label={label} rows={rows} columns={columns} rowId={detailRowId}
        contentWidths={contentWidths} scale={scale} singleLine domLayout="normal" scope={warehouse}
        style={{ height: `min(max(14rem, 64dvh), ${naturalHeight}px)` }}
        grid={{ onGridReady, rowBuffer: 5, rowClassRules: { 'detail-editing-row': ({ data }) => Boolean(data?.editing) } }} />
    </div>
  </>;
}

export function DetailWorkbench({ scale, groups, recovery, category, ym, keywords, selected, choose, problemsOnly, filter, review, writable, paused, change, save, feedback }: {
  scale: number; groups: DetailGroup[]; recovery: DetailGroup | undefined; category: Category; ym: string; keywords: string[];
  selected: string; choose: (warehouse: string) => void; problemsOnly: boolean; filter: (value: boolean) => void;
  review: { warehouse: string; showDraft: boolean } | undefined; writable: boolean; paused: boolean;
  change: ChangeDetailRows; save: (warehouse: string) => void; feedback: (project: DetailProject) => ReactNode;
}) {
  const [query, search] = useState('');
  const [folded, setFolded] = useState<DetailBucket[]>(['本月无明细']);
  const [switchOpen, setSwitchOpen] = useState(false);
  const [editing, setEditing] = useState<DetailEditor | null>(null);
  const editor = useRef<DetailEditor | null>(null);
  const root = useRef<HTMLDivElement>(null);
  function setEditor(next: DetailEditor | null) {
    editor.current = next;
    setEditing(next);
  }

  const projects = useMemo(() => groups.map(group => detailProject(group, category, ym, keywords,
    review?.warehouse === group.warehouse && review.showDraft)), [groups, category, ym, keywords, review]);
  const visible = detailQueue(projects, query, problemsOnly);
  const selectedBucket = projects.find(project => project.warehouse === selected)?.bucket;
  useEffect(() => {
    if (selectedBucket === '本月无明细') setFolded(previous => previous.filter(bucket => bucket !== selectedBucket));
  }, [selected, selectedBucket]);
  const project = recovery && recovery.warehouse === selected ? detailProject(recovery, category, ym, keywords, Boolean(review?.showDraft))
    : activeDetailProject(projects, selected, problemsOnly, editing?.warehouse);
  const warehouse = project?.warehouse ?? '';
  useEffect(() => {
    if (problemsOnly && !editing && warehouse && warehouse !== selected) choose(warehouse);
  }, [problemsOnly, editing, warehouse, selected, choose]);
  const canEdit = writable && !project?.draft?.conflicted;
  const current = useRef({ change, save, canEdit, warehouse, rows: project?.rows ?? emptyRows });
  current.current = { change, save, canEdit, warehouse, rows: project?.rows ?? emptyRows };

  const finish = useCallback((restoreFocus = false) => {
    const entry = editor.current;
    if (!entry) return;
    setEditor(null);
    current.current.save(entry.warehouse);
    if (restoreFocus) requestAnimationFrame(() => {
      if (editor.current) return;
      const cell = root.current?.querySelector<HTMLButtonElement>(detailRowSelector(entry.id) + ' [col-id="' + entry.field + '"] button');
      (cell ?? root.current)?.focus({ preventScroll: true });
    });
  }, []);
  const actions = useMemo<RowActions>(() => ({
    start(warehouse, id, field) {
      if (warehouse !== current.current.warehouse || !current.current.canEdit) return;
      finish();
      setEditor({ warehouse, id, field, baseline: current.current.rows });
    },
    finish,
    change(warehouse, id, field, value) {
      current.current.change(warehouse, rows => rows.map(row => row.id === id ? editDetailRow(row, field, value, category) : row));
    },
    remove(warehouse, id) {
      if (editor.current?.id === id) setEditor(null);
      current.current.change(warehouse, rows => rows.filter(row => row.id !== id));
      current.current.save(warehouse);
    },
  }), [category, finish]);

  const scopeEditor = editing?.warehouse === warehouse && canEdit ? editing : null;
  function add() {
    finish();
    const row = { id: randomUUID(), device: '', unit: '台班', amount: '', tax: '' };
    setEditor({ warehouse, id: row.id, field: 'device', baseline: project?.rows ?? emptyRows });
    change(warehouse, rows => [...rows, row]);
  }
  function select(warehouse: string) {
    finish();
    choose(warehouse);
    setSwitchOpen(false);
  }
  useLayoutEffect(() => {
    if (editing && !scopeEditor) setEditor(null);
  }, [editing, scopeEditor]);

  const queueProps = {
    projects: visible, current: warehouse, choose: select, query, search, problemsOnly, folded,
    filter: (next: boolean) => { finish(); filter(next); },
    toggle: (bucket: DetailBucket) => setFolded(previous => previous.includes(bucket) ? previous.filter(item => item !== bucket) : [...previous, bucket]),
  };
  return <div className="mechanical-work mechanical-details">
    <div className="recon-shell">
      <aside aria-label="项目队列"><DetailProjectQueue {...queueProps} /></aside>
      <div className="recon-main">
        <Button htmlType="button" className="recon-choose" onClick={() => setSwitchOpen(true)}>切换项目（{visible.length}）</Button>
        {project ? <section className="recon-desk" aria-label={project.name + ' 明细工作台'}>
          <header className="recon-header">
            <div className="recon-header-top">
              <div className="recon-header-title"><h2>{project.name}</h2><span className="status-tag status-neutral">{project.rows.length} 条明细</span>{statusSignals(project)}</div>
              <Button htmlType="button" type="primary" className="detail-add" disabled={!canEdit} onMouseDown={event => event.preventDefault()} onClick={add}>增行</Button>
            </div>
            <div className="recon-header-equation">
              <div className="recon-equation">
                <span className="recon-term">合价 <strong className="recon-money">{money(project.gross)}</strong></span>
                <span className="recon-term">不含税价 <strong className="recon-money">{money(project.net)}</strong></span>
              </div>
              <span className="recon-unit">金额单位：元</span>
            </div>
          </header>
          {feedback(project)}
          <DetailsTable project={project} category={category} ym={ym} keywords={keywords} scale={scale}
            writable={canEdit} editing={scopeEditor} problemsOnly={problemsOnly} actions={actions} root={root} />
        </section> : <p className="recon-empty">{problemsOnly ? '没有待补字段的项目。' : '请在“管理显示名单”中选择项目。'}</p>}
      </div>
    </div>
    <DialogPresence>{switchOpen && <MechanicalDialog className="mechanical-queue-dialog" title="切换项目" busy={false}
      paused={paused} close={() => setSwitchOpen(false)}>
      <DetailProjectQueue {...queueProps} />
    </MechanicalDialog>}</DialogPresence>
  </div>;
}

export function MechanicalDialog({ title, close, busy, dirty = false, paused = false, className = '', layout = 'scroll-body', footer, children }: {
  className?: string; title: string; close: () => void; busy: boolean; dirty?: boolean; paused?: boolean;
  layout?: BusinessModalLayout;
  footer?: React.ReactNode | ((requestClose: () => boolean) => React.ReactNode);
  children: React.ReactNode | ((requestClose: () => boolean) => React.ReactNode);
}) {
  const titleId = useId();
  const closing = useDialogClose({ busy, dirty, close, active: !paused });
  const body = typeof children === 'function' ? children(closing.requestClose) : children;
  const actions = typeof footer === 'function' ? footer(closing.requestClose) : footer;
  if (layout === 'pane') {
    return <BusinessModal open={!paused} layout="pane" requestClose={closing.requestClose} className={`mechanical-dialog ${className}`} titleId={titleId}>
      <DialogContents title={title} titleId={titleId} closing={closing}>
        {body}
        {actions !== undefined && <div className="dialog-actions">{actions}</div>}
      </DialogContents>
    </BusinessModal>;
  }
  return <BusinessModal open={!paused} layout={layout} requestClose={closing.requestClose} className={`mechanical-dialog ${className}`} titleId={titleId}>
    <DialogContents title={title} titleId={titleId} closing={closing} footer={actions !== undefined ? <div className="dialog-actions">{actions}</div> : undefined}>
      {body}
    </DialogContents>
  </BusinessModal>;
}
