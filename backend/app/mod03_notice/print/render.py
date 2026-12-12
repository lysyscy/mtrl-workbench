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
import re
import shutil
import struct
import tempfile
from pathlib import Path
from typing import Any

from app.core.errors import ExternalServiceError, human_reason
from app.mod03_notice.print.template import PrintTemplate
from app.mod03_notice.print.typst_template import TypstDocument, build_typst_document

DEFAULT_STATIC_CJK_FONTS: tuple[str, ...] = ("msyh.ttc", "msyhbd.ttc", "simsun.ttc")
DEFAULT_MAX_TASKS_PER_CHILD = 500
DEFAULT_RENDER_TIMEOUT_SECONDS = 30.0
_CJK_PROBE_CODEPOINTS: tuple[int, ...] = tuple(ord(ch) for ch in "付款通知书中文")

_WORKER_ROOT: Path | None = None
_WORKER_FONT_DIR: Path | None = None


def _cmap_format4_has_all(data: bytes, sub_offset: int, codepoints: tuple[int, ...]) -> bool:
    if sub_offset + 14 > len(data):
        return False
    seg_count_x2 = struct.unpack_from(">H", data, sub_offset + 6)[0]
    seg_count = seg_count_x2 // 2
    end_off = sub_offset + 14
    start_off = end_off + seg_count_x2 + 2
    delta_off = start_off + seg_count_x2
    range_off = delta_off + seg_count_x2
    if range_off + seg_count_x2 > len(data):
        return False
    for cp in codepoints:
        if cp > 0xFFFF:
            return False
        matched = False
        for i in range(seg_count):
            end_code = struct.unpack_from(">H", data, end_off + i * 2)[0]
            if cp > end_code:
                continue
            start_code = struct.unpack_from(">H", data, start_off + i * 2)[0]
            if cp < start_code:
                break
            id_delta = struct.unpack_from(">h", data, delta_off + i * 2)[0]
            id_range_pos = range_off + i * 2
            id_range_offset = struct.unpack_from(">H", data, id_range_pos)[0]
            if id_range_offset == 0:
                glyph_id = (cp + id_delta) & 0xFFFF
            else:
                glyph_pos = id_range_pos + id_range_offset + (cp - start_code) * 2
                if glyph_pos + 2 > len(data):
                    return False
                raw_gid = struct.unpack_from(">H", data, glyph_pos)[0]
                glyph_id = ((raw_gid + id_delta) & 0xFFFF) if raw_gid != 0 else 0
            matched = glyph_id != 0
            break
        if not matched:
            return False
    return True


def _cmap_format12_has_all(data: bytes, sub_offset: int, codepoints: tuple[int, ...]) -> bool:
    if sub_offset + 16 > len(data):
        return False
    n_groups = struct.unpack_from(">I", data, sub_offset + 12)[0]
    groups_off = sub_offset + 16
    if groups_off + n_groups * 12 > len(data):
        return False
    for cp in codepoints:
        lo, hi = 0, n_groups - 1
        matched = False
        while lo <= hi:
            mid = (lo + hi) // 2
            start_c, end_c, start_gid = struct.unpack_from(">III", data, groups_off + mid * 12)
            if cp < start_c:
                hi = mid - 1
            elif cp > end_c:
                lo = mid + 1
            else:
                matched = (start_gid + (cp - start_c)) != 0
                break
        if not matched:
            return False
    return True


