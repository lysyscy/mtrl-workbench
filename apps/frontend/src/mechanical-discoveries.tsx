import { Fragment } from 'react';
import { Button, Input, Segmented } from 'antd';
import type { ICellRendererParams } from 'ag-grid-community';
import { BoundedGrid } from './bounded-grid';
import { numberColumnWidth } from './grid';
import { layoutCallback } from './grid-layout-callback';
import { mechanicalMoney as money } from './mechanical-api';
import type { Discovery, SourceRow } from './mechanical-api';
import { compareDiscoveries, discoveryKinds, discoverySummary, discoveryTime, groupDiscoveriesByProject, sourceTotals, workTime } from './mechanical-work-model';

export type DiscoveryFilter = { query: string; view: 'project' | 'detail'; expanded: string[] };
type FindingRow = { key: string; project: string; discovery: Discovery } & ({ kind: 'finding' } | { kind: 'group'; count: number });

function Time({ discovery }: { discovery: Discovery }) {
  const date = discoveryTime(discovery);
  return date ? <time dateTime={date}>{workTime(date)}</time> : '—';
}

function Kind({ discovery }: { discovery: Discovery }) {
  return <span className={`status-tag ${discovery.kind === 'unmapped' || discovery.kind === 'missing-project' ? 'status-pending' : 'status-info'}`}>
    {discoveryKinds[discovery.kind]}
  </span>;
}

export function DiscoveryList({findings, label, filter, onFilter, shown, scale = 1, blocked, writable, review, add}: {
  findings: Discovery[]; label: (warehouse: string) => string; filter: DiscoveryFilter; onFilter: (filter: DiscoveryFilter) => void;
  shown: string[]; scale?: number; blocked: boolean; writable: boolean; review: (d: Discovery) => void; add: (warehouse: string) => void;
}) {
  const query = filter.query.trim().toLowerCase();
  const matches = findings.filter(d => [d.warehouse, d.warehouse && label(d.warehouse), d.projectName, d.projectId,
    discoveryKinds[d.kind], discoverySummary(d), discoveryTime(d), ...Object.values(d.sources ?? {}).flatMap(rows => rows.flatMap(row => [row.bill, row.title]))]
    .join(' ').toLowerCase().includes(query));
  const groups = groupDiscoveriesByProject(matches, label);
  const renderRows = (group: typeof groups[number]): FindingRow[] => group.findings.map(discovery => ({
    key:'finding:'+discovery.id, kind:'finding', project:group.name, discovery,
  }));
  const rows: FindingRow[] = filter.view === 'detail' ? groups.flatMap(renderRows)
    .sort((a, b) => compareDiscoveries(a.discovery, b.discovery))
    : groups.flatMap(group => [{ key:group.key, kind:'group', project:group.name, discovery:group.findings[0]!, count:group.findings.length },
      ...(filter.expanded.includes(group.key) ? renderRows(group) : [])]);
  function actions({ data: row }: ICellRendererParams<FindingRow>) {
    if (!row) return null;
    if (row.kind === 'group') {
      const expanded = filter.expanded.includes(row.key);
      return <Button size="small" aria-expanded={expanded} onClick={() => onFilter({
        ...filter, expanded:expanded ? filter.expanded.filter(key => key !== row.key) : [...filter.expanded, row.key],
      })}>{expanded ? '收起明细' : '展开明细'}</Button>;
    }
    const d = row.discovery;
    return <div className="recon-actions">
      <Button size="small" disabled={blocked} onClick={() => review(d)}>核实发现</Button>
      {d.warehouse && !shown.includes(d.warehouse) && <Button size="small" disabled={blocked || !writable} onClick={() => add(d.warehouse)}>加入显示</Button>}
    </div>;
  }
  return <>
    <div className="recon-discovery-filters">
      <Input aria-label="搜索项目或关键词" placeholder="搜索项目或关键词" allowClear value={filter.query} onChange={e => onFilter({...filter, query:e.target.value})}/>
      <Segmented<DiscoveryFilter['view']> aria-label="来源发现显示方式" value={filter.view} onChange={view => onFilter({...filter, view})}
        options={[{ label:'按项目归并', value:'project' }, { label:'全部明细', value:'detail' }]}/>
    </div>
    {rows.length ? <BoundedGrid fill minRows={4} scale={scale} table="mechanical-discoveries" className="mechanical-modal-table recon-discovery-table"
      label="待核实来源发现" rows={rows} rowId={row => row.key} grid={{ getRowClass:p => p.data?.kind === 'group' ? 'recon-discovery-group' : '' }} columns={[
        {field:'project',headerName:'项目',flex:1.1,minWidth:Math.round(150 * scale),suppressAutoSize:true,wrapText:true,autoHeight:true,cellRenderer:({data:row}:ICellRendererParams<FindingRow>) => row && <>
          {row.project}{row.kind === 'group' && <small>{row.count} 条待核实</small>}</>},
        {colId:'kind',headerName:'发现类型',width:Math.round(104 * scale),minWidth:Math.round(96 * scale),maxWidth:Math.round(130 * scale),suppressAutoSize:true,cellRenderer:({data:row}:ICellRendererParams<FindingRow>) => row && <Kind discovery={row.discovery}/>},
        {colId:'summary',headerName:'金额 / 摘要',flex:1.6,minWidth:Math.round(200 * scale),suppressAutoSize:true,wrapText:true,autoHeight:true,valueGetter:layoutCallback(p => discoverySummary(p.data!.discovery))},
        {colId:'time',headerName:'发现时间',width:Math.round(140 * scale),minWidth:Math.round(132 * scale),maxWidth:Math.round(164 * scale),suppressAutoSize:true,cellRenderer:({data:row}:ICellRendererParams<FindingRow>) => row && <Time discovery={row.discovery}/>},
        {colId:'actions',headerName:'操作',width:Math.round(164 * scale),minWidth:Math.round(152 * scale),maxWidth:Math.round(200 * scale),suppressAutoSize:true,cellRenderer:actions},
      ]}/>
      : <p className="recon-empty">{query ? '没有匹配的来源发现。' : '暂无待核实的来源发现。'}</p>}
  </>;
}

