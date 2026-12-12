"""批量打印 / 仅导出 PDF 编排（`ACC-PAY-PRINT-001` + `ACC-PAY-PDF-001`）。

依据（《说明书》§4.6 + `DEV-P-07` / `API-07`）：
- 入口一律 **系统内勾选**（不依赖外部文件 / 手输清单），**单选与多选同一条通路**（001-09）。
- 版式一律取自 i8（`design`），**本地只渲染与出纸，不自绘版式**（001-01）。
- **取不到版式 / 渲染失败 ⇒ 该单据显式报错、不静默产出空白件**（001-03 / PDF-001-05）。
- **出纸失败 ⇒ 显式报出原因**（001-08）。
- **批内任一单据未产出 ⇒ 结束时列明未出单号**（001-07 / PDF-001-06）。
- 「仅导出 PDF」与「批量打印」**共用同一次勾选**，渲染后提供下载、**不投递**（PDF-001-01/02）。

批次准备与打印投递分两步执行，单据渲染和回执由下列共享函数处理。
⭐ 本件**兼作 `MOD-03` 的包间出口**（`TAIL-195` 批 2a）：**跨包调用只许经本件**（见文末那段）。
"""

from __future__ import annotations

from app.mod03_notice import repository as _repo

import re
from dataclasses import dataclass, field
from typing import Callable, Protocol

from app.core.errors import MustReportError
from app.core.logging import get_logger
from app.mod02_i8.browser_session import StrictSessionStopped
from app.mod02_i8.client import I8OnlineConflictError
from app.mod02_i8.login import I8AuthFailedError
from app.mod03_notice.models import PaymentNotice
from app.mod03_notice.print.dispatch import DispatchOutcome
from app.mod03_notice.print.fields import build_detail_rows, build_values
from app.mod03_notice.print.signatures import bind_signatures, check_signature_coverage
from app.mod03_notice.print.template import render_html
from app.mod03_notice.print.typst_template import TypstDocument, build_typst_document

logger = get_logger()

MODE_PRINT = "print"
MODE_PDF = "pdf"

_UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


class DesignLike(Protocol):
    """版式取数器协议（生产 = `print/design.DesignFetcher`；测试注入桩）。

    ⚠️ 返回的是**版式模板**（`PaymentNoticeDesign.tpl`），不是 HTML。
    """

    def fetch(self, bill_type: str):  # -> PaymentNoticeDesign
        ...


class DetailLike(Protocol):
    """单张单据的**主表 / 明细 / 流程**取数器协议。

    ⚠️ **必填依赖** —— 漏传会导致渲染出空值（印出空白件而毫无提示），故不给默认值。
    生产 = `mod02_i8.notice_source.NoticeDetailFetcher`。
    """

    def fetch_info(self, ph_id: str) -> dict:
        ...

    def fetch_detail(self, ph_id: str) -> list[dict]:
        ...

    def fetch_flow(self, ph_id: str) -> list[dict]:
        ...


class SignatureStoreLike(Protocol):
    """签名图取用器协议（生产 = `print/signatures.SignatureStore`）。"""

    def uri_for(self, rel: str) -> str:
        ...


@dataclass
class ItemOutcome:
    """单张单据的结果（逐单据留痕，支撑 001-07 / PDF-001-06 的未出清单）。"""

    notice_id: int
    bill_no: str
    ok: bool
    unverified: bool = False
    """⭐ **已投递但无法核实**（`TAIL-46`-①）：`ok=True` 且本进程说不清"到底出纸没有"。
    ⚠️ 它**不是失败** —— 用户 2026-09-18 实测教训：「假失败比假成功更危险」（报失败 ⇒ 人重复打印白浪费纸）。"""
    reason: str = ""
    pdf_path: str = ""
    delivery: DispatchOutcome | None = None

    def receipt_fields(self) -> dict:
        return self.delivery.receipt_fields() if self.delivery else {}


