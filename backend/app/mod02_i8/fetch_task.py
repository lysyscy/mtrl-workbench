"""i8 抓取共用的月份、降级与执行记录规则。

依据：《说明书》§3.1.3（触发方式 + 执行记录）· §3.2.1（导出条件）· §3.6（接口不可用时降级）· §9.2（时间口径）。
验收：`ACC-I8-FETCH-001`（8 点）。

⚠️ 本模块**纯逻辑**（不连库、不碰网络）：HTTP 与落库由调用方注入。
"""

from __future__ import annotations

from app.core.errors import MustReportError
from app.core.logging import get_logger
from app.core.period import MODE_MONTH, parse_period, period_capabilities, period_range

logger = get_logger()

# ⚠️ 不接竞价平台 —— **i8 是唯一外部数据源**（001-08 / §6.1.2 / `NG-13` / `DEV-J-05`）
EXTERNAL_SOURCES: tuple[str, ...] = ("i8",)

# 抓取业务范围的确认令牌；保留旧值兼容既有调用，强踢不另设确认。
# ⚠️ **唯一存放处**：`MOD-03`/`MOD-08`/`MOD-07` 各抓取点**共用这一份**，
#    免得同一句"会强踢"的告知在多处各写一份、改一处漂一处（实测过这类副本必漂）。
CONFIRM_TOKEN = "kick-ok"
KICK_WARNING = (
    "工作台直连遇到 i8 在线冲突时，需另行确认是否让现有会话下线。"
    "请确认抓取范围；同一张表**串行**抓取，失败**不会自动重试登录**。"
)


def build_fetch_params(year_month: str) -> dict:
    """入参 = **核算年月** → 单据日期起止（**闭区间**）（001-01）。

    ⚠️ 抓取**只允许「月」**（001-02）—— 业务上就是"一次一个月"，跨月 / 整年 / 全部一律拒绝。
    """
    if period_capabilities("fetch") != (MODE_MONTH,):
        raise RuntimeError("抓取只允许「月」模式（001-02）")
    mode, _ = parse_period(year_month)
    if mode != MODE_MONTH:
        raise MustReportError(
            f"抓取只允许「单月」核算年月，不支持跨月 / 整年 / 全部（收到：「{year_month}」）"
        )
    start, end = period_range(year_month)
    return {"year_month": year_month, "start_date": start, "end_date": end}


def degrade_to_excel(exc: BaseException) -> dict:
    """接口不可用 ⇒ **降级为手动 Excel 导入**，且**必须显式说明处于降级路径**（§3.6）。

    ⚠️ **不得静默** —— 返回体里带 `degraded=True` 与说明；调用方必须把它呈给用户。
    ⚠️ **服务对象 = m11**（它们的手动/导入通道仍在）。
       ⛔ **m08 不在列**：库存手动导入已按用户 2026-09-22 裁定删除 ⇒ m08 用
       `degrade_no_manual`（显式报错待人处理），**别再把 m08 接回本函数**。
    """
    logger.warning("i8 抓不到数 ⇒ 降级为手动 Excel 导入：%s", exc)
    return {
        "degraded": True,
        "excel_import_available": True,
        "message": (
            "i8 抓不到数 ⇒ 已**降级为手动 Excel 导入**路径。"
            "请从 i8 导出该月数据后在本页导入。"
        ),
    }


def degrade_no_manual(exc: BaseException) -> dict:
    """接口不可用且**无手动兜底** ⇒ **显式报错待人处理**（m08 专用的降级说明）。

    依据 = 用户 2026-09-22 裁定：「库存单据手动导入给删掉，不要了」⇒ 库存数据唯一入口 = i8 抓取。
    ⚠️ 同样**不得静默**（`degraded=True` ＋ 原因），但**不得**再承诺"可手动导入"。
    """
    logger.warning("i8 抓不到数（本域无手动兜底）：%s", exc)
    return {
        "degraded": True,
        "message": (
            "i8 抓不到数 ⇒ 本次抓取**失败**。"
            "请稍后在 i8 可用时重试。"
        ),
    }


def fetch_record_payload(
    *,
    object_desc: str,
    success: int,
    fail: int,
    error_message: str = "",
) -> dict:
    """每次抓取**留一条执行记录**（时间 · 对象 · 结果 · 失败原因）（001-07）。

    供看板提示「本月尚未抓取」「最近一次抓取失败」。
    """
    if (fail or error_message) and not success:
        status = "failed"
    elif fail:
        status = "partial"
    else:
        status = "success"
    return {
        "run_type": "fetch",
        "target": object_desc,
        "status": status,
        "success_count": success,
        "fail_count": fail,
        "total_count": success + fail,
        "error_message": error_message,
    }


def assert_single_external_source() -> None:
    """**防回归**：外部数据源只能是 i8（001-08）。"""
    if EXTERNAL_SOURCES != ("i8",):
        raise AssertionError(f"外部数据源被改动：{EXTERNAL_SOURCES}（应为仅 i8）")


__all__ = [
    "EXTERNAL_SOURCES",
    "CONFIRM_TOKEN", "KICK_WARNING",
    "build_fetch_params", "degrade_to_excel", "fetch_record_payload",
    "assert_single_external_source",
]
