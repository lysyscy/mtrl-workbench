import { ApiError } from '@/shared/api/api';
import { archiveOilAccount, deleteOilArchive, saveOilAccount, saveOilCard } from './oilcard-api';
import type { AccountFields, CardFields, OilAccount, OilArchives, OilCard } from './oilcard-api';
import { archiveRef, cardKindLabel, isAccount, lastActiveAccountCard, lifecycleGuard } from './oilcard-archive-model';
import type { ArchiveDirectory, ArchiveObject } from './oilcard-archive-model';

type AccountAction = 'replace' | 'assign' | 'rename' | 'account-remark' | 'archive-account' | 'enable-account';
type CardAction = 'correct' | 'card-holder' | 'card-remark' | 'reparent' | 'reclaim-card' | 'archive-card' | 'enable-card';
export type ArchiveCardMode = 'none' | 'reclaim' | 'archive';
export type ArchiveTask =
  | { kind: 'create-card'; cardKind: OilCard['kind']; parentId: number | null; requestId: string }
  | { kind: 'create-account'; cardId: number | null; requestId: string }
  | { kind: AccountAction; row: OilAccount }
  | { kind: CardAction; row: OilCard }
  | { kind: 'delete'; row: ArchiveObject };

const accountLabels = {
  replace: '换卡', assign: '变更归属项目', rename: '更正账户名称', 'account-remark': '编辑备注',
  'archive-account': '归档账户', 'enable-account': '重新启用账户',
} satisfies Record<AccountAction, string>;
const cardLabels = { correct: '更正卡号笔误', 'card-holder': '修改持卡人', 'card-remark': '编辑备注', reparent: '变更所属主卡' };
export function taskTitle(task: ArchiveTask) {
  switch (task.kind) {
    case 'create-card': return task.cardKind === 'primary' ? '新增主卡' : '新增副卡';
    case 'create-account': return '新增账户';
    case 'replace': return task.row.card_id === null ? '绑卡' : accountLabels.replace;
    case 'reclaim-card': return '机关回收';
    case 'archive-card': return `归档${cardKindLabel(task.row)}`;
    case 'enable-card': return `${task.row.status === 'reclaimed' ? '恢复在用' : '重新启用'}${cardKindLabel(task.row)}`;
    case 'delete': return isAccount(task.row) ? '删除账户' : `删除${cardKindLabel(task.row)}`;
    case 'card-holder': return task.row.holder ? cardLabels['card-holder'] : '设置持卡人';
    case 'correct': return task.row.card_no ? cardLabels.correct : '补全卡号';
    case 'reparent': return task.row.parent_card_id === null ? '挂接主卡' : cardLabels.reparent;
    case 'card-remark': return cardLabels[task.kind];
    case 'assign':
    case 'rename':
    case 'account-remark':
    case 'archive-account':
    case 'enable-account': return accountLabels[task.kind];
  }
}

export function initialTaskDraft(task: ArchiveTask) {
  return {
    text: task.kind === 'correct' ? task.row.card_no ?? '' : task.kind === 'rename' ? task.row.name : '',
    holder: task.kind === 'card-holder' ? task.row.holder : '',
    remark: task.kind === 'account-remark' || task.kind === 'card-remark' ? task.row.remark : '',
    related: task.kind === 'create-card' ? task.parentId : task.kind === 'create-account' ? task.cardId :
      task.kind === 'reparent' ? task.row.parent_card_id : task.kind === 'replace' || task.kind === 'enable-account' ? task.row.card_id : null,
    project: task.kind === 'assign' ? task.row.project_id : null,
    numberPending: false,
    archiveCardMode: 'none' as ArchiveCardMode,
  };
}
export type ArchiveTaskDraft = ReturnType<typeof initialTaskDraft>;

type Target = { request_id: string } | { id: number; version: string };
type Mutation =
  | { kind: 'card'; fields: CardFields; target: Target }
  | { kind: 'account'; fields: AccountFields; target: Target }
  | { kind: 'archive'; row: OilAccount; card: OilCard | null; cardAction: 'reclaim' | 'archive' | null }
  | { kind: 'delete'; row: ArchiveObject };
const cardFields = (row: OilCard): CardFields => ({ card_no: row.card_no, kind: row.kind, parent_card_id: row.parent_card_id, holder: row.holder, status: row.status, remark: row.remark });
const accountFields = (row: OilAccount): AccountFields => ({ name: row.name, project_id: row.project_id, card_id: row.card_id, status: row.status, remark: row.remark });
const updateCard = (row: OilCard, fields: Partial<CardFields>): Mutation => ({ kind: 'card', fields: { ...cardFields(row), ...fields }, target: row });
const updateAccount = (row: OilAccount, fields: Partial<AccountFields>): Mutation => ({ kind: 'account', fields: { ...accountFields(row), ...fields }, target: row });

