import type { OilAccount } from './oilcard-api';
import type { OilInvoice, OilInvoiceAllocation } from './oilcard-invoice-api';

export type OilScope = { kind: 'all' } | { kind: 'primary'; id: number | null } | { kind: 'account'; id: number };
export type OilScopeFilter = OilScope & {
  account: OilAccount | undefined;
  record: (row: Pick<OilInvoiceAllocation, 'account_id' | 'card_id'>) => boolean;
  invoice: (row: OilInvoice) => boolean;
};
