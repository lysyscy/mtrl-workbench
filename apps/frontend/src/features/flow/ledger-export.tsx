import { requestFile } from '@/shared/api/api';
import { ProjectExport, reportMonth, type ExportScopeProps } from '@/shared/ui/ledger-controls';
import { exportSupplierDebt } from './ledger-api';

export function LedgerExport(props: ExportScopeProps & { kind: 'ledger' | 'debt' | 'supplier' }) {
  const { kind } = props;
  if (kind === 'supplier') {
    return <ProjectExport {...props} title="按供应商导出"
      description="按项目及供应商汇总集采、辅材和机械欠款。"
      defaultProjects={props.projects.map(item => item.id)}
      summary={count => `已选 ${count} 个项目，按以下顺序导出。`}
      success="供应商欠款已导出。"
      exportFile={(chosen, signal) => exportSupplierDebt(chosen.map(item => item.id), signal)} />;
  }
  const month = reportMonth();
  return <ProjectExport {...props} triggerType={kind === 'ledger' ? 'primary' : 'default'} title={kind === 'ledger' ? '逐月台账导出' : '总欠款汇总导出'}
    description={kind === 'ledger' ? `报告月 ${month}，每项目3表，多项目ZIP` : '实时汇总，一项目一行，无欠款数据的项目不出行'}
    summary={count => kind === 'ledger' ? count === 1 ? '将生成1个工作簿。' : `选了${count}个项目，将生成一个zip。` : `已选 ${count} 个项目，按以下顺序导出。`}
    success={kind === 'ledger' ? '台账已导出。' : '总欠款已导出。'}
    exportFile={(chosen, signal) => {
      const params = new URLSearchParams({ projects: chosen.map(item => item.warehouse_name!).join(',') });
      if (kind === 'ledger') params.set('ym', month);
      return requestFile(`/api/m05/${kind === 'ledger' ? 'ledger' : 'debt'}/export?${params}`, signal);
    }} />;
}
