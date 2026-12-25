import Button from 'antd/es/button';
import Input from 'antd/es/input';
import Radio from 'antd/es/radio';
import Select from 'antd/es/select';
import { useId, useState } from 'react';
import type { ReactNode } from 'react';
import { BusinessModal } from '@/shared/ui/business-modal';
import { DialogContents } from '@/shared/ui/dialog-close';
import type { DialogCloseState } from '@/shared/ui/dialog-close';
import { archiveLabel, archiveRef, cardKindLabel, cardStatusLabel, lastActiveAccountCard, lifecycleGuard } from './oilcard-archive-model';
import type { ArchiveDirectory, ArchiveRef } from './oilcard-archive-model';
import { cardChangeImpact, cardSnapshotImpact, normalizeCardNumber, planArchiveTask, projectSnapshotImpact, taskTitle } from './oilcard-archive-tasks';
import type { ArchiveCardMode, ArchiveField, ArchiveMutation, ArchiveTask, ArchiveTaskDraft } from './oilcard-archive-tasks';

function Change({ before, after }: { before: string; after: string }) {
  return <div className="oilcard-impact-change"><s>{before}</s><span aria-label="改为">→</span><strong>{after}</strong></div>;
}

export function OilArchiveForm({ task, draft, directory, update, closing, disabled, error, conflict, reload, submit, jump }: {
  task: ArchiveTask; draft: ArchiveTaskDraft; directory: ArchiveDirectory; update: (patch: Partial<ArchiveTaskDraft>) => void;
  closing: DialogCloseState; disabled: boolean; error: string; conflict: boolean; reload: () => Promise<void>;
  submit: (mutation: ArchiveMutation) => void; jump: (ref: ArchiveRef) => void;
}) {
  const titleId = useId();
  const fieldId = useId();
  const [touched, setTouched] = useState<Partial<Record<ArchiveField, boolean>>>({});
  const [submitted, setSubmitted] = useState(false);
  const [reloading, setReloading] = useState(false);
  const title = taskTitle(task);
  const plan = planArchiveTask(task, draft, directory);
  const stale = conflict || plan.kind === 'conflict';
  const readOnly = closing.busy || disabled || stale || reloading;
  const wholeCard = task.kind === 'archive-account' ? lastActiveAccountCard(task.row, directory) : null;
  const isCardLifecycle = task.kind === 'archive-card' || task.kind === 'reclaim-card' || task.kind === 'enable-card';
  const chosenCard = directory.card(draft.related);
  const chosenParent = directory.card(chosenCard?.parent_card_id ?? null);
  const blockers = isCardLifecycle
    ? lifecycleGuard(task.row, directory, task.kind === 'archive-card' ? 'archived' : task.kind === 'reclaim-card' ? 'reclaimed' : 'active')
    : [chosenParent, chosenCard].filter(item => item?.status === 'archived');
  const dispatchNote = chosenCard?.status === 'reclaimed' && ' 保存后该副卡将自动从「机关回收」转为「在用」，并记录发往项目。';
  const cardText = (id: number | null, empty: string) => {
    if (id === null) return empty;
    const card = directory.card(id);
    const suffix = card?.status === 'reclaimed' ? '（机关回收）' : card?.status === 'archived' ? '（已归档）' : '';
    const holder = card?.kind === 'primary' && card.holder ? `（持卡人：${card.holder}）` : '';
    return card ? `${archiveLabel(card)}${holder}${suffix}` : `卡片 #${id}`;
  };
  const accountCard = (id: number | null) => cardText(id, '未绑卡');
  const parentCard = (id: number | null) => cardText(id, '未挂主卡');
  const projectText = (id: number | null) => id === null ? '请选择项目' :
    directory.projectName(id) + (directory.projects.get(id)?.status === 'archived' ? '（项目已归档）' : '');
  async function reloadArchives() {
    setReloading(true);
    try { await reload(); } finally { setReloading(false); }
  }

  function relatedPicker(primary = false) {
    const choices = primary ? directory.primaryChoices : directory.secondaryChoices;
    const name = primary ? '所属主卡' : '关联副卡';
    const label = primary ? parentCard : accountCard;
    const emptyLabel = task.kind === 'create-account' ? '暂不绑卡' : task.kind === 'create-card' ? '暂不挂主卡' : label(null);
    const options = [{ value: 0, label: emptyLabel, disabled: false },
      ...choices.map(card => ({ value: card.id, label: label(card.id), disabled: false }))];
    if (draft.related !== null && !choices.some(card => card.id === draft.related)) options.push({ value: draft.related, label: label(draft.related), disabled: true });
    return <label>{name}<Select aria-label={name} value={draft.related ?? 0} disabled={readOnly} options={options}
      showSearch={{ optionFilterProp: 'label' }} onChange={value => update({ related: value || null })} /></label>;
  }
  function fieldIssue(field: ArchiveField) {
    return plan.kind === 'fields' && (touched[field] || submitted) ? plan.errors[field] : undefined;
  }
  function fieldProps(field: ArchiveField) {
    const invalid = Boolean(fieldIssue(field));
    return { id: `${fieldId}-${field}`,
      ...(invalid && { status: 'error' as const, 'aria-invalid': true, 'aria-describedby': `${fieldId}-${field}-error` }),
      onBlur: () => setTouched(previous => ({ ...previous, [field]: true })) };
  }
  function fieldError(field: ArchiveField) {
    const message = fieldIssue(field);
    return message && <span className="oilcard-field-error" id={`${fieldId}-${field}-error`}>{message}</span>;
  }
  const projectPicker = <label>归属项目<Select {...fieldProps('project')} aria-label="归属项目" value={draft.project ?? undefined} placeholder="请选择项目"
    disabled={readOnly} showSearch={{ optionFilterProp: 'label' }} options={directory.projectChoices.map(project => ({ value: project.id, label: projectText(project.id) }))}
    onChange={value => update({ project: value ?? null })} />{fieldError('project')}</label>;
  const note = <label>备注<Input.TextArea rows={2} value={draft.remark} disabled={readOnly} onChange={event => update({ remark: event.target.value })} /></label>;
  const nameInput = <label>账户名称<Input {...fieldProps('name')} aria-label="账户名称" maxLength={255} value={draft.text} disabled={readOnly}
    onChange={event => update({ text: event.target.value })} />{fieldError('name')}</label>;
  const holderInput = <label>持卡人<Input aria-label="持卡人" maxLength={64} placeholder="如：史、张三、公司名下"
    value={draft.holder} disabled={readOnly} onChange={event => update({ holder: event.target.value })} /></label>;
  const numberInput = <><label>完整卡号<Input {...fieldProps('number')} aria-label="完整卡号" value={draft.text} disabled={readOnly || draft.numberPending}
    placeholder="输入或粘贴完整卡号" onChange={event => update({ text: normalizeCardNumber(event.target.value).slice(0, 128) })} />
    {fieldError('number')}</label>
    {(task.kind === 'create-card' || (task.kind === 'correct' && task.row.card_no)) &&
      <Button size="small" type={draft.numberPending ? 'primary' : 'default'} aria-pressed={draft.numberPending} disabled={readOnly}
        onClick={() => update({ numberPending: !draft.numberPending })}>{task.kind === 'create-card' ? '先建卡、卡号待补' : '标为卡号待补'}</Button>}</>;
  let fields: ReactNode = null, impact: ReactNode;
  switch (task.kind) {
    case 'create-card':
      fields = <>{numberInput}{task.cardKind === 'primary' ? holderInput : relatedPicker(true)}{note}</>;
      impact = <>新建在用{task.cardKind === 'primary' ? '主卡' : '副卡'}。{draft.numberPending && '卡号会列入「待补卡号」。'}{task.cardKind === 'secondary' && <>所属主卡为 {parentCard(draft.related)}。</>}</>;
      break;
    case 'create-account':
      fields = <>{nameInput}{projectPicker}{relatedPicker()}{note}</>;
      impact = <>新建在用账户，并记录初始项目与副卡关联。{draft.related === null && '账户会列入「未绑卡账户」。'}{dispatchNote}</>;
      break;
    case 'replace':
      fields = relatedPicker();
      impact = <><Change before={accountCard(task.row.card_id)} after={accountCard(draft.related)} />{cardSnapshotImpact}
        {task.row.card_id !== null && draft.related !== null && draft.related !== task.row.card_id ? ' 本次写入换卡记录。' : ' 初次绑卡和解绑记为关联变更。'}{dispatchNote}</>;
      break;
    case 'assign':
      fields = projectPicker;
      impact = <><Change before={projectText(task.row.project_id)} after={projectText(draft.project)} />{projectSnapshotImpact} 本次写入关联变更记录。</>;
      break;
    case 'rename':
      fields = nameInput;
      impact = <><Change before={task.row.name} after={draft.text.trim() || '请输入账户名称'} />账务继续关联同一账户，并显示更正后的账户名称。</>;
      break;
    case 'card-holder':
      fields = holderInput;
      impact = <><Change before={task.row.holder || '未填写'} after={draft.holder.trim() || '未填写'} />
        仅更新主卡持卡人，下挂副卡与核对视图同步显示，各笔账务与备注保留。</>;
      break;
    case 'card-remark':
    case 'account-remark':
      fields = note;
      impact = task.kind === 'card-remark' ? '仅更新本卡备注，各笔账务备注保留。' : '仅更新账户备注，各笔账务备注保留。';
      break;
    case 'correct':
      fields = numberInput;
      impact = <><Change before={archiveLabel(task.row)} after={draft.numberPending ? '卡号待补' : draft.text || '请输入完整卡号'} />{cardChangeImpact}</>;
      break;
    case 'reparent':
      fields = relatedPicker(true);
      impact = <><Change before={parentCard(task.row.parent_card_id)} after={parentCard(draft.related)} />
        该副卡下有 {directory.boundAccounts(task.row.id).length} 个用卡账户。该副卡的历史账务在核对汇总与总台账中
        {draft.related === null ? '转入未关联主卡分组。' : '随新主卡调整分组。'}</>;
      break;
    case 'archive-account':
      fields = wholeCard && <div className="oilcard-choice">
        <p>这是副卡 {archiveLabel(wholeCard)} 最后一个在用账户。</p>
        <Radio.Group aria-label="归档范围" value={draft.archiveCardMode} disabled={readOnly}
          onChange={event => update({ archiveCardMode: event.target.value as ArchiveCardMode })}>
          <Radio value="none" aria-label="仅归档账户" aria-describedby={`${fieldId}-account-only`}>仅归档账户
            <span id={`${fieldId}-account-only`}>副卡保留在用，待处理区会提示尚未回收。</span>
          </Radio>
          <Radio value="reclaim" aria-label="归档账户并标记副卡机关回收" aria-describedby={`${fieldId}-reclaim-card`}>归档账户并标记副卡机关回收
            <span id={`${fieldId}-reclaim-card`}>副卡转为机关回收保管，可随时再发给其他项目。</span>
          </Radio>
          <Radio value="archive" aria-label="一并归档账户和副卡" aria-describedby={`${fieldId}-archive-both`}>一并归档账户和副卡
            <span id={`${fieldId}-archive-both`}>副卡同时停用归档，重新启用后可继续使用。</span>
          </Radio>
        </Radio.Group>
      </div>;
      impact = <><Change before="在用" after="已归档" />
        {draft.archiveCardMode === 'reclaim' && wholeCard && <>同时将副卡 {archiveLabel(wholeCard)} 标记为机关回收。</>}
        {draft.archiveCardMode === 'archive' && wholeCard && <>同时归档副卡 {archiveLabel(wholeCard)}。</>}
        已有账务和归属快照继续纳入历史核对与总台账。</>;
      break;
    case 'enable-account':
      fields = relatedPicker();
      impact = <><Change before="已归档" after="在用" />{draft.related !== task.row.card_id && <Change before={accountCard(task.row.card_id)} after={accountCard(draft.related)} />}{cardSnapshotImpact}{dispatchNote}</>;
      break;
    case 'reclaim-card':
      impact = <><Change before={cardStatusLabel(task.row.status)} after="机关回收" />副卡收回机关保管并记录回收轨迹，可随时重新发往其他项目。</>;
      break;
    case 'archive-card':
      impact = <><Change before={cardStatusLabel(task.row.status)} after="已归档" />已有关联与账务保留。此卡退出在用卡片候选。</>;
      break;
    case 'enable-card':
      impact = <><Change before={cardStatusLabel(task.row.status)} after="在用" />{cardKindLabel(task.row)}恢复为可用档案。下级档案状态各自保留。</>;
      break;
    case 'delete':
      impact = <>删除「{archiveLabel(task.row)}」档案。有关联或账务的档案由系统保留，可用归档停止使用。</>;
      break;
  }
  const impactTone = task.kind === 'delete' ? ' danger' :
    task.kind === 'reparent' || task.kind === 'archive-card' || task.kind === 'reclaim-card' || task.kind === 'archive-account' ? ' warning' : '';
  const contents = <div className="oilcard-task-fields">
    {(stale || plan.kind === 'blocked' || error) && <div className="oilcard-task-warning" role="alert">
      <p>{stale ? '档案已变化，请重新载入并核对最新档案。' : plan.kind === 'blocked' ? plan.message : error}</p>
      {stale ? <Button size="small" loading={reloading} disabled={closing.busy} onClick={() => void reloadArchives()}>重新载入最新档案</Button> : plan.kind === 'blocked' && blockers.length > 0 &&
        <div className="oilcard-blocker-links">{blockers.map(row => {
          if (!row) return null;
          const ref = archiveRef(row);
          return <Button key={`${ref.kind}-${ref.id}`} type="link" disabled={closing.busy} onClick={() => jump(ref)}>
            {row.status === 'archived' ? '处理' : '查看'} {archiveLabel(row)}
          </Button>;
        })}</div>}
      {stale && error && <p>{error}</p>}
    </div>}
    {'row' in task && <p className="oilcard-task-target">{archiveLabel(task.row)}</p>}
    {fields}
    <div className={`oilcard-impact${impactTone}`}><h3>影响预览</h3>{impact}</div>
  </div>;
  const footer = <div className="dialog-actions">
    <Button disabled={closing.busy || reloading} onClick={closing.requestClose}>取消</Button>
    <Button type="primary" danger={task.kind === 'delete'} loading={closing.busy} disabled={readOnly || plan.kind === 'blocked' || plan.kind === 'unchanged'}
      onClick={() => {
        if (plan.kind === 'ready') submit(plan.mutation);
        if (plan.kind === 'fields') {
          setSubmitted(true);
          const first = Object.keys(plan.errors)[0];
          requestAnimationFrame(() => document.getElementById(`${fieldId}-${first}`)?.focus());
        }
      }}>{task.kind === 'delete' ? '确认删除' :
        task.kind === 'reclaim-card' ? '确认回收' :
        task.kind === 'archive-card' || task.kind === 'archive-account' ? '确认归档' :
        task.kind === 'enable-card' || task.kind === 'enable-account' ? '确认启用' : '确认保存'}</Button>
  </div>;
  return <BusinessModal open titleId={titleId} className="oilcard-invoice-dialog oilcard-command-dialog" requestClose={closing.requestClose} layout="scroll-body">
    <DialogContents title={title} titleId={titleId} closing={closing} footer={footer}>{contents}</DialogContents>
  </BusinessModal>;
}