export type ArchiveField = 'number' | 'name' | 'project';
type TaskPlan = { kind: 'ready'; mutation: Mutation } | { kind: 'unchanged' } | { kind: 'conflict' } |
  { kind: 'blocked'; message: string } | { kind: 'fields'; errors: Partial<Record<ArchiveField, string>> };
const block = (message: string): TaskPlan => ({ kind: 'blocked', message });
const invalid = (errors: Partial<Record<ArchiveField, string>>): TaskPlan => ({ kind: 'fields', errors });
const apply = (mutation: Mutation): TaskPlan => ({ kind: 'ready', mutation });
const unchanged: TaskPlan = { kind: 'unchanged' };
export const normalizeCardNumber = (value: string) => value.replace(/\s/g, '');
export const cardChangeImpact = '不写入换卡轨迹。更正卡号会同步更新该卡历史账务的展示卡号，不影响发票票面卡号与原件识别值。';
export const cardSnapshotImpact = '历史充值、发票分配与期初记录继续引用当时的卡片。';
export const projectSnapshotImpact = '历史充值、发票分配与期初记录继续引用当时的项目。';

export function planArchiveTask(task: ArchiveTask, draft: ArchiveTaskDraft, directory: ArchiveDirectory): TaskPlan {
  const row = 'row' in task ? directory.lookup(archiveRef(task.row)) : undefined;
  if ('row' in task && row?.version !== task.row.version) return { kind: 'conflict' };
  const cardNo = draft.numberPending ? null : normalizeCardNumber(draft.text) || null;
  const projectId = draft.project;
  const related = directory.card(draft.related);
  const project = projectId === null ? undefined : directory.projects.get(projectId);
  const validProject = project && project.project_type !== 'shell';
  const validSecondary = draft.related === null || related && directory.usableSecondary(related);
  const validPrimary = draft.related === null || related?.kind === 'primary' && related.status === 'active';
  const name = draft.text.trim();
  function cardNumberIssue(id?: number) {
    if (cardNo && [...directory.cards.values()].some(card => card.id !== id && card.card_no === cardNo)) return '完整卡号已建档。请从档案中选择已有卡片。';
    return '';
  }
  switch (task.kind) {
    case 'create-card': {
      if (!cardNo && !draft.numberPending) return invalid({ number: '请填写完整卡号，或选择「先建卡、卡号待补」。' });
      const issue = cardNumberIssue();
      if (issue) return invalid({ number: issue });
      if (task.cardKind === 'secondary' && !validPrimary) return block('请选择在用主卡，或先不绑定主卡。');
      return apply({ kind: 'card', target: { request_id: task.requestId }, fields: {
        holder: task.cardKind === 'primary' ? draft.holder.trim() : '',
        card_no: cardNo, kind: task.cardKind, parent_card_id: task.cardKind === 'secondary' ? draft.related : null, status: 'active', remark: draft.remark,
      } });
    }
    case 'create-account':
      if (!name || !validProject) return invalid({
        ...(!name && { name: '请填写用卡账户名称。' }),
        ...(!validProject && { project: '请选择正式项目。' }),
      });
      if (!validSecondary) return block('请选择在用副卡，或先不绑卡。');
      return apply({ kind: 'account', target: { request_id: task.requestId }, fields: {
        name, project_id: project.id, card_id: draft.related, status: 'active', remark: draft.remark,
      } });
    case 'replace':
      if (draft.related === task.row.card_id) return unchanged;
      if (!validSecondary) return block('请先启用所选副卡及其主卡，或另选在用副卡。');
      return apply(updateAccount(task.row, { card_id: draft.related }));
    case 'assign':
      if (!validProject) return invalid({ project: '请选择正式项目。' });
      if (project.id === task.row.project_id) return unchanged;
      return apply(updateAccount(task.row, { project_id: project.id }));
    case 'rename': return !name ? invalid({ name: '请填写用卡账户名称。' }) : name === task.row.name ? unchanged : apply(updateAccount(task.row, { name }));
    case 'account-remark': return draft.remark === task.row.remark ? unchanged : apply(updateAccount(task.row, { remark: draft.remark }));
    case 'card-holder': {
      if (task.row.kind !== 'primary') return block('持卡人仅在主卡维护。');
      const holder = draft.holder.trim();
      return holder === task.row.holder ? unchanged : apply(updateCard(task.row, { holder }));
    }
    case 'card-remark': return draft.remark === task.row.remark ? unchanged : apply(updateCard(task.row, { remark: draft.remark }));
    case 'correct': {
      if (!draft.numberPending && draft.text === (task.row.card_no ?? '')) return unchanged;
      if (!cardNo && !draft.numberPending) return invalid({ number: task.row.card_no ? '请填写完整卡号，或选择「标为卡号待补」。' : '请填写完整卡号。' });
      const issue = cardNumberIssue(task.row.id);
      if (issue) return invalid({ number: issue });
      return cardNo === task.row.card_no ? unchanged : apply(updateCard(task.row, { card_no: cardNo }));
    }
    case 'reparent':
      if (draft.related === task.row.parent_card_id) return unchanged;
      if (!validPrimary) return block('请选择在用主卡，或解除绑定。');
      return apply(updateCard(task.row, { parent_card_id: draft.related }));
    case 'archive-account': {
      if (task.row.status !== 'active') return block('此账户已归档。');
      const card = lastActiveAccountCard(task.row, directory);
      if (draft.archiveCardMode !== 'none' && !card) return block('此副卡仍有其他在用账户，或卡片状态已变化。请选择仅归档账户。');
      return apply({
        kind: 'archive', row: task.row,
        card: draft.archiveCardMode === 'none' ? null : card,
        cardAction: draft.archiveCardMode === 'none' ? null : draft.archiveCardMode,
      });
    }
    case 'enable-account':
      if (task.row.status !== 'archived') return block('此账户已在用。');
      if (!validSecondary) return block('请先启用关联卡片，或在此改绑在用副卡、解除绑定后重新启用。');
      return apply(updateAccount(task.row, { status: 'active', card_id: draft.related }));
    case 'reclaim-card': {
      if (task.row.kind !== 'secondary') return block('主卡常驻机关保管，不能设为机关回收。');
      if (task.row.status === 'reclaimed') return block('卡片已处于目标状态。');
      if (lifecycleGuard(task.row, directory, 'reclaimed').length) return block('请先逐项归档或改挂下列在用档案。');
      return apply(updateCard(task.row, { status: 'reclaimed' }));
    }
    case 'archive-card':
    case 'enable-card': {
      const status = task.kind === 'archive-card' ? 'archived' : 'active';
      if (status === task.row.status) return block('卡片已处于目标状态。');
      if (lifecycleGuard(task.row, directory, status).length) return block(task.kind === 'archive-card'
        ? '请先逐项归档或改挂下列在用档案。' : '请先启用所属主卡，或通过「改主卡」改挂、解除绑定。');
      return apply(updateCard(task.row, { status }));
    }
    case 'delete': return row?.deletable === true ? apply({ kind: 'delete', row: task.row }) : block(row?.delete_block_reason || '此档案当前无法删除，可在详情中处理归档。');
  }
}

