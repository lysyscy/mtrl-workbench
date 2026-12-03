import { useState } from 'react';
import type { ReactNode } from 'react';
import { Button, Input, Popconfirm, Segmented } from 'antd';
import type { ReconciliationState, ReconciliationMode } from './mechanical-api';
import { mechanicalMoney as money } from './mechanical-api';
import { MonthlyComparison, Amount } from './mechanical-months';
import type { WorkWrite } from './mechanical-months';
import { ClearingForm, ItemEditor, ItemLedger, newItem } from './mechanical-items';
import type { ItemSelection } from './mechanical-items';
import { validMonth } from './mechanical-fields';
import { projectItems, projectQueueSignals, projectRelation, projectRelationTier, workTime } from './mechanical-work-model';

type Project = ReconciliationState['projects'][number];
export type QueueScope = 'shown' | 'all';
export type ConfirmDraftChange = (change: () => void) => void;
const tiers = ['有未解释差额', '超期或待核实', '待补平未超期', '已对平及其他'];

export function ProjectQueue({data, projects, mode, current, choose, disabled, scope, onScope, query, onQuery, embedded}: {
  data: ReconciliationState; projects: Project[]; mode: ReconciliationMode; current: string; choose: (wh: string) => void; disabled: boolean;
  scope: QueueScope; onScope: (scope: QueueScope) => void; query: string; onQuery: (query: string) => void; embedded?: boolean;
}) {
  const [folded, setFolded] = useState<number[]>([4]);
  const bucketed = projects.map(project => ({ project, tier: projectRelationTier(data, project, mode) }));
  return <div className="recon-queue">
    {!embedded && <div className="recon-queue-head"><h2 className="recon-queue-title">项目</h2><small>未解释差额</small></div>}
    <div className="recon-queue-filters">
      <Segmented<QueueScope> aria-label="项目范围" value={scope} disabled={disabled} onChange={onScope}
        options={[{label:'显示名单',value:'shown'},{label:'全部项目',value:'all'}]}/>
      <Input aria-label="搜索项目" placeholder="搜索项目" allowClear value={query} disabled={disabled} onChange={e => onQuery(e.target.value)}/>
    </div>
    {tiers.map((name, index) => {
      const tier = index + 1;
      const list = bucketed.filter(row => row.tier === tier);
      if (!list.length) return null;
      const open = !folded.includes(tier) || Boolean(query.trim());
      return <section key={tier}>
        <Button type="text" className="recon-tier recon-disclose" aria-expanded={open}
          onClick={() => setFolded(prev => prev.includes(tier) ? prev.filter(n => n !== tier) : [...prev, tier])}
          disabled={Boolean(query.trim())}>{name}<span>{list.length}</span></Button>
        {open && list.map(({ project }) => {
          const rel = projectRelation(data, project.warehouse, mode);
          const summary = projectQueueSignals(data, project, mode);
          return <Button type="text" key={project.warehouse} className="recon-project" aria-current={current === project.warehouse} disabled={disabled} onClick={() => choose(project.warehouse)}>
            <span className="recon-project-line"><strong title={project.name}>{project.name}</strong><Amount gap value={rel.unexplained}/></span>
            <small title={summary.full}>{summary.text}</small>
          </Button>;
        })}
      </section>;
    })}
    {!projects.length && <p className="muted">没有匹配的项目。</p>}
  </div>;
}

