"""已提交数据库报表的进程内响应复用，按 PostgreSQL 可见性快照核对。"""
import re
from collections import OrderedDict
from collections.abc import Callable, Hashable
from gzip import compress
from threading import Lock

from fastapi import Request, Response
from pydantic_core import to_json
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.session import current_name
from app.core.timing import today_cn

_MAX_BYTES = 48 * 1024 * 1024
_MAX_ENTRIES = 128
_LOCK = Lock()
_cache: OrderedDict[tuple, tuple[bytes, bool]] = OrderedDict()
_size = 0
_SNAPSHOT = text("""
    SELECT pg_current_snapshot()::text, current_schemas(true)::text, current_user
    WHERE pg_current_xact_id_if_assigned() IS NULL
""")


def _remember(key, body, zipped):
    global _size
    if len(body) > _MAX_BYTES:
        return
    with _LOCK:
        previous = _cache.pop(key, None)
        if previous:
            _size -= len(previous[0])
        _cache[key] = body, zipped
        _size += len(body)
        while _size > _MAX_BYTES or len(_cache) > _MAX_ENTRIES:
            _size -= len(_cache.popitem(last=False)[1][0])


def _accepts_gzip(header: str) -> bool:
    wildcard = False
    for entry in header.lower().split(","):
        coding, separator, weight = entry.strip().partition(";")
        quality = re.fullmatch(r"\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)\s*", weight)
        accepted = not separator or (quality is not None and float(quality[1]) > 0)
        if coding.strip() == "gzip":
            return accepted
        if coding.strip() == "*":
            wildcard = accepted
    return wildcard


def report_response(request: Request, session: Session, build: Callable[[], object], *,
                    scope: Hashable = (), encode: Callable = to_json) -> Response:
    """仅用于完全由本会话已提交数据、请求及显式 scope 决定的无副作用报表。"""
    header = ",".join(request.headers.getlist("accept-encoding"))
    accepts_gzip = _accepts_gzip(header)

    def response(body, zipped=False):
        headers = {"Vary": "Accept-Encoding"}
        if zipped:
            headers["Content-Encoding"] = "gzip"
        elif not accepts_gzip and "gzip" in header:
            # 外部约束: Starlette 压缩中间件按子串识别 gzip，需显式保留未压缩响应。
            headers["Content-Encoding"] = "identity"
        return Response(body, media_type="application/json", headers=headers)

    bind = session.get_bind() if isinstance(session, Session) else None
    if (not isinstance(bind, Engine) or bind.dialect.name != "postgresql"
            or session.identity_map or session.new or session.dirty or session.deleted):
        return response(encode(build()))
    before = session.execute(_SNAPSHOT).one_or_none()
    if before is None:
        return response(encode(build()))
    key = (bind, tuple(before), current_name(), today_cn(), request.url.path,
           scope, accepts_gzip)
    with _LOCK:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
    if cached is not None:
        return response(*cached)
    body = encode(build())
    zipped = accepts_gzip and len(body) >= 1024
    if zipped:
        body = compress(body, compresslevel=6, mtime=0)
    # 外部约束: READ COMMITTED 下多条 SELECT 可跨提交，只有首尾可见性相同才能重用。
    if session.execute(_SNAPSHOT).one_or_none() == before:
        _remember(key, body, zipped)
    return response(body, zipped)
