"""`MOD-11` 集采台账 · **仓储层**（只做取数 / 落库，不写判定）。

⚠️ **判定一律调 `domain` 出口**（结算 / 欠款 / 子表校验 / 两态）—— 本文件里⛔ 不出现第二个"结算口径"。
⚠️ **项目键 = 仓库名**（§2.7.4）：比较 / 筛选一律用它，**写库仍按档案 id** ⇒ 本层负责把 `project_id`
   经项目出口翻译成 `warehouse_name`，⛔ 不让上层各自 join 一遍。
⚠️ 派生金额（发票合计 / 付款合计 / 结算 / 欠款）**一律不落库**（§6.4.1 末行）⇒ 本层只回原始子表行。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import delete, false, func, select
from sqlalchemy.orm import Session

from app.core.db import any_ids
from app.core.errors import MustReportError
from app.core.money import ZERO, sum_money, try_money
from app.mod01_projects import service as PS
from app.mod01_projects.domain import norm_full_name
from app.mod11_jc import domain as D          # ⚠️ 只**调**它的出口（三态归一 / 判定），⛔ 不在本层复写逻辑
from app.mod11_jc.models import (
    KIND_PARTY_TRADE,
    KIND_PARTY_UNKNOWN,
    PARTY_KIND_NAMES,
    SRC_MANUAL,
    SRC_NOTICE,
    TAG_IN,
    JcContract,
    JcIgnoreRule,
    JcInvoice,
    JcPartyKind,
    JcPayment,
    JcSubtableOperation,
)


def plan_audit_contexts(conn, *, lock=False):
    """同连接读取合同约定；确认回写时锁住关联及约定，防止检查后变化。"""
    from sqlalchemy import inspect, text
    inspector = inspect(conn)
    if not inspector.has_table('jc_contract') or not inspector.has_table('jc_payment'):
        return {}
    if lock and conn.dialect.name == 'postgresql':
        conn.exec_driver_sql('LOCK TABLE jc_contract, jc_payment IN SHARE ROW EXCLUSIVE MODE')
    columns = {c['name'] for c in inspector.get_columns('jc_contract')}
    method = 'c.payment_method' if 'payment_method' in columns else "'' AS payment_method"
    payment_columns = {c['name'] for c in inspector.get_columns('jc_payment')}
    alloc = 'p.alloc_amount' if 'alloc_amount' in payment_columns else 'NULL AS alloc_amount'
    order = ', p.alloc_order, p.id' if 'alloc_order' in payment_columns else ''
    rows = conn.execute(text(f'SELECT p.notice_id,c.id,c.contract_no,{method},{alloc} '
        'FROM jc_payment p JOIN jc_contract c ON c.id=p.contract_id WHERE p.notice_id IS NOT NULL '
        f'ORDER BY p.notice_id{order}')).mappings()
    grouped: dict[int, list[dict]] = {}
    for r in rows:
        grouped.setdefault(int(r['notice_id']), []).append({
            'id': r['id'], 'contract_no': r['contract_no'], 'payment_method': r['payment_method'],
            'alloc_amount': str(r['alloc_amount']) if r['alloc_amount'] is not None else None})
    result: dict[int, dict] = {}
    for nid, items in grouped.items():
        if len(items) == 1:
            result[nid] = {k: items[0][k] for k in ('id', 'contract_no', 'payment_method')}
        else:
            merged, conflict = D.merge_contract_payment_methods([c['payment_method'] for c in items])
            result[nid] = {'id': items[0]['id'], 'contract_no': '、'.join(c['contract_no'] for c in items if c['contract_no']),
                           'payment_method': merged, 'method_conflict': conflict, 'contracts': items}
    return result


def included_contract_nos_by_bill_name(s: Session) -> dict[str, tuple[str, ...]]:
    """返回已纳入集采台账合同的 `bill_name -> (contract_no, ...)` 映射。"""
    rows = s.execute(
        select(JcContract.bill_name, JcContract.contract_no)
        .where(JcContract.tag == TAG_IN)
        .order_by(JcContract.id.asc())
    ).all()
    grouped: dict[str, list[str]] = {}
    for bill_name, contract_no in rows:
        name = str(bill_name or "").strip()
        no = str(contract_no or "").strip()
        if name and no:
            grouped.setdefault(name, []).append(no)
    return {k: tuple(dict.fromkeys(v)) for k, v in grouped.items()}


def list_contracts(
    s: Session,
    *,
    tags: list[str] | None = None,
    arch: str = "",
    supplier: str = "",
    project_key: str = "",
) -> list[dict]:
    """合同主表行（**语义形状**）—— 筛选口径（`ACC-JC-UI-001/001-02` / `001-14`）：

    - `project_key` = **仓库名**（与集采合同的「项目」字段**同一键空间** ⇒ **直接判等、不做模糊匹配**）；
    - `tags` 三态多值（空 ⇒ 不筛）；`arch` / `supplier` 支持**包含**匹配（供应商是自由文本，取子串）。
    ⚠️ 未给任何筛选 ⇒ **全量**（判据「复位后回到全量」）。
    """
    projects = PS.warehouse_index(s)
    wh_by_id = {int(p.id): str(p.warehouse_name) for p in projects.values()}
    stmt = select(JcContract)
    if tags:
        stmt = stmt.where(JcContract.tag.in_([str(t) for t in tags]))
    if str(arch or "").strip():
        stmt = stmt.where(JcContract.arch == str(arch).strip())
    if str(supplier or "").strip():
        stmt = stmt.where(JcContract.supplier.contains(str(supplier).strip()))
    if str(project_key or "").strip():
        project = projects.get(str(project_key).strip())
        stmt = stmt.where(JcContract.project_id == project.id) if project else stmt.where(false())
    # ⭐ 默认行序 = **合同日期从早到晚、同一天按录入先后、无日期放最后**（用户 2026-11-03 口径）。
    # ⚠️ `contract_date` 是 `String(10)` 且 **NOT NULL**（无日期 = 空串，⛔ 不是 SQL NULL）
    #    ⇒ 后置只能靠"空串排最后"这个布尔序，⛔ 别写 `NULLS LAST`（这里根本没有 NULL）。
    # ⚠️ 行序 **不影响** 项目内派生序号：`domain.project_sequences` 自己按同一口径重排编号，
    #    且 `service.build_list` 用**全量**行算号（筛选不改号）⇒ 这里只是把展示顺序对齐它。
    stmt = stmt.order_by(
        JcContract.contract_date == "", JcContract.contract_date, JcContract.id)

    out: list[dict] = []
    for row in s.execute(stmt).scalars().all():
        wh = wh_by_id.get(row.project_id, "")
        out.append({
            "id": row.id,
            "contract_no": row.contract_no,
            "approve_status": row.approve_status,
            "date": row.contract_date,
            "material": row.material_name,
            "supplier": row.supplier,
            "contract_amt": row.contract_amt,
            "trade_co": row.trade_co,
            "trade_contract_amt": row.trade_contract_amt,
            "payment_term": row.payment_term,
            "payment_method": row.payment_method,
            "remark": row.remark,
            "tag": row.tag,
            "arch": row.arch,
            "arch_no": row.arch_no,
            "ret_date": row.ret_date,
            "missing_in_i8": bool(getattr(row, "missing_in_i8", False)),
            "project_key": str(wh or ""),          # ⭐ 筛选键（仓库名）
        })
    return out


def contract_of(s: Session, contract_id: int) -> JcContract | None:
    return s.get(JcContract, int(contract_id))


def contracts_for_link(s: Session, ids: list[int]) -> dict[int, JcContract]:
    if not ids:
        return {}
    stmt = (select(JcContract).where(JcContract.id == any_ids(ids))
            .order_by(JcContract.id).with_for_update(read=True).execution_options(populate_existing=True))
    return {contract.id: contract for contract in s.scalars(stmt)}


def invoices_of(s: Session, contract_id: int) -> list[dict]:
    """该合同的**全部**发票子表行（两张同款子表都在这一张表里，靠 `kind` 区分 · §6.4.2）。"""
    stmt = select(JcInvoice).where(JcInvoice.contract_id == int(contract_id)).order_by(JcInvoice.id)
    return [
        {"id": r.id, "kind": r.kind, "date": r.invoice_date, "amount": r.amount}
        for r in s.execute(stmt).scalars().all()
    ]


def payments_of(s: Session, contract_id: int) -> list[dict]:
    """该合同的付款子表行（手工 ＋ 付款域引用 · §6.4.3）。"""
    return payments_of_many(s, [contract_id]).get(int(contract_id), [])


def invoices_of_many(s: Session, contract_ids: list[int]) -> dict[int, list[dict]]:
    """批量取发票子表（列表页要一次算清所有合同的派生金额 ⇒ ⛔ 别在循环里逐条查库）。"""
    ids = [int(i) for i in contract_ids]
    if not ids:
        return {}
    stmt = (select(JcInvoice.contract_id, JcInvoice.id, JcInvoice.kind, JcInvoice.invoice_date, JcInvoice.amount)
            .where(JcInvoice.contract_id == any_ids(ids)).order_by(JcInvoice.contract_id, JcInvoice.id))
    out: dict[int, list[dict]] = {i: [] for i in ids}
    for contract_id, invoice_id, kind, date, amount in s.execute(stmt):
        out[contract_id].append({"id": invoice_id, "kind": kind, "date": date, "amount": amount})
    return out


def allocations_by_notice(s: Session, notice_ids: list[int]) -> dict[int, list[D.LinkAllocation]]:
    grouped: dict[int, list[D.LinkAllocation]] = {}
    if notice_ids:
        stmt = (select(JcPayment.notice_id, JcPayment.contract_id, JcPayment.alloc_amount, JcPayment.alloc_order)
                .where(JcPayment.notice_id == any_ids(notice_ids)).order_by(JcPayment.alloc_order, JcPayment.id))
        for nid, cid, amount, order in s.execute(stmt):
            if nid is not None:
                grouped.setdefault(nid, []).append(D.LinkAllocation(cid, amount, order))
    return grouped


def effective_flows(s: Session, notice_ids: list[int]) -> dict[int, list[dict]]:
    from app.mod05_flow import service as flows

    grouped: dict[int, list[dict]] = {}
    for f in flows.flows_of_notices(s, notice_ids):
        if f.status == "effective" and f.notice_id is not None:
            grouped.setdefault(f.notice_id, []).append({"id": f.id, "pay_date": f.pay_date, "amount": f.amount})
    return grouped


def payments_of_many(s: Session, contract_ids: list[int], *, include_dates: bool = True) -> dict[int, list[dict]]:
    """即使只查一张合同，也按通知书全部关联顺序分配统计付款。"""
    from app.mod03_notice import service as notices
    from app.mod05_flow import service as flows

    if not contract_ids:
        return {}
    stmt = (select(JcPayment.contract_id, JcPayment.id, JcPayment.source, JcPayment.notice_id,
                   JcPayment.pay_date, JcPayment.amount, JcPayment.alloc_amount, JcPayment.alloc_order)
            .where(JcPayment.contract_id == any_ids(contract_ids)).order_by(JcPayment.contract_id, JcPayment.id))
    rows = s.execute(stmt).all()
    notice_ids = sorted({int(r.notice_id) for r in rows if r.notice_id is not None})
    stats = notices.stat_paid_of_many(s, notice_ids)
    split_ids = sorted({r.notice_id for r in rows if r.notice_id is not None and r.alloc_amount is not None})
    links = allocations_by_notice(s, split_ids)
    for r in rows:
        if r.notice_id is not None and r.alloc_amount is None:
            links[r.notice_id] = [D.LinkAllocation(r.contract_id, None, 0)]
    paid = {nid: D.allocate_notice_paid(stats.get(nid) or ZERO, items) for nid, items in links.items()}
    dates = flows.latest_effective_dates(s, notice_ids) if include_dates else {}
    split_dates = {}
    if include_dates:
        for nid, live in effective_flows(s, split_ids).items():
            if sum_money(f["amount"] for f in live) == (stats.get(nid) or ZERO):
                for cid, slices in D.split_notice_flows(live, links[nid]).items():
                    split_dates[nid, cid] = slices[-1]["pay_date"] if slices else ""
    out: dict[int, list[dict]] = {i: [] for i in contract_ids}
    for r in rows:
        cid, nid = r.contract_id, r.notice_id
        linked = r.source == SRC_NOTICE
        payment = {"id": r.id, "contract_id": cid, "source": r.source, "notice_id": nid,
                   "amount": paid.get(nid, {}).get(cid, ZERO) if linked else r.amount,
                   "alloc_amount": r.alloc_amount, "alloc_order": r.alloc_order, "split_count": len(links.get(nid, []))}
        if include_dates:
            payment["date"] = split_dates.get((nid, cid), dates.get(nid) or "") if linked else r.pay_date
        out[cid].append(payment)
    return out


def project_id_by_key(s: Session, project_key: str) -> int | None:
    """**仓库名 → 档案 id**（写动作要 id，而前后端之间「项目」一律以**仓库名**为键 · §2.7.4）。

    ⚠️ 这是"键 → 内部 id"的**唯一**翻译口；返回 `None` = 查不到（调用方必须**显式报错**，⛔ 不静默）。
    """
    key = str(project_key or "").strip()
    if not key:
        return None
    project = PS.warehouse_index(s).get(key)
    return project.id if project else None


def project_choices(s: Session) -> list[dict]:
    """「项目」筛选 / 新增合同的候选（键 = 仓库名 · 展示名另给）—— 同 `MOD-09` 的口径：**唯一出口**。"""
    # 保留本视图原有ord/id顺序和全部档案（含无仓库行）。
    rows = sorted(PS.all_projects(s), key=lambda p: (p.ord, p.id))
    return [
        {"key": str(p.warehouse_name or ""), "display": str(getattr(p, "display_name", "") or p.warehouse_name or "")}
        for p in rows
    ]


# ============================================================ 写动作（`M5-4`）
# ⚠️ 本层只落库、**不写判定**：三态归一走 `domain.normalize_tag`、子表校验走
#   `domain.invoice_problem` / `payment_problem`（调用方 = `service`）⇒ ⛔ 别在这里再判一遍。
# ⚠️ 白名单之外的列**一律不改**（`EDITABLE_COLS`）—— 防"顺手改了金额 / 三态"绕过各自出口。

#: 可手改列的白名单（判据 `001-12`「三列 ＋ 备注可手改并落值」）。
#: ⭐⭐ **2026-09-26 用户裁定收窄**（他的原话："实际集采台账上能被手改的很少"）：只留**界面上
#:   真给了入口的列** = "Excel 的地盘"这 6 列（材料名 / 付款方式 / 备注 / 存档三列，与台账页那几格一一对应）。
#:   ⛔ **i8 的事实列**（合同日期 / 供应商 / 甲方单位）不在其中：界面上本来**没有入口**，而放行它
#:      = 任何一条接口调用都能改 i8 的事实。TAIL-313已审核日期通过专项事务保护，界面仍无手改入口。
#:   ⛔ **合同金额 / 贸易公司两列**也不在其中：它们的写入口归**抓取**（按甲方类型分叉）与
#:      历史Excel补值入口已归档；既有供应商价继续保留。
#:      ⚠️ 2026-09-19 曾把它放进来（"合同金额可能不对"）——现按 2026-09-26 的口径移出：
#:        界面上没有那一格可填，留着它只会让人误以为"能改"。
#: ⚠️ **三态不在其中** —— 它有专门出口 `set_tag` / `set_tags`（标记与编辑分开，免得互相绕过）。
#: 历史Excel导入已归档；当前编辑白名单只服务正常集采业务。
#:    ⇒ 改一边必须改另一边，⛔ 别只改这里。
EDITABLE_COLS: tuple[str, ...] = (
    "material_name", "remark", "arch", "arch_no", "ret_date", "payment_term", "payment_method",
)


def insert_contract(s: Session, *, project_id: int, contract_date: str = "",
                    material_name: str = "", supplier: str = "", contract_amt=0,
                    trade_co=None, trade_contract_amt=None, tag: str = TAG_IN,
                    remark: str = "", payment_term: str = "", payment_method: str = "") -> JcContract:
    """手工新增合同 ⇒ **真的建档**（判据 `ACC-JC-UI-001/001-13`）。

    ⚠️ 三态由**调用方**给（`service.act_add_contract` 按"手工新增 ⇒ 纳入台账"填，见判据 `001-07`）
    —— 本层⛔ 不替业务拍默认值。
    """
    row = JcContract(
        project_id=int(project_id),
        contract_date=str(contract_date or "")[:10],
        material_name=str(material_name or "")[:128],
        supplier=str(supplier or "")[:128],
        contract_amt=Decimal(str(contract_amt or 0)),
        trade_co=(str(trade_co) if trade_co not in (None, "") else None),
        trade_contract_amt=(Decimal(str(trade_contract_amt))
                            if trade_contract_amt not in (None, "") else None),
        tag=str(tag or TAG_IN),
        payment_term=payment_term,
        payment_method=payment_method,
        remark=str(remark or "")[:255],
    )
    s.add(row)
    s.flush()
    return row


def set_tag(s: Session, contract_id: int, tag: str) -> int:
    """单条三态标记 ⇒ 受影响行数（`0` = 没这条合同）。判据 `ACC-JC-FETCH-001/001-03`。"""
    row = s.get(JcContract, int(contract_id))
    if row is None:
        return 0
    row.tag = str(tag)
    s.flush()
    return 1


def set_tags(s: Session, contract_ids, tag: str) -> list[int]:
    """**批量**三态标记 ⇒ **实际改到的 id 列表**（判据 `001-05`）。

    ⭐ 那条判据的三件事都由本函数保证：
    ① **只作用于给定 id**（`WHERE id IN (...)`）；
    ② **不新建 / 不删除**任何行（只改 `tag`）⇒ **行数不变**；
    ③ 返回 `affected` ⇒ **壳拿它清空勾选**（⛔ 不是"清空所有勾选"，是清掉刚标过的那些）。
    """
    ids = [int(i) for i in (contract_ids or ())]
    if not ids:
        return []
    rows = list(s.execute(select(JcContract).where(JcContract.id.in_(ids))).scalars())
    for r in rows:
        r.tag = str(tag)
    s.flush()
    return [int(r.id) for r in rows]


def update_contract(s: Session, contract_id: int, **cols) -> int:
    """按**白名单**改主表列（判据 `001-12`「三列 ＋ 备注可手改并落值」）⇒ 受影响行数。

    ⛔ 非白名单键一律忽略（含三态 —— 它走 `set_tag`）；⚠️ **传了空串 = 清空**（与"没传"不同：
    没传的键**不动**）⇒ 调用方只传要改的列。
    """
    row = s.get(JcContract, int(contract_id))
    if row is None:
        return 0
    for key, val in (cols or {}).items():
        if key not in EDITABLE_COLS:
            continue
        if key in ("contract_amt", "trade_contract_amt"):
            if val in (None, ""):
                val = None if key == "trade_contract_amt" else Decimal("0")
            else:
                val = Decimal(str(val))
        setattr(row, key, val)
    s.flush()
    return 1


def insert_invoice(s: Session, *, contract_id: int, kind: str, invoice_date: str, amount) -> JcInvoice:
    """发票子表增行（供应商 / 贸易公司**同款**）—— 校验在 `domain.invoice_problem`（调用方先判）。"""
    row = JcInvoice(contract_id=int(contract_id), kind=str(kind),
                    invoice_date=str(invoice_date or "")[:10], amount=Decimal(str(amount or 0)))
    s.add(row)
    s.flush()
    return row


def delete_invoice(s: Session, invoice_id: int) -> int:
    """发票子表删行 ⇒ 受影响行数（`0` = 没有这条）。"""
    row = s.get(JcInvoice, int(invoice_id))
    if row is None:
        return 0
    s.delete(row)
    s.flush()
    return 1


def insert_payment(s: Session, *, contract_id: int, pay_date: str, amount,
                   source: str = SRC_MANUAL, notice_id=None, alloc_amount: Decimal | None = None, alloc_order: int = 0) -> JcPayment:
    """新增手工付款或通知书关联，同一合同与通知书组合唯一。"""
    row = JcPayment(contract_id=int(contract_id), pay_date=str(pay_date or "")[:10],
                    amount=Decimal(str(amount or 0)), source=str(source),
                    alloc_amount=alloc_amount, alloc_order=alloc_order,
                    notice_id=(int(notice_id) if notice_id not in (None, "") else None))
    s.add(row)
    s.flush()
    return row


def delete_payment(s: Session, payment_id: int) -> int:
    """付款子表删行 ⇒ 受影响行数。"""
    row = s.get(JcPayment, int(payment_id))
    if row is None:
        return 0
    s.delete(row)
    s.flush()
    return 1


def count_contracts(s: Session) -> int:
    """全表合同行数 —— 判据 `001-05`「**不改行数**」要**独立复算**时用它（⛔ 不靠接口自证）。"""
    return int(s.execute(select(func.count()).select_from(JcContract)).scalar_one())


# ---------------------------------------------------------- 子表操作回执（幂等键 = request_id）
#
# ⚠️ 本层只做**取 / 落**，判定（键冲突、账号归属、动作不认识）一律在 `service`。

def lock_subtable_operations(s: Session) -> None:
    """把同一事务里的子表操作串行化 —— 同一 `request_id` 的并发重复提交只能有一个真正落库。

    ⚠️ 用事务级 advisory lock（本模块**占 411**；`384` = 历史账号锁、`406` = 过程资料、`419` = 配置）
       —— 三处工具都只在 `postgresql` 下执行 ⇒ sqlite 内存库测试不炸（那些库也没这张表）。
    ⚠️ 锁的是**整个子表操作域**（不是一个 `request_id`）：`request_id` 是新生成的，锁它没有意义
       （两个并发请求本来就是**两个不同的** `request_id`，锁各自等于不锁）。
    """
    if s.get_bind().dialect.name == 'postgresql':
        s.connection().exec_driver_sql('SELECT pg_advisory_xact_lock(%s, %s)', (411, 0))


def subtable_operation_by_request(s: Session, request_id: str) -> JcSubtableOperation | None:
    """按 `request_id` 取回执（**全库唯一**）—— ⛔ 不按账号过滤：账号判定在调用方。"""
    key = str(request_id or "").strip()
    if not key:
        return None
    return s.execute(
        select(JcSubtableOperation).where(JcSubtableOperation.request_id == key)
    ).scalars().first()


def subtable_operation_of_account(s: Session, *, account: str, request_id: str) -> JcSubtableOperation | None:
    """按 **账号 ＋ `request_id`** 取回执 —— 别的账号读同一个键一律"没有"。

    ⚠️ 未登录（`account` 空串）一律取不到：回执只回给**当初写入它的那个账号**。
    """
    who = str(account or "").strip()
    if not who:
        return None
    row = subtable_operation_by_request(s, request_id)
    return row if row is not None and str(row.account or "") == who else None


def insert_subtable_operation(s: Session, *, request_id: str, account: str, action: str,
                              contract_id: int = 0, row_id: int = 0,
                              request_hash: str, result: dict) -> JcSubtableOperation:
    """落一条子表操作回执（**与业务变更同事务** —— 调用方必须在同一 `session` 里先落业务行）。

    ⚠️ `request_id` 带全库唯一键 ⇒ 并发下真撞了数据库会直接拒；服务层先用 advisory lock 串行化，
       让"先查后写"在并发下也成立。
    """
    row = JcSubtableOperation(
        request_id=str(request_id or "").strip(), account=str(account or "").strip(),
        action=str(action or ""), contract_id=int(contract_id or 0), row_id=int(row_id or 0),
        request_hash=str(request_hash or ""), result=dict(result or {}),
    )
    s.add(row)
    s.flush()
    return row


# ============================================================ 抓取落库（`M5-6`）

#: 「**抓取会刷新**」的列 —— i8 的事实；已审核锁定的合同日期除外（TAIL-313）。
#: ⛔ 人工字段（三态 / 存档三列 / 备注 / 付款方式）**不在其中**：那是人的地盘，重抓不许动
#:   （判据 `ACC-JC-FETCH-001/001-09`「再次导入**不覆盖旁路字段**」）。
#: ⭐ `bill_name`（i8 单据名原文）**在列里**：它是 i8 的原文、不是人的地盘 ⇒ 重抓要刷新它。
#:   ⚠️ 2026-09-19 补 —— 原先没带上它 ⇒ 落库时**静默丢掉原文**（材料名/供应商从此无法回溯）。
#: ⭐ 2026-09-20（`M5-6b`）补 `party_name`（甲方单位）—— 它是"金额落哪一列"的判据（见下）。
FETCH_COLS: tuple[str, ...] = ("contract_date", "supplier", "bill_name", "party_name", "approve_status")

#: ⭐⭐ 「**空才填**」的列（`M5-6b` · 用户 2026-09-20 口径）—— 人工可改，**已有值就绝不覆盖**：
#:   - `material_name`：i8 的 `ItemName` **有错**（实测确有 `g'c` / `hong's模板` 这种），用户会**逐一手改**
#:     ⇒ 重抓把它覆盖掉 = 抹掉人工劳动（这就是用户那句"**已经不为空就不要被覆盖**"）。
FETCH_ONLY_WHEN_BLANK: tuple[str, ...] = ("material_name",)

#: ⭐⭐ 「**按甲方类型分叉**」的列（`M5-6b`）—— 它们的刷法**取决于这张合同的甲方是不是贸易公司**，
#:   判据在 `upsert_fetched_contracts` 里（⛔ 不能像 `FETCH_COLS` 那样无脑刷）。
#:   | 列 | 正常甲方 | 贸易公司甲方 |
#:   |---|---|---|
#:   | `contract_amt`（**锚点** · 供应商价） | i8 刷新 | ⛔ **绝不自动动**（人工从 Excel 供应商线补） |
#:   | `trade_contract_amt`（贸易公司的价） | 空 | **首次写** i8 的值（那正是贸易公司价），之后不动 |
#:   | `trade_co`（贸易公司名） | 空 | **首次写**（= 甲方单位名） |
FETCH_BY_PARTY_COLS: tuple[str, ...] = ("contract_amt", "trade_contract_amt", "trade_co")


def payments_of_notice(s: Session, notice_id: int) -> list[JcPayment]:
    return list(s.scalars(select(JcPayment).where(JcPayment.notice_id == notice_id)
                          .order_by(JcPayment.alloc_order, JcPayment.id)))


def payment_of_notice(s: Session, notice_id: int) -> JcPayment | None:
    return next(iter(payments_of_notice(s, notice_id)), None)


def existing_contract_nos(s: Session, nos: list[str]) -> set[str]:
    """给定一批合同编号 ⇒ **库里已存在的**那些（`set`）—— `M5-6` 增量补材料名用。

    ⚠️ **一次查完**（⛔ 不逐条 `one_by_no` = N+1）：抓取时动辄几百条，逐条查会把"省下来的时间"还回去。
    ⚠️ 空串 / 空白编号**不参与**（它们本来就不落库，见 `upsert_fetched_contracts`）。
    """
    wanted = [str(n or "").strip() for n in (nos or ())]
    wanted = [n for n in wanted if n]
    if not wanted:
        return set()
    stmt = select(JcContract.contract_no).where(JcContract.contract_no.in_(wanted))
    return {str(x) for x in s.execute(stmt).scalars() if x}


def one_by_no(s: Session, contract_no: str, *, for_update: bool = False) -> JcContract | None:
    """按**合同编号**取一行（`M5-6` 的**幂等键**）。空编号 ⇒ `None`（不参与幂等）。"""
    no = str(contract_no or "").strip()
    if not no:
        return None
    stmt = select(JcContract).where(JcContract.contract_no == no)
    if for_update:
        # 与日期修正串行，并刷新当前 Session 已缓存的旧日期/保护状态。
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return s.execute(stmt).scalars().first()


def upsert_fetched_contracts(s: Session, *, project_id: int, rows: list[dict]) -> dict:
    """增量落库并返回统计及本批合同的 i8 字段与写入结果。

    ⭐ 幂等键 = **`contract_no`**（i8 的 `BillNo`）：

    - 没编号 ⇒ **跳过并计数**（⛔ 静默丢弃 —— 与 `API-04` 取数层同一口径）；
    - **不存在** ⇒ 新增，两态 = 「**纳入台账**」（`TAIL-97`：抓来即纳入，与手工新增**同一个默认值**）；
    - **已存在** ⇒ 只刷 `FETCH_COLS` ＋ 按 `domain.tag_after_fetch` 归一
      ⇒ 已审核锁定的日期保留，其余日期含空值仍以 i8 为准；其他字段正常同步。
      ⇒ ⛔ **不碰**存档三列 / 备注 / 付款方式 / 贸易公司（人的地盘），
        ⛔ 也**不许**把人工标的「不纳入」改回来（判据 `001-10` 的铁律）。
    """
    inserted = refreshed = skipped = changed = 0
    items = []
    for row in rows or ():
        no = str(row.get("contract_no") or "").strip()
        if not no:
            skipped += 1
            continue
        cur = one_by_no(s, no, for_update=True)
        i8_amount = try_money(row.get("contract_amt"))
        _amt = i8_amount if i8_amount is not None else ZERO
        _party = str(row.get("party_kind") or KIND_PARTY_UNKNOWN)
        _is_trade = _party == KIND_PARTY_TRADE
        _party_name = str(row.get("party_name") or "")[:128]
        approve_status = row.get("approve_status")
        if cur is None:
            s.add(JcContract(
                contract_no=no,
                approve_status=approve_status,
                project_id=int(project_id),
                contract_date=str(row.get("sign_date") or "")[:10],
                material_name=str(row.get("material_name") or "")[:128],
                supplier=str(row.get("supplier_name") or "")[:128],
                party_name=_party_name,                # ⭐ i8 的甲方单位（判据列）
                # ⭐⭐ **金额落位**（`M5-6b`）：贸易公司合同 ⇒ i8 这个价是**贸易公司的价**
                #    ⇒ 落 `trade_contract_amt`，而 `contract_amt`（**锚点** · 真供应商价）
                #    **留 0 等人从 Excel 供应商线补**（i8 里根本没有那个数）。
                contract_amt=Decimal("0") if _is_trade else _amt,
                trade_co=(_party_name or None) if _is_trade else None,
                trade_contract_amt=(_amt if _is_trade else None),
                bill_name=str(row.get("bill_name") or "")[:255],   # ⭐ i8 原文（可回溯）
                tag=TAG_IN,                            # ⭐ `TAIL-97`：新抓的默认「纳入台账」
                remark=str(row.get("remark") or "")[:255],
            ))
            inserted += 1
            status = "inserted"
        else:
            # ① 已审核锁定的日期保留；其他事实列与未锁定日期沿用原刷新策略（含空值）。
            for key, val in (("contract_date", str(row.get("sign_date") or "")[:10]),
                             ("supplier", str(row.get("supplier_name") or "")[:128]),
                             ("bill_name", str(row.get("bill_name") or "")[:255]),
                             ("party_name", _party_name),
                             ("approve_status", approve_status)):
                if key in FETCH_COLS:
                    if key == "contract_date" and cur.contract_date_locked:
                        continue
                    if key == "approve_status" and val is None:
                        continue
                    setattr(cur, key, val)
            # ② **空才填**的列：有人工值就留住（用户手改过 i8 的错材料名）
            _mat = str(row.get("material_name") or "")[:128]
            if _mat and not str(cur.material_name or "").strip():
                cur.material_name = _mat
            # ③ ⭐⭐ **按甲方类型分叉**（这一支写错 = 金额落错列**且不报错**）：
            if _is_trade:
                # 贸易公司合同：i8 这个价 ⇒ `trade_contract_amt`（**首次**写；之后不动，那是人的地盘）；
                # ⛔⛔ **绝不碰 `contract_amt`** —— 那是用户从 Excel 供应商线补的**真供应商价**，
                #      被覆盖 = 把人工劳动抹掉，而且**下次抓取才发现**（典型静默出错）。
                if not str(cur.trade_co or "").strip():
                    cur.trade_co = _party_name or cur.trade_co
                if cur.trade_contract_amt is None:
                    cur.trade_contract_amt = _amt
            else:
                # 正常甲方 **以及 `unknown`**（未指定）⇒ 金额落 `contract_amt`。
                # ⚠️ 为什么 `unknown` 也按"正常"走：这个选择是**可逆**的（金额就在正常合同的落点，
                #    用户指定成贸易公司后一眼能看见、也好还原）；反之若按贸易公司落
                #    ⇒ 会把供应商价塞进 `trade_contract_amt`，更难发现也更难还原。
                #    ⇒ 但 `unknown` **必须在回执/页面里报出来**（见 `fetch_service` 与分类页）。
                cur.contract_amt = _amt
            # ⭐ 判据 `001-10`「抓取**不覆盖已人工标记的行**」= 这里只做"归一"：
            #    人工标的「不纳入」⇒ 原样保留；其余（含新抓的）一律「纳入台账」。
            cur.tag = D.tag_after_fetch(cur.tag)
            refreshed += 1
            modified = s.is_modified(cur, include_collections=False)
            changed += int(modified)
            status = "updated" if modified else "unchanged"
        items.append({
            "contract_no": no,
            "project_name": str(row.get("project_name") or ""),
            "bill_name": str(row.get("bill_name") or ""),
            "material_name": str(row.get("material_name") or ""),
            "supplier_name": str(row.get("supplier_name") or ""),
            "contract_date": str(row.get("sign_date") or "")[:10],
            "i8_amount": str(i8_amount) if i8_amount is not None else None,
            "approval_status": approve_status,
            "status": status,
        })
    s.flush()
    return {"inserted": inserted, "refreshed": refreshed, "changed": changed, "skipped": skipped, "items": items}


def reconcile_missing_contracts(
    s: Session,
    *,
    returned_nos: set[str],
    since: str,
    complete_scope: bool,
) -> list[dict]:
    """核对本次完整抓取范围内在上游消失的集采合同：仅打标、绝不物理删除；重抓再出现自动消标。"""
    projects = PS.warehouse_index(s)
    wh_by_id = {int(p.id): str(p.warehouse_name) for p in projects.values()}
    rows = s.execute(select(JcContract).order_by(JcContract.contract_date, JcContract.id)).scalars().all()

    for row in rows:
        no = str(row.contract_no or "").strip()
        if no and no in returned_nos and getattr(row, "missing_in_i8", False):
            row.missing_in_i8 = False

    if not complete_scope or not returned_nos:
        s.flush()
        return []

    missing_items: list[dict] = []
    for row in rows:
        no = str(row.contract_no or "").strip()
        if not no:
            continue
        if since:
            if bool(getattr(row, "contract_date_locked", False)):
                continue
            cdate = str(row.contract_date or "")
            if not cdate or cdate < since:
                continue
        if no in returned_nos:
            continue
        row.missing_in_i8 = True
        missing_items.append({
            "id": int(row.id),
            "contract_no": no,
            "project_name": wh_by_id.get(int(row.project_id), ""),
            "bill_name": str(row.bill_name or ""),
            "material_name": str(row.material_name or ""),
            "supplier_name": str(row.supplier or ""),
            "contract_date": str(row.contract_date or ""),
            "contract_amt": format(try_money(row.contract_amt) or ZERO, ".2f"),
        })
    s.flush()
    return missing_items


# ============================================================ 甲方单位分类（`M5-6b`）

def list_party_kinds(s: Session) -> list[dict]:
    """全部甲方分类（未指定排前面 —— 那批是**要人去指定**的）—— 页面用。"""
    rows = s.execute(select(JcPartyKind)).scalars().all()
    out = [{"name": str(r.name), "kind": str(r.kind),
            "kind_name": PARTY_KIND_NAMES.get(str(r.kind), str(r.kind))} for r in rows]
    out.sort(key=lambda d: (d["kind"] != KIND_PARTY_UNKNOWN, d["name"]))
    return out


def party_kind_map(s: Session) -> dict[str, str]:
    """`甲方全名 -> 类型` —— ⚠️ **一次查完**（⛔ 不逐条查 = N+1；抓取时几百条都要问）。"""
    return {str(r.name): str(r.kind) for r in s.execute(select(JcPartyKind)).scalars()}


def ensure_party_kinds(s: Session, names: list[str]) -> list[str]:
    """把**没见过的**甲方登记成 `unknown` ⇒ 返回**新登记的**名字（供回执报出，⛔ 禁静默）。

    ⭐ 这是"**未知甲方自动露头**"的机器化落点：抓取遇到新甲方 ⇒ 先落一行 `unknown`
      ⇒ 分类页列出来**等人指定**；⛔ 绝不静默当成"正常"（那会把贸易公司的价落错列）。
    """
    known = {str(x) for x in s.execute(select(JcPartyKind.name)).scalars()}
    added: list[str] = []
    for raw in names or ():
        nm = str(raw or "").strip()
        if not nm or nm in known:
            continue
        s.add(JcPartyKind(name=nm[:128], kind=KIND_PARTY_UNKNOWN))
        known.add(nm)
        added.append(nm)
    if added:
        s.flush()
    return added


def set_party_kind(s: Session, name: str, kind: str) -> bool:
    """指定某甲方的类型（不存在就建）⇒ 是否落库。⛔ 类型合法性由调用方（`service`）先判。"""
    nm = str(name or "").strip()
    if not nm:
        return False
    row = s.get(JcPartyKind, nm[:128])
    if row is None:
        s.add(JcPartyKind(name=nm[:128], kind=kind))
    else:
        row.kind = kind
    s.flush()
    return True


__all__ = [
    "list_contracts", "contract_of", "invoices_of", "payments_of",
    "invoices_of_many", "payments_of_many", "project_choices",
    "payments_of_notice", "link_details_by_notice", "allocations_by_notice", "effective_flows",
    "project_id_by_key",
    "EDITABLE_COLS", "insert_contract", "set_tag", "set_tags", "update_contract",

    "insert_invoice", "delete_invoice", "insert_payment", "delete_payment", "count_contracts",
    "lock_subtable_operations", "subtable_operation_by_request", "subtable_operation_of_account",
    "insert_subtable_operation",
    "FETCH_COLS", "FETCH_ONLY_WHEN_BLANK", "FETCH_BY_PARTY_COLS",
    "one_by_no", "existing_contract_nos", "upsert_fetched_contracts", "payment_of_notice",
    "list_party_kinds", "party_kind_map", "ensure_party_kinds", "set_party_kind",
]


# ==================================================== TAIL-93 · 抓取记录的标记 ＋ 未走完读回


#: 集采抓取运行记录的标记，用于按来源核对批次。
JC_FETCH_MARK = "jc_fetch"

#: 找"最近一次集采抓取"时**最多回看**多少条运行记录（技术台账，量很小；够用即可）
LOOKBACK = 50


def fetch_detail(**extra) -> dict:
    """集采抓取**每条运行记录**的 `detail`（**写侧唯一出口**）：一律带标记 ＋ 本次的附加字段。

    ⚠️ **三种结局都必须写**（i8 取数/同步失败 · 抓取成功但有未走完 · 全走完）—— 漏掉任何一条，
       "最近一次"就指不住，读侧会掉回**更早**的记录 ⇒ 那正是付款侧 `TAIL-41` 踩过的坑：
       **抓取成功之后仍摆着上一次的未命中清单**，用户对着已解决的清单白干。
    """
    return {JC_FETCH_MARK: True, **extra}


def fetch_receipt(run) -> dict:
    detail = run.detail
    return {
        "id": run.id,
        "started_at": run.started_at.isoformat(timespec="seconds"),
        "duration_seconds": (run.finished_at - run.started_at).total_seconds() if run.finished_at else None,
        "status": run.status,
        "matched": run.success_count,
        "scope": detail.get("jc_scope"),
        "summary": detail.get("jc_summary"),
        "matched_items": detail.get("jc_matched_items"),
        "matched_items_total": detail.get("jc_matched_items_total"),
        "sync_warning": detail.get("jc_sync_warning"),
        "ignored_projects": detail.get("jc_ignored_projects"),
        "unsettled": detail.get("jc_unsettled"),
        "ignored": detail.get("jc_ignored"),
        "unsettled_count": detail.get("jc_unsettled_count"),
        "ignored_count": detail.get("jc_ignored_count"),
        "missing_count": detail.get("jc_missing_count"),
        "missing_items": detail.get("jc_missing_items"),
    }


def latest_unsettled(session: Session, *, run_id: int | None = None) -> list[dict]:
    """**最近一次集采抓取**带的「归属未走完」清单（`TAIL-93` 弹窗的数据源）。

    ⚠️⚠️ **只认最近一次**（与付款侧 `mod03_notice.repository.latest_unresolved` **同一条口径**）：
       只认「最近一条带 `JC_FETCH_MARK` 标记的记录」—— 它没带清单 ⇒ **返回空**，⛔ **不回溯更早的记录**。
    ⚠️ 清单里存的是**当时的判定** ⇒ 调用方必须按**当前档案现算**（`mod03_notice.domain.still_unsettled`）。
    ⛔ 这里**不暂存任何合同数据**（口径同付款侧：补完词**再抓一次**，库里不留半成品）。
    """
    from app.mod02_i8 import service as records
    if run_id is not None:
        run = records.marked_fetch(session, JC_FETCH_MARK, run_id=run_id)
        return list(run.detail.get("jc_unsettled") or []) if run else []
    recs = records.recent_records(session, run_type="fetch", limit=LOOKBACK)
    # ⚠️ 离线桩不处理 `order_by` ⇒ 再显式按 id 倒序一次（真库本来有序 ⇒ 语义不变）
    for r in sorted(recs, key=lambda x: getattr(x, "id", 0) or 0, reverse=True):
        detail = getattr(r, "detail", None) or {}
        if not isinstance(detail, dict) or not detail.get(JC_FETCH_MARK):
            continue                       # 不是集采抓取的记录（材料侧 / 付款侧）⇒ 跳过
        return list(detail.get("jc_unsettled") or [])
    return []


__all__ = ["JC_FETCH_MARK", "LOOKBACK", "fetch_detail", "latest_unsettled"]


def ignored_rules(s: Session) -> list[JcIgnoreRule]:
    return list(s.scalars(select(JcIgnoreRule).where(
        JcIgnoreRule.active.is_(True),
    ).order_by(JcIgnoreRule.id.desc())))


def lock_ignored_rules(s: Session, *, writing: bool = False) -> None:
    """串行去重，并保持抓取最终校验到提交之间的规则版本一致。"""
    if s.get_bind().dialect.name == "postgresql":
        statement = ("LOCK TABLE jc_ignore_project IN SHARE ROW EXCLUSIVE MODE" if writing
                     else "LOCK TABLE jc_ignore_project IN SHARE MODE")
        s.connection().exec_driver_sql(statement)


def ignore_rule_payload(row: JcIgnoreRule) -> dict:
    return {
        "id": row.id, "kind": row.kind, "name_full": row.name_full,
        "contract_no": row.contract_no, "bill_name_keyword": row.bill_name_keyword,
        "reason": row.reason, "operator": row.operator,
        "created_at": row.created_at.strftime("%Y-%m-%d %H:%M") if row.created_at else "",
    }


def list_ignored(s: Session) -> list[dict]:
    return [ignore_rule_payload(row) for row in ignored_rules(s)]


def add_ignored(s: Session, *, kind: str = "project", name_full: str = "", contract_no: str = "",
                bill_name_keyword: str = "", reason: str = "", operator: str = "") -> dict:
    if kind not in {"project", "contract", "keyword"}:
        raise MustReportError("请选择剔除规则类型")
    name = name_full.strip() if kind != "contract" else ""
    number = contract_no.strip() if kind == "contract" else ""
    keyword = bill_name_keyword.strip() if kind == "keyword" else ""
    project = norm_full_name(name)
    if kind != "contract" and not project:
        raise MustReportError("请填写 i8 项目全名")
    if kind == "contract" and not number:
        raise MustReportError("请填写完整合同编号")
    if kind == "keyword" and not keyword:
        raise MustReportError("请填写单据名关键词")
    reason = reason.strip()
    if len(name) > 512 or len(number) > 64 or len(keyword) > 512 or len(reason) > 255:
        raise MustReportError("剔除条件或原因超过允许长度")

    lock_ignored_rules(s, writing=True)
    for row in ignored_rules(s):
        if (row.kind, norm_full_name(row.name_full), row.contract_no, row.bill_name_keyword) == (
            kind, project, number, keyword,
        ):
            return {"id": row.id, "reused": True}
    obj = JcIgnoreRule(kind=kind, name_full=name, contract_no=number, bill_name_keyword=keyword,
                       reason=reason, operator=operator, active=True)
    s.add(obj)
    s.flush()
    return {"id": obj.id, "reused": False}


def delete_ignored(s: Session, *, ignore_id: int) -> None:
    lock_ignored_rules(s, writing=True)
    s.execute(delete(JcIgnoreRule).where(JcIgnoreRule.id == ignore_id, JcIgnoreRule.active.is_(True)))


def links_by_notice(session, notice_ids: list[int] | None = None) -> dict[int, list[int]]:
    """一次读取通知书到合同关联；None 全量，空集合不查询。"""
    if notice_ids is not None and not notice_ids:
        return {}
    grouped: dict[int, list[int]] = {}
    stmt = select(JcPayment.notice_id, JcPayment.contract_id).where(JcPayment.notice_id.is_not(None))
    if notice_ids is not None:
        stmt = stmt.where(JcPayment.notice_id == any_ids(notice_ids))
    for nid, cid in session.execute(stmt.order_by(JcPayment.alloc_order, JcPayment.id)).all():
        if nid is not None:
            grouped.setdefault(int(nid), []).append(int(cid))
    return grouped


def linked_suppliers(session, notice_ids: list[int] | None = None) -> dict[int, str]:
    """关联后的供应商由合同决定；批量读取，不改写历史通知书。"""
    if notice_ids is not None and not notice_ids:
        return {}
    stmt = select(JcPayment.notice_id, JcContract.supplier).join(
        JcContract, JcPayment.contract_id == JcContract.id).where(JcPayment.notice_id.is_not(None))
    if notice_ids is not None:
        stmt = stmt.where(JcPayment.notice_id == any_ids(notice_ids))
    result = {}
    for nid, supplier in session.execute(stmt.order_by(JcPayment.alloc_order, JcPayment.id)):
        result.setdefault(int(nid), str(supplier or '').strip())
    return result


def link_details_by_notice(session, notice_ids: list[int] | None = None) -> dict[int, list[dict]]:
    if notice_ids is not None and not notice_ids:
        return {}
    stmt = (select(JcPayment.notice_id, JcPayment.contract_id, JcPayment.alloc_amount, JcPayment.alloc_order,
                   JcContract.contract_no, JcContract.supplier, JcContract.tag, JcContract.material_name)
            .join(JcContract, JcPayment.contract_id == JcContract.id).where(JcPayment.notice_id.is_not(None))
            .order_by(JcPayment.alloc_order, JcPayment.id))
    if notice_ids is not None:
        stmt = stmt.where(JcPayment.notice_id == any_ids(notice_ids))
    grouped: dict[int, list[dict]] = {}
    for row in session.execute(stmt):
        item = row._asdict()
        grouped.setdefault(item.pop("notice_id"), []).append(item)
    return grouped