export function ProjectDesk({data, project, mode, disabled, write, initialize, fetch, fetchBlocked, feedback, confirmDraftChange, onDraftDirty}: {
  data: ReconciliationState; project: Project; mode: ReconciliationMode; disabled: boolean; write: WorkWrite;
  initialize: () => void; fetch: () => void; fetchBlocked: boolean; feedback: ReactNode;
  confirmDraftChange: ConfirmDraftChange; onDraftDirty: (dirty: boolean) => void;
}) {
  const [editing, setEditing] = useState<{ selection: ItemSelection | null; version: number }>({ selection: null, version: 0 });
  const [allMonths, setAllMonths] = useState(false);
  const wh = project.warehouse, report = mode === 'report';
  const r = projectRelation(data, wh, mode);
  const items = projectItems(data, wh, mode);
  const docs = data.billDifferences.filter(d => d.warehouse === wh);
  const counts = new Map<string, number>();
  for (const item of items) {
    if (item.origin_month && item.status !== 'completed' && item.status !== 'cleared') {
      counts.set(item.origin_month, (counts.get(item.origin_month) ?? 0) + 1);
    }
  }
  function select(selection: ItemSelection | null) {
    onDraftDirty(false);
    setEditing(previous => ({ selection, version: previous.version + 1 }));
  }
  function edit(selection: ItemSelection | null, after?: () => void) { confirmDraftChange(() => { select(selection); after?.(); }); }
  const cancel = () => edit(null);
  const saved = () => select(null);
  const { selection, version } = editing;
  const draft = selection?.kind === 'edit' ? selection.draft : null;
  const editingMonth = draft?.sourceMonth;
  const editor = draft ? <ItemEditor key={version} warehouse={wh} mode={mode} draft={draft} unexplained={r.unexplained}
    disabled={disabled} write={write} cancel={cancel} saved={saved} onDirty={onDraftDirty}/>
    : selection?.kind === 'clear' ? <ClearingForm key={version} item={selection.item} disabled={disabled}
      write={write} cancel={cancel} saved={saved} onDirty={onDraftDirty}/> : null;
  const canInitialize = data.history_bases.some(b => b.warehouse === wh && b.can_initialize);
  const needsInitialize = canInitialize && r.missing_reasons.includes('累计起点待补');
  const needsI8 = r.missing_reasons.some(reason => ['i8尚未取得', 'i8本次取数待采用', '本次i8来源未齐'].includes(reason));
  const recentTime = r.fetched_at || r.i8_checked_at;
  const months = r.recorded_months;
  const shortMonths = months.length > 4 && !allMonths;
  const term = (name: string, value: string | null, gap = false) => <span className="recon-term">{name} <Amount value={value} gap={gap}/></span>;
  return <div className="recon-desk">
    <header className="recon-header">
      <div className="recon-header-top">
        <div className="recon-header-title"><h2>{project.name}</h2>
          <span className="status-tag status-neutral">{recentTime ? `${r.fetched_at ? '最近取数' : '最近检查'} ${workTime(recentTime)}` : '尚未取数'}</span>
        </div>
        <div className="recon-actions">
          <Button type={needsInitialize || needsI8 ? 'default' : 'primary'} disabled={disabled} onClick={() => edit({kind:'edit', draft:newItem()})}>＋ 挂项</Button>
          <Button type={needsI8 && !needsInitialize ? 'primary' : 'default'} disabled={fetchBlocked} onClick={fetch}>更新i8</Button>
          {canInitialize && <Button type={needsInitialize ? 'primary' : 'default'} disabled={disabled} onClick={initialize}>补齐累计起点</Button>}
        </div>
      </div>
      <div className="recon-header-equation">
        <div className="recon-equation" aria-label="累计核对等式">
          {term(report ? '报表' : '班组使用', r.left)} − {term(report ? 'i6与i8' : '结算＋审批', r.right)} = {term('原始差额', r.raw, true)}
          <span className="recon-allocation">{term('待补平', r.open_timing_total)}{term('不再补平', r.permanent_total)}{term('未解释', r.unexplained, true)}</span>
        </div>
        <span className="recon-unit">单位：元</span>
      </div>
    </header>
    {feedback}
    {r.missing_reasons.length > 0 && <div className="recon-missing">
      {r.missing_reasons.map(reason => <span className="status-tag status-pending" key={reason}>{reason}</span>)}
      {report && r.left === null && r.recorded_total !== null && <>
        <span>已录入报表 {money(r.recorded_total)}{shortMonths ? `，共 ${months.length} 个月（${months[0]}–${months.at(-1)}）`
          : months.length > 0 && `（${months.join('、')}）`}</span>
        {months.length > 4 && <Button size="small" aria-expanded={allMonths} onClick={() => setAllMonths(value => !value)}>{allMonths ? '收起月份' : '展开月份'}</Button>}
      </>}
      {report && r.right === null && r.i8_usage !== null && <span>已采用i8 {money(r.i8_usage)}</span>}
      {needsInitialize && <Button size="small" disabled={disabled} onClick={initialize}>补齐累计起点</Button>}
      {needsI8 && <Button size="small" disabled={fetchBlocked} onClick={fetch}>更新i8</Button>}
    </div>}
    {r.needs_clearing_review && <p role="status" className="recon-warning">原始差额已变化，仍有待补平项未销账。请核实入账月份并逐笔确认销账。</p>}
    <MonthlyComparison warehouse={wh} mode={mode} data={data.monthly[wh]!} diff={data.i8_diffs[wh]} revision={data.cycle_map.revision}
      disabled={disabled} write={write} counts={counts} editingMonth={editingMonth} editor={editingMonth ? editor : null} cancelEditor={cancel}
      create={(ym, amount, expand) => edit({kind:'edit', draft:newItem(ym, amount, true)}, expand)}/>
    <ItemLedger items={items} selection={selection} editor={editingMonth ? null : editor} edit={next => edit(next)} write={write}
      disabled={disabled} cancel={cancel} saved={saved}/>
    {docs.length > 0 && <section className="recon-section"><h3>单据两额不同</h3>
      <div className="recon-table-scroll"><table className="wb-native-table recon-doc-table" aria-label="单据两额不同">
        <thead><tr>{['单号', '单据标题', '归属周期', '结算金额', '审批金额', '差额（审批−结算）', '操作'].map(col => <th scope="col" key={col}>{col}</th>)}</tr></thead>
        <tbody>{docs.map(d => {
          const ignore = () => write('document-ignore', { warehouse: wh, document_id: d.document_id, fact: d.fact, revision: d.revision, undo: d.ignored },
            d.ignored ? '已恢复该单提醒。' : '已忽略该单差额。');
          return <tr key={d.fact}>
            <th scope="row">{d.bill || d.id}</th><td>{d.title || '—'}</td>
            <td>{d.month && validMonth(d.month) ? d.month : d.periodName || d.periodKey || '—'}</td>
            <td><Amount value={d.settlement}/></td><td><Amount value={d.approval}/></td><td><Amount value={d.difference} gap/></td>
            <td>{d.ignored ? <Button size="small" disabled={disabled} onClick={ignore}>撤销忽略</Button>
              : <Popconfirm title="确认忽略此单差额？" description="忽略后将不再在待处理列表中提醒，两额变化时会重新提醒。"
                  okText="确认忽略" cancelText="取消" disabled={disabled} onConfirm={ignore}>
                  <Button size="small" disabled={disabled}>忽略此单差额</Button>
                </Popconfirm>}</td>
          </tr>;
        })}</tbody>
      </table></div>
    </section>}
  </div>;
}
