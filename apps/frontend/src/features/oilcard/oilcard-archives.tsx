import Button from 'antd/es/button';
import Checkbox from 'antd/es/checkbox';
import Input from 'antd/es/input';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import type { Project } from '@/shared/api/api';
import { DialogPresence } from '@/shared/ui/workspace-motion';
import { useDialogClose } from '@/shared/ui/dialog-close';
import { getOilAssignments, getOilCardCustody } from './oilcard-api';
import type { OilArchives } from './oilcard-api';
import { archiveDirectory, archivedSearchCount, archiveKey, archiveLabel, archiveRef, archiveTree, archiveTreePaths, cardKindLabel, cardStatusLabel, isAccount, lifecycleGuard } from './oilcard-archive-model';
import type { ArchiveDirectory, ArchiveObject, ArchiveRef, SecondaryBranch } from './oilcard-archive-model';
import { initialTaskDraft, taskTitle } from './oilcard-archive-tasks';
import type { ArchiveMutation, ArchiveTask, ArchiveTaskDraft } from './oilcard-archive-tasks';
import { OilArchiveForm } from './oilcard-archive-form';
import { accountOrder, primaryOrder, useOilArchiveOrder } from './oilcard-order';
import type { OilOrderScope, SaveOilOrder } from './oilcard-order';
import { ReadPlaceholder } from '@/shared/ui/read-region';
import { randomUUID } from '@/shared/api/random-id';

type Editor = { task: ArchiveTask; draft: ArchiveTaskDraft; conflict?: boolean };
type TaskOutcome = { status: 'saved'; item: ArchiveObject | undefined; archives: OilArchives } | { status: 'rejected' | 'uncertain' | 'blocked' | 'conflict' };
const emptyArchives: OilArchives = { cards: [], accounts: [] };
const handoverTime = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short' });

function StateTag({ children, tone }: { children: ReactNode; tone: 'positive' | 'pending' | 'neutral' }) {
  return <span className={`status-tag status-${tone} oilcard-archive-tag`}>{children}</span>;
}

function ArchiveTimeline({ id, directory, active, jump }: { id: number; directory: ArchiveDirectory; active: boolean; jump: (ref: ArchiveRef) => void }) {
  const query = useQuery({ queryKey: ['oilcard-assignments', id], enabled: active, queryFn: ({ signal }) => getOilAssignments(id, signal) });
  const card = (value: number | null) => {
    if (value === null) return '未绑卡';
    const row = directory.cards.get(value);
    return row ? <Button type="link" size="small" onClick={() => jump(archiveRef(row))}>{archiveLabel(row)}</Button> : `卡片 #${value}`;
  };
  return <section className="oilcard-timeline" aria-label="交接时间线">
    <h3>交接时间线</h3>
    {query.isPending ? <p role="status" className="state">正在读取交接记录…</p> : query.isError ?
      <p role="alert" className="notice">{query.error.message}<Button size="small" onClick={() => void query.refetch()}>重读交接记录</Button></p> :
      query.data.length === 0 ? <p className="state">暂无交接记录。</p> : <ol>
        {query.data.map(event => {
          const time = new Date(event.changed_at);
          const when = Number.isNaN(time.getTime()) ? event.changed_at : handoverTime.format(time);
          return <li key={event.id}>
            <div className="oilcard-timeline-heading"><strong>{event.change_kind === 'replacement' ? '换卡' : '关联变更'}</strong><time dateTime={event.changed_at}>{when}</time></div>
            <div className="oilcard-timeline-cards">{event.change_kind === 'replacement' && <>{card(event.previous_card_id)}<span aria-label="换为">→</span></>}{card(event.card_id)}</div>
            <div className="oilcard-timeline-meta"><span>{directory.projectName(event.project_id)}</span><span>{event.changed_by || '操作人未记录'}</span></div>
          </li>;
        })}
      </ol>}
  </section>;
}

