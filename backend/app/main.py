"""FastAPI 应用装配。

中间件后注册先执行，IP 白名单最先检查，GZip 最后执行。

⚠️ **不引入反向代理**（D1=A）⇒ **一律不信任 `X-Forwarded-For`**，只认 TCP 对端地址，
避免伪造头绕过白名单。

⚠️ **压缩（GZip）放最内层**：它只压"真正进到应用"的正常响应 —— 被白名单拦掉的 403 不经它
（本来就不必压，省一层 CPU）。⇒ 见 `create_app` 里的 add 顺序。
"""

from __future__ import annotations

import asyncio
import re
import stat
import uuid
from contextlib import asynccontextmanager
from email.utils import parsedate_to_datetime
from ipaddress import ip_address, ip_network
from pathlib import Path
from collections.abc import AsyncGenerator, Callable

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import session as SESS
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.logging import get_logger, setup_logging
from app.core import ui_theme
from app.home.router import router as home_router
from app.mod01_projects.router import router as mod01_router
from app.mod02_i8.router import router as mod02_router
from app.mod03_notice.notice_api_router import api_router as mod03_api_router
from app.mod03_notice.router import router as mod03_router
from app.mod05_flow.router import router as mod05_router
from app.mod06_proc.router import router as mod06_router
from app.mod07_setl.router import router as mod07_router
from app.mod08_inv.router import router as mod08_router
from app.mod09_fee.router import router as mod09_router
from app.mod11_jc.router import router as mod11_router
from app.mod13_oilcard.api import router as oilcard_router
# ⛔ `MOD-12` 差异登**已取消（已撤页）**（2026-09-20 用户裁定）—— 曾短暂存在过 `mod12_diff`
#    包与路由，依据是「独立一页」，而《说明书》§5.8.3 明写「**归属「库存单据」（不独立成模块）**」⇒
#    差异的**载体 = 调整单**（`m08`）、**产出 = 差异表**（`m06`，系统按调整单算）⇒ 无独立页。
#    ⭐ 这段注释是**撤项记录**；实际退役端点由 test_retired_imports/test_retired_payment_plan 等业务测试保护
#      退役边界按现行需求与相应行为测试核对。
#    ⇒ 包与路由都已删除；能力判据改由 `ACC-DIF-REG-001`（4 条）指着 `m08`/`m06` 的真落点。
from app.mod14_config.router import router as mod14_router
# MOD-15：**从第一天起就是 JSON API ＋ 新壳**（⛔ 没有服务端渲染页）—— 同 `mod11` 的做法。
# ⚠️ 本模块还顺手把 `core/identity.py` 的「当前登录用户」对到了**真实账号**
#    （§1.5.1 末行：留痕的改前人 / 录入人「统一取当前登录用户」＝ 账号体系与业务字段的**唯一接点**）。
from app.mod15_user.api import router as mod15_api_router
from app.mod16_equipment.api import router as equipment_router

# ⭐ 导出件注册（`TAIL-195` 批 2b · 装配层的活，与 `models_registry` 同款）：
#    业务包从此**只按名取**导出器（`EXP.get("pj")`），⛔ 不再 import 导出层 ⇒「导出层 ⇄ 业务包」的环断开。
#    ⚠️ 表在 `app/export_bindings.py`（**唯一一处**）；本处只是"进程一起就填上"。
#    ⚠️ 放**模块顶层**（⛔ 别塞进 `create_app()`）：任何 `import app.main` 的路径都必须已注册
#       —— 测试直调导出件那条路走 `backend/tests/conftest.py` 的同一个 `register_all()`。
from app import export_bindings as _export_bindings
from app import core_bindings as _core_bindings
from app import domain_bindings as _domain_bindings
from app import project_lifecycle_bindings as _project_lifecycle_bindings

_export_bindings.register_all()

# ⭐ `core` 取数口注册（`TAIL-195` 批 1b · **同款装配层的活**）：
#    `core`（公共底座）里那三处"要读库"的地方 —— 系统设置 / 身份 → i8 绑定 / 全部项目行 ——
#    从此**不再 import 业务包**：口留在 `core`，取数实现留在数据主人的包里，本处负责接上
#    （表在 `app/core_bindings.py`，**唯一一处**）。
#    ⚠️ 同样放**模块顶层**：任何 `import app.main` 的路径都必须已接上（测试那条路见 `tests/conftest.py`）。
_core_bindings.register_all()
_project_lifecycle_bindings.register_all()
_domain_bindings.register_all()

