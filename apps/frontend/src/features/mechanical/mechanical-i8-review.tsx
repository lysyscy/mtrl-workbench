import { useState } from 'react';
import { Button, Checkbox, Segmented } from 'antd';
import Decimal from 'decimal.js';
import { mechanicalMoney } from './mechanical-api';
import type { I8Preview } from './mechanical-api';
import { Amount } from './mechanical-fields';
import { partitionPreviewUnmapped, reconciliationLabels, sourceTotals, workTime } from './mechanical-work-model';

type Project = I8Preview['projects'][number];
type SourceKind = keyof Project['totals'];
const sourceLabel = Object.fromEntries(sourceTotals);
const monthLabel = (month: string) => month === 'unmapped' ? '待归月' : month;
const sum = (left: string | null | undefined, right: string | null | undefined) =>
  left == null || right == null ? null : new Decimal(left).plus(right).toFixed(2);
const delta = (before: string | null | undefined, after: string | null | undefined) =>
  before == null || after == null ? null : new Decimal(after).minus(before).toFixed(2);
const decreased = (before: string | null | undefined, after: string | null | undefined) =>
  before != null && after != null && new Decimal(after).lt(before);
type ChangedRow = Project['diff']['changed'][number];
const isChangedReduction = (row: ChangedRow) =>
  decreased(row.before_amount, row.after_amount) || (row.kind === 'team' && decreased(row.before_approval, row.after_approval));

function BillAmounts({ kind, amount, approval }: { kind: SourceKind; amount?: string | null; approval?: string | null }) {
  if (kind === 'team') return <>结算 <Amount value={amount ?? null}/>，审批 <Amount value={approval ?? null}/></>;
  return <Amount value={amount ?? null}/>;
}

function ProjectChanges({ project }: { project: Project }) {
  const { diff, impact, unmapped_bills } = project;
  const { byKey: unmappedByKey, hasDiffUnmapped, remaining: remainingUnmapped } = partitionPreviewUnmapped(diff, unmapped_bills);
  const periodMeta = (kind: SourceKind, id: string) => {
    const row = unmappedByKey.get(`${kind}:${id}`);
    return row ? <>原周期 {row.periodName || '—'}，周期键 {row.periodKey || '—'}，</> : null;
  };
  return <div className="recon-review-evidence">
    {impact && <div className="recon-review-meta">
      <span title={reconciliationLabels.report.amountHint}>报表差额变化 <Amount value={impact.report.delta} gap/>{impact.report.needs_clearing_review && '，需核实销账'}</span>
      <span title={reconciliationLabels.internal.amountHint}>i8 内部差额变化 <Amount value={impact.internal.delta} gap/>{impact.internal.needs_clearing_review && '，需核实销账'}</span>
    </div>}
    {diff.affected_months.map(month => {
      const removed = diff.removed.filter(row => row.month === month);
      const changed = diff.changed.filter(row => row.month === month || row.before_month === month);
      const added = diff.added.filter(row => row.month === month);
      const changedReductions = changed.filter(isChangedReduction).length;
      const monthReductionCount = removed.length + changedReductions;
      return <section className="recon-review-month" key={month}>
        <h4>
          <span>{monthLabel(month)}</span>
          {monthReductionCount > 0 && <span className="status-tag status-negative">减少 {monthReductionCount} 笔</span>}
        </h4>
        {month === 'unmapped' && unmapped_bills.length > 0 && <p>采用后可在项目的「待归月单据」按周期键或逐单指定归属月份。</p>}
        <ul>
          {removed.map(row => <li className="recon-review-row recon-review-row-removed" key={'removed:' + row.kind + ':' + row.id}>
            <span className="recon-review-row-main"><span className="status-tag status-negative">减少</span><span>{sourceLabel[row.kind]} {row.bill || row.id} {row.title}</span></span>
            <span className="recon-review-amount-removed"><BillAmounts {...row}/></span>
          </li>)}
          {changed.map(row => {
            const rowReduced = isChangedReduction(row);
            return <li className={rowReduced ? 'recon-review-row recon-review-row-removed' : 'recon-review-row'} key={'changed:' + row.kind + ':' + row.id}>
              <span className="recon-review-row-main">
                <span className={rowReduced ? 'status-tag status-negative' : 'status-tag status-pending'}>{rowReduced ? '变动减少' : '变动'}</span>
                <span>{sourceLabel[row.kind]} {row.bill || row.id} {row.title}</span>
              </span>
              <span className={rowReduced ? 'recon-review-amount-removed' : undefined}>
                {row.before_month !== row.month && <>{monthLabel(row.before_month)} → {monthLabel(row.month)}，</>}
                {row.month === 'unmapped' && periodMeta(row.kind, row.id)}
                <BillAmounts kind={row.kind} amount={row.before_amount} approval={row.before_approval}/> → <BillAmounts kind={row.kind} amount={row.after_amount} approval={row.after_approval}/>
              </span>
            </li>;
          })}
          {added.map(row => <li className="recon-review-row" key={'added:' + row.kind + ':' + row.id}>
            <span className="recon-review-row-main"><span className="status-tag status-positive">新增</span><span>{sourceLabel[row.kind]} {row.bill || row.id} {row.title}</span></span>
            <span>{month === 'unmapped' && periodMeta(row.kind, row.id)}<BillAmounts {...row}/></span>
          </li>)}
        </ul>
      </section>;
    })}
    {remainingUnmapped.length > 0 && <section className="recon-review-month">
      <h4>{hasDiffUnmapped ? '其余待归月单据' : '待归月单据'}</h4>
      {!hasDiffUnmapped && <p>采用后可在项目的「待归月单据」按周期键或逐单指定归属月份。</p>}
      <ul>{remainingUnmapped.map(row => <li key={row.kind + ':' + row.id}>
        <span>{sourceLabel[row.kind]} {row.bill || row.id} {row.title}</span>
        <span>原周期 {row.periodName || '—'}，周期键 {row.periodKey || '—'}，<BillAmounts {...row}/></span>
      </li>)}</ul>
    </section>}
    {!diff.affected_months.length && !remainingUnmapped.length && <p className="muted">没有逐单变化。</p>}
  </div>;
}

