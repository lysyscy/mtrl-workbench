import { cents, decimal } from '@/shared/api/api';
import type { Allocation, Candidate, CurrentLink } from './notice-contract-types';

export function currentAllocations(data: {
  rows: Candidate[]; current_links?: CurrentLink[]; current_contract_id: number | null; notice_amount: string;
}): Allocation[] {
  const links = data.current_links ?? (data.current_contract_id === null ? [] :
    [{ contract_id: data.current_contract_id, alloc_order: 0, alloc_amount: null }]);
  const candidates = new Map(data.rows.map(item => [item.id, item]));
  return [...links].sort((a,b) => a.alloc_order - b.alloc_order).map(link => {
    const candidate = candidates.get(link.contract_id);
    if (!candidate) throw new Error('当前关联合同不在候选中，请重读核对。');
    return { candidate, amount: link.alloc_amount ?? data.notice_amount };
  });
}

export function isIncluded(candidate: Candidate) {
  return !candidate.tag || candidate.tag === '纳入台账';
}

export function sameSupplier(first: Candidate, other: Candidate) {
  const supplier = first.supplier.trim();
  return supplier !== '' && supplier === other.supplier.trim();
}

function byDate(a: Candidate, b: Candidate) {
  return Number(!a.date) - Number(!b.date) || a.date.localeCompare(b.date) || a.id - b.id;
}

export function toggleContract(selected: Allocation[], candidate: Candidate, approved: string): Allocation[] {
  if (selected.some(item => item.candidate.id === candidate.id)) {
    return selected.filter(item => item.candidate.id !== candidate.id);
  }
  const single = [{ candidate, amount: approved }];
  if (!selected.length) return single;
  if (!sameSupplier(selected[0]!.candidate, candidate) || !isIncluded(candidate) || !isIncluded(selected[0]!.candidate)) {
    return selected.length === 1 ? single : selected;
  }

  const next = [...selected];
  const index = next.findIndex(item => byDate(candidate, item.candidate) < 0);
  const added = { candidate, amount: '' };
  next.splice(index < 0 ? next.length : index, 0, added);
  const total = cents(approved);
  if (next.length === 2 && !selected[0]!.edited && positiveAmount(selected[0]!.amount) === total) {
    const first = next[0]!.candidate;
    const suggested = [first.debt, first.contract_amt].map(cents).find(value => value > 0n && value < total);
    return [{ candidate: first, amount: decimal(suggested ?? total) },
      { candidate: next[1]!.candidate, amount: suggested ? decimal(total - suggested) : '' }];
  }
  const remaining = allocationSummary(selected, approved).remaining;
  if (remaining > 0n) added.amount = decimal(remaining);
  return next;
}

export function moveAllocation(selected: Allocation[], from: number, offset: -1 | 1) {
  const to = from + offset;
  if (!selected[from] || !selected[to]) return selected;
  const next = [...selected];
  next[to] = selected[from];
  next[from] = selected[to];
  return next;
}

function positiveAmount(raw: string) {
  const text = raw.trim();
  if (!/^\d+(?:\.\d{1,2})?$/.test(text)) return null;
  const amount = cents(text);
  return amount > 0n ? amount : null;
}

export function allocationSummary(selected: Allocation[], approved: string) {
  const amounts = selected.map(item => positiveAmount(item.amount));
  const total = amounts.reduce<bigint>((sum, amount) => sum + (amount ?? 0n), 0n);
  return { amounts, total, remaining: cents(approved) - total };
}

export function allocationsChanged(initial: Allocation[], selected: Allocation[]) {
  return initial.length !== selected.length || selected.some(({ candidate, amount }, i) =>
    initial[i]!.candidate.id !== candidate.id ||
    selected.length > 1 && positiveAmount(initial[i]!.amount) !== positiveAmount(amount));
}

export function selectSingleContract(selected: Allocation[], candidate: Candidate, approved: string): Allocation[] {
  if (selected.length === 1 && selected[0]!.candidate.id === candidate.id) return [];
  return [{ candidate, amount: approved }];
}

export function pinCurrentCandidates(rows: Candidate[], currentIds: Set<number>): Candidate[] {
  if (!currentIds.size) return rows;
  const current: Candidate[] = [];
  const rest: Candidate[] = [];
  for (const row of rows) (currentIds.has(row.id) ? current : rest).push(row);
  return current.length ? [...current, ...rest] : rows;
}

export function matchesCandidateFilter(candidate: Candidate, keyword: string): boolean {
  const query = keyword.trim().toLowerCase();
  if (!query) return true;
  return [candidate.material, candidate.contract_no, candidate.supplier, candidate.trade_co ?? '']
    .some(value => value.toLowerCase().includes(query));
}

export function remainingForRow(selected: Allocation[], index: number, approved: string): bigint {
  let others = 0n;
  for (let i = 0; i < selected.length; i += 1) {
    if (i === index) continue;
    const value = positiveAmount(selected[i]!.amount);
    if (value !== null) others += value;
  }
  return cents(approved) - others;
}

export function fillRemainingAllocation(selected: Allocation[], index: number, approved: string): Allocation[] {
  const fill = remainingForRow(selected, index, approved);
  if (fill <= 0n || !selected[index]) return selected;
  return selected.map((item, i) => i === index ? { ...item, amount: decimal(fill), edited: true } : item);
}

export function linkPayload(notice_id: number, selected: Allocation[], approved: string) {
  if (selected.length === 1) return { notice_id, contract_id: selected[0]!.candidate.id };
  const { amounts, remaining } = allocationSummary(selected, approved);
  if (!selected.length || remaining !== 0n || amounts.includes(null) ||
      new Set(selected.map(item => item.candidate.id)).size !== selected.length ||
      !selected.every(item => sameSupplier(selected[0]!.candidate, item.candidate) && isIncluded(item.candidate))) return null;
  return { notice_id, allocations: selected.map(({ candidate }, i) => ({
    contract_id: candidate.id, amount: decimal(amounts[i]!),
  })) };
}