@dataclass
class BatchResult:
    mode: str
    outcomes: list[ItemOutcome] = field(default_factory=list)
    batch_dir: str = ""
    files: list[tuple[str, bytes]] = field(default_factory=list)
    """⭐⭐ **本批产物的字节**（`(文件名, 字节)`，按单据顺序）—— **不落盘**：

    用户 2026-09-20 口径：「**导出的话，换成浏览器下载**」。
    ⚠️ 旧的"写进 `artifacts/pdf/<批次>/` 再给个路径"会在本机**越攒越多** ——
       实测 09-15 起已攒 **884 个 / 7.7MB**，而且用户还得**自己去翻目录**（壳里压根没用那些 URL）。
    ⇒ 渲染出的字节**只在这里停一下**，由 `pdf_cache` 交给 `GET /api/m03/pdf/{token}` 流给浏览器。
    ⚠️ 放**字节**而不是路径 ⇒ 从根上没有"文件留在本机"这回事。
    """

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def success(self) -> list[ItemOutcome]:
        return [o for o in self.outcomes if o.ok]

    @property
    def failed(self) -> list[ItemOutcome]:
        return [o for o in self.outcomes if not o.ok and (not o.delivery or o.delivery.last.status == "failed")]

    @property
    def unknown(self) -> list[ItemOutcome]:
        return [o for o in self.outcomes if o.delivery and o.delivery.last.status == "unknown"]

    @property
    def unprinted_bill_nos(self) -> list[str]:
        """未产出（未出）单据的单号 —— 结束时必须显式列明（001-07 / PDF-001-06）。"""
        return [o.bill_no for o in self.failed]


@dataclass(frozen=True)
class PreparedPdf:
    notice_id: int
    bill_no: str
    filename: str
    content: bytes


def prepare_batch(
    notices: list[PaymentNotice],
    *,
    mode: str,
    design_fetcher: DesignLike,
    detail_fetcher: DetailLike,
    signature_store: SignatureStoreLike,
    render_pdf: Callable[[str], bytes],
    on_start: Callable[[int, str], None],
    on_item: Callable[[ItemOutcome, PreparedPdf | None], None],
    on_connected: Callable[[], None] = lambda: None,
    render_typst: Callable[[TypstDocument], bytes] | None = None,
) -> None:
    """Render the confirmed scope in order, without contacting a printer."""
    designs: dict[str, object] = {}
    used_names: set[str] = set()
    connected = False
    for notice in notices:
        bill_no = (notice.bill_no or "").strip() or str(notice.id)
        on_start(notice.id, bill_no)
        prepared = None
        try:
            if not notice.ph_id:
                raise MustReportError("通知书已不存在或缺少 i8 单据标识。")
            design = _get_design(designs, design_fetcher, notice.bill_type)
            if not connected:
                on_connected()
                connected = True
            if render_typst is not None:
                doc = render_notice_typst(notice, design.tpl, detail_fetcher, signature_store)
                pdf = render_typst(doc)
            else:
                html = render_notice_html(notice, design.tpl, detail_fetcher, signature_store)
                pdf = render_pdf(html)
            if not pdf.startswith(b"%PDF-"):
                raise MustReportError("未生成有效的 PDF。")
            name = _unique_name(bill_no, used_names)
            prepared = PreparedPdf(notice.id, bill_no, name, pdf)
            outcome = ItemOutcome(notice.id, bill_no, True, pdf_path=name)
        except (StrictSessionStopped, I8OnlineConflictError, I8AuthFailedError):
            raise
        except Exception as exc:  # noqa: BLE001
            reason = _reason(exc)
            logger.warning("准备 PDF 失败：单号={} 原因={}", bill_no, reason)
            outcome = ItemOutcome(notice.id, bill_no, False, reason=reason)
        on_item(outcome, prepared)
        if mode == MODE_PRINT and not outcome.ok:
            return


