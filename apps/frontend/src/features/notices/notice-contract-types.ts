interface Invoice { id: number; kind: string; date: string; amount: string }
interface Reason { kind: string; text: string; amounts?: string[]; prior_amount?: string; invoice_total?: string; notice_codes?: string[] }

export interface CurrentLink { contract_id: number; alloc_order: number; alloc_amount: string | null }
export interface Allocation { candidate: Candidate; amount: string; edited?: boolean }

export interface Candidate {
  id: number; contract_no: string; date: string; supplier: string; material: string; tag?: string | undefined;
  contract_amt: string; trade_co: string | null; trade_contract_amt: string | null;
  inv_sum: string; trade_inv_sum: string; pay_sum: string; debt: string;
  supplier_uninvoiced: string; trade_uninvoiced: string | null; invoices: Invoice[];
  recommendation: { reasons: Reason[]; invoice_side: string; combination_limited: boolean };
}
