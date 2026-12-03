import type { Project } from './api';

const projectOrder = new Intl.Collator('zh', { numeric: true });
export function compareProjectText(left: unknown, right: unknown) {
  return projectOrder.compare(String(left ?? ''), String(right ?? ''));
}

export function projectPickerProjects(projects: readonly Project[], multiple: boolean): Project[] {
  const candidates = projects.filter(item => !multiple || item.project_type !== 'shell');
  return multiple ? candidates : candidates.sort((a, b) =>
    Number(a.status === 'archived') - Number(b.status === 'archived') || a.ord - b.ord);
}
