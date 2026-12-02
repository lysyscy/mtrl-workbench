"""A separately approved browser-only notice check on a fresh disposable preview.

The scope file describes the check; it is not an authorization credential.
Creating or using it requires the user's specific approval for the live check.
Ordinary previews retain their external-action block.
"""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit


@dataclass(frozen=True)
class BrowserNoticeCheck:
    year_month: str
    origin: str
    i8_user: str

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict) or set(data) != {'year_month', 'origin', 'i8_user'}:
            raise ValueError('浏览器验证范围只接受月份、站点原点和本地绑定的i8账号。')
        month, origin, user = (data[key] for key in ('year_month', 'origin', 'i8_user'))
        if not isinstance(month, str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
            raise ValueError('须明确一个有效的通知书月份。')
        if not isinstance(origin, str):
            raise ValueError('须明确已批准的i8站点原点。')
        try:
            parsed = urlsplit(origin)
            valid = (parsed.scheme in {'http', 'https'} and parsed.hostname and
                     not parsed.username and not parsed.password and parsed.path in {'', '/'} and
                     not parsed.query and not parsed.fragment and
                     (parsed.port is None or 0 < parsed.port < 65536))
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('i8验证目标必须是无凭据、路径和查询参数的站点原点。')
        if not isinstance(user, str) or not user.strip() or user != user.strip() or any(ord(c) < 32 for c in user):
            raise ValueError('须填写本地绑定的i8账号，不能包含控制字符或首尾空白。')
        return cls(month, origin.rstrip('/'), user)

    def receipt(self):
        declared_user = hashlib.sha256(self.i8_user.encode('utf-8')).hexdigest()
        return {'year_month': self.year_month, 'origin': self.origin,
                'session_identity_verified_by': 'origin_only',
                'declared_i8_user_sha256': declared_user, 'i8_user_sha256': declared_user,
                'mode': 'browser', 'default_external_guard_preserved': True}

    async def allows(self, request, *, preview_account):
        path, method = request.url.path, request.method
        if method == 'GET' and path == '/api/m02/browser/pending':
            return bool(request.query_params.get('device_id'))
        if method == 'POST' and path in {'/api/m02/browser/disconnect', '/api/m02/browser/complete'}:
            # The original authenticated broker checks owner, device, ticket and generation.
            return True
        if method != 'POST' or path not in {'/api/m02/browser/connect', '/api/m03/notices/fetch-jobs'}:
            return False
        try:
            body = await request.json()
        except (ValueError, UnicodeDecodeError):
            return False
        if not isinstance(body, dict):
            return False
        if path == '/api/m02/browser/connect':
            # The approved i8 username is bound on the server by bind_preview_account.
            return body.get('i8_origin') == self.origin and bool(body.get('device_id'))
        return (body.get('session_mode') == 'browser' and body.get('year_month') == self.year_month
                and body.get('expected_account') == preview_account and bool(body.get('device_id'))
                and body.get('allow_kick', False) is False)


_notice_scope: ContextVar[BrowserNoticeCheck | None] = ContextVar('preview_notice_scope', default=None)


@contextmanager
def approved_notice_context(scope: BrowserNoticeCheck):
    token = _notice_scope.set(scope)
    try:
        yield
    finally:
        _notice_scope.reset(token)


def browser_transport_allowed():
    return _notice_scope.get() is not None


def load_check(args, run: Path):
    path = getattr(args, 'browser_notice_check', None)
    if path is None:
        return None
    if not args.copy_source or not args.disposable or args.existing:
        raise RuntimeError('浏览器通知书验证只可用于新建的真实可丢弃副本。')
    from tools.audit.workspace_paths import owned_work
    scope = owned_work(path, writing=False)
    if not scope.is_relative_to(run / 'work'):
        raise RuntimeError('验证范围文件必须属于本次登记运行的work目录。')
    return BrowserNoticeCheck.parse(json.loads(scope.read_text(encoding='utf-8')))


def bind_preview_account(engine, owner, check):
    """Bind only the generated preview account; no i8 password is read or copied."""
    from sqlalchemy import select, text
    from sqlalchemy.orm import Session
    from app.mod15_user.models import UserAccount
    if not owner.get('disposable') or owner.get('preserve_schema_on_stop'):
        raise RuntimeError('拒绝在保留用途的副本绑定验证身份。')
    with Session(engine) as session:
        if session.execute(text('SELECT current_schema()')).scalar_one() != owner['schema']:
            raise RuntimeError('验证账号绑定越出登记schema。')
        user = session.execute(select(UserAccount).where(UserAccount.account == owner['preview_account'])).scalar_one()
        user.i8_user, user.i8_password = check.i8_user, ''
        session.commit()


def enforce_browser_transport():
    """Limit the disposable preview process to the fetch job's monthly list request."""
    from app.core.config import I8_PATH_COMMON_PROJECT, I8_PATH_PAYMENT_NOTICE, I8_PATH_WAREHOUSE_LIST
    from app.core.errors import MustReportError
    from app.mod02_i8.client import I8Client
    from app.mod02_i8.browser_session import I8BrowserSessionClient, StrictSessionStopped
    from app.mod02_i8.browser_relay import BrowserRelayTransport
    from app.mod02_i8.notice_source import build_list_form
    from app.mod02_i8.origin import _origin_of
    from app.mod02_i8.payable_source import PATH as payable_list_path

    strict_session = I8BrowserSessionClient._ensure_session
    relay_request = BrowserRelayTransport.handle_request
    lookup_names = {payable_list_path: '采购合同应付列表', urlsplit(I8_PATH_COMMON_PROJECT).path: '常用项目名单',
                    I8_PATH_WAREHOUSE_LIST: '仓库名单'}

    class ScopeDenied(MustReportError, StrictSessionStopped):
        """Preserve the scope error through project sync's optional archive lookup."""

    def require_scope(transport):
        scope = _notice_scope.get()
        if scope is None:
            raise ScopeDenied('缺少 --browser-notice-check 的月份授权，已阻止 i8 请求。')
        if not isinstance(transport, BrowserRelayTransport) or transport._origin != _origin_of(scope.origin):
            raise ScopeDenied(f'--browser-notice-check 只授权从指定站点的浏览器读取 {scope.year_month} 的付款通知书。')
        return scope

    def blocked(*args, **kwargs):
        raise MustReportError('此验证副本只授权浏览器中转，禁止HTTP登录或直连。')

    def browser_session(client):
        require_scope(client._reused.transport)
        return strict_session(client)

    def scoped_request(transport, request):
        scope = require_scope(transport)
        if (request.method == 'POST' and request.url.raw_path == I8_PATH_PAYMENT_NOTICE.encode('ascii')
                and _origin_of(str(request.url)) == transport._origin
                and request.headers.get('content-type') == 'application/x-www-form-urlencoded'):
            expected = build_list_form(scope.year_month)
            try:
                fields = parse_qsl(request.read().decode('ascii'), keep_blank_values=True,
                                   strict_parsing=True, max_num_fields=len(expected))
            except ValueError:
                fields = []
            if sorted(fields) == sorted(expected.items()):
                return relay_request(transport, request)
        operation = lookup_names.get(request.url.path, '本次查询')
        raise ScopeDenied(f'--browser-notice-check 只授权读取 {scope.year_month} 的付款通知书列表，已阻止{operation}。')

    I8Client._ensure_session = blocked
    I8Client._login = blocked
    I8BrowserSessionClient._ensure_session = browser_session
    BrowserRelayTransport.handle_request = scoped_request
