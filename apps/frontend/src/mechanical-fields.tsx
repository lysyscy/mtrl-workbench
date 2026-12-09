import { useId, useState } from 'react';
import type { ReactNode } from 'react';
import DatePicker from 'antd/es/date-picker';
import zhCN from 'antd/es/date-picker/locale/zh_CN';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import { mechanicalMoney } from './mechanical-api';
import { gapClass, signedMoney } from './mechanical-work-model';

export function Amount({value, gap = false}: {value: string | null; gap?: boolean}) {
  const text = gap ? signedMoney(value) : mechanicalMoney(value);
  return <span className={gap ? 'recon-money ' + gapClass(value) : 'recon-money'}>{text}</span>;
}

export const validMonth = (value: string) => /^(?!0000)\d{4}-(0[1-9]|1[0-2])$/.test(value);
export const signedAmountError = '请输入非零金额，最多两位小数（支持千分位逗号）';

export function useReconValidation<Field extends string>(errors: Record<Field, string | undefined>) {
  const prefix = useId();
  const [touched, setTouched] = useState<Set<Field>>(() => new Set());
  const [submitted, setSubmitted] = useState(false);
  const id = (name: string) => `${prefix}-${name}`;
  function field(name: Field) {
    const error = submitted || touched.has(name) ? errors[name] : undefined;
    const status: 'error' | '' = error ? 'error' : '';
    return {
      error,
      input: {
        id: id(name),
        status,
        'aria-invalid': error ? true : undefined,
        'aria-describedby': error ? `${id(name)}-error` : undefined,
        onBlur: () => setTouched(previous => previous.has(name) ? previous : new Set([...previous, name])),
      },
    };
  }
  function validate() {
    setSubmitted(true);
    const first = Object.entries(errors).find(([, error]) => Boolean(error))?.[0];
    if (first === undefined) return true;
    requestAnimationFrame(() => document.getElementById(id(first))?.focus());
    return false;
  }
  function reset() { setSubmitted(false); setTouched(new Set()); }
  return { field, validate, reset };
}

type FieldFeedback = ReturnType<ReturnType<typeof useReconValidation>['field']>;

export function RequiredMark() {
  return <span className="recon-required" aria-hidden="true">*</span>;
}

export function ReconField({ label, field, required, hint, action, children, className = '' }: {
  label: string; field: FieldFeedback; required?: boolean; hint?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return <div className={`recon-field ${className}`}>
    <div className="recon-field-head"><label htmlFor={field.input.id}>{label}{required && <RequiredMark/>}</label>
      {hint && <small className="recon-field-hint">{hint}</small>}
    </div>
    {action ? <div className="recon-field-control">{children}{action}</div> : children}
    {field.error && <span id={field.input['aria-describedby']} className="recon-field-error">{field.error}</span>}
  </div>;
}

export function MonthPicker({ label, value, onChange, ...props }: {
  label: string; value: string; onChange: (month: string) => void; id?: string; disabled?: boolean; onBlur?: () => void;
  'aria-invalid'?: boolean | undefined; 'aria-describedby'?: string | undefined; 'aria-required'?: boolean; status?: 'error' | '';
}) {
  return <DatePicker {...props} aria-label={label} picker="month" format="YYYY-MM" placeholder="YYYY-MM" locale={zhCN}
    value={value ? dayjs(value).locale('zh-cn') : null} allowClear onChange={month => onChange(month?.format('YYYY-MM') ?? '')}
    getPopupContainer={trigger => trigger.closest<HTMLElement>('.ant-modal-container') ?? document.body}/>;
}
