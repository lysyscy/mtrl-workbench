export const contractColumnViews = [
  { value: 'review', label: '核对与子表' },
  { value: 'archive', label: '归档与收发' },
  { value: 'all', label: '全部列' },
] as const;

export type ContractColumnView = typeof contractColumnViews[number]['value'];

const archiveRegistration = new Set(['arch', 'arch_no', 'ret_date']);
const archiveColumns = new Set([
  'project_seq', 'date', 'material', 'contract_no', 'approve_status', 'supplier', 'remark', 'tag',
  ...archiveRegistration,
]);
const tradeColumns = new Set(['trade_co', 'trade_contract_amt', 'trade_inv_sum']);

export function showContractColumn(column: string, view: ContractColumnView, showTrade: boolean): boolean {
  if (view === 'all') return true;
  if (view === 'archive') return archiveColumns.has(column);
  return !archiveRegistration.has(column) && (showTrade || !tradeColumns.has(column));
}
