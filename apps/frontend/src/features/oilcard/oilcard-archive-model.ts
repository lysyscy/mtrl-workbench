import { projectLabel } from '@/shared/api/api';
import type { Project } from '@/shared/api/api';
import type { OilAccount, OilArchives, OilCard } from './oilcard-api';

export type ArchiveRef = { kind: 'card' | 'account'; id: number };
export type ArchiveObject = OilCard | OilAccount;
export const isAccount = (row: ArchiveObject): row is OilAccount => 'project_id' in row;
export const archiveRef = (row: ArchiveObject): ArchiveRef => ({ kind: isAccount(row) ? 'account' : 'card', id: row.id });
export const archiveKey = ({ kind, id }: ArchiveRef) => `${kind}-${id}`;
export const archiveLabel = (row: ArchiveObject) => isAccount(row) ? row.name : row.card_no || `卡号待补 #${row.id}`;
export const cardKindLabel = (card: OilCard) => card.kind === 'primary' ? '主卡' : '副卡';
export const cardStatusLabel = (status: OilCard['status']) => status === 'active' ? '在用' : status === 'reclaimed' ? '机关回收' : '已归档';
const active = (row: ArchiveObject) => row.status === 'active';

function groupBy<T>(rows: T[], keyOf: (row: T) => number | null) {
  const groups = new Map<number | null, T[]>();
  for (const row of rows) {
    const key = keyOf(row), group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  return groups;
}

export function archiveDirectory(archives: OilArchives, projects: Project[]) {
  const cards = new Map(archives.cards.map(card => [card.id, card]));
  const accounts = new Map(archives.accounts.map(account => [account.id, account]));
  const projectsById = new Map(projects.map(project => [project.id, project]));
  const primary = archives.cards.filter(card => card.kind === 'primary');
  const secondary = archives.cards.filter(card => card.kind === 'secondary');
  const secondaryByParent = groupBy(secondary, card => card.parent_card_id);
  const accountsByCard = groupBy(archives.accounts, account => account.card_id);
  const children = (id: number | null) => secondaryByParent.get(id) ?? [];
  const boundAccounts = (id: number | null) => accountsByCard.get(id) ?? [];
  const card = (id: number | null) => id === null ? undefined : cards.get(id);
  const projectName = (id: number) => {
    const project = projectsById.get(id);
    return project ? projectLabel(project) : `项目 #${id}`;
  };
  const usableSecondary = (candidate: OilCard) => candidate.kind === 'secondary' && candidate.status !== 'archived' &&
    (candidate.parent_card_id === null || card(candidate.parent_card_id)?.status === 'active');
  return {
    cards, accounts, projects: projectsById, primary, children, boundAccounts, card, projectName, usableSecondary,
    projectChoices: projects.filter(project => project.project_type !== 'shell'),
    primaryChoices: primary.filter(active),
    secondaryChoices: secondary.filter(usableSecondary),
    archivedCount: archives.cards.filter(row => row.status === 'archived').length + archives.accounts.filter(row => row.status === 'archived').length,
    lookup: ({ kind, id }: ArchiveRef) => kind === 'card' ? cards.get(id) : accounts.get(id),
    anomalies: {
      missingNo: archives.cards.filter(row => !row.card_no),
      idle: secondary.filter(row => active(row) && !boundAccounts(row.id).some(active)),
      archivedProject: archives.accounts.filter(row => active(row) && projectsById.get(row.project_id)?.status === 'archived'),
    },
  };
}

export type ArchiveDirectory = ReturnType<typeof archiveDirectory>;
export type SecondaryBranch = { card: OilCard; accounts: OilAccount[] };

export function archiveTree(directory: ArchiveDirectory, search: string, showArchived: boolean) {
  const keyword = search.trim().toLowerCase();
  const visible = (row: ArchiveObject) => showArchived || row.status !== 'archived';
  const match = (...values: (string | undefined | null)[]) => !keyword ||
    values.some(value => value?.toLowerCase().includes(keyword));
  const matchAccount = (row: OilAccount) => match(row.name, directory.projectName(row.project_id), directory.projects.get(row.project_id)?.name_full);
  function matchCard(card?: OilCard) {
    const parent = directory.card(card?.parent_card_id ?? null);
    return match(card?.card_no, card?.holder, parent?.card_no, parent?.holder);
  }
  function secondaryBranch(card: OilCard, inherited: boolean): SecondaryBranch[] {
    if (!visible(card)) return [];
    const matched = inherited || match(archiveLabel(card));
    const accounts = directory.boundAccounts(card.id).filter(row => visible(row) && (matched || matchAccount(row)));
    return matched || accounts.length ? [{ card, accounts }] : [];
  }
  return {
    primary: directory.primary.filter(visible).flatMap(card => {
      const matched = match(archiveLabel(card), card.holder);
      const children = directory.children(card.id).flatMap(child => secondaryBranch(child, matched));
      return matched || children.length ? [{ card, children }] : [];
    }),
    unbound: directory.boundAccounts(null).filter(row => visible(row) && matchAccount(row)),
    orphaned: directory.children(null).flatMap(card => secondaryBranch(card, false)),
    missingNo: directory.anomalies.missingNo.filter(card => visible(card) && (match(archiveLabel(card)) || matchCard(card) ||
      directory.boundAccounts(card.id).some(matchAccount) || directory.children(card.id).some(child => match(child.card_no) || directory.boundAccounts(child.id).some(matchAccount)))),
    idle: directory.anomalies.idle.filter(matchCard),
    archivedProject: directory.anomalies.archivedProject.filter(row => matchAccount(row) ||
      matchCard(directory.card(row.card_id))),
  };
}

export function archiveTreePaths(tree: ReturnType<typeof archiveTree>, pendingOnly = false) {
  const paths = new Map<string, string[]>();
  const add = (row: ArchiveObject, ancestors: string[]) => {
    const key = archiveKey(archiveRef(row));
    paths.set(key, ancestors);
    return key;
  };
  function addSecondary({ card, accounts }: SecondaryBranch, ancestors: string[]) {
    const cardKey = add(card, ancestors);
    for (const account of accounts) add(account, [...ancestors, cardKey]);
  }
  if (!pendingOnly) {
    for (const { card, children } of tree.primary) {
      const cardKey = add(card, []);
      for (const child of children) addSecondary(child, [cardKey]);
    }
  }
  for (const account of tree.unbound) add(account, []);
  for (const branch of tree.orphaned) addSecondary(branch, []);
  for (const row of [...tree.missingNo, ...tree.idle, ...tree.archivedProject]) {
    const key = archiveKey(archiveRef(row));
    if (!paths.has(key)) paths.set(key, []);
  }
  return paths;
}

export function archivedSearchCount(directory: ArchiveDirectory, search: string, pendingOnly: boolean) {
  if (!search.trim()) return 0;
  const matches = archiveTreePaths(archiveTree(directory, search, true), pendingOnly);
  return [...directory.cards.values(), ...directory.accounts.values()]
    .filter(row => row.status === 'archived' && matches.has(archiveKey(archiveRef(row)))).length;
}

export function lifecycleGuard(row: ArchiveObject, directory: ArchiveDirectory, target?: OilCard['status']) {
  if (isAccount(row)) {
    if (active(row)) return [];
    const card = directory.card(row.card_id), parent = directory.card(card?.parent_card_id ?? null);
    return [parent, card].filter((item): item is OilCard => item?.status === 'archived');
  }
  const retiring = target ? target !== 'active' : active(row);
  if (retiring) {
    const childBlockers = row.kind === 'primary'
      ? directory.children(row.id).filter(child => child.status !== 'archived')
      : directory.boundAccounts(row.id).filter(active);
    if (target === 'reclaimed') {
      const parent = directory.card(row.parent_card_id);
      return parent?.status === 'archived' ? [...childBlockers, parent] : childBlockers;
    }
    return childBlockers;
  }
  const parent = directory.card(row.parent_card_id);
  return parent?.status === 'archived' ? [parent] : [];
}

export function lastActiveAccountCard(account: OilAccount, directory: ArchiveDirectory) {
  const card = directory.card(account.card_id);
  return card?.status === 'active' && directory.boundAccounts(card.id).every(row => row.id === account.id || !active(row)) ? card : null;
}
