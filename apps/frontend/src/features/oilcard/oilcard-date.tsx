import Input from 'antd/es/input';
import DatePicker from 'antd/es/date-picker';
import dayjs from 'dayjs';
import { useId } from 'react';
import { readModeEditorKey } from '@/shared/grid/read-mode-cell';

export function OilDateText({ label, caption, value, disabled, change, save, autoFocus, openCalendar = false, onCalendarOpenChange }: {
  label: string; caption?: string; value: string; disabled: boolean; change: (value: string, commit: boolean) => void; save?: () => void;
  autoFocus?: boolean; openCalendar?: boolean; onCalendarOpenChange?: (open: boolean) => void;
}) {
  const inputId = useId();
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value) && dayjs(value).isValid() && dayjs(value).format('YYYY-MM-DD') === value ? dayjs(value) : null;
  const editor = <div className="oilcard-date-text"><Input id={inputId} aria-label={label} value={value} disabled={disabled} placeholder="日期、文字或留空" autoFocus={autoFocus && !openCalendar}
    onChange={e => change(e.target.value, false)} onBlur={save} onKeyDown={event => {
      if (readModeEditorKey(event.key, { active: false, isComposing: event.nativeEvent.isComposing, keyCode: event.keyCode }) !== 'commit') return;
      event.preventDefault();
      event.currentTarget.blur();
    }} />
    <DatePicker aria-label={`选择${label}`} title="选择日期" value={date} inputReadOnly allowClear={false} disabled={disabled} format={() => ''} placeholder="" className="oilcard-calendar"
      autoFocus={openCalendar} defaultOpen={openCalendar}
      classNames={{ popup: { root: 'ag-custom-component-popup oilcard-cell-popup' } }} {...(onCalendarOpenChange ? { onOpenChange: onCalendarOpenChange } : {})}
      onChange={next => { if (next) change(next.format('YYYY-MM-DD'), true); }} /></div>;
  return caption ? <div className="oilcard-date-field"><label htmlFor={inputId}>{caption}</label>{editor}</div> : editor;
}
