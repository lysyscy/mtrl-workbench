export class ApiError extends Error {
  status: number;
  code: string;
  detail?: unknown;
  constructor(message: string, status = 0, code = '', detail?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

let requestIdentity = '';
let identityRequests = new AbortController();
export function setRequestIdentity(identity: string) {
  if (identity === requestIdentity) return;
  identityRequests.abort(); identityRequests = new AbortController(); requestIdentity = identity;
}

type IdentityCheck = { done: Promise<void>; error: string };
let identityCheck: IdentityCheck | null = null;
export function beginIdentityVerification() {
  let release!: () => void;
  const check: IdentityCheck = { done: new Promise<void>(resolve => { release = resolve; }), error: '' };
  identityCheck = check;
  return (error = '') => {
    check.error = error;
    if (identityCheck === check && !error) identityCheck = null;
    release();
  };
}

async function requestResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const signal = init.signal ? AbortSignal.any([init.signal, identityRequests.signal]) : identityRequests.signal;
  if (!(path === '/api/m15/users' && (!init.method || init.method === 'GET'))) {
    while (identityCheck) {
      const check = identityCheck;
      await new Promise<void>((resolve, reject) => {
        const abort = () => { signal.removeEventListener('abort', abort); reject(new DOMException('Aborted', 'AbortError')); };
        signal.addEventListener('abort', abort, {once: true});
        void check.done.then(() => { signal.removeEventListener('abort', abort); resolve(); });
        if (signal.aborted) abort();
      });
      if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
      if (identityCheck && identityCheck !== check) continue;
      if (check.error) throw new ApiError(check.error, 403, 'identity_unverified');
    }
  }
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  let response: Response;
  try {
    const headers = new Headers(init.headers);
    if (!headers.has('Accept')) headers.set('Accept', 'application/json');
    response = await fetch(path, { ...init, signal, credentials: 'same-origin', headers });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError('连接失败，请检查网络后重试。');
  }
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
  if (response.status === 401) {
    window.dispatchEvent(new Event('session-lost'));
    throw new ApiError('登录已失效，请重新登录后重试。', 401);
  }
  if (response.status === 403) throw new ApiError('当前无法访问，请联系管理员核对权限或访问范围。', 403);
  return response;
}

async function jsonResult(response: Response): Promise<unknown> {
  let data: unknown;
  try { data = await response.json(); }
  catch { throw new ApiError('读取结果不完整，请重试；仍失败请联系维护人员。', response.status, 'invalid_response'); }
  if (!response.ok || (record(data) && data.ok === false)) {
    const message = record(data) && typeof data.message === 'string' ? data.message : '读取失败，请重试；仍失败请联系维护人员。';
    const error = record(data) ? data : {};
    const detail = typeof error.kick_token === 'string'
      ? {...(record(error.detail) ? error.detail : {}), kick_token: error.kick_token}
      : error.detail;
    throw new ApiError(message, response.status, typeof error.code === 'string' ? error.code : '', detail);
  }
  return data;
}

export async function requestJson(path: string, init: RequestInit = {}): Promise<unknown> {
  const lifetime = identityRequests.signal;
  const result = await jsonResult(await requestResponse(path, init));
  if (lifetime.aborted) throw new DOMException('Aborted', 'AbortError');
  return result;
}

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function requestFile(path: string, signal?: AbortSignal, init: RequestInit = {}): Promise<{ blob: Blob; filename: string }> {
  const response = await requestResponse(path, { ...init, ...(signal ? { signal } : {}) });
  if (!response.ok || response.headers.get('content-type')?.includes('json')) {
    await jsonResult(response);
    throw new ApiError('导出未生成文件，请核对范围后重试。');
  }
  const encoded = response.headers.get('X-Export-Filename') ??
    response.headers.get('Content-Disposition')?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (!encoded) throw new ApiError('导出文件名不完整，请联系维护人员。');
  let filename: string;
  try { filename = decodeURIComponent(encoded); }
  catch { throw new ApiError('导出文件名不完整，请联系维护人员。'); }
  if (!filename || /[\\/:]/.test(filename)) throw new ApiError('导出文件名不完整，请联系维护人员。');
  return { blob: await response.blob(), filename };
}

export function decodeBase64(text: string) {
  const binary = atob(text);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export interface Identity { id: number; account: string; name: string; role: 'admin' | 'user'; ui_scale_css: string; theme?: string; ui_scale?: string }
export function readIdentity(value: unknown): Identity | null {
  if (record(value) && value.me === null) return null;
  const me = record(value) ? value.me : undefined;
  if (!record(me) || !Number.isInteger(me.id) || typeof me.id !== 'number' || typeof me.account !== 'string' || !me.account || typeof me.name !== 'string' || (me.role !== 'admin' && me.role !== 'user') || typeof me.ui_scale_css !== 'string' || !/^1(?:\.\d+)?$/.test(me.ui_scale_css)) {
    throw new ApiError('账号信息不完整，请重新登录；仍失败请联系维护人员。');
  }
  return { id: me.id, account: me.account, name: me.name, role: me.role, ui_scale_css: me.ui_scale_css, theme: typeof me.theme === 'string' ? me.theme : '', ui_scale: typeof me.ui_scale === 'string' ? me.ui_scale : '' };
}

export interface Project { id: number; name_full: string; warehouse_name: string | null; disp: string; project_type: 'normal' | 'shell' | 'small'; status: 'active' | 'archived'; ord: number; phid: string; alias_warehouses?: string[] }
export function projectLabel(project: Project): string { return project.disp.trim() || '未设置展示名'; }
export function readProjects(value: unknown): Project[] {
  if (!Array.isArray(value)) throw new ApiError('项目列表不完整，请重试；仍失败请联系维护人员。');
  return value.map((row: unknown) => {
    if (!record(row) || typeof row.id !== 'number' || !Number.isInteger(row.id) || typeof row.name_full !== 'string' || (row.warehouse_name !== null && typeof row.warehouse_name !== 'string') || typeof row.disp !== 'string' || !['normal','shell','small'].includes(String(row.project_type)) || !['active','archived'].includes(String(row.status)) || typeof row.ord !== 'number' || typeof row.phid !== 'string') throw new ApiError('项目列表不完整，请重试；仍失败请联系维护人员。');
    if (row.alias_warehouses !== undefined && (!Array.isArray(row.alias_warehouses) || !row.alias_warehouses.every(x => typeof x === 'string'))) throw new ApiError('项目列表不完整，请重试；仍失败请联系维护人员。');
    return {
      id: row.id, name_full: row.name_full, warehouse_name: row.warehouse_name, disp: row.disp,
      project_type: row.project_type as Project['project_type'], status: row.status as Project['status'],
      ord: row.ord, phid: row.phid,
      ...(row.alias_warehouses !== undefined ? { alias_warehouses: row.alias_warehouses as string[] } : {}),
    };
  });
}

const amountPattern = /^(-?)(\d+)(?:\.(\d{1,2}))?$/;
export function assertAmountText(value: unknown): asserts value is string {
  if (typeof value !== 'string' || !amountPattern.test(value)) throw new ApiError('金额读取不完整，请重试。');
}
function amountParts(value: string) {
  const match = amountPattern.exec(value);
  if (!match) throw new ApiError('金额读取不完整，请重试。');
  return match;
}
export function cents(value: string): bigint {
  const [, sign, whole, fraction = ''] = amountParts(value);
  return BigInt(`${sign}${whole}${fraction.padEnd(2, '0')}`);
}
export function decimal(value: bigint): string { const n = value < 0n ? -value : value; return `${value < 0n ? '-' : ''}${n / 100n}.${String(n % 100n).padStart(2, '0')}`; }
export function money(value: string): string {
  const [, sign, digits, fraction = ''] = amountParts(value);
  const whole = digits!.replace(/^0+(?=\d)/, ''), part = fraction.padEnd(2, '0');
  const firstGroup = whole.length % 3 || 3;
  const grouped = whole.length <= 3 ? whole : whole.slice(0, firstGroup) + whole.slice(firstGroup).replace(/\d{3}/g, ',$&');
  const prefix = sign === '-' && (whole !== '0' || part !== '00') ? '-' : '';
  return `${prefix}${grouped}.${part}`;
}
export const body = (value: unknown) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) });
export function searchKey(value: string): string { return value.toLocaleLowerCase().replace(/[,，\s]/g, ''); }
export function receipt(value: unknown): string { if (!record(value) || typeof value.message !== 'string') throw new ApiError('操作回执不完整，请重新读取列表核对。'); return value.message.replace(/<[^>]*>/g, '').replace(/\*\*/g, ''); }

export function confirmWrite(confirmed: boolean, message: string) {
  if (!confirmed) throw new ApiError(message, 0, 'invalid_response');
}
export const uncertainWrite = (error: unknown) => !(error instanceof ApiError) || !error.status || error.status >= 500 || error.code === 'invalid_response';
