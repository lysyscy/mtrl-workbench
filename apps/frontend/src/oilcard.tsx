import Button from 'antd/es/button';
import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, readProjects, requestJson } from './api';
import type { Identity } from './api';
import { readHistory } from './history';
import { PageActivity } from './page-activity';
import { useCellSaveQueue } from './use-cell-save';
import { getOilArchives, oilArchiveOrder, saveOilArchiveOrder } from './oilcard-api';
import type { OilArchives } from './oilcard-api';
import { OilArchiveWorkspace } from './oilcard-archives';
import type { ArchiveObject } from './oilcard-archive-model';
import { applyArchiveTask } from './oilcard-archive-tasks';
import type { ArchiveMutation } from './oilcard-archive-tasks';
import type { SaveOilOrder } from './oilcard-order';
import { OilCardWorkbench } from './oilcard-reconciliation';
import { OilLinkageSheet } from './oilcard-linkage';
import { OilTotalExport } from './oilcard-export';
import { ReadPlaceholder, ReadStatusLane, readPhase } from './read-region';
import { WorkspaceMarker, WorkspacePanel } from './workspace-motion';

const archiveKey = ['oilcard-archives'];
const tabs = [{ value: 'ledger', label: '油卡工作台' }, { value: 'linkage', label: '用油联动' }, { value: 'archives', label: '账户与油卡' }] as const;
type Tab = typeof tabs[number]['value'];