def _sfnt_face_covers_cjk(data: bytes, face_offset: int) -> bool:
    if face_offset + 12 > len(data):
        return False
    sfnt_tag = data[face_offset : face_offset + 4]
    if sfnt_tag not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        return False
    num_tables = struct.unpack_from(">H", data, face_offset + 4)[0]
    records_off = face_offset + 12
    if records_off + num_tables * 16 > len(data):
        return False
    cmap_offset: int | None = None
    tables: dict[bytes, tuple[int, int]] = {}
    for i in range(num_tables):
        rec = records_off + i * 16
        tag = data[rec : rec + 4]
        t_offset, t_length = struct.unpack_from(">II", data, rec + 8)
        if t_offset + t_length > len(data):
            return False
        tables[tag] = (t_offset, t_length)
        if tag == b"cmap":
            cmap_offset = t_offset
    has_truetype = (
        tables.get(b"glyf", (0, 0))[1] > 0 and tables.get(b"loca", (0, 0))[1] > 0
    )
    has_cff = tables.get(b"CFF ", (0, 0))[1] > 0 or tables.get(b"CFF2", (0, 0))[1] > 0
    if not (has_truetype or has_cff):
        return False
    if cmap_offset is None or cmap_offset + 4 > len(data):
        return False
    num_subtables = struct.unpack_from(">H", data, cmap_offset + 2)[0]
    if cmap_offset + 4 + num_subtables * 8 > len(data):
        return False
    for i in range(num_subtables):
        enc_pos = cmap_offset + 4 + i * 8
        platform_id, encoding_id, rel_offset = struct.unpack_from(">HHI", data, enc_pos)
        if not (platform_id == 0 or (platform_id == 3 and encoding_id in (1, 10))):
            continue
        sub_offset = cmap_offset + rel_offset
        if sub_offset + 2 > len(data):
            continue
        fmt = struct.unpack_from(">H", data, sub_offset)[0]
        if fmt == 4 and _cmap_format4_has_all(data, sub_offset, _CJK_PROBE_CODEPOINTS):
            return True
        if fmt == 12 and _cmap_format12_has_all(data, sub_offset, _CJK_PROBE_CODEPOINTS):
            return True
    return False


def _font_covers_cjk(path: Path) -> bool:
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if len(data) < 12:
        return False
    if data[:4] == b"ttcf":
        num_fonts = struct.unpack_from(">I", data, 8)[0]
        if 12 + num_fonts * 4 > len(data):
            return False
        for i in range(num_fonts):
            face_offset = struct.unpack_from(">I", data, 12 + i * 4)[0]
            if _sfnt_face_covers_cjk(data, face_offset):
                return True
        return False
    return _sfnt_face_covers_cjk(data, 0)


def resolve_static_cjk_fonts(
    font_paths: tuple[str, ...] | None = None,
    *,
    windows_fonts_dir: Path | None = None,
) -> tuple[str, ...]:
    """解析静态 CJK 字体文件路径（只收含中文字形的静态 TTF/TTC，不扫系统目录里的 VF 字体）。"""
    if font_paths is not None:
        return tuple(
            str(Path(p))
            for p in font_paths
            if Path(p).is_file() and _font_covers_cjk(Path(p))
        )
    base = windows_fonts_dir or Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    found: list[str] = []
    for name in DEFAULT_STATIC_CJK_FONTS:
        candidate = base / name
        if candidate.is_file() and _font_covers_cjk(candidate):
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
    try:
        pdf = typst.compile(
            str(main_file),
            root=str(_WORKER_ROOT),
            font_paths=[str(_WORKER_FONT_DIR)],
            ignore_system_fonts=True,
        )
    except Exception as exc:  # noqa: BLE001
        if not slot_images or "failed to decode image" not in str(exc).lower():
            raise
        cleaned_src = doc_src
        probe_file = _WORKER_ROOT / "_probe_sig.typ"
        for name in slot_images:
            probe_file.write_text(f'#image("{name}")', encoding="utf-8")
            try:
                typst.compile(
                    str(probe_file),
                    root=str(_WORKER_ROOT),
                    font_paths=[str(_WORKER_FONT_DIR)],
                    ignore_system_fonts=True,
                )
            except Exception:  # noqa: BLE001
                cleaned_src = re.sub(
                    rf'image\("{re.escape(name)}"[^)]*\)',
                    "[]",
                    cleaned_src,
                )
        try:
            probe_file.unlink()
        except OSError:
            pass
        if cleaned_src == doc_src:
            raise
        main_file.write_text(cleaned_src, encoding="utf-8")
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
