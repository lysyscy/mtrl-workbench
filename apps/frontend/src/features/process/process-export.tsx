import Button from 'antd/es/button';
import { useLayoutEffect, useRef } from 'react';
import { requestFile, type Project } from '@/shared/api/api';
import { ProjectExport } from '@/shared/ui/ledger-controls';
import { tabLabels } from './process-api';

export function ProcessExport({ owner, projects, current, tab, paused, reason }: {
  owner: string; projects: Project[]; current: string; tab: number; paused: boolean; reason: string;
}) {
  const request = useRef<AbortController | null>(null);
  const scope = useRef({ owner, tab, paused, reason });
  scope.current = { owner, tab, paused, reason };
  useLayoutEffect(() => () => request.current?.abort(), [owner, tab, paused, reason]);

  const valid = () => scope.current.owner === owner && scope.current.tab === tab && !scope.current.paused && !scope.current.reason;
  async function run(action: () => Promise<void>) {
    if (request.current || !valid()) return null;
    const controller = new AbortController();
    request.current = controller;
    try {
      await action();
      return null;
    } catch (error) {
      if (controller.signal.aborted || !valid()) return null;
      return error instanceof Error ? error.message : '导出失败，请重试。';
    } finally {
      request.current = null;
    }
  }

  const unavailable = reason || (!projects.length ? '暂无可导出的项目。' : '');
  return <ProjectExport key={`${owner}:${paused}`} kind="process" owner={owner} projects={projects}
    project={projects.find(item => item.warehouse_name === current)?.id ?? 0}
    paused={paused} unavailable={unavailable} run={run} valid={valid} signal={undefined}
    title={`批量导出，${tabLabels[tab]}`}
    description={`每项目一本工作簿，多个项目打包为 ZIP。${tab === 2 ? '差异导出按月逐列列示调整后与原始的差额。' : ''}`}
    renderTrigger={(ref, open) => <Button htmlType="button" ref={ref} type="primary" aria-haspopup="dialog" disabled={paused || Boolean(unavailable)} title={unavailable} onClick={open}>批量导出（先选项目）…</Button>}
    exportFile={async chosen => {
      const signal = request.current?.signal;
      const params = new URLSearchParams({ projects: chosen.map(item => item.warehouse_name).join(','), tab: String(tab) });
      const file = await requestFile(`/api/m06/export?${params}`, signal);
      signal?.throwIfAborted();
      return file;
    }} />;
}
