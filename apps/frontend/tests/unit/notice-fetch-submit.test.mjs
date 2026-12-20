/**
 * 「确认抓取」这条按钮真的会发请求（`TAIL-476` P0 的行为检查）。
 *
 * 为什么要有这个文件：单纯的源码正则检查（"这行写的是 `/^\d{4}-/`"）抓不到真正的故障 ——
 * 曾经的就是这样：正则被写成 `/^\\d{4}-/`，**按钮看着可点、点了什么也不发**，
 * 而"源码里有个像模像样的正则"这条检查照样通过。这里改成**真的跑一遍提交**：
 *   渲染 `NoticeFetch` 及其共用确认按钮，点击按钮并检查
 *   `fetch` 中的 `POST /api/m03/notices/fetch-jobs` 参数。
 *
 * 运行环境没有 DOM，所以这里用 `registerHooks` 把 `react`/`jsx-runtime` 之外的东西
 * 换成最小的替身：组件照常按 JSX 调用、hook 照常按顺序取格子，**业务代码一行不改**。
 * 这不是浏览器验证（真机安装/真实 i8 仍未验），只钉"点了会不会发、发的对不对"。
 *
 * 运行：`node --import=tsx --test tests/unit/notice-fetch-submit.test.mjs`
 */

import test, { beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

/** 每次渲染重置的 hook 格子。`noticeMonth` 用来固定抓取范围。 */
const cells = { list: [], index: 0, month: '2026-11' };

const stub = (source) => ({ url: `data:text/javascript,${encodeURIComponent(source)}`, shortCircuit: true });

registerHooks({
  resolve(specifier, context, nextResolve) {
    const local = specifier.startsWith('./') || specifier.startsWith('@/') ? './' + specifier.split('/').pop() : specifier;
    if (specifier === 'react/jsx-runtime') {
      return stub("export const Fragment = 'fragment'; export const jsx = (type, props) => ({ type, props }); export const jsxs = (type, props) => ({ type, props });");
    }
    if (specifier === 'react') {
      return stub(`
        export const Fragment = 'fragment';
        export function createContext() { return {}; }
        export function useContext() { return globalThis.__relaySession; }
        const cell = () => { const at = globalThis.__relayCells.index++; return globalThis.__relayCells.list[at] ??= { value: undefined, set: false }; };
        export function useState(initial) {
          const slot = cell();
          if (!slot.set) { slot.set = true; slot.value = typeof initial === 'function' ? initial() : initial; }
          const index = globalThis.__relayCells.index - 1;
          if (index === 0 && globalThis.__relayCells.month !== null) slot.value = globalThis.__relayCells.month;
          return [slot.value, next => { slot.value = typeof next === 'function' ? next(slot.value) : next; }];
        }
        export function useRef(initial) { const slot = cell(); if (!slot.set) { slot.set = true; slot.value = { current: initial }; } return slot.value; }
        export function useEffect(effect, deps) {
          const slot = cell();
          if (slot.deps && deps.every((dep, index) => Object.is(dep, slot.deps[index]))) return;
          slot.cleanup?.();
          slot.deps = deps;
          slot.cleanup = effect();
        }
        export function useMemo(factory, deps) {
          const slot = cell();
          if (!slot.deps || !deps.every((dep, index) => Object.is(dep, slot.deps[index]))) {
            slot.deps = deps;
            slot.value = factory();
          }
          return slot.value;
        }
        export function useId() { return 'fixture-id'; }
        export const useLayoutEffect = useEffect;
        export function useCallback(fn) { return fn; }
      `);
    }
    if (specifier === '@tanstack/react-query') {
      return stub(`
        export function useQuery() { return globalThis.__relayQuery; }
        export function useQueryClient() { return { invalidateQueries() {} }; }
      `);
    }
    if (local === './notice-fetch-jobs') {
      return stub("export function useNoticeFetchJobs() { return globalThis.__noticeJobs; }");
    }
    if (local === './notice-match-list') {
      return stub("export const MatchItems = 'match-list'; export const ReadyMatchItem = 'ready-match'; export const ReviewMatchItem = 'review-match';");
    }
    if (local === './business-modal') {
      return stub("export const BusinessModalTitle = {}; export function BusinessModal(p) { return { type: 'wrapper', props: p }; }");
    }
    if (specifier === 'motion/react') return stub('export const useIsPresent = () => true;');
    if (local === './history' || local === './history-guard') {
      return stub('export function useHistoryGuard() {}');
    }
    if (local === './read-region') {
      return stub('export function ReadFailure() {}');
    }
    if (local === './time-picker') {
      return stub("export const TimePicker = 'time-picker'; export const BusinessDate = 'business-date'; export const timeLabel = value => value;");
    }
    if (local === './workspace-motion') return stub("export const DialogPresence = 'presence';");
    if (local === './business-grid') return stub("export const ReadGrid = 'grid'; export const BusinessGrid = 'grid';");
    if (local === './bounded-grid') return stub("export const BoundedGrid = 'grid';");
    if (local === './ownership') return stub(
      "export const OwnershipDialog = 'ownership'; export const OwnershipProjectLink = 'project-link';" +
      "export function useContractOwnershipPending() {return {read: globalThis.__contractPending ?? {}, omit() {}};}",
    );
    if (specifier === 'react-router') return stub("export const Link = 'link';");
    if (local === './grid') return stub("export const numberColumnWidth = () => ({}); export const textWidth = numberColumnWidth;");
    if (local === './grid-text') return stub("export const EllipsisText = 'ellipsis'; export const completeColumnWidth = () => ({});");
    if (local === './mechanical-details') return stub("export const MechanicalDialog = 'mechanical-dialog';");
    if (specifier === 'antd') return stub("export const App = { useApp: () => ({ message: { success() {} } }) }; export const Button = 'button'; export const Checkbox = 'checkbox'; export const Input = { TextArea: 'textarea' }; export const Select = 'select'; export const Segmented = 'segmented'; export const Popconfirm = 'popconfirm';");
    if (specifier.startsWith('antd/es/')) {
      return stub('export default function Stub(p) { return { type: "antd", props: p }; }');
    }
    return nextResolve(specifier, context);
  },
});

const { NoticeFetch } = await import('../../src/features/notices/notice-fetch.tsx');
const { AutoLinkDialog } = await import('../../src/features/notices/notice-auto-link.tsx');
const { I8ReportFetch } = await import('../../src/shared/i8/i8-report-fetch.tsx');
const { ContractFetch } = await import('../../src/features/contracts/contract-tools.tsx');
const { MechanicalWork } = await import('../../src/features/mechanical/mechanical-work.tsx');
const { I8Review } = await import('../../src/features/mechanical/mechanical-i8-review.tsx');
const { useI8KickConfirmation } = await import('../../src/shared/i8/i8-kick-confirmation.tsx');
const { ApiError } = await import('../../src/shared/api/api.ts');
const { I8FetchActions, I8FetchStatus, useI8FetchAction } = await import('../../src/shared/i8/i8-fetch.tsx');
const { readReportFetchResult } = await import('../../src/shared/i8/i8-report-fetch-api.ts');

class MemoryStorage {
  #m = new Map();
  getItem(key) { return this.#m.has(key) ? this.#m.get(key) : null; }
  setItem(key, value) { this.#m.set(String(key), String(value)); }
  removeItem(key) { this.#m.delete(key); }
  clear() { this.#m.clear(); }
  get length() { return this.#m.size; }
  key(index) { return [...this.#m.keys()][index] ?? null; }
}

const me = { id: 1, account: 'tester001', name: '测试员' };
const jobSnapshot = month => ({
  id: 7, account: me.account, year_month: month, status: 'running', stage: 'fetching_notices',
  stage_label: '正在抓取付款通知书…', result: null, error_message: '', created_at: '2026-11-26T10:00:00',
  updated_at: '2026-11-26T10:00:00', completed_at: null, acknowledged_at: null,
});
const config = { ready: true, account: 'tester001', i8_user: 'tester001', message: '' };

function action(refresh = async () => {}) {
  cells.index = 0;
  cells.month = null;
  return useI8FetchAction({source: 'settlement', me, paused: false, refresh});
}
const fetchRequest = {path: '/api/m07/fetch', payload: {month: '2026-10', confirm: true}, parse: value => readReportFetchResult('settlement', '2026-10', value)};
const reportResponse = {ok: true, ym: '2026-10', rows: 4, stats: {inserted: 2, updated: 2, deleted: 1, kept_manual: 3}};
const response = value => ({ok: true, status: 200, json: async () => value});

let restored;
beforeEach(() => {
  restored = { fetch: globalThis.fetch, sessionStorage: globalThis.sessionStorage };
  globalThis.sessionStorage = new MemoryStorage();
  globalThis.__relayCells = cells;
  globalThis.__relayQuery = { isFetching: false, isError: false, error: null, data: config, refetch: async () => {} };
  globalThis.__noticeJobs = { currentId: undefined, accepted: [], closed: 0,
    accept(job) { this.accepted.push(job); }, recover: async () => null };
  globalThis.__relaySession = { mode: 'http', connected: false, state: null, busy: false, notice: '', extensionReady: true };
  cells.list = [];
  cells.index = 0;
  cells.month = '2026-11';
});
afterEach(() => {
  globalThis.fetch = restored.fetch;
  globalThis.sessionStorage = restored.sessionStorage;
  delete globalThis.__relayCells;
  delete globalThis.__relayQuery;
  delete globalThis.__relaySession;
  delete globalThis.__contractPending;
  delete globalThis.__noticeJobs;
});

test('共用抓取动作防双击，收发结存走专属端点并可靠重读', async () => {
  let finish, calls = 0, reads = 0;
  globalThis.fetch = async () => {calls += 1; return new Promise(resolve => {finish = () => resolve(response(reportResponse));});};
  const controller = action(async () => {reads += 1;});
  const first = controller.run(fetchRequest);
  const second = controller.run(fetchRequest);
  await Promise.resolve();
  assert.equal(calls, 1);
  finish();
  assert.equal(await second, undefined);
  assert.equal((await first).summary.kept_manual, 3);
  assert.equal(reads, 1);
  assert.equal(action().pending, false);
});

test('回执月份不符保留未知标记，关闭再开不能重复发起', async () => {
  let calls = 0;
  globalThis.fetch = async () => {calls += 1; return response({...reportResponse, ym: '2026-09'});};
  await action().run(fetchRequest);
  assert.equal(action().pending, true);
  cells.list = [];
  const reopened = action();
  assert.equal(reopened.pending, true);
  await reopened.run(fetchRequest);
  assert.equal(calls, 1);
  reopened.acknowledge();
  assert.equal(action().pending, false);
});

test('抓取已确认但重读失败保留回执，重读台账只发本地读请求', async () => {
  let calls = 0, reads = 0;
  globalThis.fetch = async () => {calls += 1; return response(reportResponse);};
  const refresh = async () => {if (++reads === 1) throw new Error('read failed');};
  const value = await action(refresh).run(fetchRequest);
  assert.equal(value.summary.total, 4);
  const controller = action(refresh);
  assert.equal(controller.pending, false);
  assert.equal(controller.error, '');
  assert.equal(controller.refreshError, 'read failed');
  await controller.reread();
  assert.equal(action().refreshError, '');
  assert.equal(reads, 2);
  assert.equal(calls, 1);
});

test('后端明确空结果沿requestJson显示原原因，不误报成功或未知', async () => {
  globalThis.fetch = async () => response({ok: false, empty: true, ym: '2026-10', message: '没有明细，未改动本地数据'});
  assert.equal(await action().run(fetchRequest), undefined);
  assert.equal(action().pending, false);
  assert.match(action().error, /未改动本地数据/);
});

test('按月回执区分库存调整保留和收发结存手工保留', () => {
  assert.equal(readReportFetchResult('settlement', '2026-10', reportResponse).summary.kept_manual, 3);
  assert.throws(() => readReportFetchResult('inventory', '2026-10', reportResponse));
  assert.equal(readReportFetchResult('inventory', '2026-10', {...reportResponse, stats: {...reportResponse.stats, kept_with_adjustment: 2}}).summary.kept_with_adjustment, 2);
});

/** 走一遍元素树，把所有命中条件的节点收起来。 */
function walk(node, hit, found = []) {
  if (node === null || node === undefined || typeof node === 'boolean') return found;
  if (Array.isArray(node)) { for (const child of node) walk(child, hit, found); return found; }
  if (typeof node === 'object') {
    if (node.type !== undefined) {
      if (hit(node)) found.push(node);
      walk(node.props?.children, hit, found);
      walk(node.props?.footer, hit, found);
    }
  }
  return found;
}

/** 渲染一次（不含 ReactDOM）并返回元素树；每次渲染都从头取 hook 格子。 */
function render({ mode = 'http', connected = false, owner = 'tester001', waitForBrowser = async () => connected } = {}) {
  cells.index = 0;
  globalThis.__relaySession = { mode, connected, state: null, busy: false, notice: '',
    actionKey: JSON.stringify([owner, mode]), extensionReady: true, waitForBrowser };
  return NoticeFetch({ me, blocked: false, close() { globalThis.__noticeJobs.closed++; } });
}

function confirmButton(tree) {
  const [actions] = walk(tree, node => node.type === I8FetchActions);
  assert.ok(actions, '必须渲染出共用抓取操作');
  const [button] = walk(I8FetchActions(actions.props), node => node.props?.children === '确认抓取');
  assert.ok(button, '必须存在确认抓取按钮');
  return button;
}

/** 点击共用确认按钮，再等请求和回执处理完成。 */
async function submit(tree) {
  confirmButton(tree).props.onClick();
  for (let i = 0; i < 40; i += 1) await new Promise(resolve => setTimeout(resolve, 5));
}

function recorder() {
  const calls = [];
  globalThis.fetch = async (path, init = {}) => {
    calls.push({ path, method: init.method ?? 'GET', body: init.body ? JSON.parse(init.body) : null, headers: init.headers ?? {} });
    return {
      status: 200,
      ok: true,
      headers: { get: () => 'application/json' },
      json: async () => jobSnapshot('2026-11'),
    };
  };
  return calls;
}

test('月份是正常值、直连方式：点「确认抓取」会真的发出 POST /api/m03/notices/fetch-jobs', async () => {
  const calls = recorder();
  const tree = render({ mode: 'http' });
  const submitButton = confirmButton(tree);
  assert.equal(submitButton.props.disabled, false, '月份合法时按钮不能是禁用状态');
  await submit(tree);
  assert.equal(calls.length, 1, '点一次必须只发一次请求');
  assert.equal(calls[0].path, '/api/m03/notices/fetch-jobs');
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].body.year_month, '2026-11', '发出去的月份必须就是界面上那个月');
  assert.equal(calls[0].body.session_mode, 'http');
  assert.equal('allow_kick' in calls[0].body, false);
  assert.equal('kick_token' in calls[0].body, false);
  assert.equal(calls[0].body.expected_account, 'tester001');
  assert.equal(globalThis.__noticeJobs.accepted[0].id, 7);
  assert.equal(globalThis.__noticeJobs.closed, 1);
});

test('选浏览器方式且已连接：同一按钮改走浏览器通道，且不带强踢授权', async () => {
  const calls = recorder();
  const tree = render({ mode: 'browser', connected: true });
  await submit(tree);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, '/api/m03/notices/fetch-jobs');
  assert.equal(calls[0].body.session_mode, 'browser');
  assert.ok(calls[0].body.device_id, '浏览器方式必须带本页连接标识');
  assert.equal('allow_kick' in calls[0].body, false, '浏览器方式不得请求强踢');
});

test('浏览器连接就绪前零提交，就绪后只发送确认过的月份一次', async () => {
  const calls = recorder();
  const ready = Promise.withResolvers();
  let waits = 0;
  const options = {mode: 'browser', waitForBrowser: () => {waits += 1; return ready.promise;}};
  const tree = render(options);
  const submitButton = confirmButton(tree);
  assert.equal(submitButton.props.disabled, false);
  submitButton.props.onClick();
  submitButton.props.onClick();
  assert.equal(waits, 1);
  assert.equal(actionsOf(render(options)).action.waiting, true);
  assert.equal(calls.length, 0);
  ready.resolve(true);
  await settle();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.session_mode, 'browser');
  assert.equal(calls[0].body.year_month, '2026-11');
});

for (const invalidation of ['cancel', 'close', 'scope', 'mode', 'owner']) {
  test(`${invalidation} 解除连接等待，迟到的就绪事件不能提交`, async () => {
    const calls = recorder();
    const ready = Promise.withResolvers();
    let signal;
    const options = {mode: 'browser', waitForBrowser: value => {signal = value; return ready.promise;}};
    confirmButton(render(options)).props.onClick();
    const waiting = render(options);
    if (invalidation === 'cancel') kickButton(waiting, '取消等待').props.onClick();
    if (invalidation === 'close') waiting.props.requestClose();
    if (invalidation === 'scope') {cells.month = '2026-10'; render(options);}
    if (invalidation === 'mode') render({mode: 'http'});
    if (invalidation === 'owner') render({...options, owner: 'another'});
    assert.equal(signal.aborted, true);
    ready.resolve(true);
    await settle();
    assert.equal(calls.length, 0);
  });
}

test('已发出的通知书请求失联，重开及连接就绪后仍只允许核对原结果', async () => {
  let posts = 0;
  globalThis.fetch = async () => {posts += 1; throw new TypeError('network interrupted');};
  confirmButton(render({mode: 'browser', connected: true})).props.onClick();
  await settle();
  assert.equal(posts, 1);
  assert.equal(actionsOf(render({mode: 'browser'})).action.pending, true);
  cells.list = [];
  const reopened = render({mode: 'browser', connected: true});
  assert.equal(actionsOf(reopened).action.pending, true);
  assert.equal(kickButton(reopened, '确认抓取'), undefined);
  await settle();
  assert.equal(posts, 1);
});

test('抓取受理回包丢失时读回原任务并关闭窗口', async () => {
  let posts = 0;
  globalThis.fetch = async () => { posts++; throw new TypeError('lost reply'); };
  confirmButton(render()).props.onClick();
  await settle();
  globalThis.__noticeJobs.recover = async () => jobSnapshot('2026-11');
  const [read] = walk(render(), node => node.props.children === '读取抓取任务');
  read.props.onClick();
  await settle();
  assert.equal(posts, 1);
  assert.equal(globalThis.__noticeJobs.accepted[0].id, 7);
  assert.equal(globalThis.__noticeJobs.closed, 1);
});

test('月份不合法时不发请求（原来的正则回归守卫）', async () => {
  const calls = recorder();
  cells.month = '2026-11-05';
  const tree = render({ mode: 'http' });
  assert.equal(confirmButton(tree).props.disabled, true);
  await submit(tree);
  assert.equal(calls.length, 0, '不是 YYYY-MM 的月份必须当场停，不能发出去猜');
});

function conflictRecorder({ repeat = false, topLevel = false } = {}) {
  const calls = [];
  globalThis.fetch = async (path, init) => {
    calls.push({path, body: JSON.parse(init.body)});
    if (path === '/api/m02/session/kick-cancel') return response({ok: true});
    if (calls.length === 1 || repeat) {
      const message = '该 i8 账号已有在线会话。请确认是否让现有会话下线并继续本次操作。';
      const token = {kick_token: 'one-time-confirmation'};
      return {ok: false, status: 409, json: async () => ({
        code: 'i8_online_conflict', message, ...(topLevel ? token : {detail: token}),
      })};
    }
    return response(jobSnapshot(calls.at(-1).body.year_month));
  };
  return calls;
}

const settle = () => new Promise(resolve => setImmediate(resolve));

const contract = {contract_id: 30, contract_no: 'C30', supplier_name: '供应商',
  material: '钢材', selectable: true, evidence: ['合同号唯一'], payable_codes: ['P3'],
  invoice_side: 'supplier', invoice_match: false, invoice_ids: []};
const linkCandidate = {notice_id: 3, code: 'N3', title: '钢材款', project_name: '项目甲',
  expected_amount: '15.00', expected_jc_supplier: '', expected_warehouse_key: '仓库甲',
  bucket: 'auto_ready', rule_code: 'explicit_contract', reason: '合同号唯一', target: contract,
  candidates: [], payable_codes: []};
const unmatched = {...linkCandidate, notice_id: 2, code: 'N2', bucket: 'needs_review',
  target: null, candidates: [contract], reason: '没有唯一合同'};
const otherCandidate = {...linkCandidate, notice_id: 1, code: 'N1'};
const linkedRow = {notice_id: 3, code: 'N3', contract_id: 30, contract_no: 'C30', reason: '已关联'};
const changed = {notice_id: 1, code: 'N1', contract_id: null, contract_no: '', reason: '金额已变化，请重新预览'};
const textOf = node => [node.props.children].flat(Infinity).join('');
function button(tree, label) {
  return walk(tree, node => textOf(node) === label)[0];
}

async function confirmAutoLink(write, refresh = async () => {}) {
  const announcements = [];
  globalThis.fetch = async (url, init) => {
    const payload = JSON.parse(init.body);
    if (url === '/api/m11/auto-link-preview') {
      assert.deepEqual(payload, {notice_ids: [3, 2, 1]});
      return response({ok: true, rows: [linkCandidate, unmatched, otherCandidate]});
    }
    assert.equal(url, '/api/m11/auto-link');
    assert.deepEqual(Object.keys(payload), ['selections']);
    assert.deepEqual(payload.selections.map(row => row.notice_id), [3, 1]);
    assert.ok(payload.selections.every(row => row.expected_amount === '15.00' && row.expected_warehouse_key === '仓库甲'));
    return write();
  };
  function renderDialog() {
    cells.month = null;
    cells.index = 0;
    return AutoLinkDialog({ids: [3, 2, 1], blocked: false, refresh, close() {},
      announce(message, needsAttention = false) { announcements.push({message, needsAttention}); }});
  }
  for (const label of ['确认读取并预览', '关联这 2 条']) {
    const target = button(renderDialog(), label);
    assert.ok(target && !target.props.disabled, label);
    target.props.onClick();
    await settle();
  }
  return {dialog: renderDialog(), announcements};
}

test('批量确认后保留需核对行并显示本地并发变化的跳过原因', async () => {
  let reads = 0;
  const {dialog, announcements} = await confirmAutoLink(
    () => response({ok: true, linked: 1, rows: [changed, linkedRow]}),
    async () => { reads++; },
  );
  assert.equal(reads, 1);
  assert.deepEqual(announcements, [{message: '已关联 1 条，跳过 1 条。', needsAttention: false}]);
  const lists = walk(dialog, node => node.type === 'match-list').map(node => node.props.items);
  assert.deepEqual(lists, [[unmatched], [linkedRow], [changed]]);
  assert.ok(walk(dialog, node => node.type === 'p' && textOf(node) === '可直接关联 0 条').length);
});

test('批量关联列表重读失败仍显示已知回执并提示核对', async () => {
  const {dialog, announcements} = await confirmAutoLink(
    () => response({ok: true, linked: 1, rows: [changed, linkedRow]}),
    async () => { throw new Error('列表读取失败'); },
  );
  assert.ok(walk(dialog, node => node.props.role === 'alert' && /已关联 1 条.*列表读取失败/.test(textOf(node))).length);
  assert.deepEqual(announcements.map(a => a.needsAttention), [true]);
  assert.equal(button(dialog, '确认已选 0 条').props.disabled, true);
});

test('批量关联缺少已提交行的回执时保留核对提示，锁住重复确认', async () => {
  const {dialog, announcements} = await confirmAutoLink(() => response({ok: true, linked: 1, rows: [linkedRow]}));
  assert.deepEqual(announcements.map(a => a.needsAttention), [true]);
  assert.ok(walk(dialog, node => node.props.role === 'alert').length);
  assert.equal(button(dialog, '关联这 2 条').props.disabled, true);
});

test('批量关联确认时断网提示核对，明确拒绝时显示后端原因', async t => {
  const denied = {ok: false, status: 409, json: async () => ({message: '单据已撤销'})};
  for (const [label, write, needsReread, reason] of [
    ['断网', () => { throw new Error('offline'); }, true, '连接失败'],
    ['明确拒绝', () => denied, false, '单据已撤销'],
  ]) {
    await t.test(label, async () => {
      const {dialog, announcements} = await confirmAutoLink(write);
      assert.ok(walk(dialog, node => node.props.role === 'alert' && textOf(node).includes(reason)).length);
      assert.equal(announcements.some(a => a.needsAttention), needsReread);
      assert.equal(button(dialog, '关联这 2 条').props.disabled, needsReread);
    });
  }
});

test('浏览器断开时仍能预览本地候选并确认人工选择', async () => {
  const requests = [];
  globalThis.__relaySession = { mode: 'browser', actionKey: 'browser-disconnected',
    waitForBrowser() { assert.fail('未使用采购应付时无需连接 i8'); } };
  globalThis.fetch = async (path, init) => {
    requests.push([path, JSON.parse(init.body)]);
    if (path.endsWith('-preview')) return response({ok: true, rows: [unmatched]});
    return response({ok: true, linked: 1, rows: [{...linkedRow, notice_id: 2, code: 'N2'}]});
  };
  function renderDialog() {
    cells.index = 0;
    cells.month = null;
    return AutoLinkDialog({ids: [2], blocked: false, refresh: async () => {}, close() {}, announce() {}});
  }
  button(renderDialog(), '确认读取并预览').props.onClick();
  await settle();
  const draft = renderDialog();
  const list = walk(draft, node => node.type === 'match-list' && node.props.items[0]?.notice_id === 2)[0];
  list.props.render(unmatched).props.choose(30);
  button(renderDialog(), '确认已选 1 条').props.onClick();
  await settle();
  assert.deepEqual(requests, [
    ['/api/m11/auto-link-preview', {notice_ids: [2]}],
    ['/api/m11/auto-link', {selections: [{notice_id: 2, contract_id: 30, expected_amount: '15.00',
      expected_jc_supplier: '', expected_warehouse_key: '仓库甲', expected_contract_supplier: '供应商'}]}],
  ]);
});

for (const pendingChoice of [false, true]) {
  test(pendingChoice ? '手动关联前保留已有候选选择，明确弃稿后交接' : '无可选候选时隐藏批量确认并可直接手动关联', async () => {
    const manual = {...unmatched, notice_id: 4, code: 'N4', candidates: [{...contract, selectable: false}]};
    const preview = pendingChoice ? [unmatched, manual] : [manual];
    globalThis.fetch = async (path) => {
      assert.equal(path, '/api/m11/auto-link-preview');
      return response({ok: true, rows: preview});
    };
    const opened = [];
    let closed = 0;
    function renderDialog() {
      cells.index = 0;
      cells.month = null;
      return AutoLinkDialog({
        ids: preview.map(row => row.notice_id), blocked: false, refresh: async () => {}, announce() {},
        close() { closed++; }, openManualLink(id) { opened.push(id); return true; },
      });
    }
    const closing = () => walk(renderDialog(), node => Boolean(node.props.closing))[0].props.closing;
    function reviewRow(row) {
      const [list] = walk(renderDialog(), node => node.type === 'match-list'
        && node.props.items.some(item => item.notice_id === row.notice_id));
      assert.ok(list);
      return list.props.render(row).props;
    }
    button(renderDialog(), '确认读取并预览').props.onClick();
    await settle();
    if (pendingChoice) {
      reviewRow(unmatched).choose(30);
    } else {
      assert.equal(button(renderDialog(), '确认已选 0 条'), undefined);
    }
    reviewRow(manual).openManualLink();
    if (pendingChoice) {
      assert.equal(closing().confirming, true);
      assert.deepEqual(opened, []);
      closing().resume();
      assert.equal(button(renderDialog(), '确认已选 1 条').props.disabled, false);
      reviewRow(manual).openManualLink();
      closing().discard();
    }
    assert.deepEqual(opened, [4]);
    assert.equal(closed, 1);
  });
}

const actionsOf = tree => walk(tree, node => node.type === I8FetchActions)[0].props;
const kickButton = (tree, label = '让现有会话下线并继续') =>
  walk(I8FetchActions(actionsOf(tree)), node => node.props?.children === label)[0];

test('在线冲突留在窗口，确认后只提交一次并把任务交给账号工作区', async () => {
  const calls = conflictRecorder();
  confirmButton(render()).props.onClick();
  await settle();
  const prompting = render();
  assert.equal(actionsOf(prompting).action.pending, false);
  assert.equal(sessionStorage.getItem('i8-fetch-pending:notices:tester001'), null);
  assert.match(actionsOf(prompting).action.kickMessage, /在线会话/);
  assert.equal(calls.length, 1);
  const confirm = kickButton(prompting);
  confirm.props.onClick();
  confirm.props.onClick();
  await settle();
  const completed = render();
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], {path: calls[0].path, body: {...calls[0].body, kick_token: 'one-time-confirmation'}});
  assert.equal(actionsOf(completed).action.sent, true);
  assert.equal(globalThis.__noticeJobs.accepted[0].id, 7);
  assert.equal(globalThis.__noticeJobs.closed, 1);
  assert.equal(actionsOf(completed).action.kickMessage, '');
});

test('已确认请求再次冲突时显示错误，原确认不能重复提交', async () => {
  const calls = conflictRecorder({repeat: true, topLevel: true});
  confirmButton(render()).props.onClick();
  await settle();
  kickButton(render()).props.onClick();
  await settle();
  const {action} = actionsOf(render());
  assert.equal(action.kickMessage, '');
  assert.equal(action.pending, false);
  assert.match(action.error, /在线会话/);
  assert.equal(calls.filter(call => call.path === '/api/m03/notices/fetch-jobs').length, 2);
  assert.equal(calls.at(-1).path, '/api/m02/session/kick-cancel');
});

for (const invalidation of ['cancel', 'month', 'mode', 'close']) {
  test(`待确认的顶号会随 ${invalidation} 失效`, async () => {
    const calls = conflictRecorder();
    confirmButton(render()).props.onClick();
    await settle();
    const prompting = render();
    const staleConfirm = kickButton(prompting);
    if (invalidation === 'cancel') kickButton(prompting, '取消').props.onClick();
    if (invalidation === 'month') {
      const [picker] = walk(prompting, node => node.props?.label === '抓取范围');
      cells.month = '2026-10';
      picker.props.onChange(cells.month);
    }
    if (invalidation === 'mode') render({mode: 'browser', connected: true});
    if (invalidation === 'close') prompting.props.requestClose();
    assert.equal(actionsOf(render()).action.kickMessage, '');
    staleConfirm.props.onClick();
    await settle();
    assert.equal(calls.length, 2);
    assert.deepEqual(calls[1], {path: '/api/m02/session/kick-cancel', body: {kick_token: 'one-time-confirmation'}});
  });
}


test('cancelled fetch confirmation cannot submit while revocation is pending or after it fails', async () => {
  const calls = [];
  const revocation = Promise.withResolvers();
  globalThis.fetch = async (path, init) => {
    calls.push([path, JSON.parse(init.body)]);
    if (calls.length === 1) return {ok: false, status: 409, json: async () => ({
      code: 'i8_online_conflict', message: '已有在线会话', detail: {kick_token: 'fixture'},
    })};
    return revocation.promise;
  };
  confirmButton(render()).props.onClick();
  await settle();
  const prompting = render();
  const staleConfirm = kickButton(prompting);
  kickButton(prompting, '取消').props.onClick();
  assert.equal(kickButton(render()), undefined);
  staleConfirm.props.onClick();
  revocation.reject(new TypeError('network failure'));
  await settle();
  staleConfirm.props.onClick();
  const [status] = walk(render(), node => node.type === I8FetchStatus);
  assert.ok(walk(I8FetchStatus(status.props), node => node.props?.role === 'status'
    && /令牌撤回未确认/.test(node.props.children)).length);
  assert.equal(confirmButton(render()).props.disabled, false);
  assert.deepEqual(calls.map(([path]) => path), ['/api/m03/notices/fetch-jobs', '/api/m02/session/kick-cancel']);
});

test('shared confirmation clears its token before a rejected revocation completes', async () => {
  const revoked = Promise.withResolvers();
  globalThis.fetch = () => revoked.promise;
  cells.month = null;
  const renderKick = () => { cells.index = 0; return useI8KickConfirmation('scope'); };
  const first = renderKick();
  first.offer(new ApiError('已有在线会话', 409, 'i8_online_conflict', {kick_token: 'fixture'}),
    () => assert.fail('cancelled confirmation submitted'));
  const prompting = renderKick();
  const cancellation = prompting.cancel();
  assert.equal(renderKick().message, '');
  prompting.confirm();
  revoked.resolve({ok: false, status: 503, json: async () => ({message: 'unavailable'})});
  await cancellation;
  assert.match(renderKick().revocationNotice, /令牌撤回未确认/);
});

test('a late kick offer is revoked after scope change or dismissal', async () => {
  const calls = recorder();
  cells.month = null;
  function renderKick(scope) {
    cells.index = 0;
    return useI8KickConfirmation(scope);
  }
  const failure = token => new ApiError('已有在线会话', 409, 'i8_online_conflict', {kick_token: token});
  const forbidden = () => assert.fail('cancelled confirmation submitted');
  const old = renderKick('first');
  old.offer(failure('first-token'), forbidden);
  const changed = renderKick('second');
  old.offer(failure('late-token'), forbidden);
  changed.offer(failure('second-token'), forbidden);
  changed.dismiss();
  changed.confirm();
  await settle();
  assert.deepEqual(calls.map(call => call.body.kick_token), ['first-token', 'late-token', 'second-token']);
  assert.ok(calls.every(call => call.path === '/api/m02/session/kick-cancel'));
});

const fetchSurfaces = [
  ['monthly report', I8ReportFetch, {source: 'settlement', month: '2026-10', paused: false, pending: false, onPending() {}},
    '/api/m07/fetch', reportResponse, p => p.data?.summary?.total === 4 && p.data?.summary?.kept_manual === 3],
  ['contract tools', ContractFetch, {blocked: false}, '/api/m11/fetch',
    {ok: true, receipt: {id: 13, matched: 2, started_at: '2026-11-20', status: 'success',
      unsettled: [{contract_no: 'CT-3', project_name: '项目甲', kind: 'needs_keyword'}]}},
    p => p.data?.id === 13 && p.pending?.[0]?.contract === 'CT-3'],
];

test('contract rule confirmation follows the selected contract through pending-list refresh', async () => {
  const a = { contract_no: 'CT-A', project_name: '项目甲', doc_name: '合同甲', kind: 'not_archived' };
  const b = { contract_no: 'CT-B', project_name: '项目乙', doc_name: '合同乙', kind: 'not_archived' };
  const calls = [];
  globalThis.fetch = async (path, init) => {
    if (path === '/api/m11/fetch') return response({ ok: true, receipt: {
      id: 13, matched: 0, started_at: '2026-11-20', status: 'success', unsettled: [a, b],
    } });
    calls.push([path, JSON.parse(init.body)]);
    return response({ ok: true });
  };
  globalThis.__contractPending = { data: [a, b], refetch: async () => {} };
  function renderContract() {
    cells.index = 0;
    cells.month = null;
    return ContractFetch({ me, blocked: false, initialSince: '', close() {}, refresh: async () => {} });
  }
  function rowActions(contract) {
    const [{ props }] = walk(renderContract(), node => typeof node.props?.actions === 'function');
    return props.actions(props.pending.find(row => row.contract === contract));
  }
  const buttons = (number, label) => walk(rowActions(number), node => node.props?.children === label);

  actionsOf(renderContract()).onRun();
  await settle();
  buttons('CT-A', '仅剔除这份合同')[0].props.onClick();
  globalThis.__contractPending.data = [b];
  assert.equal(buttons('CT-B', '确认加入剔除规则').length, 0);
  assert.deepEqual(calls, []);

  buttons('CT-B', '仅剔除这份合同')[0].props.onClick();
  assert.equal(walk(rowActions('CT-B'), node => node.props?.children === '下次抓取时，跳过合同「CT-B」。').length, 1);
  buttons('CT-B', '确认加入剔除规则')[0].props.onClick();
  await settle();
  assert.deepEqual(calls, [['/api/m14/jc-ignore', { kind: 'contract', contract_no: 'CT-B' }]]);
});

for (const [name, component, props, path, result, hasReceipt] of fetchSurfaces) {
  function surface(close = () => {}) {
    cells.index = 0;
    cells.month = null;
    return component({...props, me, close, refresh: async () => {}});
  }

  test(name + ' keeps the received result from a confirmed kick retry', async () => {
    const calls = [];
    globalThis.fetch = async (url, init) => {
      calls.push([url, JSON.parse(init.body)]);
      return calls.length === 1
        ? {ok: false, status: 409, json: async () => ({code: 'i8_online_conflict', message: '已有在线会话', detail: {kick_token: 'fixture'}})}
        : response(result);
    };
    actionsOf(surface()).onRun();
    await settle();
    kickButton(surface()).props.onClick();
    await settle();
    assert.deepEqual(calls.map(([url]) => url), [path, path]);
    assert.deepEqual(calls[1][1], {...calls[0][1], kick_token: 'fixture'});
    assert.ok(walk(surface(), node => node.props && hasReceipt(node.props)).length);
  });

  test(name + ' closes synchronously before a ready event can submit', async () => {
    const calls = recorder();
    const ready = Promise.withResolvers();
    let signal;
    globalThis.__relaySession = {...globalThis.__relaySession, mode: 'browser', waitForBrowser(value) {
      signal = value;
      return ready.promise;
    }};
    const close = () => assert.equal(signal.aborted, true);
    actionsOf(surface(close)).onRun();
    assert.equal(actionsOf(surface(close)).action.waiting, true);
    const modal = walk(surface(close), node => typeof node.props?.requestClose === 'function')[0];
    modal.props.requestClose();
    ready.resolve(true);
    await settle();
    assert.deepEqual(calls, []);
  });
}

for (const [name, component, props, field, next] of [
  ['notice', NoticeFetch, {blocked: false}, '抓取范围', '2026-10'],
  ['report', I8ReportFetch, fetchSurfaces[0][2], '收发结存抓取月份', '2026-09'],
  ['contract', ContractFetch, {blocked: false}, '合同抓取范围', 'all'],
]) {
  for (const exit of ['modal', 'heading']) {
    const dirty = component !== NoticeFetch;
    test(name + ' cancels the browser wait on ' + exit + ' close ' + (dirty ? 'before prompting to discard' : 'without prompting to discard'), async () => {
      const calls = recorder();
      const ready = Promise.withResolvers();
      let signal;
      let closed = 0;
      globalThis.__relaySession = {...globalThis.__relaySession, mode: 'browser', waitForBrowser(value) {
        signal = value;
        return ready.promise;
      }};
      function surface() {
        cells.index = 0;
        if (component !== NoticeFetch) cells.month = null;
        return component({...props, me, close: () => { assert.equal(signal.aborted, true); closed++; }, refresh: async () => {}});
      }
      const [input] = walk(surface(), node => (node.props?.label || node.props?.['aria-label']) === field
        && typeof node.props?.onChange === 'function');
      if (component === NoticeFetch) cells.month = next;
      input.props.onChange(next);
      actionsOf(surface()).onRun();
      const waiting = surface();
      assert.equal(actionsOf(waiting).action.waiting, true);
      const [modal] = walk(waiting, node => typeof node.props?.requestClose === 'function');
      const [contents] = walk(waiting, node => node.props?.closing);
      const requestClose = exit === 'modal' ? modal.props.requestClose : contents.props.closing.requestClose;
      requestClose();
      assert.equal(signal.aborted, true);
      assert.equal(walk(surface(), node => node.props?.closing)[0].props.closing.confirming, dirty);
      assert.equal(closed, dirty ? 0 : 1);
      ready.resolve(true);
      await settle();
      assert.deepEqual(calls, []);
    });
  }
}

test('mechanical wait keeps writes unlocked and can be closed before readiness', async t => {
  t.mock.method(globalThis, 'fetch', async () => { assert.fail('a closed dialog submitted'); });
  Object.defineProperty(globalThis, 'document', {configurable: true, value: {documentElement: {}}});
  Object.defineProperty(globalThis, 'getComputedStyle', {configurable: true, value: () => ({getPropertyValue: () => '1'})});
  t.after(() => {delete globalThis.document; delete globalThis.getComputedStyle;});
  const ready = Promise.withResolvers();
  let signal, locks = 0;
  globalThis.__relaySession = {...globalThis.__relaySession, mode: 'browser', waitForBrowser(value) {
    signal = value;
    return ready.promise;
  }};
  function surface() {
    cells.index = 0;
    cells.month = null;
    return MechanicalWork({
      me, data: {projects: [], warehouses: [], history_bases: [], relations: []}, warehouses: [],
      label: String, writable: true, busy: false, paused: false,
      operate: async issue => {locks += 1; await issue();}, refresh: async () => true,
    });
  }
  const start = walk(surface(), node => node.props?.children === '抓取 i8')[0];
  assert.equal(start.props.disabled, false);
  start.props.onClick();
  const modal = walk(surface(), node => node.type === 'mechanical-dialog')[0];
  assert.equal(modal.props.busy, false);
  const contents = modal.props.children(modal.props.close);
  const actions = walk(contents, node => node.type === I8FetchActions)[0];
  assert.ok(walk(I8FetchActions(actions.props), node => node.props?.children === '取消等待').length);
  assert.equal(locks, 0);
  modal.props.close();
  assert.ok(signal.aborted);
  ready.resolve(true);
  await settle();
  assert.equal(locks, 0);
});

test('mechanical reopens its unconfirmed i8 preview across warehouse changes and only refetches on request', async () => {
  const counts = {usage:1, project:0, team:0};
  const totals = {usage:'10.00', project:'0.00', team:'0.00'};
  const diff = {added:[], changed:[], removed:[], affected_months:[], unmapped_count:0, previous_fetched_at:null};
  const relation = {delta:null, needs_clearing_review:false};
  const project = {warehouse:'甲', complete:true, changed:true, reduction:false, source_status:'available',
    totals, diff, before:{}, unmapped_bills:[], impact:{report:relation, internal:relation}};
  const fetches = [], confirmations = [];
  globalThis.fetch = async (path, options) => {
    if (path === '/api/m06/workbench/i8-confirm') {
      confirmations.push(JSON.parse(options.body));
      return response({ok:true, warehouses:['甲']});
    }
    fetches.push(path);
    return response({ok:true, preview_id:'preview-' + fetches.length, counts, missing_projects:[], unmapped_projects:[],
      projects:[project, {...project,warehouse:'乙',changed:false}, {...project,warehouse:'丙',complete:false,impact:null,source_status:'incomplete'}]});
  };
  const work = warehouses => {
    cells.index = 0;
    cells.month = null;
    return MechanicalWork({
      me, data:{projects:[], relations:[]}, warehouses, label:String, writable:true, busy:false, paused:false,
      operate:async issue => { await issue(); }, refresh:async () => true,
    });
  };
  const open = warehouses => walk(work(warehouses), node => node.props?.children === '抓取 i8')[0].props.onClick();
  const modal = warehouses => walk(work(warehouses), node => node.type === 'mechanical-dialog')[0]?.props;
  const contents = warehouses => {
    const props = modal(warehouses);
    return props.children(props.close);
  };
  const review = warehouses => walk(contents(warehouses), node => node.type === I8Review)[0].props;
  open(['甲']);
  await settle();
  assert.equal(review(['甲']).changedOnly, true);
  assert.deepEqual(review(['甲']).selected, ['甲']);
  modal(['甲']).close();
  assert.equal(modal(['乙']), undefined);
  open(['乙']);
  assert.equal(review(['乙']).preview.preview_id, 'preview-1');
  assert.deepEqual(fetches, ['/api/m06/workbench/i8-fetch']);
  review(['乙']).refetch();
  await settle();
  assert.equal(review(['乙']).preview.preview_id, 'preview-2');
  walk(contents(['乙']), node => node.props?.children === '确认所选项目')[0].props.onClick();
  await settle();
  assert.equal(confirmations[0].preview_id, 'preview-2');
  assert.deepEqual(confirmations[0].warehouses, ['甲']);
  assert.equal(modal(['乙']), undefined);
  open(['乙']);
  await settle();
  assert.equal(review(['乙']).preview.preview_id, 'preview-3');
});

test('mechanical i8 confirm button stays disabled until reduction checkbox and reason are both filled', async () => {
  const counts = {usage:1, project:0, team:0};
  const totals = {usage:'10.00', project:'0.00', team:'0.00'};
  const diff = {
    added:[], changed:[],
    removed:[{kind:'usage', id:'r1', bill:'SBSY-1', title:'设备使用记录', month:'2026-11', amount:'37000.00', approval:null}],
    affected_months:['2026-11'], unmapped_count:0, previous_fetched_at:null,
  };
  const relation = {delta:null, needs_clearing_review:false};
  const project = {warehouse:'甲', complete:true, changed:true, reduction:true, source_status:'available',
    totals, diff, before:{},
    unmapped_bills:[], impact:{report:relation, internal:relation}};
  const confirmations = [];
  globalThis.fetch = async (path, options) => {
    if (path === '/api/m06/workbench/i8-confirm') {
      confirmations.push(JSON.parse(options.body));
      return response({ok:true, warehouses:['甲']});
    }
    return response({ok:true, preview_id:'preview-red', counts, missing_projects:[], unmapped_projects:[], projects:[project]});
  };
  const work = () => {
    cells.index = 0;
    cells.month = null;
    return MechanicalWork({
      me, data:{projects:[], relations:[]}, warehouses:['甲'], label:String, writable:true, busy:false, paused:false,
      operate:async issue => { await issue(); }, refresh:async () => true,
    });
  };
  const contents = () => {
    const props = walk(work(), node => node.type === 'mechanical-dialog')[0].props;
    return props.children(props.close);
  };
  const confirmButton = () => walk(contents(), node => node.props?.children === '确认所选项目')[0];
  const reductionCheck = () => walk(contents(), node => node.type === 'checkbox' && node.props?.required)[0];
  const reductionReason = () => walk(contents(), node => node.type === 'textarea' && node.props?.required)[0];

  walk(work(), node => node.props?.children === '抓取 i8')[0].props.onClick();
  await settle();
  assert.equal(confirmButton().props.disabled, true);

  reductionCheck().props.onChange({target:{checked:true}});
  assert.equal(confirmButton().props.disabled, true);

  reductionReason().props.onChange({target:{value:'   '}});
  assert.equal(confirmButton().props.disabled, true);

  reductionReason().props.onChange({target:{value:'已核实作废单据'}});
  assert.equal(confirmButton().props.disabled, false);

  reductionCheck().props.onChange({target:{checked:false}});
  assert.equal(confirmButton().props.disabled, true);

  reductionCheck().props.onChange({target:{checked:true}});
  assert.equal(confirmButton().props.disabled, false);
  confirmButton().props.onClick();
  await settle();
  assert.deepEqual(confirmations, [{
    preview_id:'preview-red', warehouses:['甲'], allow_reduction:true, reduction_reason:'已核实作废单据',
  }]);
});

test('I8Review highlights removed and decreased-amount bills ahead of added bills', () => {
  const diff = {
    added:[{kind:'usage', id:'a1', bill:'SBSY-ADD', title:'新增记录', month:'2026-11', amount:'30000.00'}],
    changed:[{kind:'usage', id:'c1', bill:'SBSY-CHG', title:'调减记录', month:'2026-11', before_month:'2026-11', before_amount:'5000.00', after_amount:'3000.00'}],
    removed:[{kind:'usage', id:'r1', bill:'SBSY-REM', title:'减少记录', month:'2026-11', amount:'37000.00'}],
    affected_months:['2026-11'], unmapped_count:0, previous_fetched_at:null,
  };
  const relation = {delta:null, needs_clearing_review:false};
  const project = {
    warehouse:'甲', complete:true, changed:true, reduction:true, source_status:'available',
    totals:{usage:'33000.00', project:'0.00', team:'0.00'},
    before:{warehouse:'甲', totals:{usage:'42000.00', project:'0.00', team:'0.00'}},
    diff, unmapped_bills:[], impact:{report:relation, internal:relation},
  };
  const preview = {
    preview_id:'p1', counts:{usage:2, project:0, team:0},
    projects:[project], unmapped_projects:[], missing_projects:[],
  };
  const renderReview = () => {
    cells.index = 0;
    cells.month = null;
    return I8Review({
      preview, label:String, changedOnly:true, setChangedOnly() {},
      selected:['甲'], setSelected() {}, disabled:false, refetchDisabled:false, refetch() {},
    });
  };
  const expand = () => {
    const projectItem = walk(renderReview(), node => typeof node.type === 'function' && node.type.name === 'ProjectReview')[0];
    return projectItem.type(projectItem.props);
  };
  const closed = expand();
  walk(closed, node => node.type === 'details')[0].props.onToggle({currentTarget:{open:true}});
  const opened = expand();
  const changesNode = walk(opened, node => typeof node.type === 'function' && node.type.name === 'ProjectChanges')[0];
  const changesTree = changesNode.type(changesNode.props);
  const rows = walk(changesTree, node => node.type === 'li' && String(node.props?.className ?? '').includes('recon-review-row'));
  assert.equal(rows.length, 3);
  assert.ok(rows[0].props.className.includes('recon-review-row-removed'));
  assert.ok(rows[1].props.className.includes('recon-review-row-removed'));
  assert.equal(rows[2].props.className, 'recon-review-row');
  assert.ok(walk(rows[0], node => node.props?.children === '减少').length);
  assert.ok(walk(rows[1], node => node.props?.children === '变动减少').length);
  assert.ok(walk(rows[2], node => node.props?.children === '新增').length);
  const monthBadge = walk(changesTree, node => node.type === 'h4')[0];
  assert.ok(walk(monthBadge, node => Array.isArray(node.props?.children) && node.props.children.join('') === '减少 2 笔').length);
});
