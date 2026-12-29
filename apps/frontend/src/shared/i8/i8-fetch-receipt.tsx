import Button from 'antd/es/button';
import { useQuery } from '@tanstack/react-query';
import { record, requestJson } from '@/shared/api/api';
import { readFetchReceipt } from './i8-api';
import type { FetchReceipt, ReceiptSource } from './i8-api';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogContents, useDialogClose } from '@/shared/ui/dialog-close';
import { I8ReceiptSummary, receiptCount } from './i8-receipt-summary';
import { ReadFailure } from '@/shared/ui/read-region';

const titles: Record<ReceiptSource, string> = {
  notices: '付款通知书', settlement: '收发结存', inventory: '库存单据',
};

const text = (value: unknown) => typeof value === 'string' ? value : '';

export function I8FetchReceiptContents({ data, historical = false }: { data: FetchReceipt; historical?: boolean }) {
  const notice = data.source === 'notices';
  const count = (key: string) => receiptCount(data.summary[key]);
  const unsettled = count('unsettled');
  const unsettledLabel = notice ? '待指定归属' : '待指认仓库';
  const unit = notice ? '条' : '行';
  const counts = notice ? [
    { label: '新增', value: count('created') },
    { label: '实际变更', value: count('updated') },
  ] : [
    { label: '新增', value: count('inserted'), unit },
    { label: '刷新已有', value: count('updated'), unit },
    { label: '删除旧源行', value: count('deleted'), unit },
    data.source === 'settlement'
      ? { label: '保留手工行', value: count('kept_manual'), unit }
      : { label: '保留有调整的源行', value: count('kept_with_adjustment'), unit, attention: true },
  ];
  return <>
    <I8ReceiptSummary {...data} groups={[
      { counts: [{ label: notice ? '抓取单据' : '读取明细', value: count('total'), unit }] },
      notice ? { counts: [{ label: '写入', value: count('written') }], breakdown: counts } : { counts },
      { counts: [
        { label: unsettledLabel, value: unsettled, unit: notice ? '条' : '个', attention: true },
        ...(notice ? [
          { label: '标记剔除', value: count('excluded') },
          { label: 'i8 已消失', value: count('missing_in_i8'), attention: true },
        ] : []),
      ], breakdown: notice ? [] : [
        { label: '自动扶正', value: count('promote') || null, unit: '个' },
        { label: '自动建档', value: count('create') || null, unit: '个' },
      ] },
    ]} />
    {data.error && <p className="notice" role="alert">{data.error}</p>}
    {data.warning && <p className="notice" role="alert">{data.warning.replaceAll('**', '')}</p>}
    {data.note && <p className="muted">{data.note.replaceAll('**', '')}</p>}
    {historical && data.status !== 'failed' && data.status !== 'empty' && count('written') === null && counts.every(item => item.value === null) &&
      <p className="muted">该批次未记录写入统计。</p>}
    {data.source === 'inventory' && data.keptAdjustmentItems && data.keptAdjustmentItems.length > 0 && <section className="i8-receipt-section" aria-label="i8 已消失的有调整源行">
      <h3>i8 已消失的有调整源行（{count('kept_with_adjustment') ?? data.keptAdjustmentItems.length} 行）</h3>
      <p className="notice" role="alert">以下已打调整单的记录在本次 i8 导出中已消失（可能已在 i8 作废），当前仍保留并继续计入汇总，请尽快在库存单据页核对。</p>
      <ul className="i8-receipt-list">{data.keptAdjustmentItems.map((row, index) => <li key={index}>
        <div className="i8-receipt-row-heading">
          <strong>{text(row.doc_no) || '单号未记录'}{text(row.seq) ? ` #${text(row.seq)}` : ''}</strong>
          {text(row.warehouse_name) && <span>{text(row.warehouse_name)}</span>}
        </div>
        {text(row.material) && <p>{text(row.material)}</p>}
        <p>原额 {text(row.amount) || '—'} → 调整额 {text(row.adj_amount) || '—'}</p>
      </li>)}</ul>
    </section>}
    {data.source === 'notices' && data.missingInI8Items && data.missingInI8Items.length > 0 && <section className="i8-receipt-section" aria-label="i8 已消失的通知书">
      <h3>i8 已消失的通知书（{count('missing_in_i8') ?? data.missingInI8Items.length} 条）</h3>
      <p className="notice" role="alert">以下付款通知书在本次抓取范围内已从 i8 消失（可能已在 i8 删除或改期），本地记录及下游关联已保留未删除，请尽快在付款通知书页核对。</p>
      <ul className="i8-receipt-list">{data.missingInI8Items.map((row, index) => <li key={index}>
        <div className="i8-receipt-row-heading">
          <strong>{text(row.bill_no) || '单号未记录'}</strong>
          {text(row.doc_date) && <span>{text(row.doc_date)}</span>}
        </div>
        {text(row.project_name) && <p>{text(row.project_name)}</p>}
        {(text(row.bill_name) || text(row.payee)) && <p>{[text(row.bill_name), text(row.payee)].filter(Boolean).join(' · ')}</p>}
        {text(row.amount_approved) && <p>审批金额 {text(row.amount_approved)}</p>}
      </li>)}</ul>
    </section>}
    {data.items && data.items.length > 0 && <section className="i8-receipt-section" aria-label={unsettledLabel}>
      <h3>{unsettledLabel}{unsettled !== null && unsettled > data.items.length ? `（已记录 ${data.items.length} 项）` : ''}</h3>
      {!historical && notice && <p>这些单据本次未写入。处理项目归属后重新抓取。</p>}
      <ul className="i8-receipt-list">{data.items.map((row, index) => <li key={index}>
        <div className="i8-receipt-row-heading">
          <strong>{text(row[notice ? 'bill_no' : 'warehouse_name']) || '编号或名称未记录'}</strong>
          {text(row.reason) && <span>{text(row.reason)}</span>}
        </div>
        <p>{text(row[notice ? 'project_name' : 'full_name']) || text(row.owner_full_name)}</p>
        {text(row.doc_name) && <p>{text(row.doc_name)}</p>}
      </li>)}</ul>
    </section>}
    {historical && data.status !== 'failed' && (data.items === null || (unsettled ?? 0) > 0 && !data.items.length) &&
      <p className="muted">该批次未记录待处理明细。</p>}
  </>;
}

export function I8FetchReceiptDialog({ source, runId, active, close }: {
  source: ReceiptSource; runId: number; active: boolean; close: () => void;
}) {
  const query = useQuery({
    queryKey: ['i8-fetch-receipt', source, runId], enabled: active,
    queryFn: async ({ signal }) => {
      const value = await requestJson(`/api/m02/fetch/records/${runId}/receipt`, { signal });
      if (record(value) && value.receipt === null) return null;
      return readFetchReceipt(record(value) ? value.receipt : null, source);
    },
  });
  const closing = useDialogClose({ busy: false, dirty: false, close });
  return <BusinessModal open={active} layout="scroll-body" className="rules-dialog jc-receipt-dialog" titleId="i8-receipt-title" requestClose={closing.requestClose}>
    <DialogContents title={`${titles[source]}抓取明细`} titleId="i8-receipt-title" closing={closing}
      footer={<div className="dialog-actions"><Button onClick={closing.requestClose}>关闭</Button></div>}>
      {query.isFetching && <p role="status">正在读取抓取结果…</p>}
      {query.isError && <ReadFailure read={query} />}
      {query.data && <I8FetchReceiptContents data={query.data} historical />}
      {query.data === null && <p className="state">该批次未记录抓取明细。</p>}
    </DialogContents>
  </BusinessModal>;
}