function ProjectSummary({ project, name }: { project: Project; name: string }) {
  const { before, totals, diff, impact } = project;
  const old = 'warehouse' in before ? before.totals : null;
  const usage = delta(old?.usage, totals.usage);
  const settlement = delta(sum(old?.project, old?.team), sum(totals.project, totals.team));
  const reductionCount = diff.removed.length + diff.changed.filter(isChangedReduction).length;
  const warnings: Array<{ text: string; tone: 'status-pending' | 'status-negative' }> = [
    project.source_status === 'no-records'
      ? { text: '本次来源无记录', tone: 'status-pending' }
      : !project.complete ? { text: '来源未齐', tone: 'status-pending' } : null,
    project.reduction
      ? { text: reductionCount > 0 ? `含减少（${reductionCount} 笔），需核实` : '含金额减少，需核实', tone: 'status-negative' }
      : null,
    diff.unmapped_count > 0 ? { text: `含 ${diff.unmapped_count} 笔待归月单据`, tone: 'status-pending' } : null,
    (impact?.report.needs_clearing_review || impact?.internal.needs_clearing_review)
      ? { text: '采用后需核实销账', tone: 'status-pending' }
      : null,
  ].filter((item): item is { text: string; tone: 'status-pending' | 'status-negative' } => item !== null);
  return <summary>
    <strong>{name}</strong>
    <span className="recon-review-meta">
      {project.complete && (old ? <>
        <span>班组使用 <Amount value={usage} gap/></span>
        <span>结算＋审批 <Amount value={settlement} gap/></span>
      </> : <span>首次取得</span>)}
      <span>
        新增 {diff.added.length} / 变动 {diff.changed.length} /{' '}
        <span className={diff.removed.length > 0 ? 'recon-review-count-removed' : undefined}>减少 {diff.removed.length}</span>
      </span>
    </span>
    {(diff.affected_months.length > 0 || warnings.length > 0) && <span className="recon-review-meta">
      {diff.affected_months.map(month => <span className="status-tag status-neutral" key={month}>{monthLabel(month)}</span>)}
      {warnings.map(warning => <span className={`status-tag ${warning.tone}`} key={warning.text}>{warning.text}</span>)}
    </span>}
  </summary>;
}

