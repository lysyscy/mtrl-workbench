"""`MOD-11` 集采台账 · **装配层**（把仓储行 + 域内核算成"页面要的形状"；⛔ 不写判定）。

⭐ 本层是**派生金额的唯一落点**：发票合计 / 付款合计 / 结算 / 欠款**全部现场算**
   （`domain.contract_amounts`）—— §6.4.1 末行要求"派生显示、不单独存储"，
   判据 `ACC-JC-UI-001/001-09` 要的"**改子表即改欠款**"就是靠"每次现算"满足的。

⚠️ 出参是**语义形状**；转成原型演示形状是**壳适配层**的职责（后端出语义、前端 `adapt*` 转形）。
⚠️ 金额在 `api` 层转字符串（`numeric(18,2)` 精度保护）⇒ 本层照实回 `Decimal`。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.errors import MustReportError
from app.mod11_jc import domain as D
from app.mod11_jc import repository as R
from app.mod11_jc.models import (
    INVOICE_KINDS,
    SRC_MANUAL,
    SRC_NOTICE,
    SUBOP_INVOICE_ADD,
    SUBOP_INVOICE_DEL,
    SUBOP_PAYMENT_ADD,
    SUBOP_PAYMENT_DEL,
    TAG_IN,
    JcInvoice,
    JcPayment,
)
from app.core.money import ZERO, sum_money, to_money


def included_contract_nos_by_bill_name(s: Session) -> dict[str, tuple[str, ...]]:
    return R.included_contract_nos_by_bill_name(s)


def plan_audit_contexts(connection, *, lock=False):
    return R.plan_audit_contexts(connection, lock=lock)


def settlement_totals_by_project(s: Session, warehouse_keys: set[str]) -> dict[str, Decimal]:
    """同会话批量读取纳入合同的结算；无合同为0，空项目集合不查询。"""
    totals = dict.fromkeys(warehouse_keys, D.ZERO)
    if not totals:
        return totals
    rows = [r for r in list_contracts(s, tags=[TAG_IN]) if r["project_key"] in totals]
    invoices = R.invoices_of_many(s, [r["id"] for r in rows])
    for r in rows:
        totals[r["project_key"]] += D.settle_amount(
            trade_co=r["trade_co"], invoices=invoices.get(r["id"], []))
    return totals


def build_list(s: Session, *, tags: list[str] | None = None, arch: str = "",
               supplier: str = "", project_key: str = "") -> dict:
    """集采台账**主表**（含派生金额与合计行）—— 判据 `ACC-JC-UI-001/001-02` / `001-11` 的数据源。

    ⚠️ **筛选后的行数就是 `count`**；判据要求「筛选后行数 = **独立复算**、**复位后回到全量**」⇒
       本函数**不缓存、不带隐式默认筛选**（不给参数 = 全量）。
    """
    rows = list_contracts(s)
    sequences = D.project_sequences(rows)
    if tags or arch or supplier or project_key:
        rows = list_contracts(s, tags=tags, arch=arch, supplier=supplier, project_key=project_key)
    ids = [r["id"] for r in rows]
    inv_map = R.invoices_of_many(s, ids)
    pay_map = R.payments_of_many(s, ids, include_dates=False)

    out: list[dict] = []
    totals = {k: D.ZERO for k in D.SUM_KEYS}
    for r in rows:
        amounts = D.contract_amounts(
            trade_co=r["trade_co"],
            invoices=inv_map.get(r["id"], []),
            payments=pay_map.get(r["id"], []),
        )
        row = {**r, **amounts, "project_seq": sequences.get(r["id"])}
        # ⭐ **本行引用过的付款通知书 id**（`M5-7` 接线时补 —— 子表**本来就在内存里**，只差带出来）。
        # ⚠️ 为什么必须带：`m03`（付款通知书页）的「集采关联」是**反查**的 ——
        #    `jcUsedNids`（全库已引用集合）· `jcRefOf`（这条被哪张合同引用）· `jcLinkCands`（候选）
        #    全都按"合同行的付款子表里有没有这个通知书 id"来判。**不带 ⇒ 它们静默变空**
        #    （候选列表消失，页面看起来只是"没数据"，不报错）—— 这正是"接后端时最该防"的那类错。
        # ⛔ 只给 **id 集合**，⛔ 不搬整张子表（那是 `/api/m11/detail` 的活）。
        row["notice_ids"] = [int(p["notice_id"]) for p in (pay_map.get(r["id"]) or [])
                             if p.get("notice_id") is not None]
        for k in D.SUM_KEYS:
            value = row.get(k)
            totals[k] += value if isinstance(value, Decimal) else Decimal(str(value or 0))
        out.append(row)

    return {
        "rows": out,
        "count": len(out),
        "totals": {k: v.quantize(Decimal("0.01")) for k, v in totals.items()},
        "columns": [dict(c) for c in D.JC_COLUMNS],
        "sum_keys": list(D.SUM_KEYS),
        "projects": R.project_choices(s),
    }


def payment_display_rows(s: Session, payments: list[dict]) -> list[dict]:
    """统计与实付一致才按笔展示；关联与合同金额仍用原始付款行。"""
    from app.mod03_notice import service as notices

    ids = sorted({p["notice_id"] for p in payments if p["source"] == SRC_NOTICE and p["notice_id"] is not None})
    links = R.allocations_by_notice(s, ids)
    stats = notices.stat_paid_of_many(s, ids)
    by_notice = R.effective_flows(s, ids)
    slices = {nid: D.split_notice_flows(live, links[nid]) for nid, live in by_notice.items()
              if sum_money(f["amount"] for f in live) == (stats.get(nid) or ZERO)}
    out = []
    for p in payments:
        if p["source"] != SRC_NOTICE:
            out.append({**p, "display_kind": "manual"})
            continue
        nid = p["notice_id"]
        split = len(links.get(nid, [])) > 1
        if nid in slices:
            out.extend({**p, "date": f["pay_date"], "amount": f["amount"], "flow_id": f["id"],
                        "display_kind": "flow", "is_split": split} for f in slices[nid][p["contract_id"]])
        elif p["amount"] or by_notice.get(nid):
            out.append({**p, "display_kind": "stat", "mismatch": True, "is_split": split})
    return out


def notice_payment_effect(s: Session, notice_id: int) -> dict | None:
    links = R.link_details_by_notice(s, [notice_id]).get(notice_id, [])
    if not links:
        return None
    payments = R.payments_of_many(s, [link["contract_id"] for link in links], include_dates=False)
    contracts = [{"contract_id": link["contract_id"], "contract_no": link["contract_no"],
                  "pay_sum": D.pay_sum(payments[link["contract_id"]])} for link in links]
    return {"contract_id": contracts[0]["contract_id"], "pay_sum": contracts[0]["pay_sum"], "contracts": contracts}


def _link_candidates(s: Session, notice_ids: list[int], *, supplier: str | None = None,
                     links: dict[int, list[int]] | None = None):
    """批量读取候选事实；逐条产出，避免为整批通知书同时复制全部候选。"""
    from app.mod01_projects import service as projects
    from app.mod03_notice import service as notices

    ids = list(dict.fromkeys(notice_ids))
    if not ids:
        return
    by_id = {n.id: n for n in notices.get_notices_by_ids(s, ids)}
    keys = {p.id: str(p.warehouse_name or '') for p in projects.all_projects(s)}
    contracts = list_contracts(s)
    sequences = D.project_sequences(contracts)
    if links is None:
        links = R.links_by_notice(s, ids)
    for nid in ids:
        notice = by_id.get(nid)
        key = keys.get(notice.ownership_id, '') if notice else ''
        current = next(iter(links.get(nid, [])), None)
        rows = D.pick_candidates(contracts=contracts, project_key=key,
                                 supplier=notice.jc_supplier if supplier is None else supplier, current_id=current) if notice else []
        included = {r["id"] for r in rows}
        missing = set(links.get(nid, [])) - included
        if missing:
            rows.extend(c for c in contracts if c["id"] in missing)
        yield {'notice_id': nid, 'notice': notice, 'project_key': key, 'current_contract_id': current,
               'rows': [{**r, 'project_seq': sequences.get(r['id'])} for r in rows]}


def _valid_linked_notices(s: Session, ids):
    from app.mod03_notice import service as notices

    return {n.id: n for n in notices.get_notices_by_ids(s, sorted(ids))
            if n.category == 'jc' and not n.excluded and (not n.i8_revoked or n.revoked_joint)}


def link_recommendations(s: Session, notice_id: int, *, supplier: str | None = None) -> dict:
    """按现有候选范围批量带回发票与推荐证据；不选择、不保存关联。"""
    context = next(_link_candidates(s, [notice_id], supplier=supplier))
    notice = context['notice']
    if notice is None or (notice.category != 'jc' or notice.excluded or notice.i8_revoked) and not context['current_contract_id']:
        return {'ok': False, 'message': '找不到可关联的集采通知书'}
    key, current, rows = context['project_key'], context['current_contract_id'], context['rows']
    read_only = notice.category != 'jc' or notice.excluded or notice.i8_revoked
    linked = R.payments_of_notice(s, notice_id)
    current_links = [{"contract_id": p.contract_id, "alloc_order": p.alloc_order,
                      "alloc_amount": str(p.alloc_amount) if p.alloc_amount is not None else None} for p in linked]
    if read_only:
        current_ids = {p.contract_id for p in linked}
        rows = [r for r in rows if r['id'] in current_ids]
    actual_supplier = next((r['supplier'] for r in rows if r['id'] == current), notice.jc_supplier)
    ids = [r['id'] for r in rows]
    invoices = R.invoices_of_many(s, ids)
    payments = {cid: [p for p in values if p.get('notice_id') != notice_id]
                for cid, values in R.payments_of_many(s, ids).items()}
    linked_ids = {p['notice_id'] for values in payments.values() for p in values if p.get('notice_id') is not None}
    prior = _valid_linked_notices(s, linked_ids)
    for row in rows:
        row['invoices'] = invoices.get(row['id'], [])
        paid = payments.get(row['id'], [])
        row.update(D.contract_amounts(trade_co=row['trade_co'], invoices=row['invoices'], payments=paid))
        row['notice_ids'] = [int(p['notice_id']) for p in paid if p.get('notice_id') is not None]
        row['supplier_uninvoiced'] = row['contract_amt'] - row['inv_sum']
        row['trade_uninvoiced'] = (row['trade_contract_amt'] - row['trade_inv_sum']
                                    if row['trade_contract_amt'] is not None else None)
        linked = [
            {'code': prior[int(p['notice_id'])].bill_no,
             'amount': p['alloc_amount'] if p.get('alloc_amount') is not None else prior[int(p['notice_id'])].amount_approved}
            for p in paid if p.get('notice_id') is not None and int(p['notice_id']) in prior
        ]
        row['recommendation'] = D.recommend_link(amount=notice.amount_approved, title=(notice.fields or {}).get('BillName', ''),
                                         remark=(notice.fields or {}).get('Remark', ''),
                                         contract_no=row['contract_no'], trade_co=row['trade_co'],
                                         invoices=row['invoices'], linked_notices=linked)
        if row['project_key'] != key:
            row['recommendation']['reasons'] = []
    rows.sort(key=lambda r: (not bool(r['date']), r['date'], r['id']))
    return {'ok': True, 'notice_amount': str(notice.amount_approved), 'current_contract_id': current,
            'current_links': current_links, 'notice_title': (notice.fields or {}).get('BillName', ''),
            'supplier': actual_supplier, 'read_only': bool(read_only), 'project_key': key, 'rows': rows}


def build_detail(s: Session, contract_id: int) -> dict | None:
    """单个合同的**明细**（两张发票子表 + 付款子表 + 派生金额）—— 子表弹窗的数据源。

    ⚠️ 两张发票子表**同款同规则**（§6.4.2）⇒ 这里按 `kind` 分组返回，⛔ 不写两套取数。
    """
    c = R.contract_of(s, contract_id)
    if c is None:
        return None
    invoices = R.invoices_of(s, contract_id)
    payments = R.payments_of(s, contract_id)
    amounts = D.contract_amounts(trade_co=c.trade_co, invoices=invoices, payments=payments)
    return {
        "id": c.id,
        "project_seq": D.project_sequences(list_contracts(s)).get(c.id),
        "contract_no": c.contract_no,
        "date": c.contract_date,
        "material": c.material_name,
        "supplier": c.supplier,
        "contract_amt": c.contract_amt,
        "trade_co": c.trade_co,
        "trade_contract_amt": c.trade_contract_amt,
        "payment_term": c.payment_term,
        "payment_method": c.payment_method,
        "remark": c.remark,
        "tag": c.tag,
        "arch": c.arch,
        "arch_no": c.arch_no,
        "ret_date": c.ret_date,
        "supplier_invoices": [r for r in invoices if r["kind"] != "trade"],
        "trade_invoices": [r for r in invoices if r["kind"] == "trade"],
        "payments": payments,
        "payment_display_rows": payment_display_rows(s, payments),
        **amounts,
    }


def debt_of_ledger(s: Session, *, rows: list[dict] | None = None) -> Decimal:
    """**集采欠款合计**（⭐ **只计「纳入台账」**的合同）—— 供付款域**注入**用（`TAIL-100`）。

    ⚠️ **为什么必须有它**：付款域的口径是「集采欠款**不在本域算** —— 由集采台账负责」
       （§4.5.1 / 判据 `ACC-FLOW-DEBT-001/001-03`）⇒ 那边**需要一个注入方**。
       而原先这个"注入方"**从来没人实现** ⇒ 看板与欠款页的「集采欠款」**恒 ¥0.00**
       （少算 7444 万级、页面还完全看不出来 —— 典型的「看着正常的错数」）。
    ⭐ **唯一出口**：算法留在集采域（⛔ 付款域不自己 sum），取值走 `build_list`
       ⇒ 与**集采台账页**显示的「集采欠款」**必然是同一个数**。
    `rows` 可传入同一请求已装配的集采行，避免为合计再次读取。
    """
    total = D.ZERO
    for r in build_list(s)["rows"] if rows is None else rows:
        if str(r.get("tag") or "") == TAG_IN:
            total += Decimal(str(r.get("debt") or 0))
    return total.quantize(Decimal("0.01"))


# ============================================================ 写动作（`M5-4`）
# ⚠️ 判定（三态归一 / 子表校验 / 去重）一律调 `domain` 出口；本层只做**编排 ＋ 回执**。
# ⚠️ 回执统一形状 `{"ok", "kind", "message", ...}`（同 `m09` 手写动作的口径）；⛔ 不抛业务异常。

#: 手工新增 / Excel 导入的**两态默认值** = 「纳入台账」。
#: 依据：判据 `ACC-JC-FETCH-001/001-07` **原文**就是「三态默认值 = 纳入台账」（现为两态）。
#: ⭐ `TAIL-97`（用户 2026-09-25 取消「待确认」）之后：**抓取与手工新增的默认值已经合流**
#:   —— 两条路都是 `TAG_IN`（`models.JcContract.tag` 的列默认也一并改成它）。
#:   ⚠️ 本常量**保留**：它仍是"人工新增这一条路"的名义出口（判据 `001-07` 指着它）。
DEFAULT_TAG_ON_CREATE = TAG_IN


def act_add_contract(s: Session, *, project_id: int, **fields) -> dict:
    """手工新增合同 ⇒ **建档**（判据 `ACC-JC-UI-001/001-13`「保存真的建档」）。

    ⚠️「取消不入库」= 前端**不调本接口**（本接口一旦被调用就落库）⇒ 本层⛔ 没有"草稿态"。
    """
    try:
        fields = D.normalize_payment_fields(fields)
    except ValueError:
        return {"ok": False, "kind": "err", "message": "账期请填写非负整数 x±y天，合同付款方式请选择候选值"}
    tag = D.normalize_tag(fields.pop("tag", None) or DEFAULT_TAG_ON_CREATE)
    row = R.insert_contract(s, project_id=int(project_id), tag=tag, **fields)
    return {"ok": True, "kind": "ok", "id": int(row.id), "tag": tag,
            "message": f"已建档（三态 = 「{tag}」）"}


def act_set_tag(s: Session, *, contract_id: int, tag) -> dict:
    """单条三态标记（判据 `001-03` 的"逐条"那一半）。"""
    t = D.normalize_tag(tag)
    if not R.set_tag(s, contract_id, t):
        return {"ok": False, "kind": "err", "message": f"找不到合同 {contract_id}"}
    return {"ok": True, "kind": "ok", "id": int(contract_id), "tag": t,
            "message": f"已标记为「{t}」"}


def act_batch_tag(s: Session, *, contract_ids, tag) -> dict:
    """**批量**三态标记（判据 `001-03` 的"批量"那一半 ＋ `001-05`）。

    ⭐ `001-05` 的三条：**只作用于勾选行** · **动作后清空勾选** · **不改行数**
    ⇒ 返回 `affected_ids`（壳据此清空**刚标过的那些**勾选），并返回**前后行数**
    （把"不改行数"做成**可观测**的 —— 断言另用 SQL 独立复算，⛔ 不靠本接口自证）。
    """
    t = D.normalize_tag(tag)
    ids = [int(i) for i in (contract_ids or ())]
    if not ids:
        return {"ok": False, "kind": "err", "message": "请先勾选要标记的行", "affected_ids": []}
    before = R.count_contracts(s)
    affected = R.set_tags(s, ids, t)
    after = R.count_contracts(s)
    return {"ok": True, "kind": "ok", "tag": t, "affected_ids": affected,
            "count": len(affected), "row_count_before": before, "row_count_after": after,
            "message": f"已把 {len(affected)} 行标记为「{t}」"}


def act_update_contract(s: Session, *, contract_id: int, **cols) -> dict:
    """主表可改列（备注 / 收发登记三列 / 金额…）—— 判据 `001-12`「可手改并落值」。

    ⚠️ 白名单在 `repository.EDITABLE_COLS`（三态**不在其中** ⇒ 它走 `act_set_tag`）。
    """
    if "method" in cols:
        return {"ok": False, "kind": "err", "message": "旧付款条件字段已停用，请填写账期和合同付款方式"}
    try:
        cols = D.normalize_payment_fields(cols)
    except ValueError:
        return {"ok": False, "kind": "err", "message": "账期请填写非负整数 x±y天，合同付款方式请选择候选值"}
    if not R.update_contract(s, contract_id, **cols):
        return {"ok": False, "kind": "err", "message": f"找不到合同 {contract_id}"}
    return {"ok": True, "kind": "ok", "id": int(contract_id), "message": "已保存"}


# ------------------------------------------------- 子表操作的可靠保存（局部 · 标识幂等）
#
# ⭐ 用户口径（2026-11-03）：子表增删**带标识**的重复请求 ⇒ 回放原回执，⛔ 不重复产生 / 删除事实；
#    同标识换动作 / 换参数 / 换账号 ⇒ **明确拒绝**；⛔ 绝不"日期金额一样就当同一笔"。
# ⚠️ 只有**带了**标识的调用才走这套（没带的照旧执行 —— 迁移前的前端仍在用）。
# ⚠️ 回执与本函数的业务变更在**同一个 `session`** 里落 ⇒ `session_scope()` 一次性提交 / 回滚
#    ⇒ 事务失败**不会**留下"成功回执"，也不会留下半截事实。

def subtable_account() -> str:
    """回执归属的账号 = **登录会话身份**（`current_name()`）；未登录 ⇒ 空串（回执对谁都不回）。

    ⚠️ 刻意**不**回落到 `current_operator()`：那是"人"的展示名，可以多人共用一个占位；
       回执是"谁提交的"这件事，必须按可校验的账号身份隔离（判据：别的账号读不到我的回执）。
    """
    from app.core.session import current_name
    return str(current_name() or "").strip()


def _request_key(raw) -> str:
    """归一操作标识（空 / `None` ⇒ `""` = 老调用）；不合法返回 `""` 并由调用方回错误文案。"""
    try:
        return D.request_key(raw)
    except ValueError:
        return ""


def _request_conflict(key: str) -> dict:
    return D.subtable_result_conflict(key)


def _replay(s: Session, *, key: str, action: str, **fields) -> dict | None:
    """命中回执 ⇒ 回放原成功回执；同键换了内容 / 换了账号 ⇒ 拒绝；未命中 ⇒ `None`（照常执行）。

    ⚠️ 比对的是「动作 ＋ 参数 ＋ 账号」的摘要（`D.request_hash`）⇒ 内容变了**必须**拒绝，
       ⛔ 不能因为"看起来像同一笔"就重新执行（那正是重复付款 / 重复发票的入口）。
    """
    if not key:
        return None
    row = R.subtable_operation_by_request(s, key)
    if row is None:
        return None
    if str(row.account or "") != subtable_account():
        return _request_conflict(key)
    if str(row.request_hash or "") != D.request_hash(action=action, **fields):
        return _request_conflict(key)
    return dict(row.result or {})


def _remember(s: Session, *, key: str, action: str, result: dict, fields: dict,
              row_id: int | None = None, contract_id: int | None = None) -> None:
    """记下这次操作的**成功**回执（与业务变更同事务）—— ⚠️ 只有成功路径才调用。

    ⚠️ 摘要只按 `fields`（= 请求里**本来就有**的东西）算 ⇒ 重放时客户端还能算出一模一样的摘要；
       而增行得到的**新行 id** 是执行结果、不是请求参数 ⇒ 只进 `row_id` 列、⛔ 不进摘要
       （进了摘要就永远匹配不上，重放会退化成"同键不同内容"被拒）。
    ⚠️ `contract_id` / `row_id` 只从**一处**取（两份来源会变成"同名关键字传两次"的 `TypeError`）。
    ⚠️ 删行请求本身不带 `contract_id` ⇒ 由调用方**在删之前**从那一行读出来传进来（只落列、不进摘要）：
       回执要能说清"这次删的是哪份合同的子表行"，⛔ 但行没了之后不能再要求重新算摘要。
    """
    if not key:
        return
    contract = fields.get("contract_id")
    R.insert_subtable_operation(
        s, request_id=key, account=subtable_account(), action=action,
        contract_id=int((contract if contract_id is None else contract_id) or 0),
        row_id=int(fields["row_id"] if row_id is None else row_id),
        request_hash=D.request_hash(action=action, **fields), result=result)


def subtable_operation(s: Session, *, request_id) -> dict:
    """`GET /api/m11/subtable-operation` 的读出口 —— 只回**当前账号自己**的回执。

    ⚠️ 未登录 / 没查到 / 是别人的 ⇒ 一律 `{"ok": True, "status": "not_found"}`：
       ⛔ 不区分"没这条"和"不是你的"（那等于泄露别人的操作存在性）。
    """
    key = _request_key(request_id)
    if not key:
        return D.subtable_operation_missing()
    row = R.subtable_operation_of_account(s, account=subtable_account(), request_id=key)
    if row is None:
        return D.subtable_operation_missing()
    return D.subtable_operation_of(row)


def act_add_invoice(s: Session, *, contract_id: int, kind: str, date, amount,
                    request_id: str | None = None) -> dict:
    """发票子表增行（供应商 / 贸易公司**同款**）—— 校验走 `D.invoice_problem`（判据 `001-05`）。

    ⭐ 带 `request_id` 时幂等：重复请求回放原回执，⛔ 不重复增行（见上方"可靠保存"注释）。
    """
    if str(kind) not in INVOICE_KINDS:
        return {"ok": False, "kind": "err", "message": f"不认识的子表类型：{kind}"}
    day = str(date or "").strip()
    bad = D.invoice_problem(day, amount)
    if bad:
        return {"ok": False, "kind": "err", "message": bad}
    key = _request_key(request_id)
    if str(request_id or "").strip() and not key:
        return {"ok": False, "kind": "err", "message": D.MSG_REQUEST_BAD}
    money = D.parse_amount(amount)
    fields = dict(contract_id=int(contract_id or 0), kind=str(kind),
                  date=day, amount=str(money))
    if key:
        R.lock_subtable_operations(s)
        hit = _replay(s, key=key, action=SUBOP_INVOICE_ADD, **fields)
        if hit is not None:
            return hit
    row = R.insert_invoice(s, contract_id=contract_id, kind=str(kind),
                           invoice_date=day, amount=money)
    result = {"ok": True, "kind": "ok", "id": int(row.id), "message": "已增发票行"}
    _remember(s, key=key, action=SUBOP_INVOICE_ADD, result=result, fields=fields,
              row_id=int(row.id))
    return result


def act_del_invoice(s: Session, *, invoice_id: int, request_id: str | None = None) -> dict:
    """发票子表删行。

    ⭐ 带 `request_id` 时幂等：删成功后重放仍回"已删除"（回执只增不删 ⇒ 删行不会把回执带走）。
    """
    key = _request_key(request_id)
    if str(request_id or "").strip() and not key:
        return {"ok": False, "kind": "err", "message": D.MSG_REQUEST_BAD}
    fields = dict(row_id=int(invoice_id or 0))
    if key:
        R.lock_subtable_operations(s)
        hit = _replay(s, key=key, action=SUBOP_INVOICE_DEL, **fields)
        if hit is not None:
            return hit
    # ⚠️ 合同 id **在删之前**读：删完这行就没了，回执里"这次删的是哪份合同"就再也补不出来。
    #    它只落回执的 `contract_id` 列、⛔ 不进摘要（进摘要 ⇒ 重放时读不到该值 ⇒ 退化成"同键不同内容"）。
    owner = s.get(JcInvoice, int(invoice_id or 0))
    owner_id = int(owner.contract_id) if owner is not None else 0
    if not R.delete_invoice(s, invoice_id):
        return {"ok": False, "kind": "err", "message": f"找不到发票行 {invoice_id}"}
    result = {"ok": True, "kind": "ok", "message": "已删除"}
    _remember(s, key=key, action=SUBOP_INVOICE_DEL, result=result, fields=fields,
              contract_id=owner_id)
    return result


def act_add_payment(s: Session, *, contract_id: int, date, amount,
                    source: str = SRC_MANUAL, notice_id=None,
                    request_id: str | None = None) -> dict:
    """新增手工付款，重复请求回放原回执。"""
    if str(source or SRC_MANUAL) != SRC_MANUAL or notice_id not in (None, ""):
        return {"ok": False, "kind": "err",
                "message": "通知书关联请使用付款通知书页关联入口，手工付款不接受通知书引用"}
    day = str(date or "").strip()
    bad = D.payment_problem(day, amount)
    if bad:
        return {"ok": False, "kind": "err", "message": bad}
    key = _request_key(request_id)
    if str(request_id or "").strip() and not key:
        return {"ok": False, "kind": "err", "message": D.MSG_REQUEST_BAD}
    money = D.parse_amount(amount)
    fields = dict(contract_id=int(contract_id or 0), date=day,
                  amount=str(money), source=SRC_MANUAL, notice_id="")
    if key:
        R.lock_subtable_operations(s)
        hit = _replay(s, key=key, action=SUBOP_PAYMENT_ADD, **fields)
        if hit is not None:
            return hit
    row = R.insert_payment(s, contract_id=contract_id, pay_date=day,
                           amount=money, source=SRC_MANUAL, notice_id=None)
    result = {"ok": True, "kind": "ok", "id": int(row.id), "message": "已增付款行"}
    _remember(s, key=key, action=SUBOP_PAYMENT_ADD, result=result, fields=fields,
              row_id=int(row.id))
    return result


def act_del_payment(s: Session, *, payment_id: int, request_id: str | None = None) -> dict:
    """删除手工付款行；通知书关系由正式解绑入口处理。

    ⭐ 带 `request_id` 时幂等：删成功后重放仍回"已删除"。
    """
    key = _request_key(request_id)
    if str(request_id or "").strip() and not key:
        return {"ok": False, "kind": "err", "message": D.MSG_REQUEST_BAD}
    fields = dict(row_id=int(payment_id or 0))
    if key:
        R.lock_subtable_operations(s)
        hit = _replay(s, key=key, action=SUBOP_PAYMENT_DEL, **fields)
        if hit is not None:
            return hit
    row = s.get(JcPayment, int(payment_id))
    if row is not None and row.source == SRC_NOTICE:
        return {"ok": False, "kind": "err", "message": "请到付款通知书页改关联或解绑"}
    owner_id = int(row.contract_id) if row is not None else 0   # 同上：删之前读，只落 `contract_id` 列
    if not R.delete_payment(s, payment_id):
        return {"ok": False, "kind": "err", "message": f"找不到付款行 {payment_id}"}
    result = {"ok": True, "kind": "ok", "message": "已删除"}
    _remember(s, key=key, action=SUBOP_PAYMENT_DEL, result=result, fields=fields,
              contract_id=owner_id)
    return result


# ---------------------------------------------------------------- 付款域双向引用（`M5-5`）

def act_link_notice(s: Session, *, notice_id: int, contract_id: int | None = None,
                    allocations: list[dict] | None = None) -> dict:
    from app.mod03_notice import service as notices

    def error(message: str) -> dict:
        return {"ok": False, "kind": "err", "message": message}

    if (contract_id is None) == (allocations is None) or allocations == []:
        return error("请选择合同或提供分配明细，两者只能选一项")
    ids = [a["contract_id"] for a in allocations] if allocations else [int(contract_id or 0)]
    s.flush()
    notice = notices.get_notice(s, notice_id, with_for_update=True, populate_existing=True)
    if notice is None:
        return error(f"找不到付款通知书 {notice_id}")
    if notice.category != "jc" or notice.excluded or notice.i8_revoked:
        return error("仅有效集采通知书可新增或更换关联；已有关系仍可查看、解除")
    contracts = R.contracts_for_link(s, ids)
    for cid in ids:
        if cid not in contracts:
            return error(f"找不到集采合同 {cid}")
        if notice.ownership_id is None or contracts[cid].project_id != notice.ownership_id:
            return error("只能关联本通知书所属项目的合同，请重读核对项目归属")

    first = contracts[ids[0]]
    supplier = first.supplier.strip()
    target: list[tuple[int, Decimal | None]] = [(first.id, None)]
    if allocations and len(allocations) > 1:
        if any(c.tag != TAG_IN for c in contracts.values()):
            return error("多合同分配只能选择纳入台账的合同")
        if not supplier or any(c.supplier.strip() != supplier for c in contracts.values()):
            return error("多合同分配须选择同一非空供应商的合同")
        try:
            target = list(D.validate_link_allocations(notice.amount_approved, [
                (a["contract_id"], to_money(a.get("amount"))) for a in allocations]))
        except ValueError as exc:
            return error(str(exc))

    old = R.payments_of_notice(s, notice_id)
    changed = [(p.contract_id, p.alloc_amount) for p in old] != target
    notice.jc_auto_link_blocked = False
    notice.jc_supplier = supplier
    if changed:
        for p in old:
            R.delete_payment(s, p.id)
    result = {"ok": True, "kind": "ok", "changed": changed, "contract_id": first.id}
    if len(target) == 1:
        if not changed:
            return {**result, "message": f"这行通知书已经关联在集采合同 #{first.id} 上（未重复关联）"}
        moved_from = old[0].contract_id if len(old) == 1 else None
        row = _insert_notice_link(s, notice, first)
        msg = (f"已从集采合同 #{moved_from} 改关联到 #{first.id}" if moved_from
               else f"已改为仅关联集采合同 #{first.id}" if len(old) > 1
               else f"已关联到集采合同 #{first.id}")
        return {**result, "payment_id": row.id, "moved_from": moved_from, "message": msg}

    details = []
    for index, (cid, amount) in enumerate(target, 1):
        if changed:
            R.insert_payment(s, contract_id=cid, pay_date="", amount=ZERO, source=SRC_NOTICE,
                             notice_id=notice.id, alloc_amount=amount, alloc_order=index)
        details.append({"contract_id": cid, "amount": str(amount), "order": index})
    return {**result, "contract_ids": ids, "allocations": details,
            "message": f"已关联 {len(ids)} 份集采合同" if changed else "合同分配未变化"}


def _insert_notice_link(s: Session, notice, contract) -> JcPayment:
    notice.jc_supplier = contract.supplier.strip()
    return R.insert_payment(s, contract_id=contract.id, pay_date="",
                            amount=0, source=SRC_NOTICE, notice_id=notice.id)


@dataclass(frozen=True)
class LinkSelection:
    notice_id: int
    contract_id: int
    expected_amount: Decimal
    expected_jc_supplier: str
    expected_warehouse_key: str
    expected_contract_supplier: str | None = None


@dataclass(frozen=True)
class NoticeLinkMatch:
    notice_id: int
    code: str
    title: str
    project_name: str
    expected_amount: Decimal | None
    expected_jc_supplier: str
    expected_warehouse_key: str
    outcome: D.MatchOutcome

    def as_row(self) -> dict:
        target = self.outcome.target
        return {
            "notice_id": self.notice_id, "code": self.code, "title": self.title,
            "project_name": self.project_name,
            "expected_amount": str(self.expected_amount) if self.expected_amount is not None else None,
            "expected_jc_supplier": self.expected_jc_supplier, "expected_warehouse_key": self.expected_warehouse_key,
            "bucket": self.outcome.bucket, "rule_code": self.outcome.rule_code, "reason": self.outcome.reason,
            "payable_codes": self.outcome.payable_codes,
            "candidates": [asdict(c) for c in self.outcome.candidates],
            "target": asdict(target) if target else None,
        }


def _link_blocker(notice, warehouse_key: str, links: dict) -> D.MatchOutcome | None:
    from app.mod03_notice.domain import APPROVE_STATUS_DONE

    if notice is None:
        return D.MatchOutcome("skipped", "notice_missing", "通知书已不存在")
    if notice.category != "jc" or notice.excluded or notice.i8_revoked or notice.approve_status != APPROVE_STATUS_DONE:
        return D.MatchOutcome("skipped", "notice_ineligible", "仅有效且已批的集采通知书可批量关联")
    if notice.id in links:
        return D.MatchOutcome("skipped", "already_linked", "已有合同关联")
    if notice.jc_auto_link_blocked:
        return D.MatchOutcome("skipped", "manually_unlinked", "这条通知书已手工解绑，可从单条关联入口重新选择")
    if not warehouse_key or notice.amount_approved <= 0:
        return D.MatchOutcome("skipped", "notice_incomplete", "项目归属未确定或审批金额不大于零")
    return None


def _warehouse_keys(s: Session) -> dict[int, str]:
    from app.mod01_projects import service as projects
    return {p.id: p.warehouse_name for p in projects.warehouse_index(s).values()}


def auto_link_plan(
    s: Session, notice_ids: list[int], payables: list[dict] | None = None, *,
    payable_source_failed: bool = False, for_update: bool = False,
) -> list[NoticeLinkMatch]:
    """批量读本地事实，按仓库和 i8 项目名分别匹配。"""
    from app.mod03_notice import service as notices

    ids = list(dict.fromkeys(notice_ids))
    if not ids:
        return []
    found = {n.id: n for n in notices.get_notices_by_ids(s, ids, for_update=for_update, lock_keys=for_update)}
    links = R.links_by_notice(s, ids)
    keys = _warehouse_keys(s)
    blockers = {nid: _link_blocker(found.get(nid), keys.get(found[nid].ownership_id, "") if nid in found else "", links)
                for nid in ids}
    eligible_keys = {keys[found[nid].ownership_id] for nid in ids if blockers[nid] is None}
    contracts: dict[str, list[dict]] = defaultdict(list)
    included_ids = []
    for contract in list_contracts(s) if eligible_keys else ():
        if contract["project_key"] in eligible_keys:
            contracts[contract["project_key"]].append(contract)
            if contract["tag"] == TAG_IN:
                included_ids.append(contract["id"])
    invoices = R.invoices_of_many(s, included_ids)
    source_rows: dict[tuple[str, Decimal], list[dict]] = defaultdict(list)
    for payable in payables or ():
        source_rows[payable["project"], payable["amount"]].append(payable)

    rows = []
    for nid in ids:
        notice = found.get(nid)
        fields = (notice.fields or {}) if notice else {}
        title = str(fields.get("BillName") or "")
        warehouse_key = keys.get(notice.ownership_id, "") if notice else ""
        outcome = blockers[nid]
        if outcome is None:
            notice = found[nid]
            outcome = D.match_notice_contract(
                amount=notice.amount_approved, project_key=warehouse_key, supplier=notice.jc_supplier,
                title=title, remark=str(fields.get("Remark") or ""), contracts=contracts[warehouse_key],
                invoices=invoices,
                payables=None if payables is None else source_rows[notice.project_name, notice.amount_approved],
                payable_source_failed=payable_source_failed,
            )
        rows.append(NoticeLinkMatch(
            nid, (notice.bill_no or str(nid)) if notice else str(nid), title,
            notice.project_name if notice else "", notice.amount_approved if notice else None,
            notice.jc_supplier if notice else "", warehouse_key, outcome,
        ))
    return rows


def act_auto_link(s: Session, selections: list[LinkSelection]) -> dict:
    """只重核本地事实，跳过已变更记录。"""
    from app.mod03_notice import service as notices

    ids = [row.notice_id for row in selections]
    if not ids:
        return {"ok": True, "linked": 0, "rows": []}
    s.flush()
    found = {n.id: n for n in notices.get_notices_by_ids(s, ids, for_update=True, lock_keys=True)}
    links = R.links_by_notice(s, ids)
    keys = _warehouse_keys(s)
    contracts = R.contracts_for_link(s, sorted({r.contract_id for r in selections}))
    rows = []
    for selection in selections:
        notice = found.get(selection.notice_id)
        key = keys.get(notice.ownership_id, "") if notice else ""
        blocker = _link_blocker(notice, key, links)
        contract = contracts.get(selection.contract_id)
        linked = None
        reason = ""
        if blocker:
            reason = blocker.reason
        elif notice is None or (notice.amount_approved, notice.jc_supplier, key) != (
            selection.expected_amount, selection.expected_jc_supplier, selection.expected_warehouse_key,
        ):
            reason = "通知书金额、供应商或项目已变化，请重新预览"
        elif contract is None or contract.tag != TAG_IN or contract.project_id != notice.ownership_id:
            reason = "合同已不存在、不再纳入台账或已更换项目，请重新预览"
        elif ((notice.jc_supplier.strip() and notice.jc_supplier.strip() != contract.supplier.strip())
              or (selection.expected_contract_supplier is not None
                  and selection.expected_contract_supplier != contract.supplier.strip())):
            reason = "合同供应商与预览或已填供应商不一致，请重新预览"
        else:
            _insert_notice_link(s, notice, contract)
            linked = contract
            links[notice.id] = [contract.id]
        rows.append({
            "notice_id": selection.notice_id, "code": (notice.bill_no or str(notice.id)) if notice else str(selection.notice_id),
            "contract_id": linked.id if linked is not None else None,
            "contract_no": linked.contract_no if linked is not None else "",
            "reason": reason or "已关联",
        })
    return {"ok": True, "linked": sum(row["contract_id"] is not None for row in rows), "rows": rows}


def act_unlink_notice(s: Session, *, notice_id: int) -> dict:
    """**解绑**：摘掉这条通知书的关联记录（= 删合同的付款子表里那条 `source=notice` 行）。

    ⚠️ 解绑后**两侧同时**变回"未关联"（因为只有一份记录）—— 这正是双向可见的另一面。
    """
    from app.mod03_notice import service as notices
    s.flush()
    notice = notices.get_notice(s, int(notice_id), with_for_update=True, populate_existing=True)
    old = R.payments_of_notice(s, notice_id)
    if not old:
        return {"ok": False, "kind": "err", "message": "这行通知书当前没有关联集采合同"}
    cid = int(old[0].contract_id)
    contract = R.contract_of(s, cid)
    if notice is not None:
        notice.jc_auto_link_blocked = True
        if contract is not None:
            notice.jc_supplier = contract.supplier
    for payment in old:
        R.delete_payment(s, payment.id)
    return {"ok": True, "kind": "ok", "contract_id": cid,
            "message": f"已解除 {len(old)} 份集采合同关联"}


# ---------------------------------------------------------------- 导出（`M5-9`）

def export_print_xlsx(s: Session, *, projects: list[str]) -> bytes:
    """独立打印版：项目全部纳入合同，判版依据项目所有合同。"""
    from app import export_registry as EXP

    selected = list(dict.fromkeys(str(key).strip() for key in projects if str(key).strip()))
    if not selected:
        raise MustReportError("请先选择要导出的项目")
    data = build_list(s)
    displays = {p["key"]: p["display"] for p in data["projects"] if p["key"]}
    if any(key not in displays for key in selected):
        raise MustReportError("所选项目已不存在，请刷新后重新选择")
    sections = []
    for key in selected:
        project_rows = [r for r in data["rows"] if r["project_key"] == key]
        included = sorted((r for r in project_rows if r["tag"] == TAG_IN),
                          key=lambda r: r["project_seq"])
        if not included:
            raise MustReportError(f"项目「{displays[key]}」没有纳入台账的合同")
        sections.append({"display": displays[key], "rows": included,
                         "trade": any(str(r.get("trade_co") or "").strip() for r in project_rows)})
    return EXP.get("jc_print").build_xlsx(sections)


def export_xlsx(s: Session, *, ids: list[int]) -> bytes:
    """把**页面上当前看到的那些行**导出成一本 xlsx ⇒ 字节。

    ⭐ **为什么收 `ids` 而不是"筛选条件"**：页面的筛选是**前端**算的（还含「合同金额为空/非空」
      这种 `build_list` 里没有的条件）⇒ 传条件就得在后端**再实现一遍** ⇒ **两套口径必打架**。
       传 id ⇒ **行集合就是前端看到的那些**，口径 100% 一致。
    ⚠️ 所以这里先 `build_list(s)`（**不带筛选 = 全量**，拿到派生金额）再**按 id 收窄**：
       多算了一点，但换到的是"导出与屏幕**逐行一致**"——这笔账在本项目永远划算。
    ⚠️ 空 `ids` ⇒ **空表**（不回落全量）：⛔ "我一列都没勾/筛出 0 行，却导出了整本台账" 是最坏的一种意外。
    """
    from app import export_registry as EXP
    jc_export = EXP.get("jc")

    want = {int(x) for x in (ids or ())}
    if not want:
        return jc_export.build_xlsx([])
    data = build_list(s)
    all_rows = data.get("rows") or data.get("items") or []
    by_id = {int(r["id"]): r for r in all_rows}
    rows = [by_id[int(i)] for i in dict.fromkeys(ids) if int(i) in by_id]
    return jc_export.build_xlsx(rows)


# ---------------------------------------------------------------- 甲方单位分类（`M5-6b`）

def party_kinds(s: Session) -> dict:
    """甲方单位分类清单 ＋ **每类下的合同条数** —— `M5-6b` 的读出口（页面用）。

    ⚠️ 条数**现场算**（⛔ 不落库）：落库就是第二份真相（本模块一贯口径）。
    ⭐ `unknown` 排在**最前**（`R.list_party_kinds` 保证）—— 那批正是**要人去指定**的。
    """
    from sqlalchemy import select

    from app.mod11_jc.models import KIND_PARTY_UNKNOWN, PARTY_KIND_NAMES, PARTY_KINDS, JcContract

    items = R.list_party_kinds(s)
    by_party: dict[str, int] = {}
    for nm in s.execute(select(JcContract.party_name)).scalars():
        key = str(nm or "").strip()
        if key:
            by_party[key] = by_party.get(key, 0) + 1
    for it in items:
        it["count"] = by_party.get(it["name"], 0)
    # ⚠️ **在册合同里出现过、但分类表里没有**的甲方（理论上不该有 —— 抓取时会 `ensure`）
    #    ⇒ 若真出现（如手工新增 / Excel 导入带进来的甲方名），**列出来**，⛔ 不静默忽略。
    listed = {it["name"] for it in items}
    for nm, cnt in sorted(by_party.items()):
        if nm not in listed:
            items.append({"name": nm, "kind": KIND_PARTY_UNKNOWN,
                          "kind_name": PARTY_KIND_NAMES[KIND_PARTY_UNKNOWN], "count": cnt})
    unknown = sum(1 for it in items if it["kind"] == KIND_PARTY_UNKNOWN)
    return {"ok": True, "items": items, "unknown": unknown,
            "kinds": list(PARTY_KINDS), "kind_names": PARTY_KIND_NAMES}


def act_set_party_kind(s: Session, *, name: str, kind: str) -> dict:
    """指定某甲方单位的类型（`M5-6b`）—— ⛔ 类型非法一律拒（判定**在后端**，前端不自行判）。

    ⚠️ ⚠️ **只改分类，不回头重算已有合同的金额落位** —— 这与 §4.2.2「改规则不重算历史」同款：
       已经落错列的行，改完分类后**由人重抓一次或手改**（页面对这类行会提示）。
       ⛔ 别在这里补一个"顺便重算"—— 那会**静默改动历史金额**，是本项目最忌的一类动作。
    """
    from app.mod11_jc.models import PARTY_KIND_NAMES, PARTY_KINDS

    nm = str(name or "").strip()
    if kind not in PARTY_KINDS:
        return {"ok": False, "kind": "err", "message": f"未知的甲方类型：{kind}"}
    if not nm:
        return {"ok": False, "kind": "err", "message": "甲方单位名不能为空"}
    R.set_party_kind(s, nm, kind)
    return {"ok": True, "kind": "ok", "name": nm, "party_kind": kind,
            "message": f"已把「{nm}」标为「{PARTY_KIND_NAMES.get(kind, kind)}」"}


__all__ = ["project_references",
    "export_xlsx", "export_print_xlsx",
    "build_list", "build_detail", "link_recommendations", "debt_of_ledger", "settlement_totals_by_project",
    "DEFAULT_TAG_ON_CREATE", "act_add_contract", "act_set_tag", "act_batch_tag",
    "act_update_contract", "act_add_invoice", "act_del_invoice",
    "act_add_payment", "act_del_payment",
    "subtable_operation", "subtable_account",
    "act_link_notice", "act_unlink_notice", "auto_link_plan", "act_auto_link",
    "party_kinds", "act_set_party_kind",
    "list_contracts", "links_by_notice", "link_drift_warnings", "payment_contexts", "notice_payment_effect",
]


def list_contracts(session, **kw):
    from app.mod11_jc import repository
    return repository.list_contracts(session, **kw)


def linked_suppliers(session, notice_ids: list[int] | None = None):
    return R.linked_suppliers(session, notice_ids)


def links_by_notice(session, notice_ids: list[int] | None = None):
    from app.mod11_jc import repository
    return repository.links_by_notice(session, notice_ids=notice_ids)


def project_references(session, project_id, warehouse, *, lock=False):
    """项目安全删除的只读关联明细；包括停用、撤销及恢复记录。"""
    from app.core.references import project_references as read
    from .models import JcContract, JcImportBatch

    return read(session, ((JcContract, '集采合同'), (JcImportBatch, '集采导入历史批次'),), project_id, warehouse, lock=lock)



def payment_contexts(s: Session, notice_ids: list[int], pay_date: str = "") -> dict:
    """合同付款约定与提醒事实；复用现有结算/付款/欠款口径。"""
    from app.mod03_notice import service as notices

    links = R.link_details_by_notice(s, notice_ids)
    ids = {item["contract_id"] for linked in links.values() for item in linked}
    if not ids:
        return {}
    stats = notices.stat_paid_of_many(s, list(links))
    invoices = R.invoices_of_many(s, sorted(ids))
    payments = R.payments_of_many(s, sorted(ids), include_dates=False)
    rows = {r["id"]: r for r in R.list_contracts(s) if r["id"] in ids}
    result = {}
    for nid, linked in links.items():
        entries, warnings, settlements, paid = [], [], [], []
        for link in linked:
            cid = link["contract_id"]
            c = rows[cid]
            amounts = D.contract_amounts(trade_co=c["trade_co"], invoices=invoices[cid], payments=payments[cid])
            settlements.append(amounts["settle"])
            paid.append(amounts["pay_sum"])
            warning = D.payment_term_warning(payment_term=c["payment_term"], trade_co=c["trade_co"],
                                             invoices=invoices[cid], debt=amounts["debt"], pay_date=pay_date)
            identity = {k: link[k] for k in ("contract_id", "contract_no", "material_name")}
            if warning:
                warnings.append({**identity, **warning})
            entries.append({**identity, "alloc_order": link["alloc_order"],
                            "alloc_amount": str(link["alloc_amount"]) if link["alloc_amount"] is not None else None,
                            "payment_term": c["payment_term"], "payment_method": c["payment_method"],
                            "contract_amounts": {"settlement": str(amounts["settle"]) if amounts["settle"] else None,
                                                 "paid": str(amounts["pay_sum"])}, "term_warning": warning})
        method, conflict = D.merge_contract_payment_methods([e["payment_method"] for e in entries])
        aggregate = {"settlement": str(sum_money(settlements)) if all(v and v > ZERO for v in settlements) else None,
                     "paid": str(sum_money(paid))}
        result[nid] = {"contract_id": entries[0]["contract_id"],
                       "contract_no": "、".join(e["contract_no"] for e in entries if e["contract_no"]),
                       "payment_term": " / ".join(e["payment_term"] for e in entries if e["payment_term"]),
                       "contract_payment_method": method, "method_conflict": conflict, "contracts": entries,
                       "contract_amounts": aggregate if len(entries) > 1 else entries[0]["contract_amounts"],
                       "notice_paid": str(stats.get(nid) or ZERO), "term_warnings": warnings,
                       "term_warning": next((e["term_warning"] for e in entries if e["term_warning"]), None)}
    return result


def link_drift_warnings(s: Session, notice_ids: list[int] | None = None) -> dict[int, str]:
    from app.mod03_notice import service as notices

    multi = {nid: items for nid, items in R.link_details_by_notice(s, notice_ids).items() if len(items) > 1}
    if not multi:
        return {}
    warnings = {}
    for notice in notices.get_notices_by_ids(s, list(multi)):
        items = multi[notice.id]
        reasons = []
        if sum_money(item["alloc_amount"] or ZERO for item in items) != notice.amount_approved:
            reasons.append("合同分配合计与审批金额不一致")
        if any(item["tag"] != TAG_IN for item in items):
            reasons.append("关联合同已标为不纳入")
        if reasons:
            warnings[notice.id] = "；".join(reasons)
    return warnings