export function OilCardPage({ me, blocked, active }: { me: Identity | null; blocked: boolean; active: boolean }) {
  const client = useQueryClient();
  const [tab, setTab] = useState<Tab>('ledger');
  const [visited, setVisited] = useState(() => new Set<Tab>(['ledger']));
  const [ledgerLocked, setLedgerLocked] = useState(false), [ledgerUncertain, setLedgerUncertain] = useState(false);
  const [linkageLocked, setLinkageLocked] = useState(false), [linkageUncertain, setLinkageUncertain] = useState(false);
  const query = useQuery({ queryKey: archiveKey, enabled: active && !blocked, queryFn: ({ signal }) => getOilArchives(signal) });
  const projects = useQuery({ queryKey: ['projects', 'all'], enabled: active && !blocked,
    queryFn: async ({ signal }) => readProjects(await requestJson('/api/m01/projects?status=all&keyword=', { signal })) });
  const data = query.data;
  const disabled = blocked || !active || !me || ledgerLocked || linkageLocked || !data || query.isError || !projects.data || projects.isError;
  const saves = useCellSaveQueue<never, OilArchives>({
    enabled: active && !blocked && Boolean(me), canWrite: !disabled && !query.isFetching,
    read: reload, write: async (command: never) => command, acknowledge: () => undefined, saved: () => '',
  }, { key: 'oilcard-archives', label: '油卡档案' });
  const { busy, uncertain, verified, error } = saves;
  const writeDisabled = disabled || uncertain || query.isFetching;
  const scale = Number(me?.ui_scale_css) || 1;

  async function reload() {
    await client.invalidateQueries({ refetchType: 'none' });
    await client.cancelQueries({ queryKey: archiveKey, exact: true });
    const result = await client.fetchQuery({ queryKey: archiveKey, staleTime: 0, queryFn: ({ signal }) => getOilArchives(signal) });
    await projects.refetch({ throwOnError: true });
    if (me) await client.fetchQuery({ queryKey: ['history', `${me.id}:${me.account}`], staleTime: 0,
      queryFn: async ({ signal }) => readHistory(await requestJson('/api/history/status', { signal })) });
    void client.refetchQueries({ type: 'active', stale: true, predicate: query =>
      query.queryKey[0] === 'oilcard-assignments' || query.queryKey[0] === 'oilcard-reconciliation' });
    return result;
  }
  async function perform(mutation: ArchiveMutation, description: string) {
    let verify: Awaited<ReturnType<typeof applyArchiveTask>> | undefined;
    let item: ArchiveObject | undefined;
    let readback: OilArchives | undefined;
    let conflict = false;
    const status = await saves.run(async signal => {
      try { verify = await applyArchiveTask(mutation, signal); }
      catch (failure) {
        conflict = failure instanceof ApiError && failure.code === 'data_conflict';
        throw failure;
      }
    }, result => {
      const actual = verify?.(result);
      if (actual === null) throw new ApiError('档案读回与本次操作不符。');
      item = actual;
      readback = result;
      return '';
    }, description + '。');
    if (status === 'saved') return readback ? { status, item, archives: readback } : { status: 'blocked' as const };
    return { status: status === 'rejected' && conflict ? 'conflict' as const : status };
  }
  const reorder: SaveOilOrder = async ({ kind, parentId, previous, order }) => {
    if (writeDisabled || busy) return 'blocked';
    return saves.run(signal => saveOilArchiveOrder(kind, parentId, previous, order, signal), result => {
      const actual = oilArchiveOrder(result, kind, parentId);
      if (actual.length !== order.length || actual.some((id, at) => id !== order[at])) throw new ApiError('显示顺序已变化。');
      return '';
    }, '保存显示顺序。');
  };
  function chooseTab(value: Tab) {
    setVisited(previous => previous.has(value) ? previous : new Set(previous).add(value));
    setTab(value);
  }
  const projectsWait = projects.isPending && !projects.data;
  const dependencyPhase = data && (projects.data || projects.isError) ? 'content' : !data && query.isError ? 'error' : 'pending';
  const pageLayout = tab === 'linkage' ? 'flow' : 'split';
  const workspaceLocked = busy || uncertain || query.isError || projects.isError;
  return <section className={`wb-surface oilcard-page page-shell page-shell--${pageLayout}${pageLayout === 'split' ? ' oilcard-page-bounded' : ''}`} data-page-layout={pageLayout} aria-label="油卡管理">
    <div data-page-chrome className="oilcard-workspace-bar">
      <div className="oilcard-tabs" role="tablist" aria-label="油卡工作表">{tabs.map((item, index) =>
        <button type="button" className="oilcard-tab" key={item.value} role="tab" id={`oilcard-tab-${item.value}`} aria-controls={`oilcard-panel-${item.value}`}
          aria-selected={tab === item.value} tabIndex={tab === item.value ? 0 : -1} onClick={() => chooseTab(item.value)}
          onKeyDown={event => {
            const nextIndex = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 :
              event.key === 'ArrowRight' ? (index + 1) % tabs.length : event.key === 'ArrowLeft' ? (index + tabs.length - 1) % tabs.length : index;
            const next = tabs[nextIndex];
            if (!next || (nextIndex === index && event.key !== 'Home' && event.key !== 'End')) return;
            event.preventDefault();
            chooseTab(next.value);
            event.currentTarget.ownerDocument.getElementById(`oilcard-tab-${next.value}`)?.focus();
          }}>{item.label}{tab === item.value && <WorkspaceMarker className="oilcard-tab-marker" layoutId="oilcard-workspace-tab" />}</button>)}
      </div>
      <OilTotalExport disabled={disabled || workspaceLocked} active={active && !blocked} />
    </div>
    {!me && <p className="state">登录后可维护油卡档案。</p>}
    {ledgerUncertain && tab !== 'ledger' && <p className="notice" role="alert">充值或收票结果待核实，请先核对后再继续编辑。<Button onClick={() => chooseTab('ledger')}>核对保存结果</Button></p>}
    {linkageUncertain && tab !== 'linkage' && <p className="notice" role="alert">用油自定义额保存结果待核实，请先核对后再继续编辑。<Button onClick={() => chooseTab('linkage')}>核对保存结果</Button></p>}
    {error && <p className="notice" role="alert">{error}<Button disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
    {uncertain && <p className="notice" role="alert">核对刚才的档案变更后再继续。<Button disabled={!verified || blocked || busy} onClick={() => saves.confirm()}>已核对，保留输入继续</Button></p>}
    <ReadStatusLane phase={projectsWait ? 'reading' : readPhase(query)} announce="正在读取油卡档案及项目…">
      {(query.isError || projects.isError) && <p className="notice" role="alert"><span className="read-failure-text">{data && '更新未成功，保留上次结果。'}{query.error?.message || projects.error?.message}</span><Button disabled={blocked || busy} onClick={() => void saves.reread()}>重读核对</Button></p>}
    </ReadStatusLane>
    <div className="workspace-panels page-split-panels">
      {tab !== 'archives' && (!data || projectsWait) && <div className="oilcard-read-reserve read-reserve" aria-hidden="true"><ReadPlaceholder rows={6} quiet={dependencyPhase === 'error'} /></div>}
      <WorkspacePanel id="oilcard-panel-ledger" labelledBy="oilcard-tab-ledger" active={tab === 'ledger'}>
        {data && !projectsWait && <PageActivity.Provider value={active && tab === 'ledger'}>
          <OilCardWorkbench me={me} archives={data} projects={projects.data ?? []} active={active && tab === 'ledger'} blocked={blocked} scale={scale}
            archiveLocked={workspaceLocked || linkageLocked} orderDisabled={writeDisabled || busy} reorder={reorder} onWriteLock={setLedgerLocked} onUncertain={setLedgerUncertain} />
        </PageActivity.Provider>}
      </WorkspacePanel>
      <WorkspacePanel id="oilcard-panel-linkage" labelledBy="oilcard-tab-linkage" active={tab === 'linkage'}>
        {visited.has('linkage') && data && !projectsWait && <PageActivity.Provider value={active && tab === 'linkage'}>
          <OilLinkageSheet me={me} projects={projects.data ?? []} accounts={data.accounts} active={active && tab === 'linkage'} blocked={blocked} scale={scale}
            otherLocked={workspaceLocked || ledgerLocked} onWriteLock={setLinkageLocked} onUncertain={setLinkageUncertain} />
        </PageActivity.Provider>}
      </WorkspacePanel>
      <WorkspacePanel id="oilcard-panel-archives" labelledBy="oilcard-tab-archives" active={tab === 'archives'}>
        {visited.has('archives') && <PageActivity.Provider value={active && tab === 'archives'}>
          <OilArchiveWorkspace archives={data} projects={projects.data ?? []} active={active && tab === 'archives'} blocked={blocked}
            disabled={writeDisabled || tab !== 'archives'} busy={busy} error={error} phase={dependencyPhase} reorder={reorder} perform={perform}
            clearError={saves.clearFeedback} reload={saves.reread} />
        </PageActivity.Provider>}
      </WorkspacePanel>
    </div>
  </section>;
}