def _client_ip(request: Request) -> str:
    client = request.client
    return client.host if client else ""


def _install_ip_allowlist(app: FastAPI) -> None:
    """应用层 IP 白名单（D1=A）。

    `ALLOWED_IP_CIDRS` 为空时：dev 放行；**prod 直接拒绝启动**（不接受"默认全放"）。
    """
    settings = get_settings()
    raw = (settings.allowed_ip_cidrs or "").strip()
    networks = [ip_network(cidr.strip()) for cidr in raw.split(",") if cidr.strip()]

    if not networks and settings.app_env != "dev":
        raise RuntimeError(
            "ALLOWED_IP_CIDRS 未配置 —— 非 dev 环境拒绝以「默认全放」启动（工程底线·安全）"
        )

    app.add_middleware(_IPAllowlist, networks=networks)


class _IPAllowlist:
    def __init__(self, app: ASGIApp, networks):
        self.app = app
        self.networks = networks

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.networks:
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        host = _client_ip(request)
        try:
            addr = ip_address(host)
        except ValueError:
            message = "来源地址非法"
        else:
            if any(addr in net for net in self.networks):
                await self.app(scope, receive, send)
                return
            get_logger().warning("IP 白名单拦截：{} {}", host, request.url.path)
            message = "来源 IP 不在允许范围"
        await JSONResponse({"code": "forbidden", "message": message}, status_code=403)(scope, receive, send)


class _SessionLoader:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        SESS.set_current_name("")
        try:
            who = SESS.read(Request(scope).cookies.get(SESS.COOKIE_NAME))
            if who:
                SESS.set_current_name(who)
            await self.app(scope, receive, send)
        finally:
            SESS.set_current_name("")


def _install_session(app: FastAPI) -> None:
    app.add_middleware(_SessionLoader)


#: 「写动作」的方法集（未登录 ⇒ 一律拒）—— 读方法（GET/HEAD/OPTIONS）**不在**其中（§1.5.1「只能看」）
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: 未登录也能打的**写**端点 —— **只管"登录本身"**（⛔ 往里加业务端点就是开口子）
AUTH_FREE_WRITE_PATHS = frozenset({"/m15/login", "/api/m15/logout"})