function CardCustodyTimeline({ id, directory, active, jump }: { id: number; directory: ArchiveDirectory; active: boolean; jump: (ref: ArchiveRef) => void }) {
  const query = useQuery({ queryKey: ['oilcard-card-custody', id], enabled: active, queryFn: ({ signal }) => getOilCardCustody(id, signal) });
  return <section className="oilcard-timeline" aria-label="回收与发放记录">
    <h3>回收与发放记录</h3>
    {query.isPending ? <p role="status" className="state">正在读取回收与发放记录…</p> : query.isError ?
      <p role="alert" className="notice">{query.error.message}<Button size="small" onClick={() => void query.refetch()}>重读记录</Button></p> :
      query.data.length === 0 ? <p className="state">暂无回收与发放记录。</p> : <ol>
        {query.data.map(event => {
          const time = new Date(event.changed_at);
          const when = Number.isNaN(time.getTime()) ? event.changed_at : handoverTime.format(time);
          const accountRow = event.account_id === null ? undefined : directory.accounts.get(event.account_id);
          return <li key={event.id}>
            <div className="oilcard-timeline-heading"><strong>{event.event_kind === 'reclaimed' ? '机关回收' : '发往项目'}</strong><time dateTime={event.changed_at}>{when}</time></div>
            {(event.project_id !== null || event.account_id !== null) && <div className="oilcard-timeline-cards">
              {event.project_id !== null && <span>{directory.projectName(event.project_id)}</span>}
              {event.account_id !== null && (accountRow
                ? <Button type="link" size="small" onClick={() => jump(archiveRef(accountRow))}>{archiveLabel(accountRow)}</Button>
                : <span>账户 #{event.account_id}</span>)}
            </div>}
            <div className="oilcard-timeline-meta"><span>{event.changed_by || '操作人未记录'}</span></div>
          </li>;
        })}
      </ol>}
  </section>;
}

function ArchiveFact({ label, children, action }: { label: string; children: ReactNode; action?: ReactNode }) {
  return <div className="oilcard-archive-fact">
    <dt>{label}</dt>
    <dd><div className="oilcard-archive-value">{children}</div>{action}</dd>
  </div>;
}

function ArchiveDetail({ row, directory, active, disabled, begin, jump, receipt }: {
  row: ArchiveObject; directory: ArchiveDirectory; active: boolean; disabled: boolean; begin: (task: ArchiveTask) => void; jump: (ref: ArchiveRef) => void;
  receipt: ReactNode;
}) {
  const guardId = useId();
  const account = isAccount(row);
  const inUse = row.status === 'active';
  const secondaryCard = !account && row.kind === 'secondary';
  const statusTone = row.status === 'active' ? 'positive' : row.status === 'reclaimed' ? 'pending' : 'neutral';
  const statusText = account ? (inUse ? '在用' : '已归档') : cardStatusLabel(row.status);
  const relation = directory.card(account ? row.card_id : row.parent_card_id);
  const hasBlockers = lifecycleGuard(row, directory).length > 0;
  const lifecycle: ArchiveTask = account
    ? { kind: inUse ? 'archive-account' : 'enable-account', row }
    : { kind: inUse ? 'archive-card' : 'enable-card', row };
  const related = account ? [] : row.kind === 'primary' ? directory.children(row.id) : directory.boundAccounts(row.id);
  function fieldAction(label: string, task: ArchiveTask) {
    return <Button className="oilcard-field-action" size="small" disabled={disabled} onClick={() => begin(task)}>{label}</Button>;
  }
  const label = archiveLabel(row);
  return <section className="oilcard-archive-detail" aria-label={`${label}详情`}>
    <div className="oilcard-detail-header">
      <div className="oilcard-detail-heading">
        <h2>{label}</h2><StateTag tone="neutral">{account ? '用卡账户' : cardKindLabel(row)}</StateTag>
        <StateTag tone={statusTone}>{statusText}</StateTag>
        {receipt}
      </div>
      <div className="oilcard-detail-actions">
        {secondaryCard ? <>
          {row.status === 'active' && <Button size="small" disabled={disabled} aria-describedby={hasBlockers ? guardId : undefined} onClick={() => begin({ kind: 'reclaim-card', row })}>机关回收</Button>}
          {row.status === 'reclaimed' && <Button size="small" disabled={disabled} aria-describedby={hasBlockers ? guardId : undefined} onClick={() => begin({ kind: 'enable-card', row })}>恢复在用</Button>}
          {row.status !== 'archived' && <Button size="small" disabled={disabled} aria-describedby={hasBlockers ? guardId : undefined} onClick={() => begin({ kind: 'archive-card', row })}>归档</Button>}
          {row.status === 'archived' && <Button size="small" disabled={disabled} aria-describedby={hasBlockers ? guardId : undefined} onClick={() => begin({ kind: 'enable-card', row })}>重新启用</Button>}
        </> : <Button size="small" disabled={disabled} aria-describedby={hasBlockers ? guardId : undefined} onClick={() => begin(lifecycle)}>
          {inUse ? '归档' : '重新启用'}
        </Button>}
        {row.deletable === true && <Button size="small" danger disabled={disabled} onClick={() => begin({ kind: 'delete', row })}>删除</Button>}
      </div>
    </div>
    {hasBlockers && <p id={guardId} className="oilcard-archive-muted oilcard-guard-hint">
      {inUse ? `还有在用${!account && row.kind === 'primary' ? '副卡' : '账户'}。请先归档或改挂，再归档此卡。` :
        account ? '关联副卡或所属主卡已归档。请先启用卡片，或在启用账户时改绑、解绑。' :
          '所属主卡已归档。请先启用主卡，或通过「改主卡」改挂、解除绑定。'}
    </p>}
    <dl className="oilcard-archive-facts">
      {account ? <>
        <ArchiveFact label="账户名称" action={fieldAction('改名', { kind: 'rename', row })}>{row.name}</ArchiveFact>
        <ArchiveFact label="归属项目" action={fieldAction('改项目', { kind: 'assign', row })}>
          {directory.projectName(row.project_id)} {directory.projects.get(row.project_id)?.status === 'archived' && <StateTag tone="pending">项目已归档</StateTag>}
        </ArchiveFact>
        <ArchiveFact label="关联副卡" action={fieldAction(row.card_id === null ? '绑卡' : '换卡', { kind: 'replace', row })}>
          {relation ? <Button type="link" size="small" onClick={() => jump(archiveRef(relation))}>{archiveLabel(relation)}</Button> : '未绑卡'}
        </ArchiveFact>
      </> : <>
        <ArchiveFact label="完整卡号" action={fieldAction(row.card_no ? '改卡号' : '补卡号', { kind: 'correct', row })}>
          {row.card_no || '待补'}
        </ArchiveFact>
        {row.kind === 'primary' && <ArchiveFact label="持卡人" action={fieldAction(row.holder ? '改持卡人' : '填持卡人', { kind: 'card-holder', row })}>
          {row.holder || '—'}
        </ArchiveFact>}
        {row.kind === 'secondary' && <ArchiveFact label="所属主卡" action={fieldAction(row.parent_card_id === null ? '挂主卡' : '改主卡', { kind: 'reparent', row })}>
          {relation ? <Button type="link" size="small" onClick={() => jump(archiveRef(relation))}>{archiveLabel(relation)}</Button> : '未挂主卡'}
          {relation?.holder && <span className="oilcard-archive-muted">持卡人：{relation.holder}</span>}
        </ArchiveFact>}
        <ArchiveFact label={row.kind === 'primary' ? '下挂副卡' : '下挂账户'}>
          {related.length === 0 ? '暂无' : <div className="oilcard-related-objects">
            <span className="oilcard-archive-muted">{related.length} 个</span>
            <ul>{related.map(item => <li key={archiveKey(archiveRef(item))}>
              <Button type={isAccount(item) ? 'default' : 'link'} size="small" onClick={() => jump(archiveRef(item))}>
                {archiveLabel(item)}{item.status === 'reclaimed' ? '（机关回收）' : item.status === 'archived' ? '（已归档）' : ''}
              </Button>
            </li>)}</ul>
          </div>}
        </ArchiveFact>
      </>}
      <ArchiveFact label="备注" action={fieldAction('编辑', account ? { kind: 'account-remark', row } : { kind: 'card-remark', row })}>{row.remark || '—'}</ArchiveFact>
    </dl>
    {row.deletable === false && <p className="oilcard-archive-muted oilcard-delete-note">{row.delete_block_reason || '有关联记录的档案可通过归档停止使用。'}</p>}
    {account && <ArchiveTimeline id={row.id} directory={directory} active={active} jump={jump} />}
    {secondaryCard && <CardCustodyTimeline id={row.id} directory={directory} active={active} jump={jump} />}
  </section>;
}

export function OilArchiveWorkspace({ archives, projects, active, blocked, disabled, busy, error, phase, reorder, perform, clearError, reload }: {
  archives: OilArchives | undefined; projects: Project[]; active: boolean; blocked: boolean; disabled: boolean; busy: boolean; error: string;
  phase: 'pending' | 'content' | 'error'; reorder: SaveOilOrder;
  perform: (mutation: ArchiveMutation, description: string) => Promise<TaskOutcome>;
  clearError: () => void; reload: () => Promise<boolean>;
}) {
  const [editor, setEditor] = useState<Editor | null>(null);
  const [search, setSearch] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [pendingOnly, setPendingOnly] = useState(false);
  const [selection, setSelection] = useState<ArchiveRef | null>(null);
  const [collapsed, setCollapsed] = useState(new Set<string>());
  const [receipt, setReceipt] = useState<{ text: string } | null>(null);
  const objects = useRef<HTMLDivElement>(null);
  const detail = useRef<HTMLDivElement>(null);
  const nextNavigation = useRef<(() => void) | null>(null);
  const pendingHeading = useRef<HTMLHeadingElement>(null);
  const detailsId = useId();
  const keyword = search.trim();
  const directory = useMemo(() => archiveDirectory(archives ?? emptyArchives, projects), [archives, projects]);
  const tree = useMemo(() => archiveTree(directory, search, showArchived), [directory, search, showArchived]);
  const first = pendingOnly ? tree.unbound[0] ?? tree.orphaned[0]?.card ?? tree.missingNo[0] ?? tree.idle[0] ?? tree.archivedProject[0] :
    tree.primary[0]?.card ?? tree.unbound[0] ?? tree.orphaned[0]?.card ?? tree.missingNo[0] ?? tree.idle[0] ?? tree.archivedProject[0];
  const selected = selection ? directory.lookup(selection) ?? first : first;
  const selectedKey = selected ? archiveKey(archiveRef(selected)) : '';
  const editDisabled = disabled || busy || editor !== null;
  const drag = useOilArchiveOrder(archives ?? emptyArchives, active && !editDisabled, Boolean(keyword), reorder);
  const archivedMatches = showArchived ? 0 : archivedSearchCount(directory, search, pendingOnly);
  useLayoutEffect(() => {
    if (detail.current) detail.current.scrollTop = 0;
  }, [selectedKey]);
  useEffect(() => {
    if (!receipt) return;
    const timer = window.setTimeout(() => setReceipt(null), 2700);
    return () => window.clearTimeout(timer);
  }, [receipt]);
  const closing = useDialogClose({
    busy,
    dirty: editor !== null && JSON.stringify(editor.draft) !== JSON.stringify(initialTaskDraft(editor.task)),
    close() {
      setEditor(null);
      const navigate = nextNavigation.current;
      nextNavigation.current = null;
      navigate?.();
    },
  });
  const editorClosing = {
    ...closing,
    requestClose() { nextNavigation.current = null; return closing.requestClose(); },
    resume() { nextNavigation.current = null; closing.resume(); },
  };
  useEffect(() => {
    if (active || !editor) return;
    nextNavigation.current = null;
    if (closing.confirming) closing.resume();
    setEditor(null);
    clearError();
  }, [active, clearError, closing, editor]);
  function reveal(ref: ArchiveRef, current = directory) {
    const key = archiveKey(ref);
    const includesArchived = showArchived || current.lookup(ref)?.status === 'archived';
    let path = archiveTreePaths(archiveTree(current, search, includesArchived), pendingOnly).get(key);
    if (path === undefined && pendingOnly) {
      path = archiveTreePaths(archiveTree(current, search, includesArchived)).get(key);
      if (path !== undefined) setPendingOnly(false);
    }
    if (path === undefined && keyword) {
      const complete = archiveTree(current, '', includesArchived);
      path = archiveTreePaths(complete, pendingOnly).get(key);
      if (path === undefined && pendingOnly) {
        path = archiveTreePaths(complete).get(key);
        if (path !== undefined) setPendingOnly(false);
      }
      if (path !== undefined) setSearch('');
    }
    if (includesArchived !== showArchived) setShowArchived(includesArchived);
    if (path?.length) {
      const parents = path;
      setCollapsed(previous => parents.some(parent => previous.has(parent)) ?
        new Set([...previous].filter(parent => !parents.includes(parent))) : previous);
    }
    setSelection(ref);
    requestAnimationFrame(() => {
      const entry = objects.current?.querySelector<HTMLButtonElement>(`[data-archive-object="${key}"], [data-archive-shortcut="${key}"]`);
      entry?.scrollIntoView({ block: 'nearest' });
      entry?.focus({ preventScroll: true });
    });
  }
  function jump(ref: ArchiveRef) {
    if (!editor) { reveal(ref); return; }
    nextNavigation.current = () => reveal(ref);
    closing.requestClose();
  }
  function begin(task: ArchiveTask) {
    if (editDisabled) return;
    clearError();
    setEditor({ task, draft: initialTaskDraft(task) });
  }
  async function submit(mutation: ArchiveMutation) {
    if (!editor) return;
    const outcome = await perform(mutation, taskTitle(editor.task));
    if (outcome.status === 'saved') {
      setEditor(null);
      setReceipt({ text: `${taskTitle(editor.task)}已保存` });
      if (outcome.item) reveal(archiveRef(outcome.item), archiveDirectory(outcome.archives, projects));
      else setSelection(null);
    } else if (outcome.status === 'uncertain') setEditor(null);
    else if (outcome.status === 'conflict') setEditor(current => current === editor ? { ...current, conflict: true } : current);
  }
  async function reloadEditor() {
    if (await reload()) setEditor(null);
  }
  function selectObject(ref: ArchiveRef) {
    setSelection(ref);
    const pane = detail.current;
    if (pane && getComputedStyle(pane).overflowY === 'visible') {
      requestAnimationFrame(() => pane.scrollIntoView({ block: 'start' }));
    }
  }
  function archiveRow(row: ArchiveObject, scope: OilOrderScope, siblings: number[], children?: ReactNode) {
    const ref = archiveRef(row), key = archiveKey(ref), selected = key === selectedKey;
    const item = { scope, id: row.id, siblings, label: isAccount(row) ? row.name : `${cardKindLabel(row)} ${archiveLabel(row)}` };
    const open = !collapsed.has(key) || Boolean(keyword);
    const project = isAccount(row) ? directory.projects.get(row.project_id) : undefined;
    const projectLabel = project && directory.projectName(project.id);
    const addPrimaryChild = !isAccount(row) && row.kind === 'primary';
    const addAccount = !isAccount(row) && row.kind === 'secondary' && row.status !== 'archived';
    const control = drag.handle(item);
    const number = !isAccount(row) ? row.card_no : null;
    const addLabel = addPrimaryChild ? '新增副卡' : '新增账户';
    return <li key={key} className="oilcard-object">
      <div className="oilcard-object-line oilcard-order-row" data-object-kind={isAccount(row) ? 'account' : row.kind} {...drag.row(item)}>
        {control ?? <span className="oilcard-tree-spacer" aria-hidden="true" />}
        {children ? <button type="button" className="oilcard-branch-toggle" aria-label={`${open ? '收起' : '展开'} ${item.label}`}
          disabled={Boolean(keyword) || editor !== null} aria-expanded={open} onClick={() => setCollapsed(current => {
            const next = new Set(current);
            if (next.has(key)) next.delete(key); else next.add(key);
            return next;
          })}><span aria-hidden="true" /></button> : <span className="oilcard-tree-spacer" aria-hidden="true" />}
        <button type="button" className="oilcard-object-select" data-archive-object={key} aria-pressed={selected}
          aria-controls={detailsId} onClick={() => selectObject(ref)}>
          {!isAccount(row) && <span className="oilcard-object-kind">{cardKindLabel(row)}</span>}
          <strong>{number && /^\d{19}$/.test(number) ? <>{number.slice(0, -4)}<span className="oilcard-card-tail">{number.slice(-4)}</span></> : archiveLabel(row)}</strong>
          {!isAccount(row) && row.kind === 'primary' && row.holder &&
            <small className="oilcard-holder-tag" title={`持卡人：${row.holder}`}>持卡人：{row.holder}</small>}
          {isAccount(row) && row.name !== projectLabel && <small>{directory.projectName(row.project_id)}</small>}
          {project?.status === 'archived' && <StateTag tone="pending">项目已归档</StateTag>}
          {!isAccount(row) && row.status === 'reclaimed' && <StateTag tone="pending">机关回收</StateTag>}
          {row.status === 'archived' && <StateTag tone="neutral">已归档</StateTag>}
          {!isAccount(row) && !row.card_no && <StateTag tone="pending">卡号待补</StateTag>}
        </button>
        {(addPrimaryChild || addAccount) && <Button type="text" size="small" className="oilcard-row-add" title={addLabel} aria-label={addLabel}
          disabled={editDisabled}
          onClick={() => begin(addPrimaryChild ?
            { kind: 'create-card', cardKind: 'secondary', parentId: row.id, requestId: randomUUID() } :
            { kind: 'create-account', cardId: row.id, requestId: randomUUID() })}>+</Button>}
      </div>
      {open && children}
    </li>;
  }
  function accountRows(rows: OilArchives['accounts']) {
    const siblings = rows.map(row => row.id);
    return rows.map(row => archiveRow(row, accountOrder, siblings));
  }
  function secondaryRows(branches: SecondaryBranch[], parentId: number | null) {
    const siblings = branches.map(({ card }) => card.id);
    return branches.map(({ card, accounts }) => archiveRow(card, { kind: 'secondary', parentId }, siblings,
      accounts.length > 0 && <ul className="oilcard-tree-branch">{accountRows(accounts)}</ul>));
  }
  const primaryIds = tree.primary.map(({ card }) => card.id);
  const branchKeys = [...tree.primary.flatMap(({ card, children }) => children.length > 0 ? [archiveKey(archiveRef(card))] : []),
    ...[...tree.primary.flatMap(group => group.children), ...tree.orphaned].flatMap(({ card, accounts }) => accounts.length > 0 ? [archiveKey(archiveRef(card))] : [])];
  const allCollapsed = branchKeys.length > 0 && branchKeys.every(key => collapsed.has(key));
  const pendingCount = new Set([...tree.unbound, ...tree.orphaned.map(branch => branch.card), ...tree.missingNo, ...tree.idle, ...tree.archivedProject]
    .map(row => archiveKey(archiveRef(row)))).size;
  const anomalies = [
    { label: '未绑卡账户', count: tree.unbound.length, items: accountRows(tree.unbound) },
    { label: '无主卡副卡', count: tree.orphaned.length, items: secondaryRows(tree.orphaned, null) },
    ...[{ label: '待补卡号', tag: '卡号待补', rows: tree.missingNo }, { label: '闲置在用副卡', tag: '闲置', rows: tree.idle },
      { label: '所属项目已归档的在用账户', tag: '项目已归档', rows: tree.archivedProject }].map(({ label, tag, rows }) => ({
      label, count: rows.length, items: rows.map(row => <li key={archiveKey(archiveRef(row))}>
        <Button size="small" type="link" data-archive-shortcut={archiveKey(archiveRef(row))} aria-controls={detailsId}
          onClick={() => selectObject(archiveRef(row))}>{archiveLabel(row)}</Button>
        {isAccount(row) && row.name !== directory.projectName(row.project_id) && <span className="oilcard-archive-muted">{directory.projectName(row.project_id)}</span>}
        <StateTag tone="pending">{tag}</StateTag>
        {row.status === 'archived' && <StateTag tone="neutral">已归档</StateTag>}
      </li>),
    })),
  ].filter(group => group.count > 0);
  const saveReceipt = <span className="oilcard-save-receipt" aria-live="polite">{(receipt || drag.receipt) &&
    <span>{receipt ? '已保存' : '顺序已保存'}<span className="oilcard-sr-only">，{receipt?.text ?? drag.receipt}</span></span>}</span>;
  return <div className="oilcard-archives">
    <div className="oilcard-archive-toolbar wb-toolbar" data-page-chrome>
      <div className="oilcard-archive-controls">
        <Input className="oilcard-archive-search" type="search" aria-label="搜索油卡档案" placeholder="搜索卡号、持卡人、项目或账户"
          value={search} disabled={editor !== null} allowClear onChange={event => setSearch(event.target.value)} />
        <Checkbox checked={showArchived} disabled={editor !== null} onChange={event => setShowArchived(event.target.checked)}>
          显示已归档 <span className="oilcard-archive-count">({directory.archivedCount})</span>
        </Checkbox>
        <Button htmlType="button" className={pendingCount > 0 ? 'status-pending oilcard-pending-filter' : ''} aria-pressed={pendingOnly}
          disabled={editor !== null || (!pendingOnly && pendingCount === 0)} onClick={() => {
            setPendingOnly(!pendingOnly);
            if (pendingOnly) {
              if (objects.current) objects.current.scrollTop = 0;
            } else requestAnimationFrame(() => {
              if (objects.current) objects.current.scrollTop = 0;
              pendingHeading.current?.focus({ preventScroll: true });
            });
          }}>待处理 ({pendingCount})
        </Button>
      </div>
      <div className="oilcard-archive-controls wb-toolbar-actions">
        <Button htmlType="button" type="primary" disabled={editDisabled} onClick={() => begin({ kind: 'create-card', cardKind: 'primary', parentId: null, requestId: randomUUID() })}>
          新增主卡
        </Button>
      </div>
    </div>
    {!archives || phase === 'pending' ? <div className="oilcard-read-reserve read-reserve" aria-hidden="true">
      <ReadPlaceholder rows={6} quiet={phase === 'error'} />
    </div> : <div className="oilcard-archive-layout">
      <div className="oilcard-object-column" ref={objects}>
        {archivedMatches > 0 && <div className="oilcard-archive-matches">已归档中有 {archivedMatches} 项匹配
          <Button size="small" onClick={() => setShowArchived(true)}>显示已归档</Button>
        </div>}
        {!pendingOnly && <section aria-label="卡片与用卡账户">
          <div className="oilcard-tree-heading"><h2 className="oilcard-archive-section-title">卡片与用卡账户</h2>
            <Button size="small" disabled={branchKeys.length === 0 || Boolean(keyword) || editor !== null} onClick={() => setCollapsed(current => {
              const next = new Set(current);
              for (const key of branchKeys) { if (allCollapsed) next.delete(key); else next.add(key); }
              return next;
            })}>{allCollapsed ? '全部展开' : '全部收起'}</Button>
          </div>
          {tree.primary.length ? <ul className="oilcard-object-list">{tree.primary.map(({ card, children }) =>
            archiveRow(card, primaryOrder, primaryIds, children.length > 0 && <ul className="oilcard-tree-branch">{secondaryRows(children, card.id)}</ul>))}</ul> :
            <p className="state">{search ? '主卡与副卡中没有符合搜索条件的档案。' : '暂无符合当前范围的主卡。'}</p>}
        </section>}
        <section className="oilcard-anomalies" aria-label="待处理 / 异常区">
          <h2 className="oilcard-archive-section-title" ref={pendingHeading} tabIndex={-1}>待处理 / 异常区</h2>
          {anomalies.length === 0 && <p className="state">当前没有待处理档案。</p>}
          {anomalies.map(({ label, count, items }) => <section key={label} className="oilcard-anomaly-group" aria-label={label}>
            <h3>{label} <span className="oilcard-archive-count">{count}</span></h3>
            <ul className="oilcard-object-list">{items}</ul>
          </section>)}
        </section>
      </div>
      <div className="oilcard-detail-column" id={detailsId} ref={detail} tabIndex={-1} aria-label="档案详情">
        {(disabled || busy) && <p className="oilcard-edit-banner">{busy ? '正在保存并核对档案…' : '档案暂时只读，恢复后可继续维护。'}</p>}
        {selected ? <ArchiveDetail row={selected} directory={directory} active={active && !blocked} disabled={editDisabled} begin={begin} jump={jump} receipt={saveReceipt} /> :
          <section className="oilcard-archive-detail"><div className="oilcard-detail-heading"><h2>档案概览</h2>{saveReceipt}</div>
            <p>主卡 {directory.primary.length} 张，副卡 {directory.cards.size - directory.primary.length} 张，用卡账户 {directory.accounts.size} 个。</p>
          </section>}
      </div>
    </div>}
    <DialogPresence>{editor && active && <OilArchiveForm task={editor.task} draft={editor.draft} directory={directory}
      update={patch => setEditor(current => current && ({ ...current, draft: { ...current.draft, ...patch } }))}
      closing={editorClosing} disabled={disabled} error={error} conflict={editor.conflict ?? false}
      reload={reloadEditor} submit={mutation => void submit(mutation)} jump={jump} />}</DialogPresence>
  </div>;
}
