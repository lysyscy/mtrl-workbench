"""`MOD-11` 集采台账 · **域内核**（纯函数：不连库、不写路由）。

口径主人（**只引用、不复述取值**）：
- 《说明书》**§6.4.1** —— 合同主表 **19 字段**清单（其中 3 个 = 子表合计、2 个 = 系统自动算 ⇒ **不落库**）；
- **§6.4.2** —— 发票子表：两张**同款同规则**（供应商 / 贸易公司），字段 = **「发票日期 ＋ 金额」**；
  日期**必填**（发票要能对上所属期）· 金额**必须 > 0、不设上限**；
- **§6.4.3** —— 付款子表：0/1/N · 每条**标明来源**（手工 / 付款域引用）；
- **§6.4.4** —— **欠款 = 结算 − 付款** · **合同级实时、不拆月度**；
- **§6.5.3** —— **两态**（`纳入台账` / `不纳入`）· ⭐ **抓来即「纳入台账」**（`TAIL-97` 2026-09-25 取消
  「待确认」）· ⛔ **人工标记不被抓取覆盖**（"标了不纳入就不许改回来"这条铁律**保留**）；
- **§6.6.2** —— 单合同引用不校验金额，多合同分配合计须等于审批金额；
- **§2.7.4** —— 项目**候选键 = 仓库名**（比较 / 筛选一律用它）。

[用户2026-10-23] 账期与合同付款方式独立维护，其余条件保留备注；旧method仅作历史兼容。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import combinations
import hashlib
import json
import re
from typing import Any, Literal

from app.mod05_flow.models import PAY_METHODS
from app.core.money import ZERO, amount_text, require_positive, sub_money, sum_money, to_money
from app.core.timing import parse_iso_date
from app.mod11_jc.models import (
    KIND_SUPPLIER,
    KIND_TRADE,
    TAG_IN,
    TAG_OUT,
    TAGS,
)

MSG_BAD_AMOUNT = "金额不合法：必须是大于 0 的数字（不设上限），已保留原值"
MSG_NEED_DATE = "日期必填：发票要能对上所属期（默认取系统当日，可改）"

#: 集采台账**表头** —— ⭐ **列的唯一主人**（`TAIL-298`）：屏幕表头 / 屏幕行为表（隐藏·钉列）
#:   与 Excel 导出**一律从它派生**，⛔ 壳里不再另写一份列字面量、导出也不另写一份列清单。
#  ⚠️ 顺序即口径（`ACC-JC-UI-001/001-12` 钉着"三列紧贴操作列左侧"），别按"好看"重排。
#: ⭐ `key` = 列的**稳定身份**：壳的屏幕行为表按它定位（`web/shell/pages-b.js` 的
#:   `JC_HIDE_IDS` / `JC_PIN_IDS` —— 隐藏与钉列**各一条 id 清单**），⛔ 不按列号 ——
#:   加一列 / 调列序**不该**改行为，列号那套正是 `TAIL-298` 要治的静默错位。
#:   ⇒ 行为表里写错的 id 在这里找不到 ⇒ 判据当场红（`tests/test_ux_pages.py::001-61`）。
#: ⭐ `export_label`（可选）= **Excel 表头的字**（缺省 = `label`）：屏幕上带「（自动）」「（自由文本）」
#:   这类**屏内注解**，导出**不带**（Excel 里那是噪声）—— 见 `report_export/jc_export.py`。
JC_COLUMNS: tuple[dict[str, Any], ...] = (
    {"key": "project_seq", "label": "序号", "type": "text"},   # 项目内动态号（TAIL-290）＝行字典 / 导出的同名键
    {"key": "date", "label": "合同日期", "type": "date"},
    {"key": "material", "label": "材料名", "type": "text"},
    {"key": "contract_no", "label": "合同编号", "type": "text"},
    {"key": "approve_status", "label": "审批状态", "type": "tag"},
    {"key": "supplier", "label": "供应商", "type": "text"},
    {"key": "contract_amt", "label": "合同金额", "type": "num"},
    {"key": "inv_sum", "label": "发票金额", "type": "num"},          # = 供应商发票子表合计（派生）
    {"key": "trade_co", "label": "贸易公司名", "type": "text"},
    {"key": "trade_contract_amt", "label": "贸易公司合同金额", "type": "num"},
    {"key": "trade_inv_sum", "label": "贸易公司发票金额", "type": "num"},  # = 贸易发票子表合计（派生）
    {"key": "settle", "label": "结算金额（自动）", "export_label": "结算金额", "type": "num"},    # 系统自动算
    {"key": "pay_sum", "label": "付款金额", "type": "num"},           # = 付款子表合计（派生）
    {"key": "debt", "label": "欠款金额（自动）", "export_label": "欠款金额", "type": "num"},      # 系统自动算
    {"key": "payment_term", "label": "账期", "type": "text"},
    {"key": "payment_method", "label": "合同付款方式", "type": "text"},
    {"key": "remark", "label": "备注", "type": "text"},
    {"key": "tag", "label": "三态", "type": "tag"},
    {"key": "arch", "label": "合同存档情况", "type": "tag"},
    {"key": "arch_no", "label": "存档号", "type": "text"},
    {"key": "ret_date", "label": "寄回日期", "type": "date"},
    {"key": "ops", "label": "操作", "type": "text"},
)

#: 子表表头（两张发票子表**共用** · §6.4.2「同款同规则」）—— 「发票日期 ＋ 金额」两列
#: ⚠️ `TAIL-298` **同批核对**：这两张子表的「序号」是弹窗里按**行序**现生成的行号（壳 `i+1`），
#:   行字典（`R.invoices_of`）里**没有**这个键、也**没有导出**（`JCINV_THEAD` 那列是 `#`）
#:   ⇒ 它**不是**「元数据 / 行字典 / 导出三者同名」那一类（主表「序号」才是，见 `JC_COLUMNS`）。
#:   ⇒ ⛔ 别拿 `idx` 去 `row.get(...)` 取值（会静默拿到空）。
INV_COLUMNS: tuple[dict[str, Any], ...] = (
    {"key": "idx", "label": "序号", "type": "text"},
    {"key": "date", "label": "发票日期", "type": "date"},
    {"key": "amount", "label": "金额", "type": "num"},
)

#: 付款子表表头（日期 ＋ 金额 ＋ **来源** · §6.4.3「每条标明来源」）
#: ⚠️ 「序号」同上（`TAIL-298` 同批核对）；`source` 是真键（`R.payments_of` 给 `manual` / `notice`）。
PAY_COLUMNS: tuple[dict[str, Any], ...] = (
    {"key": "idx", "label": "序号", "type": "text"},
    {"key": "date", "label": "付款日期", "type": "date"},
    {"key": "amount", "label": "金额", "type": "num"},
    {"key": "source", "label": "来源", "type": "text"},
)

#: 「操作」列（按钮 / 表单 HTML）**只在页面上成立** ⇒ `/api/*` 导出必须剔除
PAGE_ONLY_KEYS: tuple[str, ...] = ("ops",)

#: ⭐ **主表金额列一律只读汇总**（§6.4.1 末行 · 判据 `001-09`：「录入只走子表」）
#  ⇒ 它们**不是**录入项：本元组同时是"这些列不许出现在任何写端点入参里"的唯一清单。
DERIVED_MONEY_KEYS: tuple[str, ...] = ("inv_sum", "settle", "trade_inv_sum", "pay_sum", "debt")

#: 合计行要求和的金额列（其余列不求和）
SUM_KEYS: tuple[str, ...] = ("contract_amt", "inv_sum", "trade_contract_amt", "trade_inv_sum",
                             "settle", "pay_sum", "debt")


# ---------------------------------------------------------------- 金额 / 日期（纯函数）


def parse_amount(raw) -> Decimal:
    """子表金额（§6.4.2）：**必须 > 0**，**不设上限**（可超合同金额）⇒ 只走"是否为正"这一个出口。

    ⚠️ 与 `MOD-09` 手填项的口径**刻意不同**（那边允许 0 与负数）—— 别把两套搅在一起。
    """
    try:
        return require_positive(amount_text(raw))
    except (ArithmeticError, ValueError) as exc:
        raise ValueError(MSG_BAD_AMOUNT) from exc


def invoice_problem(date, amount) -> str | None:
    """发票子表校验出口（§6.4.2）：日期**必填** ＋ 金额 **> 0 不设上限** ⇒ `None` = 可落库。

    ⚠️ 判据 `001-05` 钉的是「**只填金额不填日期 ⇒ 不得落库**」—— 本函数非空时**调用方必须拒写**。
    """
    day = str(date or "").strip()
    if not day:
        return MSG_NEED_DATE
    try:
        canonical_day = parse_iso_date(day).isoformat()
    except ValueError:
        canonical_day = None
    if canonical_day != day:
        return "请填写有效的年月日（YYYY-MM-DD）"
    try:
        parse_amount(amount)
    except ValueError as exc:
        return str(exc)
    return None


def payment_problem(date, amount) -> str | None:
    """付款子表校验出口（§6.4.3 / §6.4.2 **同款**）：与发票**同一套**规则（`001-05`：「发票与付款同款」）。

    ⚠️ 付款日期由**壳侧默认取系统当日**（`001-07`）—— 那是录入便利，不是"可以不填"。
    """
    return invoice_problem(date, amount)


# ------------------------------------------------------ 子表操作标识（局部可靠保存 / 恢复）
#
# ⭐ 为什么需要：子表增删原先没有稳定操作标识 ⇒ 页面刷新后浏览器只记得"这次可能没存成功"，
#    服务端却说不出"那一次到底成了没有" ⇒ 只能逼用户「重读明细 → 自行比对 → 已核对」。
# ⚠️ 口径（用户 2026-11-03 确认）：**只给 m11 子表**加回执，⛔ 不扩成全站框架；
#    带标识的重复请求 ⇒ 回放原回执（⛔ 不重复产生 / 删除事实）；同标识换动作或换参数 ⇒ **明确拒绝**；
#    ⛔ 绝不"因为日期和金额一样就当同一笔"—— 判重只认标识。

MSG_REQUEST_BAD = "请求标识不合法：只允许 1~160 个字母、数字或 - _ . : 组成的标识（UUID 亦可），本次未修改数据"
MSG_REQUEST_TAKEN = "该请求标识已用于另一次操作或另一个账号，未重复执行，本次未修改数据"

#: 子表操作标识的字符域 —— 有界、可打印、⛔ 不含空白与斜杠（省得进日志 / 键名时出歧义）。
_REQUEST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,160}$")

#: 回执里"这次操作是什么"的字段清单 —— ⭐ **同标识不同内容**只按它比对（⛔ 不按日期金额猜）。
#: ⚠️ 账号**不在**这里：它由回执的 `account` 列单独比对（摘要只描述"操作内容"）。
_REQUEST_FIELDS: tuple[str, ...] = (
    "action", "contract_id", "row_id", "kind", "date", "amount", "source", "notice_id",
)


def request_key(raw) -> str:
    """归一子表操作标识：空 / `None` ⇒ `""`（= 老调用，行为不变）；不合法 ⇒ `ValueError`。

    ⚠️ 空串**不是错**：没带标识的老调用照旧执行（迁移前的前端仍在用）。带了的才受幂等保护。
    """
    text = str(raw if raw is not None else "").strip()
    if not text:
        return ""
    if not _REQUEST_RE.match(text):
        raise ValueError(MSG_REQUEST_BAD)
    return text


def request_hash(**fields) -> str:
    """把「动作 ＋ 参数 ＋ 账号」压成一个摘要 —— ⭐ 同标识再次提交时**只按它**判断内容变没变。

    ⚠️ 用 `sort_keys` ＋ `default=str`（金额 `Decimal`、id 数字都稳定）⇒ 同样的输入永远同样的摘要；
       ⛔ 别把"看起来一样"当成等价（日期写法 / 金额写法不同就是不同内容，那是客户端该保持一致的事）。
    """
    payload = {name: str(fields.get(name, "")) for name in _REQUEST_FIELDS}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def subtable_operation_of(row) -> dict:
    """回执读出口 —— 查到了就回 `completed` ＋ **原样**的成功回执（判据：形状与首次一致）。"""
    return {"ok": True, "status": "completed", "result": dict((row.result if row is not None else None) or {})}


def subtable_operation_missing() -> dict:
    """回执没查到 —— ⚠️ `not_found` **不是**"可以换一个新标识重发"的依据（客户端保留原标识即可）。"""
    return {"ok": True, "status": "not_found"}


def subtable_result_conflict(request_id: str) -> dict:
    """同标识换了内容 / 换了账号 ⇒ **明确拒绝**（⛔ 不静默当成重放、⛔ 也不静默再执行一次）。"""
    return {"ok": False, "kind": "err", "message": MSG_REQUEST_TAKEN, "request_id": request_id}


# ---------------------------------------------------------------- 结算 / 欠款（唯一出口）


def _sum(rows: list[dict] | None, key: str = "amount") -> Decimal:
    return sum_money(row.get(key) or ZERO for row in rows or ())


def supplier_invoice_sum(invoices: list[dict] | None) -> Decimal:
    """供应商发票子表合计（只看 `kind = supplier` 的行）。"""
    return _sum([r for r in (invoices or ()) if str(r.get("kind") or KIND_SUPPLIER) == KIND_SUPPLIER])


def trade_invoice_sum(invoices: list[dict] | None) -> Decimal:
    """贸易公司发票子表合计（只看 `kind = trade` 的行）。"""
    return _sum([r for r in (invoices or ()) if str(r.get("kind") or "") == KIND_TRADE])


def pay_sum(payments: list[dict] | None) -> Decimal:
    """付款子表合计（手工 ＋ 付款域引用**一起算** —— 都是付款事实）。"""
    return _sum(payments)


def _settlement_kind(trade_co) -> str:
    return KIND_TRADE if str(trade_co or "").strip() else KIND_SUPPLIER


def settle_amount(*, trade_co, invoices: list[dict] | None) -> Decimal:
    """**结算金额**（§6.4.4 / 判据 `001-10`）：**有**贸易公司 → 贸易发票合计；**无** → 供应商发票合计。

    ⭐ **两条路互不串用**（判据原文）：有贸易公司时，供应商发票子表里有多少钱**都不影响**结算。
    """
    if _settlement_kind(trade_co) == KIND_TRADE:
        return trade_invoice_sum(invoices)
    return supplier_invoice_sum(invoices)


def debt_amount(*, settle, pay) -> Decimal:
    """**欠款 = 结算 − 付款**（§6.4.4）· **合同级实时、不拆月度**（⇒ 签名里**没有年月**，这是刻意的）。"""
    return sub_money(settle or ZERO, pay or ZERO)


def contract_amounts(*, trade_co, invoices: list[dict] | None, payments: list[dict] | None) -> dict:
    """主表那 5 个金额列的**派生值**（⛔ 一律现场算，不落库 —— §6.4.1 末行）。

    ⭐ 判据 `001-09`「主表金额列 = 只读汇总，**改子表即改欠款**」就是靠**每次现算**满足的：
      子表一变，这个函数的返回值立刻变 ⇒ 不存在"主表存了一份、忘了同步"。
    """
    inv = supplier_invoice_sum(invoices)
    tinv = trade_invoice_sum(invoices)
    pay = pay_sum(payments)
    settle = tinv if _settlement_kind(trade_co) == KIND_TRADE else inv
    return {
        "inv_sum": inv,
        "trade_inv_sum": tinv,
        "pay_sum": pay,
        "settle": settle,
        "debt": debt_amount(settle=settle, pay=pay),
    }


# ---------------------------------------------------------------- 三态（§6.5.3）


def normalize_tag(raw) -> str:
    """**两态**取值归一：认不出的**一律回落到「纳入台账」**（`TAIL-97`：抓来即纳入 ⇒ 默认值就是它）。

    ⚠️ 改前是「回落**待确认**」＋ 理由"⛔ 不猜成纳入（不替用户拍板）" ——
       那条理由随用户 2026-09-25 的裁定**失效**：现在「纳入台账」**就是**系统默认值，
       认不出的值回落到它才是自洽的（回落方向与"抓来即纳入"一致）。
    """
    v = str(raw if raw is not None else "").strip()
    return v if v in TAGS else TAG_IN


def tag_after_fetch(current) -> str:
    """**抓取（含全量重抓）之后该行保留的两态**（§6.5.3 · `TAIL-97`）。

    ⭐ 规则只有一条：**已人工标记的「不纳入」持久保留**；其余（含新抓的行）一律「纳入台账」。
    ⚠️⛔ 这条**铁律在"取消待确认"之后必须保留**：人工标了「不纳入」⇒ 抓取**不许**改回来
       （依据 = 判据 `ACC-JC-FETCH-001/001-10` 的延伸；⛔ 别把它当成"顺手简化掉"的分支）。
    """
    v = str(current if current is not None else "").strip()
    if v == TAG_OUT:
        return v
    return TAG_IN


# ---------------------------------------------------------------- 付款引用（§6.6.2）


def pick_candidates(*, contracts, project_key, supplier, current_id=None) -> list[dict]:
    """关联弹窗的**候选范围**（§6.6.2 / 判据 `001-05`）：本项目 ＋ 已匹配供应商下的合同。

    ⭐ 两条细节（判据原文）：
    ① 项目键 = **仓库名**，与集采合同的「项目」字段**同一键空间** ⇒ **直接判等、不做模糊匹配**；
    ② **当前已关联的那张无条件保留**（否则「改 / 解绑」时看起来像从没关联过）。
    ⚠️ `supplier` 为空（还没匹配到）⇒ 候选**只剩当前那张** ⇒ 调用方要按"候选为空给提示、不许提交"处理（`001-06`）。
    """
    key = str(project_key or "").strip()
    sup = str(supplier or "").strip()
    out: list[dict] = []
    for c in contracts or ():
        if current_id is not None and int(c.get("id") or 0) == int(current_id):
            out.append(c)                                    # ② 当前那张无条件保留
            continue
        if str(c.get("project_key") or "").strip() != key:
            continue
        if sup and str(c.get("supplier") or "").strip() != sup:
            continue
        out.append(c)
    return out


__all__ = [
    "ZERO", "MSG_BAD_AMOUNT", "MSG_NEED_DATE",
    "JC_COLUMNS", "INV_COLUMNS", "PAY_COLUMNS", "PAGE_ONLY_KEYS",
    "DERIVED_MONEY_KEYS", "SUM_KEYS",
    "parse_amount", "invoice_problem", "payment_problem",
    "supplier_invoice_sum", "trade_invoice_sum", "pay_sum",
    "settle_amount", "debt_amount", "contract_amounts",
    "normalize_tag", "tag_after_fetch",
    "pick_candidates", "recommend_link",
    "LinkAllocation", "allocate_notice_paid", "split_notice_flows",
    "merge_contract_payment_methods", "validate_link_allocations",
    "match_notice_contract",
    "MSG_REQUEST_BAD", "MSG_REQUEST_TAKEN",
    "request_key", "request_hash", "subtable_operation_of", "subtable_operation_missing",
    "subtable_result_conflict",
]


def project_sequences(rows: list[dict]) -> dict[int, int]:
    """全项目纳入合同的动态号；调用方筛选与返回行序不参与编号。"""
    counts: dict[str, int] = {}
    result: dict[int, int] = {}
    included = [r for r in rows if r["tag"] == TAG_IN]
    for row in sorted(included, key=lambda r: (not bool(r["date"]), r["date"] or "", r["id"])):
        key = row["project_key"]
        counts[key] = counts.get(key, 0) + 1
        result[row["id"]] = counts[key]
    return result


def _contract_mentions(text: str) -> set[str]:
    text = str(text or '').upper()
    full = re.findall(r'(?<![A-Z0-9/_-])CGHT(?:XX)?-?\d+(?:-\d+)*(?![A-Z0-9/_-])', text)
    tails = re.findall(r'合同[号编号：:\s]*(\d{8,})(?!\d)', text)
    return set(full) | {f'CGHT{digits}' for digits in tails}


MatchBucket = Literal["auto_ready", "needs_review", "skipped"]


@dataclass(frozen=True)
class MatchCandidate:
    contract_id: int
    contract_no: str
    supplier_name: str
    material: str
    selectable: bool
    evidence: list[str]
    payable_codes: list[str]
    invoice_side: str
    invoice_match: bool
    invoice_ids: list[int]


@dataclass(frozen=True)
class MatchOutcome:
    bucket: MatchBucket
    rule_code: str
    reason: str
    candidates: list[MatchCandidate] = field(default_factory=list)
    target: MatchCandidate | None = None

    @property
    def payable_codes(self) -> list[str]:
        candidates = [self.target] if self.target else self.candidates
        return list(dict.fromkeys(code for candidate in candidates for code in candidate.payable_codes))


def _mentions_number(text: str, parsed: set[str], contract_no: str) -> bool:
    number = contract_no.strip().upper()
    if not number:
        return False
    if number in parsed:
        return True
    literal = re.escape(number)
    if re.search(r"[A-Z]", number) and re.search(r"\d", number):
        return bool(re.search(rf"(?<![A-Z0-9/_-]){literal}(?![A-Z0-9/_-])", text))
    return bool(re.search(rf"合同[号编号：:\s]*{literal}(?![A-Z0-9/_-])", text))


def match_notice_contract(
    *, amount: Decimal, project_key: str, supplier: str, title: str, remark: str,
    contracts: list[dict], invoices: dict[int, list[dict]], payables: list[dict] | None,
    payable_source_failed: bool = False,
) -> MatchOutcome:
    """对同仓库合同分类。payables 为 None 表示还未读取采购应付。"""
    from app.mod03_notice.sup_match import match_of, pool_of

    supplier = supplier.strip()
    text = f"{title}\n{remark}".upper()
    mentions = _contract_mentions(text)
    mentioned = {c["id"] for c in contracts if _mentions_number(text, mentions, c["contract_no"])}
    matched_suppliers = [supplier] if supplier else match_of(title, pool_of(contracts, project_key=project_key))["cands"]
    exact_payables: dict[tuple[str, str], list[str]] = defaultdict(list)
    for payable in payables or ():
        if payable["amount"] == amount:
            exact_payables[payable["supplier"].strip(), payable["contract_no"].strip().upper()].append(payable["code"])

    candidates = []
    for c in contracts:
        explicit = c["id"] in mentioned
        is_included = c["tag"] == TAG_IN
        if not is_included and not explicit:
            continue
        name = c["supplier"].strip()
        conflict = bool(supplier and supplier != name)
        codes = exact_payables.get((name, c["contract_no"].strip().upper()), [])
        side = _settlement_kind(c["trade_co"])
        invoice_ids = [i["id"] for i in invoices.get(c["id"], [])
                       if i["kind"] == side and i["amount"] == amount]
        evidence = []
        if explicit:
            evidence.append("通知书明确提及本合同号")
        if name in matched_suppliers:
            evidence.append("与已填供应商一致" if supplier else "单据名称命中供应商")
        if codes:
            evidence.append("采购应付金额与审批金额一致")
        if invoice_ids:
            evidence.append("贸易公司单笔发票金额一致" if side == KIND_TRADE else "供应商单笔发票金额一致")
        if not is_included:
            evidence.append("合同未纳入台账")
        if conflict:
            evidence.append("与已填供应商不一致")
        candidates.append(MatchCandidate(
            c["id"], c["contract_no"], name, c["material"], is_included and not conflict,
            evidence, codes, side, bool(invoice_ids), invoice_ids,
        ))
    candidates.sort(key=lambda c: (c.contract_id not in mentioned, not c.selectable, not c.payable_codes, not c.invoice_match))

    def review(code: str, reason: str, review_candidates: list[MatchCandidate]) -> MatchOutcome:
        return MatchOutcome("needs_review", code, reason, review_candidates)

    if mentioned:
        if any(c["id"] in mentioned and c["tag"] != TAG_IN for c in contracts):
            return review("contract_excluded", "通知书提及的合同未纳入台账", candidates)
        if len(mentioned) != 1:
            return review("contract_ambiguous", "通知书提及多份合同", candidates)
        target = candidates[0]
        if not target.selectable:
            return review("supplier_conflict", "通知书提及的合同与已填供应商不一致", candidates)
        return MatchOutcome("auto_ready", "explicit_contract", "通知书明确提及本合同号", target=target)

    if not candidates:
        return review("no_contracts", "本项目没有纳入台账的合同", candidates)

    selected_supplier = matched_suppliers[0] if len(matched_suppliers) == 1 else ""
    if selected_supplier:
        candidates = [c for c in candidates if c.selectable and c.supplier_name == selected_supplier]
    numbered = [c for c in candidates if c.selectable and c.contract_no.strip()]
    if numbered and payables is None:
        if payable_source_failed:
            return review("payable_source_failed", "采购应付读取失败，需人工核对", candidates)
        return review("payable_required", "需核对采购应付", candidates)

    targets = [c for c in numbered if c.payable_codes]
    if not selected_supplier:
        if len(exact_payables) == 1 and len(targets) == 1:
            target = targets[0]
            if not matched_suppliers or target.supplier_name in matched_suppliers:
                return MatchOutcome("auto_ready", "payable_resolves_supplier",
                                    "本项目同额采购应付唯一确定供应商和纳入合同", target=target)
        reason = "单据名称命中多家供应商" if matched_suppliers else "未能确定实际供应商"
        return review("supplier_unresolved", reason, candidates)

    if not numbered:
        return review("no_supplier_contract", "本项目没有该供应商带合同号的纳入合同", candidates)
    numbers = {number for name, number in exact_payables if name == selected_supplier}
    if not numbers:
        return review("no_exact_payable", "未找到同项目、同供应商且金额一致的采购应付", candidates)
    if len(numbers) != 1 or len(targets) != 1:
        return review("payable_contract_unresolved", "同额采购应付无法唯一对应一份纳入台账的合同", candidates)
    return MatchOutcome("auto_ready", "unique_payable_contract",
                        "同项目、同供应商的同额采购应付唯一对应一份纳入合同", target=targets[0])


def _invoice_combination(rows, target: Decimal):
    amounts = [Decimal(str(row['amount'])) for row in rows]
    middle = len(rows) // 2

    def subsets(indices: range):
        for size in range(len(indices) + 1):
            for group in combinations(indices, size):
                yield sum((amounts[i] for i in group), Decimal(0)), group

    right_by_sum = {}
    for total, group in subsets(range(middle, len(rows))):
        right_by_sum.setdefault(total, group)

    matches = (
        left + right_by_sum[target - total]
        for total, left in subsets(range(middle))
        if target - total in right_by_sum
    )
    best = min(matches, key=lambda group: (len(group), group), default=())
    return [rows[i] for i in best]


def recommend_link(*, amount, title, contract_no, trade_co, invoices, linked_notices, remark: str = ''):
    """返回证据，不返回选择；供应商票与贸易公司票分别展示、按付款侧匹配。"""
    target = Decimal(str(amount or 0))
    side = _settlement_kind(trade_co)
    rows = [r for r in invoices if r['kind'] == side]
    reasons = []
    text = f"{title}\n{remark}".upper()
    mentions = _contract_mentions(text)
    if contract_no and _mentions_number(text, mentions, contract_no):
        reasons.append({'kind': 'contract_no', 'text': '通知书明确提及本合同号'})
    matched = next(([r] for r in rows if Decimal(str(r['amount'])) == target and target > 0), None)
    if not matched and target > 0:
        if rows and sum(Decimal(str(r['amount'])) for r in rows) == target:
            matched = rows
        elif 2 < len(rows) <= 12:
            matched = _invoice_combination(rows, target)
    if matched:
        reasons.append({'kind': 'invoice', 'text': '单笔发票金额一致' if len(matched) == 1 else '多笔发票合计一致',
                        'invoice_ids': [r['id'] for r in matched],
                        'amounts': [str(r['amount']) for r in matched]})
    elif rows and linked_notices and target > 0:
        prior = sum(Decimal(str(n['amount'])) for n in linked_notices)
        total = sum(Decimal(str(r['amount'])) for r in rows)
        if prior > 0 and prior + target == total:
            reasons.append({'kind': 'combined_notices', 'text': '与已关联通知书合计等于发票合计，需核对材料',
                            'prior_amount': str(prior), 'invoice_total': str(total),
                            'notice_codes': [n['code'] for n in linked_notices]})
    return {'reasons': reasons, 'invoice_side': side,
            'combination_limited': len(rows) > 12}


def normalize_payment_term(raw) -> str:
    if raw is None or raw == "":
        return ""
    if not isinstance(raw, str):
        raise ValueError("账期请填写 x±y天，例如90±10天")
    value = re.fullmatch(r"\s*([0-9]+)\s*(?:±\s*([0-9]+)\s*)?天?\s*", raw)
    if not value or len(raw) > 32:
        raise ValueError("账期请填写非负整数 x±y天，例如90±10天")
    result = f"{int(value[1])}±{int(value[2] or 0)}天"
    if len(result) > 32:
        raise ValueError("账期过长，请核对天数")
    return result


def normalize_payment_fields(fields: dict) -> dict:
    result = dict(fields)
    if "payment_term" in result:
        result["payment_term"] = normalize_payment_term(result["payment_term"])
    if "payment_method" in result:
        method = result["payment_method"]
        if not isinstance(method, str) or method.strip() not in ("", *PAY_METHODS):
            raise ValueError("合同付款方式请选择现汇、银行承兑、商业承兑、供应链或其他；未约定可留空")
        result["payment_method"] = method.strip()
    return result


def remark_payment_proposal(*, remark, payment_term="", payment_method="") -> dict:
    """迁移明确的独立或连写片段；保留增补、质保及有歧义的条款。"""
    parts = re.split(r"([，,；;、\n]+)", remark or "")
    methods = {**{m: m for m in PAY_METHODS}, "承兑": "银行承兑", "银承": "银行承兑",
               "商承": "商业承兑", "现金": "现汇", "电汇": "现汇"}
    candidates = {"payment_term": [], "payment_method": []}
    pattern = (r"(?:增补)?\s*(?P<term>[0-9]+\s*(?:±\s*[0-9]+\s*(?:天(?:内)?)?|天(?:内)?))?"
               r"\s*(?P<method>银行承兑|商业承兑|银承|商承|现汇|现金|电汇|承兑|供应链|其他)?"
               r"\s*(?:[0-9]+(?:\.[0-9]+)?[%％]质保金.*)?")
    for index in range(0, len(parts), 2):
        token = parts[index].strip()
        match = re.fullmatch(pattern, token)
        if not match:
            continue
        offset = len(parts[index]) - len(parts[index].lstrip())
        for key, group in (("payment_term", "term"), ("payment_method", "method")):
            if match[group]:
                value = (normalize_payment_term(match[group].removesuffix("内")) if key == "payment_term"
                         else methods[match[group]])
                start, end = match.span(group)
                candidates[key].append((index, value, start + offset, end + offset))
    result = {"payment_term": payment_term or "", "payment_method": payment_method or "", "remark": remark or ""}
    remove = {}
    for key, matches in candidates.items():
        values = {value for _, value, _, _ in matches}
        if len(values) == 1 and not result[key]:
            result[key] = next(iter(values))
            for index, _, start, end in matches:
                remove.setdefault(index, []).append((start, end))
    if remove:
        for index, spans in remove.items():
            for start, end in sorted(spans, reverse=True):
                parts[index] = parts[index][:start] + parts[index][end:]
        kept = [i for i in range(0, len(parts), 2) if parts[i].strip()]
        result["remark"] = "".join((parts[i-1] if n else "") + parts[i] for n, i in enumerate(kept)).strip()
    return result



def payment_term_warning(*, payment_term, trade_co, invoices, debt, pay_date):
    from datetime import date
    if not payment_term or Decimal(str(debt)) <= 0 or not pay_date:
        return None
    term = normalize_payment_term(payment_term)
    base, margin = term.removesuffix("天").split("±")
    maximum = int(base) + int(margin)
    day = date.fromisoformat(pay_date)
    side = _settlement_kind(trade_co)
    evidence = []
    for invoice in invoices:
        if invoice["kind"] != side:
            continue
        try:
            start = date.fromisoformat(invoice["date"])
        except (ValueError, TypeError):
            continue
        if (day - start).days <= maximum:
            last = start.toordinal() + maximum
            evidence.append({"invoice_id": invoice["id"], "invoice_date": start.isoformat(),
                             "remind_through": date.fromordinal(last).isoformat() if last <= date.max.toordinal() else None})
    return ({"message": "该合同存在未满账期的发票，请核对本次付款", "payment_term": term,
             "max_days": maximum, "pay_date": day.isoformat(), "invoice_side": side, "invoices": evidence}
            if evidence else None)


@dataclass(frozen=True)
class LinkAllocation:
    contract_id: int
    alloc_amount: Decimal | None
    alloc_order: int


def allocate_notice_paid(stat_paid: Decimal, links: Sequence[LinkAllocation]) -> dict[int, Decimal]:
    if len(links) == 1 and links[0].alloc_amount is None:
        return {links[0].contract_id: to_money(stat_paid)}
    remaining = max(to_money(stat_paid), ZERO)
    paid = {}
    for index, link in enumerate(sorted(links, key=lambda item: (item.alloc_order, item.contract_id))):
        take = remaining if index == len(links) - 1 else min(remaining, link.alloc_amount or ZERO)
        paid[link.contract_id] = take
        remaining -= take
    return paid


def split_notice_flows(flows: Sequence[dict], links: Sequence[LinkAllocation]) -> dict[int, list[dict]]:
    if len(links) == 1 and links[0].alloc_amount is None:
        return {links[0].contract_id: [dict(f) for f in flows]}
    slices: dict[int, list[dict]] = {link.contract_id: [] for link in links}
    previous = dict.fromkeys(slices, ZERO)
    total = ZERO
    for flow in sorted(flows, key=lambda f: (f["pay_date"], f["id"])):
        total += to_money(flow["amount"])
        current = allocate_notice_paid(total, links)
        for cid, paid in current.items():
            delta = paid - previous[cid]
            if delta:
                slices[cid].append({**flow, "amount": delta})
        previous = current
    return slices


def merge_contract_payment_methods(methods: Sequence[str]) -> tuple[str, bool]:
    distinct = {method.strip() for method in methods if method.strip()}
    return (next(iter(distinct)), False) if len(distinct) == 1 else ("", bool(distinct))


def validate_link_allocations(notice_amount: Decimal, allocations: Sequence[tuple[int, Decimal]]) -> list[tuple[int, Decimal]]:
    normalized = [(cid, to_money(amount)) for cid, amount in allocations]
    if len(normalized) >= 2:
        if len({cid for cid, _ in normalized}) != len(normalized):
            raise ValueError("同一合同不能重复分配")
        if any(amount <= ZERO for _, amount in normalized):
            raise ValueError("每份分配金额必须大于零")
        if sum_money(amount for _, amount in normalized) != to_money(notice_amount):
            raise ValueError("分配金额合计必须等于通知书审批金额")
    return normalized
