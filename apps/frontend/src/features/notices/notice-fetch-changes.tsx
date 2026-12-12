import Button from 'antd/es/button';
import Segmented from 'antd/es/segmented';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { money } from '@/shared/api/api';
import { fetchNoticeJobChanges } from './notice-fetch-job-data';
import type { FinishedNoticeFetchJob, NoticeChangeGroup, NoticeChangeItem } from './notice-fetch-job-data';
import { MatchItems } from './notice-match-list';

const groupLabels = { created: '新增', updated: '更新', excluded: '本次剔除' } satisfies Record<NoticeChangeGroup, string>;
const groups: readonly NoticeChangeGroup[] = ['created', 'updated', 'excluded'];
const pageSize = 50;

export function FetchChangeDetails({ job }: { job: FinishedNoticeFetchJob }) {
  const { result } = job;
  const firstGroup = groups.find(group => result[group] > 0);
  const [group, setGroup] = useState<NoticeChangeGroup>(firstGroup ?? 'created');

  return <section className="notice-match-section" aria-labelledby="notice-fetch-changes-title">
    <h3 id="notice-fetch-changes-title">本次变更明细</h3>
    {!result.has_change_details ? <p className="muted">这次抓取未保存变更明细。</p> : <>
      <Segmented<NoticeChangeGroup> aria-label="变更明细类别" value={group} onChange={setGroup}
        options={groups.map(value => ({ value, label: `${groupLabels[value]}（${result[value]}）` }))} />
      {!firstGroup ? <p className="muted">本次抓取没有新增、更新或剔除的通知书。</p>
        : result[group] === 0 ? <p className="muted">本次未{group === 'excluded' ? '剔除' : groupLabels[group]}通知书。</p>
          : <ChangePageList key={group} job={job} group={group} />}
    </>}
  </section>;
}

function ChangePageList({ job, group }: { job: FinishedNoticeFetchJob; group: NoticeChangeGroup }) {
  const { account, id, result } = job;
  const query = useInfiniteQuery({
    queryKey: ['notice-fetch-changes', account, id, group],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => {
      const page = await fetchNoticeJobChanges(account, id, { group, offset: pageParam, limit: pageSize, signal });
      if (page.total !== result[group]) throw new Error('变更明细与抓取统计不一致，请重试。');
      return page;
    },
    getNextPageParam: page => page.has_more ? page.offset + page.limit : undefined,
    staleTime: Infinity,
  });
  const items = query.data?.pages.flatMap<NoticeChangeItem>(page => page.items) ?? [];
  return <>
    {query.isPending && <p role="status">正在读取变更明细…</p>}
    {items.length > 0 && <MatchItems items={items} itemKey={item => item.notice_id}
      render={item => <ChangeItem item={item} />} />}
    {query.error && <p className="notice" role="alert">{query.error.message}</p>}
    {query.hasNextPage && <Button className="notice-fetch-load-more" htmlType="button" loading={query.isFetching}
      onClick={() => void query.fetchNextPage()}>{query.isFetchNextPageError ? '重试加载更多' : '加载更多'}</Button>}
    {query.isLoadingError && <Button htmlType="button" loading={query.isFetching}
      onClick={() => void query.refetch()}>重新读取</Button>}
  </>;
}

function ChangeItem({ item }: { item: NoticeChangeItem }) {
  return <div className="notice-match-item notice-fetch-change-item">
    <div className="notice-match-facts">
      <strong>{item.bill_no || `通知书 ${item.notice_id}`}</strong>
      {item.doc_date && <time dateTime={item.doc_date}>{item.doc_date}</time>}
      {'amount_approved' in item && <span>{money(item.amount_approved)} 元</span>}
      {'approve_status' in item && <span>{item.approve_status}</span>}
      {'excluded' in item && item.excluded && <span>已按规则剔除</span>}
    </div>
    {(item.bill_name || item.project_name || item.payee) && <p className="notice-match-facts">
      {item.bill_name && <span>{item.bill_name}</span>}
      {item.project_name && <span>{item.project_name}</span>}
      {item.payee && <span>{item.payee}</span>}
    </p>}
    {'rule_kind' in item && <p>命中{item.rule_label}规则 · {item.matched_values.join('、')}</p>}
    {'changes' in item && <>
      <dl className="notice-fetch-field-changes">
        {item.changes.map(change => <div key={change.field}>
          <dt>{change.label}</dt>
          <dd>{changeValue(change, change.before)} <span aria-label="变为">→</span> {changeValue(change, change.after)}</dd>
        </div>)}
      </dl>
      {item.alerts.map(alert => <p className="notice notice-fetch-merge-alert" key={alert.field}>
        <strong>越界提醒</strong> {alert.message}
      </p>)}
    </>}
  </div>;
}

function changeValue(change: { kind: 'amount' | 'text'; field: string }, value: string | null) {
  if (!value) return '（空）';
  if (change.kind === 'amount') return money(value);
  if (change.field === 'bill_type') {
    if (value === 'mechanical') return '付款通知书';
    if (value === 'material') return '其他支出';
  }
  return value;
}
