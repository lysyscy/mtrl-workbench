import * as v from 'valibot';
import { ApiError, requestJson } from '@/shared/api/api';
import { readyMatch, reviewMatch } from './notice-link-matches';

export const noticeFetchJobsPath = '/api/m03/notices/fetch-jobs';
const count = v.pipe(v.number(), v.safeInteger(), v.minValue(0));
const text = v.string();
const result = v.object({
  year_month: text, notices_saved: v.boolean(), fetched: count, saved: count, upserted: count,
  has_change_details: v.optional(v.boolean(), false),
  created: count, updated: count, excluded: count, ignored_count: count, unresolved: count,
  missing_in_i8: v.optional(count, 0),
  missing_in_i8_items: v.optional(v.array(v.object({
    notice_id: count, bill_no: text, doc_date: text, bill_name: text, project_name: text, payee: text, amount_approved: text,
  })), []),
  ignored: v.array(v.object({ bill_no: text, project_name: text, doc_name: text, reason: text })),
  auto_linked: count, auto_linked_items: v.array(readyMatch),
  manual_review: count, manual_review_items: v.array(reviewMatch),
  payable_source_failed: v.boolean(), payable_source_error: text, fetch_error: text, matching_error: text,
});
const jobFields = {
  id: v.pipe(count, v.minValue(1)), account: text, year_month: text, stage_label: text, error_message: text,
  created_at: text, updated_at: text,
};
const jobSchema = v.variant('status', [
  v.object({
    ...jobFields, status: v.literal('running'), stage: v.picklist(['fetching_notices', 'saving_notices', 'matching_jc']),
    result: v.nullable(result), completed_at: v.null(), acknowledged_at: v.null(),
  }),
  v.object({
    ...jobFields, status: v.literal('completed'), stage: v.literal('completed'),
    result, completed_at: text, acknowledged_at: v.nullable(text),
  }),
  v.object({
    ...jobFields, status: v.literal('failed'), stage: v.literal('failed'),
    result, completed_at: text, acknowledged_at: v.nullable(text),
  }),
]);

export type NoticeFetchJob = v.InferOutput<typeof jobSchema>;
export type FinishedNoticeFetchJob = Exclude<NoticeFetchJob, { status: 'running' }>;

export function isNoticeFetchPeriod(period: string) {
  if (period === '全部') return true;
  const month = /^\d{4}-(0[1-9]|1[0-2])$/;
  const year = period.slice(0, 4);
  if (year === '0000') return false;
  if (period.length === 4) return /^\d{4}$/.test(period);
  if (period.length === 7) return month.test(period);
  const [first, last] = period.split('~');
  return period.length === 15 && first?.length === 7 && last?.length === 7 &&
    month.test(first) && month.test(last) && last.startsWith(year) && first <= last;
}

export function readNoticeFetchJob(value: unknown, expected: { account: string; period?: string; id?: number }) {
  const parsed = v.safeParse(jobSchema, value);
  if (!parsed.success || parsed.output.account !== expected.account
    || expected.period !== undefined && parsed.output.year_month !== expected.period
    || expected.id !== undefined && parsed.output.id !== expected.id
    || parsed.output.result && parsed.output.result.year_month !== parsed.output.year_month) {
    throw new ApiError('抓取任务回执与本次请求不一致，请重读。', 0, 'invalid_response');
  }
  return parsed.output;
}

export function fetchJobViews(jobs: readonly NoticeFetchJob[]) {
  const visible = jobs.filter(job => job.acknowledged_at === null).sort((a, b) => b.id - a.id);
  return {
    running: visible.find(job => job.status === 'running'),
    finished: visible.find(job => job.status !== 'running'),
  };
}

export function noticeFetchResultView({ pathname, jobId, openedId }: {
  pathname: string; jobId: number; openedId: number | null;
}) {
  return pathname === '/notices' || openedId === jobId ? 'dialog' : 'reminder';
}