function ProjectReview({ project, name, checked, disabled, onCheck }: {
  project: Project; name: string; checked: boolean; disabled: boolean; onCheck: (checked: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  return <li className="recon-review-project">
    <Checkbox aria-label={'采用' + name} checked={checked} disabled={disabled || !project.complete}
      onChange={e => onCheck(e.target.checked)}/>
    <details onToggle={e => setOpen(e.currentTarget.open)}>
      <ProjectSummary project={project} name={name}/>
      {open && <ProjectChanges project={project}/>}
    </details>
  </li>;
}

function PreviewExceptions({ preview, label }: { preview: I8Preview; label: (wh: string) => string }) {
  const { unmapped_projects, missing_projects } = preview;
  if (!unmapped_projects.length && !missing_projects.length) return null;
  return <details className="recon-preview-exceptions" open={missing_projects.length > 0 || undefined}>
    <summary>取数例外（{unmapped_projects.length + missing_projects.length}）</summary>
    {unmapped_projects.length > 0 && <section className="recon-review-month"><h4>归属待确认</h4>
      <ul>{unmapped_projects.map(project => <li key={project.projectId}>
        <strong>{project.projectName || project.projectId}</strong>
        <span>{sourceTotals.map(([k, name]) => `${name} ${project.counts[k]} 笔，${mechanicalMoney(project.totals[k])}`).join(' / ')}</span>
      </li>)}</ul>
    </section>}
    {missing_projects.length > 0 && <section className="recon-review-month"><h4>本次未返回，保留已采用累计</h4>
      <ul>{missing_projects.map(project => <li key={project.warehouse}>
        <strong>{label(project.warehouse)}{project.fetched_at && <small>最近取数 {workTime(project.fetched_at)}</small>}</strong>
        <span>{sourceTotals.map(([k, name]) => `${name} ${mechanicalMoney(project.totals[k])}`).join(' / ')}</span>
      </li>)}</ul>
    </section>}
  </details>;
}

export function I8Review({ preview, label, changedOnly, setChangedOnly, selected, setSelected, disabled, refetchDisabled, refetch }: {
  preview: I8Preview; label: (wh: string) => string; changedOnly: boolean; setChangedOnly: (changedOnly: boolean) => void;
  selected: string[]; setSelected: (selection: string[]) => void; disabled: boolean; refetchDisabled: boolean; refetch: () => void;
}) {
  const changed = preview.projects.filter(project => project.changed);
  const visible = changedOnly ? changed : preview.projects;
  const selectable = visible.filter(project => project.complete).map(project => project.warehouse);
  return <>
    <div className="recon-adoption-filters">
      <Segmented<'changed' | 'all'> aria-label="筛选采用预览" value={changedOnly ? 'changed' : 'all'} disabled={disabled}
        onChange={value => setChangedOnly(value === 'changed')} options={[
          {label:`仅看有变化（${changed.length}）`,value:'changed'}, {label:`全部（${preview.projects.length}）`,value:'all'},
        ]}/>
      <Button disabled={disabled || !selectable.length} onClick={() => setSelected(selectable)}>全选可采用</Button>
      <Button disabled={disabled || !selected.length} onClick={() => setSelected([])}>清空选择</Button>
      <Button className="recon-refetch" disabled={refetchDisabled} onClick={refetch}>重新抓取</Button>
    </div>
    <p className="muted">{sourceTotals.map(([kind, name]) => `${name} ${preview.counts[kind]} 笔`).join('，')}。金额单位为元。</p>
    {preview.missing_projects.length > 0 && <p className="notice" role="alert">
      本次全量抓取有 {preview.missing_projects.length} 个已采用项目未从 i8 返回（可能上游单据已清空或项目权限变更），已保留原累计，请在下方「取数例外」中核实。
    </p>}
    {visible.length ? <ul className="recon-review-projects" aria-label="i8 累计采用预览">
      {visible.map(project => {
        const { warehouse } = project;
        return <ProjectReview key={warehouse} project={project} name={label(warehouse)} checked={selected.includes(warehouse)}
          disabled={disabled} onCheck={checked => setSelected(checked ? [...selected, warehouse] : selected.filter(wh => wh !== warehouse))}/>;
      })}
    </ul> : <p className="recon-empty">{changedOnly ? '本次抓取与已采用数据完全一致，无单据或金额变化。' : '本次没有可列出的项目。'}</p>}
    <PreviewExceptions preview={preview} label={label}/>
  </>;
}
