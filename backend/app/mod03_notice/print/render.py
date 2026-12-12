"""出 PDF：Typst 沙箱子进程池渲染（主路径）与 Playwright 兜底（历史 HTML 入口）。

主路径（`render_typst_to_pdf` / `render_template_to_pdf`）：
- 使用 `typst==0.15.2` 离线编译 `TypstDocument`，单页热态 ~40 ms；
- 运行在 `ProcessPoolExecutor(max_workers=1, max_tasks_per_child=500)` 中，
  隔离原生内存峰值与偶发异常，每 500 次自动回收子进程；
- 静态 CJK 字体隔离（默认硬链 `msyh.ttc` / `msyhbd.ttc` / `simsun.ttc` 到子进程私有目录，
  `ignore_system_fonts=True`，规避可变字体 `NotoSansSC-VF.ttf` 字重退化与豆腐块）；
- 绝不持有数据库写事务。
"""

from __future__ import annotations

import concurrent.futures
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from app.core.errors import ExternalServiceError, human_reason
from app.mod03_notice.print.template import PrintTemplate
from app.mod03_notice.print.typst_template import TypstDocument, build_typst_document

DEFAULT_STATIC_CJK_FONTS: tuple[str, ...] = ("msyh.ttc", "msyhbd.ttc", "simsun.ttc")
DEFAULT_MAX_TASKS_PER_CHILD = 500
DEFAULT_RENDER_TIMEOUT_SECONDS = 30.0

_WORKER_ROOT: Path | None = None
_WORKER_FONT_DIR: Path | None = None


def resolve_static_cjk_fonts(
    font_paths: tuple[str, ...] | None = None,
    *,
    windows_fonts_dir: Path | None = None,
) -> tuple[str, ...]:
    """解析静态 CJK 字体文件路径（只收静态 TTF/TTC，不扫系统目录里的 VF 字体）。"""
    if font_paths is not None:
        return tuple(str(Path(p)) for p in font_paths if Path(p).is_file())
    base = windows_fonts_dir or Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    found: list[str] = []
    for name in DEFAULT_STATIC_CJK_FONTS:
        candidate = base / name
        if candidate.is_file():
            found.append(str(candidate))
    return tuple(found)


def _prepare_typst_workdir(
    font_files: tuple[str, ...],
) -> tuple[tempfile.TemporaryDirectory[str], Path, Path]:
    tmp = tempfile.TemporaryDirectory(prefix="mtrl_typst_", ignore_cleanup_errors=True)
    base = Path(tmp.name)
    doc_dir = base / "doc"
    doc_dir.mkdir()
    font_dir = base / "fonts"
    font_dir.mkdir()
    linked = 0
    for src_str in font_files:
        src = Path(src_str)
        if not src.is_file():
            continue
        dst = font_dir / src.name
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        linked += 1
    if linked == 0:
        tmp.cleanup()
        raise RuntimeError(
            "未找到可用的静态 CJK 字体文件（msyh.ttc / msyhbd.ttc / simsun.ttc），拒绝生成无字形 PDF。"
        )
    return tmp, doc_dir, font_dir


def _init_typst_worker(doc_dir: str, font_dir: str) -> None:
    global _WORKER_ROOT, _WORKER_FONT_DIR
    _WORKER_ROOT = Path(doc_dir)
    _WORKER_FONT_DIR = Path(font_dir)


def _compile_typst_in_worker(doc_src: str, slot_images: dict[str, bytes]) -> bytes:
    import typst

    if _WORKER_ROOT is None or _WORKER_FONT_DIR is None:
        raise RuntimeError("Typst worker 未初始化。")
    for stale in _WORKER_ROOT.glob("sig_*"):
        try:
            stale.unlink()
        except OSError:
            pass
    for name, data in slot_images.items():
        if "/" in name or "\\" in name or ".." in name:
            raise ValueError(f"非法槽位文件名：{name}")
        (_WORKER_ROOT / name).write_bytes(data)
    main_file = _WORKER_ROOT / "main.typ"
    main_file.write_text(doc_src, encoding="utf-8")
    pdf = typst.compile(
        str(main_file),
        root=str(_WORKER_ROOT),
        font_paths=[str(_WORKER_FONT_DIR)],
        ignore_system_fonts=True,
    )
    if pdf is None:
        raise RuntimeError("Typst 编译未返回 PDF 字节。")
    return bytes(pdf)


