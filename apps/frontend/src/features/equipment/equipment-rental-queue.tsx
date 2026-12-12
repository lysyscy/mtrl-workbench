import { useRef, useState } from 'react';
import type { DragEvent } from 'react';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Segmented from 'antd/es/segmented';
import { rentalBuckets } from './equipment-rental-model';
import type { RentalBucket, RentalProject, RentalQueueMode } from './equipment-rental-model';
import { formatMoney } from './equipment-ui';

export function ProjectSignals({ project }: { project: RentalProject }) {
  return <>
    <span className="status-tag status-neutral">{project.group.lines.length} 条</span>
    {project.pendingCount > 0 && <span className="status-tag status-pending">{project.pendingCount} 项待定</span>}
    {project.saveErrorCount > 0 && <span className="status-tag status-negative">保存失败</span>}
    {project.savingCount > 0 && <span className="status-tag status-neutral">保存中</span>}
    {project.unlinked && <span className="status-tag status-neutral" title="未关联系统项目档案，月度确认时不计入项目机械费汇总">未建档</span>}
  </>;
}

export type QueueProps = {
  projects: RentalProject[];
  positions: ReadonlyMap<string, number>;
  current: string | undefined;
  mode: RentalQueueMode;
  setMode: (mode: RentalQueueMode) => void;
  query: string;
  search: (query: string) => void;
  folded: RentalBucket[];
  toggle: (bucket: RentalBucket) => void;
  select: (key: string) => void;
  canReorder: boolean;
  move: (source: string, target: string, after: boolean) => void;
};

export function RentalProjectQueue({ projects, positions, current, mode, setMode, query, search, folded, toggle, select, canReorder, move }: QueueProps) {
  const dragSource = useRef<string | null>(null);
  const [drop, setDrop] = useState<{ key: string; after: boolean } | null>(null);
  const searching = Boolean(query.trim());
  function clearDrag() {
    dragSource.current = null;
    setDrop(null);
  }
  function dropAfter(event: DragEvent<HTMLButtonElement>) {
    const bounds = event.currentTarget.getBoundingClientRect();
    return event.clientY > bounds.top + bounds.height / 2;
  }

  function item(project: RentalProject, position?: number) {
    const { key, group } = project;
    const ordered = position !== undefined;
    return <button type="button" key={key} className="equipment-queue-project" aria-current={key === current}
      draggable={ordered && canReorder} data-drop={drop?.key === key ? (drop.after ? 'after' : 'before') : undefined}
      onMouseDown={event => { if (!ordered || !canReorder) event.preventDefault(); }}
      onClick={() => select(key)}
      onDragStart={event => {
        if (!ordered || !canReorder) { event.preventDefault(); return; }
        dragSource.current = key;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', group.project_name);
      }}
      onDragOver={event => {
        if (!canReorder || !dragSource.current || dragSource.current === key) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        const after = dropAfter(event);
        setDrop(previous => previous?.key === key && previous.after === after ? previous : { key, after });
      }}
      onDragLeave={event => {
        if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return;
        setDrop(previous => previous?.key === key ? null : previous);
      }}
      onDrop={event => {
        const source = dragSource.current;
        if (!source) return;
        event.preventDefault();
        clearDrag();
        move(source, key, dropAfter(event));
      }}>
      <span className="equipment-queue-project-title">
        {ordered && <span className="equipment-queue-position">{position}</span>}
        <strong title={group.project_name}>{group.project_name}</strong>
        <span className="equipment-queue-money">{group.subtotal === null ? '未计租' : '¥' + formatMoney(group.subtotal)}</span>
      </span>
      <span className="equipment-queue-signals"><ProjectSignals project={project} /></span>
    </button>;
  }
  return <div className="equipment-queue">
    <div className="equipment-queue-head">
      <h2>项目</h2>
      <Segmented<RentalQueueMode> aria-label="项目队列模式" size="small" value={mode} onChange={setMode}
        options={[{ label: '按状态', value: 'triage' }, { label: '调整顺序', value: 'order' }]} />
    </div>
    <Input aria-label="搜索项目" placeholder="搜索项目" allowClear value={query} onChange={event => search(event.target.value)} />
    {mode === 'order' ? <nav aria-label="项目导出顺序" onDragEnd={clearDrag}>
      {projects.map(project => item(project, positions.get(project.key)))}
    </nav> : rentalBuckets.map(bucket => {
      const list = projects.filter(project => project.bucket === bucket);
      if (!list.length) return null;
      const open = searching || !folded.includes(bucket);
      return <section key={bucket} aria-label={bucket}>
        <Button type="text" className="equipment-queue-bucket" aria-expanded={open}
          disabled={searching} onClick={() => toggle(bucket)}>{bucket}<span>{list.length}</span></Button>
        {open && list.map(project => item(project))}
      </section>;
    })}
    {!projects.length && <p className="equipment-project-empty">没有匹配的项目。</p>}
  </div>;
}