def dispatch_prepared(pdf: PreparedPdf, dispatch_pdf: Callable[[bytes], object]) -> ItemOutcome:
    try:
        reply = dispatch_pdf(pdf.content)
        if isinstance(reply, DispatchOutcome):
            status = reply.last.status
            return ItemOutcome(
                pdf.notice_id, pdf.bill_no, status == "accepted",
                unverified=status != "failed", reason=reply.last.reason, delivery=reply,
            )
        note = str(reply or "")
        return ItemOutcome(pdf.notice_id, pdf.bill_no, True, unverified=bool(note), reason=note)
    except Exception as exc:  # noqa: BLE001
        reason = _reason(exc)
        logger.warning("投递打印机失败：单号={} 原因={}", pdf.bill_no, reason)
        return ItemOutcome(pdf.notice_id, pdf.bill_no, False, reason=reason)


def complete_preparation(
    mode: str,
    ids: tuple[int, ...],
    outcomes: dict[int, ItemOutcome],
    prepared: list[PreparedPdf],
    *,
    bill_nos: dict[int, str],
) -> BatchResult:
    """Report every confirmed item, including those left unprocessed after a stop."""
    result = BatchResult(mode=mode)
    for notice_id in ids:
        outcome = outcomes.get(notice_id)
        if outcome is None or (mode == MODE_PRINT and outcome.ok):
            bill_no = bill_nos.get(notice_id, str(notice_id))
            reason = "本批准备失败，未投递。" if outcome else "本批准备已停止，未处理此单。"
            outcome = ItemOutcome(notice_id, bill_no, False, reason=reason)
        result.outcomes.append(outcome)
    if mode == MODE_PDF:
        result.files = [(pdf.filename, pdf.content) for pdf in prepared]
    return result


# --------------------------------------------------------------------- internals


def _prepare_notice_render_inputs(
    notice,
    tpl,
    detail_fetcher: DetailLike,
    signature_store: SignatureStoreLike,
) -> tuple[dict, list[dict], dict]:
    ph_id = str(getattr(notice, "ph_id", "") or "")
    info = {
        **dict(getattr(notice, "fields", None) or {}),
        **(detail_fetcher.fetch_info(ph_id) or {}),
    }
    detail = detail_fetcher.fetch_detail(ph_id)
    flow = detail_fetcher.fetch_flow(ph_id)

    values = build_values(info, detail)
    detail_rows = build_detail_rows(detail)
    bound = bind_signatures(signature_store, flow, tpl=tpl)
    check_signature_coverage(tpl, flow, bound)  # 001-06：零命中即抛错，不出无签名件
    return values, detail_rows, bound


def render_notice_html(
    notice,
    tpl,
    detail_fetcher: DetailLike,
    signature_store: SignatureStoreLike,
) -> str:
    """单张单据 → 打印 HTML（**模板驱动渲染**）—— 预览工具与历史 HTML 路径共用。"""
    values, detail_rows, bound = _prepare_notice_render_inputs(notice, tpl, detail_fetcher, signature_store)
    html, _slots = render_html(tpl, values=values, detail_rows=detail_rows, signatures=bound)
    return html


def render_notice_typst(
    notice,
    tpl,
    detail_fetcher: DetailLike,
    signature_store: SignatureStoreLike,
) -> TypstDocument:
    """单张单据 → `TypstDocument`（生产批量打印与导出 PDF 主路径）。"""
    values, detail_rows, bound = _prepare_notice_render_inputs(notice, tpl, detail_fetcher, signature_store)
    return build_typst_document(tpl, values=values, detail_rows=detail_rows, signatures=bound)


def _get_design(cache: dict[str, object], fetcher: DesignLike, bill_type: str):
    """批内按单据类型复用版式；**失败也缓存**（避免对同一类型反复失败重取）。"""
    if bill_type not in cache:
        try:
            cache[bill_type] = fetcher.fetch(bill_type)
        except (StrictSessionStopped, I8OnlineConflictError, I8AuthFailedError):
            raise
        except Exception as exc:  # noqa: BLE001
            cache[bill_type] = exc
    value = cache[bill_type]
    if isinstance(value, BaseException):
        raise value
    return value