class PdfRenderer:
    """PDF 渲染器：主路径走 Typst 可回收子进程池，保留历史 HTML 兜底接口。"""

    def __init__(
        self,
        browsers_path: str | None = None,
        *,
        font_paths: tuple[str, ...] | None = None,
        max_tasks_per_child: int = DEFAULT_MAX_TASKS_PER_CHILD,
        timeout_seconds: float = DEFAULT_RENDER_TIMEOUT_SECONDS,
    ) -> None:
        self._browsers_path = browsers_path or os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        self._font_files = resolve_static_cjk_fonts(font_paths)
        if not self._font_files:
            raise RuntimeError(
                "未找到可用的静态 CJK 字体文件（msyh.ttc / msyhbd.ttc / simsun.ttc），拒绝生成无字形 PDF。"
            )
        self._max_tasks_per_child = max(1, int(max_tasks_per_child))
        self._timeout_seconds = float(timeout_seconds)
        self._pool: concurrent.futures.ProcessPoolExecutor | None = None
        self._workdir_tmp: tempfile.TemporaryDirectory[str] | None = None
        self._browser: Any = None
        self._playwright: Any = None

    def _ensure_pool(self) -> concurrent.futures.ProcessPoolExecutor:
        if self._pool is None:
            if self._workdir_tmp is not None:
                self._workdir_tmp.cleanup()
                self._workdir_tmp = None
            tmp, doc_dir, font_dir = _prepare_typst_workdir(self._font_files)
            try:
                self._pool = concurrent.futures.ProcessPoolExecutor(
                    max_workers=1,
                    max_tasks_per_child=self._max_tasks_per_child,
                    initializer=_init_typst_worker,
                    initargs=(str(doc_dir), str(font_dir)),
                )
            except Exception:
                tmp.cleanup()
                raise
            self._workdir_tmp = tmp
        return self._pool

    def _reset_pool(self, *, wait: bool = False, kill: bool = False) -> None:
        pool = self._pool
        self._pool = None
        tmp = self._workdir_tmp
        self._workdir_tmp = None
        if pool is not None:
            procs = list((getattr(pool, "_processes", None) or {}).values()) if kill else []
            if kill:
                try:
                    kill_workers = getattr(pool, "kill_workers", None)
                    if callable(kill_workers):
                        kill_workers()
                    else:
                        for proc in procs:
                            proc.kill()
                except Exception as exc:  # noqa: BLE001
                    logging.getLogger(__name__).warning("Typst 渲染子进程强杀失败：%s", type(exc).__name__)
            try:
                pool.shutdown(wait=wait, cancel_futures=True)
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).warning("Typst 渲染池关闭失败：%s", type(exc).__name__)
            for proc in procs:
                try:
                    proc.join(timeout=2.0)
                except Exception as exc:  # noqa: BLE001
                    logging.getLogger(__name__).warning("Typst 渲染子进程回收等待失败：%s", type(exc).__name__)
        if tmp is not None:
            try:
                tmp.cleanup()
            except OSError:
                pass

    def render_typst_to_pdf(self, doc: TypstDocument) -> bytes:
        """在隔离且可回收的子进程池内将 `TypstDocument` 编译为 PDF 字节。"""
        try:
            pool = self._ensure_pool()
            future = pool.submit(_compile_typst_in_worker, doc.source, doc.images)
            return future.result(timeout=self._timeout_seconds)
        except (TimeoutError, concurrent.futures.BrokenExecutor) as exc:
            self._reset_pool(wait=True, kill=True)
            raise ExternalServiceError(human_reason("PDF 渲染失败", exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(human_reason("PDF 渲染失败", exc)) from exc

    def render_template_to_pdf(
        self,
        tpl: PrintTemplate,
        *,
        values: dict | None = None,
        detail_rows: list[dict] | None = None,
        signatures: dict | None = None,
        geometry: dict | None = None,
        detail_ids: frozenset[str] | None = None,
    ) -> bytes:
        """模板 + 数据 → Typst 渲染出 PDF 字节。"""
        doc = build_typst_document(
            tpl,
            values=values,
            detail_rows=detail_rows,
            signatures=signatures,
            geometry=geometry,
            detail_ids=detail_ids,
        )
        return self.render_typst_to_pdf(doc)

    def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        from playwright.sync_api import sync_playwright

        if self._browsers_path:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = self._browsers_path
        pw = sync_playwright().start()
        self._playwright = pw
        self._browser = pw.chromium.launch(headless=True)
        return self._browser

    def render_html_to_pdf(self, html: str) -> bytes:
        """历史 HTML → PDF 兜底入口（供仍传原始 HTML 的探针脚本使用）。"""
        try:
            browser = self._ensure_browser()
            page = browser.new_page()
            try:
                page.set_content(html, wait_until="networkidle")
                pdf = page.pdf(print_background=True, format="A4")
            finally:
                page.close()
        except Exception as exc:  # noqa: BLE001
            raise ExternalServiceError(human_reason("PDF 渲染失败", exc)) from exc
        return pdf

    def close(self) -> None:
        self._reset_pool(wait=True)
        # 外部约束: M0-0B Playwright browser.close() 在 Windows 下会挂死，仅停止宿主句柄
        try:
            if self._playwright is not None:
                self._playwright.stop()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("PDF 渲染器停止失败：%s", type(exc).__name__)
        self._browser = None
        self._playwright = None


__all__ = [
    "DEFAULT_MAX_TASKS_PER_CHILD",
    "DEFAULT_RENDER_TIMEOUT_SECONDS",
    "DEFAULT_STATIC_CJK_FONTS",
    "PdfRenderer",
    "resolve_static_cjk_fonts",
]