function hasFields<T extends object>(row: T | undefined, fields: Partial<T>) {
  return row && Object.entries(fields).every(([key, value]) => row[key as keyof T] === value);
}
export async function applyArchiveTask(mutation: Mutation, signal: AbortSignal) {
  switch (mutation.kind) {
    case 'card': {
      const item = await saveOilCard(mutation.fields, mutation.target, signal);
      return (result: OilArchives) => hasFields(result.cards.find(row => row.id === item.id), mutation.fields) ? item : null;
    }
    case 'account': {
      const item = await saveOilAccount(mutation.fields, mutation.target, signal);
      return (result: OilArchives) => {
        if (!hasFields(result.accounts.find(row => row.id === item.id), mutation.fields)) return null;
        if (mutation.fields.status === 'active' && mutation.fields.card_id !== null &&
          result.cards.find(card => card.id === mutation.fields.card_id)?.status !== 'active') return null;
        return item;
      };
    }
    case 'archive': {
      await archiveOilAccount(mutation.row, mutation.card, mutation.cardAction, signal);
      const expectedCardStatus = mutation.cardAction === 'reclaim' ? 'reclaimed' : 'archived';
      return (result: OilArchives) => {
        const item = result.accounts.find(row => row.id === mutation.row.id);
        if (item?.status === 'archived' && (!mutation.card || result.cards.some(card => card.id === mutation.card?.id && card.status === expectedCardStatus))) return item;
        return null;
      };
    }
    case 'delete': {
      const ref = archiveRef(mutation.row);
      await deleteOilArchive(ref.kind, mutation.row, signal);
      return (result: OilArchives) => {
        if ((ref.kind === 'card' ? result.cards : result.accounts).some(row => row.id === ref.id)) throw new ApiError('档案仍在，请重读核对。');
        return undefined;
      };
    }
  }
}

export type ArchiveMutation = Mutation;
