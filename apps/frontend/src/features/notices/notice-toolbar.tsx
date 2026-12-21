import type { Dispatch, SetStateAction } from 'react';
import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Select from 'antd/es/select';
import type { UseQueryResult } from '@tanstack/react-query';
import type { Project } from '@/shared/api/api';
import { ProjectPicker } from '@/shared/ui/ledger-controls';
import { TimePicker } from '@/shared/ui/time-picker';
import type { useGridSearch } from '@/shared/grid/grid-search';
import { categories, live } from './notices-api';
import type { NoticeRow } from './notices-api';
import type { Draft } from './notice-maintenance';
import { defaultNoticeFilters } from './notice-types';
import type { NoticeFilters, PickedNotices, PrintState } from './notice-types';

export function NoticeToolbar({
  picked,
  selectedAmounts,
  hidden,
  hiddenHint,
  clearSelection,
  actionsUnavailable,
  print,
  draft,
  startPrint,
  blocked,
  active,
  printOwner,
  recoverPrint,
  unavailable,
  setPrinterOpen,
  batchUnavailable,
  selectedPayCount,
  batchReason,
  openPayment,
  payError,
  action,
  setFetchOpen,
  shown,
  setAutoIds,
  begin,
  exporting,
  exportExcel,
  statisticsVisible,
  setShowStatistics,
  filters,
  setFilters,
  projects,
  searchInput,
  setSearch,
  setPasteScope,
  setPasteOpen,
  exportError,
}: {
  picked: PickedNotices;
  selectedAmounts: { approved: string; due: string };
  hidden: number;
  hiddenHint: string;
  clearSelection: () => void;
  actionsUnavailable: boolean;
  print: PrintState | null;
  draft: Draft | null;
  startPrint: (mode: 'print' | 'pdf') => void;
  blocked: boolean;
  active: boolean;
  printOwner: string;
  recoverPrint: () => Promise<void>;
  unavailable: boolean;
  setPrinterOpen: (open: boolean) => void;
  batchUnavailable: boolean;
  selectedPayCount: number;
  batchReason: string;
  openPayment: () => void;
  payError: string;
  action: (path: string, payload: unknown, clear?: boolean) => Promise<boolean>;
  setFetchOpen: (open: boolean) => void;
  shown: NoticeRow[];
  setAutoIds: (ids: number[]) => void;
  begin: (row?: NoticeRow) => void;
  exporting: boolean;
  exportExcel: () => Promise<void>;
  statisticsVisible: boolean;
  setShowStatistics: Dispatch<SetStateAction<boolean>>;
  filters: NoticeFilters;
  setFilters: Dispatch<SetStateAction<NoticeFilters>>;
  projects: UseQueryResult<Project[]>;
  searchInput: ReturnType<typeof useGridSearch>['input'];
  setSearch: (value: string) => void;
  setPasteScope: (ids: number[] | null) => void;
  setPasteOpen: (open: boolean) => void;
  exportError: string;
}) {
  return <>
    <div className="notice-selection wb-toolbar" data-page-chrome role="status">
      <span>已勾选 <b>{picked.size}</b> 行</span>
      <span>审批金额 <b>{selectedAmounts.approved}</b> 元</span>
      <span>本次应付 <b>{selectedAmounts.due}</b> 元</span>
      {hidden > 0 && <><span className="notice-tag rule">当前列表外 {hidden} 条</span><span>{hiddenHint}</span></>}
      {picked.size > 0 && <Button htmlType="button" onClick={clearSelection}>清空勾选</Button>}
      <div className="notice-selection-actions wb-toolbar-actions">
        <Button htmlType="button" disabled={unavailable} onClick={() => setPrinterOpen(true)}>打印机设置</Button>
        <Button htmlType="button" disabled={blocked || !active || Boolean(print) || !printOwner || Boolean(draft)} onClick={() => void recoverPrint()}>查看打印批次</Button>
        <Button htmlType="button" disabled={actionsUnavailable || Boolean(print) || !picked.size || Boolean(draft)} onClick={() => startPrint('pdf')}>导出 PDF</Button>
        <Button htmlType="button" disabled={actionsUnavailable || Boolean(print) || !picked.size || Boolean(draft)} onClick={() => startPrint('print')}>批量打印</Button>
        <Button htmlType="button" type="primary" className="notice-pay-action" disabled={batchUnavailable || !selectedPayCount || Boolean(draft)} title={batchReason} onClick={openPayment}>付款{selectedPayCount ? `（${selectedPayCount} 条）` : ''}</Button>
      </div>
    </div>
    {payError && <p className="notice" role="alert">{payError}</p>}
    <div className="notice-tools wb-toolbar" data-page-chrome>
      <div className="notice-batch" role="group" aria-label="已勾选通知书的批量处理">
        <div className="notice-batch-group" role="group" aria-label="批量改分类">
          <span>批量改分类</span>
          {Object.entries(categories).map(([key, label]) => <Button htmlType="button" key={key} disabled={batchUnavailable} title={batchReason} onClick={() => { if (!hidden) void action('/api/m03/actions/category', { ids: [...picked.keys()], category: key }); }}>{label}</Button>)}
        </div>
        <div className="notice-batch-group" role="group" aria-label="剔除与恢复">
          <Button htmlType="button" danger disabled={batchUnavailable} title={batchReason || undefined} onClick={() => { if (!hidden) void action('/api/m03/actions/exclude', { ids: [...picked.keys()] }, true); }}>批量剔除</Button>
          <Button htmlType="button" disabled={batchUnavailable} title={batchReason || undefined} onClick={() => { if (!hidden) void action('/api/m03/actions/restore', { ids: [...picked.keys()] }, true); }}>恢复剔除</Button>
        </div>
      </div>
      <div className="notice-toolbar wb-toolbar-actions">
        <Button htmlType="button" type="text" className="notice-statistics-toggle" role="switch" aria-checked={statisticsVisible}
          disabled={Boolean(draft)} onClick={() => setShowStatistics(visible => !visible)}>显示统计列</Button>
        <Button htmlType="button" disabled={unavailable} onClick={() => setFetchOpen(true)}>抓取 i8</Button>
        <Button htmlType="button" loading={exporting} disabled={actionsUnavailable || !shown.length} onClick={() => void exportExcel()}>导出 Excel</Button>
        <Button htmlType="button" disabled={actionsUnavailable || !shown.some(r => live(r) && r.category === 'jc' && !r.has_link)} onClick={() => setAutoIds(shown.filter(r => live(r) && r.category === 'jc' && !r.has_link).map(r => r.notice_id))}>批量关联集采合同</Button>
        <Button htmlType="button" disabled={unavailable || Boolean(draft)} onClick={() => begin()}>手动新增</Button>
      </div>
    </div>
    <div className="notice-filters wb-toolbar" data-page-chrome>
      <div className="time-picker-field"><span>单据时间</span><TimePicker singleEntry label="单据时间" value={filters.period} modes={['月', '跨月', '年', '全部']} onChange={period => setFilters(f => ({ ...f, period }))} /></div>
      <div className="notice-project"><span>项目</span><ProjectPicker projects={projects.data ?? []} selected={filters.projects} pick={projectIds => setFilters(f => ({ ...f, projects: projectIds }))} multiple emptyLabel="全部项目" label="项目筛选" disabled={projects.isPending || projects.isError} /></div>
      <label>分类<Select aria-label="通知书分类" disabled={false} value={filters.category} onChange={value => setFilters(f => ({ ...f, category: value, link: '' }))} options={[{ value: '', label: '全部' }, ...Object.entries(categories).map(([value, label]) => ({ value, label })), { value: 'exclude', label: '剔除' }]} /></label>
      <label>合同关联（集采）<Select aria-label="合同关联" disabled={!['', 'jc'].includes(filters.category)} value={filters.link} onChange={value => setFilters(f => ({ ...f, link: value }))} options={[{ value: '', label: '全部' }, { value: 'no', label: '未关联' }, { value: 'yes', label: '已关联' }]} /></label>
      <label>审批状态<Select aria-label="审批状态" disabled={filters.category === 'exclude'} value={filters.approval} onChange={value => setFilters(f => ({ ...f, approval: value }))} options={[{ value: '', label: '全部' }, ...['已批', '未批'].map(value => ({ value, label: value }))]} /></label>
      <label>付款状态<Select aria-label="付款状态" disabled={filters.category === 'exclude'} value={filters.paid} onChange={value => setFilters(f => ({ ...f, paid: value }))} options={[{ value: '', label: '全部' }, ...['已付清', '未付清'].map(value => ({ value, label: value }))]} /></label>
      {filters.pending && <span className="notice-pending-chip">只看{filters.pending === 'ownership' ? '待指定归属' : '撤单有牵涉'}<Button htmlType="button" aria-label="清除待办筛选" onClick={() => setFilters(f => ({ ...f, pending: '' }))}>×</Button></span>}
      <div className="notice-filter-search">
        <label className="notice-search-field">搜索<Input aria-label="通知书搜索" type="search" allowClear placeholder="搜索各列内容" {...searchInput} /></label>
        <div className="notice-filter-buttons">
          <Button htmlType="button" onClick={() => { setFilters(defaultNoticeFilters()); setSearch(''); setPasteScope(null); }}>重置</Button>
          <Button htmlType="button" disabled={unavailable || Boolean(draft)} onClick={() => setPasteOpen(true)}>粘贴单据号勾选</Button>
        </div>
      </div>
    </div>
    {exportError && <p className="notice notice-export-error" role="alert">Excel 导出失败。{exportError}</p>}
  </>;
}
