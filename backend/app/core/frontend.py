"""Serve complete React releases without changing the API or database target."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import threading

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send

from app.core.logging import get_logger


def validate_frontend_dir(directory: str, *, base: str) -> Path:
    root = Path(directory).resolve(strict=True)
    if not (root / 'index.html').is_file() or not (root / 'assets').is_dir():
        raise RuntimeError('前端预览需要完整生产构建，请先执行 pnpm build')
    if base not in {'/app', '/preview'}:
        raise ValueError('Unsupported frontend entry')
    html = (root / 'index.html').read_text(encoding='utf-8')
    assets = re.findall(r'(?:src|href)=[\"\']([^\"\']*/assets/[^\"\']+)[\"\']', html)
    if not assets or any(not asset.startswith(base + '/assets/') for asset in assets):
        raise RuntimeError('前端构建基址与入口不一致')
    for asset in assets:
        path = (root / 'assets' / asset.split('/assets/', 1)[1]).resolve()
        if not path.is_relative_to(root / 'assets') or not path.is_file():
            raise RuntimeError('前端构建资源缺失')
    return root


class _FrontendReleaseHolder:
    """Atomically swaps validated frontend release directories without restarting the app."""

    def __init__(self, initial_root: Path, *, base: str, resolve_dir: Callable[[], str | None] | None = None) -> None:
        self._base = base
        self._resolve_dir = resolve_dir
        self._lock = threading.Lock()
        self._root = initial_root
        self._raw = str(initial_root)
        self._assets = StaticFiles(directory=initial_root / 'assets')
        self._last_failed: str | None = None

    def _refresh(self) -> None:
        if self._resolve_dir is None:
            return
        candidate = self._resolve_dir()
        if not candidate or candidate == self._raw or candidate == self._last_failed:
            return
        with self._lock:
            if candidate == self._raw or candidate == self._last_failed:
                return
            try:
                new_root = validate_frontend_dir(candidate, base=self._base)
                if new_root == self._root:
                    self._raw = candidate
                    self._last_failed = None
                    return
                new_assets = StaticFiles(directory=new_root / 'assets')
            except Exception as exc:
                self._last_failed = candidate
                get_logger().warning('忽略无效前端热切换目录 {}：{}', candidate, exc)
                return
            self._root = new_root
            self._raw = candidate
            self._assets = new_assets
            self._last_failed = None
            get_logger().info('前端 {} 资源热切换至 {}', self._base, new_root)

    @property
    def root(self) -> Path:
        self._refresh()
        return self._root

    async def serve_assets(self, scope: Scope, receive: Receive, send: Send) -> None:
        self._refresh()
        await self._assets(scope, receive, send)


def install_frontend(
    app: FastAPI,
    directory: str,
    static_file,
    *,
    base: str,
    resolve_dir: Callable[[], str | None] | None = None,
) -> None:
    if not directory:
        return
    root = validate_frontend_dir(directory, base=base)
    holder = _FrontendReleaseHolder(root, base=base, resolve_dir=resolve_dir)
    app.mount(base + '/assets', holder.serve_assets, name='frontend-' + base[1:] + '-assets')

    @app.get(base, include_in_schema=False)
    @app.get(base + '/{path:path}', include_in_schema=False)
    def frontend_preview(request: Request, path: str = ''):
        # Missing versioned assets must be 404, never the SPA document.
        if path.startswith('assets/') or Path(path).suffix:
            raise HTTPException(status_code=404)
        return static_file(request, holder.root / 'index.html', 'text/html')


def install_preview(
    app: FastAPI,
    directory: str,
    static_file,
    *,
    resolve_dir: Callable[[], str | None] | None = None,
) -> None:
    install_frontend(app, directory, static_file, base='/preview', resolve_dir=resolve_dir)