export function fetchJobPollInterval(job: NoticeFetchJob | undefined) {
  return job?.status === 'running' ? 1000 : false;
}

export function latestFetchJob(previous: NoticeFetchJob | undefined, incoming: NoticeFetchJob) {
  if (previous && (previous.acknowledged_at || previous.status !== 'running' && incoming.status === 'running'
    || previous.updated_at >= incoming.updated_at)) return previous;
  return incoming;
}

export async function recoverNoticeFetchJob(account: string, signal: AbortSignal) {
  const value = await requestJson(`${noticeFetchJobsPath}/active`, { signal });
  return value === null ? null : readNoticeFetchJob(value, { account });
}

export async function pollNoticeFetchJob(account: string, id: number, signal: AbortSignal) {
  const value = await requestJson(`${noticeFetchJobsPath}/${id}`, { signal });
  return readNoticeFetchJob(value, { account, id });
}

export async function acknowledgeNoticeFetchJob(account: string, id: number) {
  const value = await requestJson(`${noticeFetchJobsPath}/${id}/ack`, { method: 'POST' });
  const acknowledged = readNoticeFetchJob(value, { account, id });
  if (!acknowledged.acknowledged_at) throw new ApiError('关闭结果尚待确认，请重试。');
  return acknowledged;
}

const amount = v.pipe(text, v.regex(/^-?\d+\.\d{2}$/));
const changeFields = {
  notice_id: v.pipe(count, v.minValue(1)), bill_no: text, doc_date: text, bill_name: text, project_name: text, payee: text,
};
const pageFields = { job_id: count, total: count, offset: count, limit: count, has_more: v.boolean() };
const diffLabel = { field: text, label: text };
const changePage = v.variant('group', [
  v.object({ ...pageFields, group: v.literal('created'), items: v.array(v.object({
    ...changeFields, amount_approved: amount, approve_status: text, excluded: v.boolean(),
  })) }),
  v.object({ ...pageFields, group: v.literal('updated'), items: v.array(v.object({
    ...changeFields,
    changes: v.array(v.variant('kind', [
      v.object({ ...diffLabel, kind: v.literal('text'), before: v.nullable(text), after: v.nullable(text) }),
      v.object({ ...diffLabel, kind: v.literal('amount'), before: v.nullable(amount), after: v.nullable(amount) }),
    ])),
    alerts: v.array(v.object({
      ...diffLabel, code: v.literal('stat_above_approved'), retained_amount: amount, approved_amount: amount, message: text,
    })),
  })) }),
  v.object({ ...pageFields, group: v.literal('excluded'), items: v.array(v.object({
    ...changeFields, amount_approved: amount, rule_kind: text, rule_label: text, matched_values: v.array(text),
  })) }),
]);
type NoticeChangePage = v.InferOutput<typeof changePage>;
export type NoticeChangeGroup = NoticeChangePage['group'];
export type NoticeChangeItem = NoticeChangePage['items'][number];

export async function fetchNoticeJobChanges(account: string, jobId: number, { group, offset, limit, signal }: {
  group: NoticeChangeGroup; offset: number; limit: number; signal: AbortSignal;
}) {
  const params = new URLSearchParams({ group, offset: String(offset), limit: String(limit), expected_account: account });
  const value = await requestJson(`${noticeFetchJobsPath}/${jobId}/changes?${params}`, { signal });
  const parsed = v.safeParse(changePage, value);
  if (!parsed.success || parsed.output.job_id !== jobId || parsed.output.group !== group ||
      parsed.output.offset !== offset || parsed.output.limit !== limit ||
      parsed.output.items.length !== Math.max(0, Math.min(limit, parsed.output.total - offset)) ||
      parsed.output.has_more !== (offset + limit < parsed.output.total)) {
    throw new ApiError('本次变更明细读取不完整，请重试。', 0, 'invalid_response');
  }
  return parsed.output;
}