class _AuthGate:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in WRITE_METHODS:
            request = Request(scope)
            if request.url.path not in AUTH_FREE_WRITE_PATHS and not SESS.read(request.cookies.get(SESS.COOKIE_NAME)):
                get_logger().warning("未登录拦截写动作：{} {}", request.method, request.url.path)
                response = JSONResponse(
                    {"code": "unauthorized", "message": "未登录：本系统未登录只能查看，改数据请先登录"},
                    status_code=401,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _install_auth_gate(app: FastAPI) -> None:
    app.add_middleware(_AuthGate)


class _RequestId:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = (Headers(scope=scope).get("X-Request-ID") or uuid.uuid4().hex[:12])[:64]
        scope.setdefault("state", {})["request_id"] = rid

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Request-ID"] = rid
            await send(message)

        with get_logger().contextualize(request_id=rid):
            await self.app(scope, receive, send_with_id)


def _install_cors(app: FastAPI) -> None:
    settings = get_settings()
    origins = [o.strip() for o in (settings.cors_allow_origins or "").split(",") if o.strip()]
    if not origins:
        return  # 同源部署，无需 CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        get_logger().warning("业务错误 {}：{}", exc.code, exc.message)
        return JSONResponse(exc.to_payload(), status_code=exc.http_status)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    from app.mod03_notice.print_batch_store import prune_expired
    from app.mod13_oilcard.invoice_retirement import purge_expired
    from app.core.audit import purge_expired_audit_logs

    stopping = asyncio.Event()

    async def expire_runtime_data():
        while not stopping.is_set():
            try:
                await asyncio.wait_for(stopping.wait(), timeout=30)
                return
            except TimeoutError:
                pass
            try:
                await asyncio.to_thread(purge_expired)
            except Exception as error:
                get_logger().error('油卡已删发票清理失败，将继续重试：{}', type(error).__name__)
            try:
                await asyncio.to_thread(purge_expired_audit_logs)
            except Exception as error:
                get_logger().error('审计日志清理失败，将继续重试：{}', type(error).__name__)
            try:
                await asyncio.to_thread(prune_expired)
            except OSError as error:
                get_logger().error('打印批次状态清理失败，将继续重试：{}', type(error).__name__)

    setup_logging()
    get_logger().info("应用启动 env={}", get_settings().app_env)
    cleanup = asyncio.create_task(expire_runtime_data())
    try:
        yield
    finally:
        stopping.set()
        await cleanup
        get_logger().info("应用停止")


def _static_file(request: Request, path: Path, media_type: str) -> Response:
    """Revalidate on every request; stat is request-local, never a content cache."""
    headers = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    try:
        info = path.stat()
    except OSError:
        # Preserve FileResponse's existing missing-file failure path.
        return FileResponse(path, media_type=media_type, headers=headers)
    if not stat.S_ISREG(info.st_mode):
        return FileResponse(path, media_type=media_type, headers=headers)
    response = FileResponse(path, media_type=media_type, headers=headers, stat_result=info)
    # One semantic validator for identity and gzip; their encoded bytes differ.
    response.headers["etag"] = "W/" + response.headers["etag"]
    not_modified = False
    if "if-none-match" in request.headers:
        value = request.headers["if-none-match"]
        tag = r'(?:W/)?"[\x21\x23-\x7e\x80-\xff]*"'
        if value.strip() == "*":
            not_modified = True
        elif re.fullmatch(r"[ \t]*" + tag + r"(?:[ \t]*,[ \t]*" + tag + r")*[ \t]*", value):
            current = response.headers["etag"].removeprefix("W/")
            not_modified = any(t.removeprefix("W/") == current for t in re.findall(tag, value))
    elif "if-modified-since" in request.headers:
        try:
            since = parsedate_to_datetime(request.headers["if-modified-since"])
            modified = parsedate_to_datetime(response.headers["last-modified"])
            not_modified = since.tzinfo is not None and since >= modified
        except (ValueError, TypeError, OverflowError):
            pass
    if not_modified:
        return Response(status_code=304, headers={
            k: response.headers[k] for k in ("etag", "last-modified", "cache-control", "vary")
        })
    return response


def _env_frontend_app_dir_resolver():
    """Watch config.ENV_FILE by stat() and return updated FRONTEND_APP_DIR when .env changes."""
    from dotenv import dotenv_values
    from app.core import config as core_config

    env_path = core_config.ENV_FILE

    def _stat_sig(path: Path) -> tuple[int, int] | None:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    last_sig = _stat_sig(env_path)
    last_val: str | None = None

    def _resolve() -> str | None:
        nonlocal last_sig, last_val
        sig = _stat_sig(env_path)
        if sig is None or sig == last_sig:
            return last_val
        last_sig = sig
        try:
            parsed = dotenv_values(env_path)
        except OSError:
            return last_val
        raw = next((v for k, v in parsed.items() if k and k.upper() == "FRONTEND_APP_DIR"), None)
        value = (raw or "").strip()
        if value:
            candidate = Path(value)
            if not candidate.is_absolute():
                candidate = (env_path.parent / candidate).resolve()
            last_val = str(candidate)
        return last_val

    return _resolve


def create_app(*, preview_dir_resolver: Callable[[], str | None] | None = None) -> FastAPI:
    setup_logging()
    settings = get_settings()

    app = FastAPI(
        title="材料报表自动化工作台",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env == "dev" else None,
        redoc_url=None,
    )

    # GZip 会暂存响应头。文件首块前断连时，外围纯 ASGI 中间件允许下游无输出结束。
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

    # ⚠️ add 顺序 = CORS → audit → session → auth → request_id → 白名单（运行期执行顺序相反）
    _install_cors(app)
    from app.core.audit import install_audit_context
    install_audit_context(app)
    _install_session(app)
    _install_auth_gate(app)          # ⭐ §1.5.1「未登录 ⇒ 写动作一律拒」（2026-09-25 用户裁定 A）
    app.add_middleware(_RequestId)
    _install_ip_allowlist(app)
    _install_error_handlers(app)
    app.include_router(home_router)
    app.include_router(mod01_router)
    app.include_router(mod02_router)
    app.include_router(mod03_router)
    # ⭐ **JSON API 汇总**（前端壳 `app/web/` 用）：列表查询 ＋ 改分类 / 剔除 / 恢复 / 统计手改 /
    #    手动行增删 / 批量付款 —— 判定一律共用同一批纯函数出口。
    # ⚠️ 2026-09-19（`§19` 批 4 · **S4⑤**）：MOD-03 的**服务端渲染页已全部删除**（授权 `D18`）——
    #    静态页 `m03.html`（批 4.5）＋ 列表页 `/m03/notices` / 批量付款窗口 `/m03/pay` /
    #    查看关联 `/m03/notices/trace` ＋ 9 条行级 PRG（`notice_actions_router` / `notice_pay_router`）。
    #    ⛔ 此前的「本文件永远保留 / 用户裁定 A」是**张冠李戴**（裁定的对象是**前端形态**：
    #    保留后端托管单页 MVP · 不启用 Vue3 工程），2026-09-18 已当场更正 ⇒ 归入删除范围。
    app.include_router(mod03_api_router)
    # 系统付款计划已退出；原表核对由skill承接。
    # MOD-05 同款：`/m05` · `/m05/debt` · `/m05/ledger` · `/m05/stats` 都在本 router 内
    app.include_router(mod05_router)
    # MOD-08 起：报表域页面同样服务端渲染（`/m06` 过程资料 · `/m07` 收发结存 · `/m08` 库存单据）
    app.include_router(mod06_router)
    app.include_router(mod07_router)
    app.include_router(mod08_router)
    # MOD-09 特殊费用月报表（独立新报表 = 1 自动项 + N 手填项，§5.5 / `DEV-R-04`）
    app.include_router(mod09_router)
    # MOD-11 集采台账（M5 切片 5 · 2026-09-19 开工）：**从第一天起就是 JSON API ＋ 新壳**
    #  ⚠️ 本模块没有服务端渲染页；读 `/api/m11/list` · `/api/m11/detail`（写动作随 M5-4 进）
    app.include_router(mod11_router)
    app.include_router(oilcard_router)
    app.include_router(equipment_router)
    # ⛔ 原 `mod12_router`（差异登记的 JSON API）已撤 —— 见上方 import 处的说明（2026-09-20 用户裁定）
    app.include_router(mod14_router)
    # MOD-15 用户管理（`MOD-15` · §1.5）：**从第一天起就是 JSON API ＋ 新壳**（⛔ 无服务端渲染页）
    #  ⚠️ 本模块还顺手把 `core/identity.py` 的「当前登录用户」对到了**真实账号**
    #     （§1.5.1 末行：留痕的改前人 / 录入人「统一取当前登录用户」＝ 账号体系与业务字段的唯一接点）
    app.include_router(mod15_api_router)
    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "env": settings.app_env}

    @app.get("/static/theme.css", include_in_schema=False)
    def theme_css(request: Request) -> Response:
        from app.core.db import session_scope
        from app.mod15_user import repository as USR

        who = SESS.read(request.cookies.get(SESS.COOKIE_NAME))
        if who:
            with session_scope() as s:
                name = USR.theme_by_account(s, who)
        else:
            name = ui_theme.DEFAULT_THEME
        render = ui_theme.render_react_theme if request.query_params.get("surface") == "react" else ui_theme.render_theme
        return Response(
            content=render(name), media_type="text/css",
            headers={"Cache-Control": "no-cache"},
        )

    # 正式入口只挂载完整 React 发布包；空配置用于 API / 隔离预览，不恢复旧壳。
    if settings.frontend_app_dir:
        from app.core.frontend import install_frontend
        install_frontend(
            app,
            settings.frontend_app_dir,
            _static_file,
            base='/app',
            resolve_dir=_env_frontend_app_dir_resolver(),
        )

    # ⚠️ 根路径 `/` 已由 `home_router` 接管（**302 → `/app`** —— 看板已进壳），**别再注册第二个 `/`** ——
    #    FastAPI 按注册顺序匹配（先注册的赢），多注册一个会让人以为是它在生效。

    from app.core.frontend import install_preview
    install_preview(app, settings.frontend_preview_dir, _static_file, resolve_dir=preview_dir_resolver)

    return app


_DEFAULT_APP: FastAPI | None = None


def __getattr__(name: str) -> object:
    global _DEFAULT_APP
    if name == "app":
        if _DEFAULT_APP is None:
            _DEFAULT_APP = create_app()
        return _DEFAULT_APP
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