function Sources({ sources }: { sources: Record<string, SourceRow[]> }) {
  return <>{sourceTotals.map(([kind, label]) => {
    const rows = sources[kind] ?? [];
    return rows.length > 0 && <details key={kind}><summary>{label}（{rows.length} 条）</summary>
      <BoundedGrid maxHeight="calc(260px * var(--fscale))" minRows={3} table={'mechanical-sources-'+kind} className="mechanical-modal-table" label={label+'单据'} rows={rows} rowId={row=>row.id} columns={[
        {colId:'bill',headerName:'单号',valueGetter:layoutCallback(p=>p.data!.bill||p.data!.id)},
        {colId:'title',headerName:'单据标题',valueGetter:layoutCallback(p=>p.data!.title||'—')},
        {colId:'period',headerName:'来源周期',valueGetter:layoutCallback(p=>p.data!.periodName||p.data!.periodKey||'未可靠映射')},
        {colId:'amount',headerName:'本期结算额',...numberColumnWidth(rows.map(row=>money(row.amount))),cellClass:'money',valueGetter:layoutCallback(p=>money(p.data!.amount))},
        {colId:'approval',headerName:'本期审批额',...numberColumnWidth(rows.map(row=>money(row.approval))),cellClass:'money',valueGetter:layoutCallback(p=>money(p.data!.approval))},
      ]}/></details>;
  })}</>;
}

export function DiscoveryEvidence({ discovery }: { discovery: Discovery }) {
  const reason = discovery.kind === 'unmapped' ? '归属尚未唯一确定，金额未分配。请先核实对应项目。'
    : discovery.kind === 'first' ? '首次发现。请核对历史金额及报表覆盖范围。'
    : discovery.kind === 'missing-project' ? '原有项目本轮未返回，旧值保留。' : 'i8 单据或金额有变化，请核实报表是否覆盖。';
  return <>
    <dl className="recon-discovery-evidence">
      <dt>发现时间</dt><dd><Time discovery={discovery}/></dd>
      <dt>发现原因</dt><dd>{reason}</dd>
      {sourceTotals.map(([kind, label]) => <Fragment key={kind}><dt>{label}</dt><dd>{money(discovery.totals?.[kind])}{discovery.totals?.[kind] != null && ' 元'}</dd></Fragment>)}
    </dl>
    {discovery.sources && <Sources sources={discovery.sources}/>}
  </>;
}
