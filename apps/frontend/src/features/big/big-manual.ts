import { money } from '@/shared/api/api';
import type { BigRow, EditableManualKey } from './big-api';

export const bigManualAmount = (field: EditableManualKey) => field !== 'open_ym' && field !== 'note';

export function bigManualText(field: EditableManualKey, value: string | null) {
  return value === null ? '' : bigManualAmount(field) ? money(value) : value;
}

export function bigManualRead(field: EditableManualKey, saved: BigRow['manual'][EditableManualKey], draft?: string) {
  if (draft !== undefined) return { text: draft, sourceMonth: '' };
  return { text: bigManualText(field, saved.value), sourceMonth: saved.value === null ? '' : saved.from };
}