def _safe_name(bill_no: str) -> str:
    cleaned = _UNSAFE_NAME_RE.sub("_", bill_no).strip(" .")
    return cleaned or "未命名单据"


def _unique_name(bill_no: str, used: set[str]) -> str:
    """单号 → 批内**不重名**的文件名（如同一单号被重复勾选 ⇒ `X.pdf` / `X_2.pdf`）。
    """
    stem = _safe_name(bill_no)
    name = f"{stem}.pdf"
    seq = 2
    while name in used:
        name = f"{stem}_{seq}.pdf"
        seq += 1
    used.add(name)
    return name


def _reason(exc: BaseException) -> str:
    """出纸 / 渲染失败要**如实说原因**（001-08）—— 异常自己带的话优先。

    ⚠️ `TAIL-212`：兜底**不许**回异常类名（那是技术串、用户看不懂）⇒ 给一句人话。
    """
    text = str(exc).strip()
    return text or "（打印服务没有说明原因）"


# ------------------------------------------------- 包间出口（`TAIL-195` 批 2a）
# ⚠️⚠️ 跨包调用**只许经这一层**（计划 §2.3：「包间只经 `service` 调用，**不得跨包直查对方表**」）。
#    ⛔ 别的包**别** `import app.mod03_notice.repository` —— 守卫 = `backend/tests/test_layering.py` **规则 C**。
#    ⭐ 与 `repository` 里那份**是同一个对象**（纯再导出，⛔ 不另写一套）——
#       同款先例：`mod03_notice/repository.py` 再导出 `MOD-02` 的运行记录仓储。
def stat_paid_is_protected(s, notice_id: int) -> bool:
    """统计付款金额是否受人工留痕保护。"""
    from app.mod03_notice.domain import F_STAT_PAID, was_manually_edited
    return was_manually_edited(_repo.list_stat_traces(s, notice_id), notice_id, F_STAT_PAID)


list_stat_traces = _repo.list_stat_traces             # 统计手改留痕（=「是否手改」的唯一事实来源）
restore_stat_paid_auto = _repo.restore_stat_paid_auto  # 恢复模式与留痕，同事务包间出口


__all__ = ["project_references",
    "MODE_PRINT", "MODE_PDF",
    "DesignLike", "DetailLike", "SignatureStoreLike",
    "ItemOutcome", "BatchResult",
    "render_notice_html",
    "render_notice_typst",
    "list_stat_traces",        # ⭐ 包间出口（`TAIL-195` 批 2a）
    "restore_stat_paid_auto",
    "get_notice", "get_notices_by_ids", "all_notice_rows", "debt_notice_rows", "stat_paid_of_many",
    "mechanical_settlement_rows",
]


def get_notice(session, notice_id, **kw):
    from app.mod03_notice import repository
    return repository.get_notice(session, notice_id, **kw)


def get_notices_by_ids(session, ids, **kw):
    from app.mod03_notice import repository
    return repository.get_notices_by_ids(session, ids, **kw)


def flow_notice_rows(session, ids):
    from .repository import flow_notice_rows as load
    return load(session, ids)


def all_notice_rows(session):
    from app.mod03_notice import repository
    return repository.all_notice_rows(session)


def debt_notice_rows(session, *, project_id: int | None = None):
    from app.mod03_notice import repository
    return repository.debt_notice_rows(session, project_id=project_id)


mechanical_settlement_rows = _repo.mechanical_settlement_rows


def stat_paid_of_many(session, ids):
    """批量通知书统计付款事实，供集采装配金额。"""
    from app.mod03_notice import repository
    return repository.stat_paid_of_many(session, ids)


def project_references(session, project_id, warehouse, *, lock=False):
    """项目安全删除的只读关联明细；包括停用、撤销及恢复记录。"""
    from app.core.references import project_references as read
    from .models import PaymentNotice

    return read(session, ((PaymentNotice, '付款通知书'),), project_id, warehouse, lock=lock)
