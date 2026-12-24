import { useMemo } from 'react';
import type { EquipmentItem } from './equipment-api';
import { buildProjectGroups, isTriageItem } from './equipment-distribution-model';
import type { DistributionScope } from './equipment-distribution-model';


export function DistributionRail({ items, label, scope, select }: {
  items: EquipmentItem[];
  label: string;
  scope: DistributionScope;
  select: (scope: DistributionScope) => void;
}) {
  const groups = useMemo(() => buildProjectGroups(items), [items]);
  const triage = useMemo(() => items.filter(isTriageItem).length, [items]);
  function choice(next: DistributionScope, title: string, count: number, warnings = 0) {
    const current = next.kind === 'project' ? scope.kind === 'project' && scope.name === next.name : scope.kind === next.kind;
    return <button type="button" key={next.kind + title} className="equipment-dist-choice" aria-current={current}
      onClick={() => select(next)}>
      <span title={title}>{title}</span>
      {warnings > 0 && warnings !== count && <span className="status-tag status-pending">{warnings} 待办</span>}
      <span className={'status-tag ' + ((next.kind === 'triage' || warnings === count) && count ? 'status-pending' : 'status-neutral')}>{count}</span>
    </button>;
  }
  return <nav className="equipment-dist-nav" aria-label="分布范围">
      {choice({ kind: 'all' }, '全部' + label, items.length)}
      {choice({ kind: 'triage' }, '待核 / 待同步', triage)}
      <h2>按当前项目 / 地点</h2>
      <div className="equipment-dist-projects">
        {groups.map(group =>
          choice({ kind: 'project', name: group.name }, group.name, group.total, group.issueCount))}
      </div>
  </nav>;
}
