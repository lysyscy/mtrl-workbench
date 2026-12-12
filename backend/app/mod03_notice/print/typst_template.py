"""版式模板 → Typst 源码与固定槽位图片映射（纯函数，不连库、不发请求）。

几何与样式与 `print/template.py`（HTML/CSS 基线）严格对齐：
- px → pt 换算：`GEOMETRY["scale"] (0.684) × 0.75`；
- 框线：先汇总 `H_edges` / `V_edges` 边矩阵，再按游程合并输出 `table.hline` / `table.vline`
  （表格本身 `stroke: none`，杜绝幽灵框线与双倍粗细）；
- 行高：`rows: auto` + 每行首格零宽撑杆（`box(width: 0pt, height: ...)`），保证行高不小于模板设计高度且多行文本自动撑开；
- 签名图：固定槽位键 `"sig_N.png"` 落入沙箱目录，禁用 `image.decode`；
- 排版对齐：`cjk-latin-spacing: none`、`top-edge: "ascender", bottom-edge: "descender"`、
  `leading: 0.47em`、`pad(y: 0.24 * font_pt)` 与 ASCII 零宽折行（对应 CSS `line-height: 1.5` 与 `word-break: break-all`）。
"""

from __future__ import annotations

import base64
import re
import struct
import zlib
from dataclasses import dataclass

from app.mod03_notice.print.template import (
    DS_DETAIL,
    GEOMETRY,
    PrintTemplate,
    is_image_cell,
    node_of,
)

PX_TO_PT = 0.75
DEFAULT_LEADING_EM = 0.47
DEFAULT_Y_INSET_EM = 0.24

_FONT_SIZE_RE = re.compile(r"htFontSize_(\d+)")
_COLOR_HEX_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_BMP_DIMENSION = 16384
_MAX_BMP_PIXELS = 64_000_000


@dataclass(frozen=True)
class TypstDocument:
    """一次 Typst 编译所需的全部输入（源码 + 固定槽位签名图 + 签名落点日志）。"""

    source: str
    images: dict[str, bytes]
    signature_slots: list[tuple]


def _font_px(cell: dict, default: float) -> float:
    found = _FONT_SIZE_RE.search(str(cell.get("className") or ""))
    return float(found.group(1)) if found else float(default)


def _safe_color(raw: object) -> str:
    text = str(raw or "#000000").strip()
    return text if _COLOR_HEX_RE.match(text) else "#000000"


def _insert_ascii_zwsp(line: str) -> str:
    if not line:
        return ""
    out: list[str] = []
    n = len(line)
    for i, ch in enumerate(line):
        out.append(ch)
        if i + 1 < n:
            nxt = line[i + 1]
            if ch.isascii() and not ch.isspace() and nxt.isascii() and not nxt.isspace():
                out.append("\u200b")
    return "".join(out)


def _typst_escape(text: str) -> str:
    """将单元格文本转为 Typst 字符串字面量，彻底阻断标记解析并保留 ASCII 零宽折行。"""
    if not text:
        return ""
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    parts: list[str] = []
    for line in s.split("\n"):
        escaped = _insert_ascii_zwsp(line).replace("\\", "\\\\").replace('"', '\\"')
        parts.append(f'#"{escaped}"')
    return "#linebreak()".join(parts)


def _encode_png(width: int, height: int, scanlines: list[bytes], *, rgba: bool) -> bytes:
    raw = bytearray()
    for row in scanlines:
        raw.append(0)
        raw.extend(row)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    color_type = 6 if rgba else 2
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + _chunk(b"IEND", b"")
    )


def _mask_shift_and_scale(mask: int) -> tuple[int, int]:
    if mask == 0:
        return 0, 0
    shift = (mask & -mask).bit_length() - 1
    max_val = mask >> shift
    return shift, max_val


def _extract_channel(pixel: int, mask: int, shift: int, max_val: int) -> int:
    if mask == 0 or max_val == 0:
        return 0
    val = (pixel & mask) >> shift
    return 255 if max_val == 255 and val == 255 else (val * 255 + max_val // 2) // max_val


def _bmp_to_png(data: bytes) -> bytes | None:
    if len(data) < 54 or data[:2] != b"BM":
        return None
    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    dib_size = struct.unpack_from("<I", data, 14)[0]
    if dib_size < 40 or len(data) < 14 + dib_size:
        return None
    width, raw_height, planes, bpp, compression = struct.unpack_from("<iiHHI", data, 18)
    clr_used = struct.unpack_from("<I", data, 46)[0]
    height = abs(raw_height)
    if (
        width <= 0
        or height <= 0
        or width > _MAX_BMP_DIMENSION
        or height > _MAX_BMP_DIMENSION
        or width * height > _MAX_BMP_PIXELS
        or planes != 1
        or bpp not in (1, 4, 8, 24, 32)
        or compression not in (0, 3)
    ):
        return None
    if compression == 3 and bpp != 32:
        return None

    row_stride = ((bpp * width + 31) // 32) * 4
    if pixel_offset + row_stride * height > len(data):
        return None

    top_down = raw_height < 0
    row_indices = range(height) if top_down else range(height - 1, -1, -1)

    if bpp in (1, 4, 8):
        palette_offset = 14 + dib_size
        palette_count = clr_used if clr_used > 0 else (1 << bpp)
        if palette_offset + palette_count * 4 > len(data):
            return None
        palette = [
            (data[palette_offset + i * 4 + 2], data[palette_offset + i * 4 + 1], data[palette_offset + i * 4])
            for i in range(palette_count)
        ]
        scanlines: list[bytes] = []
        for y in row_indices:
            src_start = pixel_offset + y * row_stride
            out = bytearray(width * 3)
            for x in range(width):
                if bpp == 8:
                    idx = data[src_start + x]
                elif bpp == 4:
                    byte = data[src_start + (x // 2)]
                    idx = (byte >> 4) if x % 2 == 0 else (byte & 0x0F)
                else:
                    byte = data[src_start + (x // 8)]
                    idx = (byte >> (7 - (x % 8))) & 1
                if idx >= len(palette):
                    return None
                r, g, b = palette[idx]
                pos = x * 3
                out[pos] = r
                out[pos + 1] = g
                out[pos + 2] = b
            scanlines.append(bytes(out))
        return _encode_png(width, height, scanlines, rgba=False)

    if bpp == 24:
        scanlines = []
        for y in row_indices:
            src_start = pixel_offset + y * row_stride
            out = bytearray(width * 3)
            for x in range(width):
                p = src_start + x * 3
                pos = x * 3
                out[pos] = data[p + 2]
                out[pos + 1] = data[p + 1]
                out[pos + 2] = data[p]
            scanlines.append(bytes(out))
        return _encode_png(width, height, scanlines, rgba=False)

    if compression == 3:
        mask_offset = 14 + 40
        if len(data) < mask_offset + 12:
            return None
        r_mask, g_mask, b_mask = struct.unpack_from("<III", data, mask_offset)
        a_mask = struct.unpack_from("<I", data, mask_offset + 12)[0] if dib_size >= 56 else 0
    else:
        r_mask, g_mask, b_mask, a_mask = 0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000

    r_shift, r_max = _mask_shift_and_scale(r_mask)
    g_shift, g_max = _mask_shift_and_scale(g_mask)
    b_shift, b_max = _mask_shift_and_scale(b_mask)
    a_shift, a_max = _mask_shift_and_scale(a_mask)

    scanlines = []
    has_alpha = False
    for y in row_indices:
        src_start = pixel_offset + y * row_stride
        out = bytearray(width * 4)
        for x in range(width):
            pixel = struct.unpack_from("<I", data, src_start + x * 4)[0]
            pos = x * 4
            out[pos] = _extract_channel(pixel, r_mask, r_shift, r_max)
            out[pos + 1] = _extract_channel(pixel, g_mask, g_shift, g_max)
            out[pos + 2] = _extract_channel(pixel, b_mask, b_shift, b_max)
            alpha = _extract_channel(pixel, a_mask, a_shift, a_max) if a_mask else 255
            if alpha != 0:
                has_alpha = True
            out[pos + 3] = alpha
        scanlines.append(bytes(out))
    if not has_alpha:
        opaque_lines: list[bytes] = []
        for line in scanlines:
            buf = bytearray(line)
            buf[3::4] = b"\xff" * width
            opaque_lines.append(bytes(buf))
        scanlines = opaque_lines
    return _encode_png(width, height, scanlines, rgba=True)


_MAX_PNG_DECOMPRESSED_BYTES = 32 * 1024 * 1024
_PNG_CHANNELS_BY_COLOR_TYPE: dict[int, int] = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _expected_png_raw_size(
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    interlace: int,
) -> int | None:
    channels = _PNG_CHANNELS_BY_COLOR_TYPE.get(color_type)
    if channels is None or bit_depth not in (1, 2, 4, 8, 16) or interlace not in (0, 1):
        return None
    bits_per_pixel = channels * bit_depth
    if interlace == 0:
        row_bytes = (width * bits_per_pixel + 7) // 8
        return height * (1 + row_bytes)
    adam7 = (
        (0, 0, 8, 8),
        (4, 0, 8, 8),
        (0, 4, 4, 8),
        (2, 0, 4, 4),
        (0, 2, 2, 4),
        (1, 0, 2, 2),
        (0, 1, 1, 2),
    )
    total = 0
    for x0, y0, dx, dy in adam7:
        pw = (width - x0 + dx - 1) // dx if width > x0 else 0
        ph = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pw > 0 and ph > 0:
            total += ph * (1 + (pw * bits_per_pixel + 7) // 8)
    return total


def _is_valid_png(raw: bytes) -> bool:
    if len(raw) < 33 or not raw.startswith(_PNG_SIGNATURE):
        return False
    pos = 8
    saw_ihdr = False
    saw_iend = False
    expected_len: int | None = None
    idat_chunks: list[bytes] = []
    while pos + 12 <= len(raw):
        chunk_len = struct.unpack_from(">I", raw, pos)[0]
        chunk_type = raw[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + chunk_len
        if data_end + 4 > len(raw):
            return False
        expected_crc = struct.unpack_from(">I", raw, data_end)[0]
        actual_crc = zlib.crc32(raw[pos + 4 : data_end]) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            return False
        if not saw_ihdr:
            if chunk_type != b"IHDR" or chunk_len != 13:
                return False
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack_from(
                ">IIBBBBB", raw, data_start
            )
            if width <= 0 or height <= 0 or comp != 0 or filt != 0:
                return False
            expected_len = _expected_png_raw_size(width, height, bit_depth, color_type, interlace)
            if expected_len is None or expected_len <= 0 or expected_len > _MAX_PNG_DECOMPRESSED_BYTES:
                return False
            saw_ihdr = True
        elif chunk_type == b"IDAT":
            idat_chunks.append(raw[data_start:data_end])
        elif chunk_type == b"IEND":
            if chunk_len != 0:
                return False
            saw_iend = True
            break
        pos = data_end + 4
    if not (saw_ihdr and saw_iend and idat_chunks) or expected_len is None:
        return False
    try:
        decomp = zlib.decompressobj()
        out = decomp.decompress(b"".join(idat_chunks), expected_len + 1)
        if not decomp.eof or decomp.unconsumed_tail:
            return False
        tail = decomp.flush(1)
    except zlib.error:
        return False
    return len(out) + len(tail) == expected_len


def _is_valid_jpeg(raw: bytes) -> bool:
    if len(raw) < 12 or not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        return False
    pos = 2
    saw_sof = False
    saw_sos = False
    end = len(raw) - 2
    while pos < end:
        if raw[pos] != 0xFF:
            return False
        while pos < end and raw[pos] == 0xFF:
            pos += 1
        if pos >= end:
            break
        marker = raw[pos]
        pos += 1
        if marker in (0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7):
            continue
        if marker == 0xD9:
            break
        if pos + 2 > len(raw):
            return False
        seg_len = struct.unpack_from(">H", raw, pos)[0]
        if seg_len < 2 or pos + seg_len > len(raw):
            return False
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if seg_len < 8:
                return False
            height, width = struct.unpack_from(">HH", raw, pos + 3)
            if width <= 0 or height <= 0:
                return False
            saw_sof = True
        if marker == 0xDA:
            saw_sos = True
            break
        pos += seg_len
    return saw_sof and saw_sos


def _is_valid_gif(raw: bytes) -> bool:
    if len(raw) < 14 or not raw.startswith((b"GIF87a", b"GIF89a")) or raw[-1] != 0x3B:
        return False
    width, height = struct.unpack_from("<HH", raw, 6)
    if width <= 0 or height <= 0:
        return False
    packed = raw[10]
    pos = 13
    if packed & 0x80:
        gct_size = 3 * (1 << ((packed & 0x07) + 1))
        pos += gct_size
    if pos >= len(raw):
        return False
    saw_image = False
    while pos < len(raw):
        block = raw[pos]
        pos += 1
        if block == 0x3B:
            return saw_image
        if block == 0x2C:
            if pos + 9 > len(raw):
                return False
            img_w, img_h = struct.unpack_from("<HH", raw, pos + 4)
            img_packed = raw[pos + 8]
            if img_w <= 0 or img_h <= 0:
                return False
            pos += 9
            if img_packed & 0x80:
                pos += 3 * (1 << ((img_packed & 0x07) + 1))
            if pos >= len(raw):
                return False
            lzw_min = raw[pos]
            if lzw_min < 2 or lzw_min > 8:
                return False
            pos += 1
            while pos < len(raw):
                sub_len = raw[pos]
                pos += 1
                if sub_len == 0:
                    break
                pos += sub_len
            if pos > len(raw):
                return False
            saw_image = True
        elif block == 0x21:
            if pos >= len(raw):
                return False
            pos += 1
            while pos < len(raw):
                sub_len = raw[pos]
                pos += 1
                if sub_len == 0:
                    break
                pos += sub_len
            if pos > len(raw):
                return False
        else:
            return False
    return False


def _has_webp_bitstream_chunk(
    raw: bytes, start: int, end: int, *, allow_anmf: bool = True
) -> bool:
    pos = start
    while pos + 8 <= end:
        sub_tag = raw[pos : pos + 4]
        sub_size = struct.unpack_from("<I", raw, pos + 4)[0]
        data_pos = pos + 8
        if data_pos + sub_size > end:
            return False
        if sub_tag == b"VP8 " and sub_size >= 10 and raw[data_pos + 3 : data_pos + 6] == b"\x9d\x01\x2a":
            return True
        if sub_tag == b"VP8L" and sub_size >= 5 and raw[data_pos] == 0x2F:
            return True
        if allow_anmf and sub_tag == b"ANMF" and sub_size >= 24:
            if _has_webp_bitstream_chunk(raw, data_pos + 16, data_pos + sub_size, allow_anmf=False):
                return True
        pos = data_pos + sub_size + (sub_size & 1)
    return False


def _is_valid_webp(raw: bytes) -> bool:
    if len(raw) < 20 or not raw.startswith(b"RIFF") or raw[8:12] != b"WEBP":
        return False
    riff_size = struct.unpack_from("<I", raw, 4)[0]
    if riff_size + 8 != len(raw):
        return False
    chunk_tag = raw[12:16]
    chunk_size = struct.unpack_from("<I", raw, 16)[0]
    if 20 + chunk_size > len(raw):
        return False
    if chunk_tag == b"VP8 ":
        return chunk_size >= 10 and raw[23:26] == b"\x9d\x01\x2a"
    if chunk_tag == b"VP8L":
        return chunk_size >= 5 and raw[20] == 0x2F
    if chunk_tag == b"VP8X":
        if chunk_size < 10:
            return False
        pos = 20 + chunk_size + (chunk_size & 1)
        return _has_webp_bitstream_chunk(raw, pos, len(raw))
    return False


def _normalize_signature_image(raw: bytes) -> tuple[str, bytes] | None:
    if raw.startswith(_PNG_SIGNATURE):
        return (".png", raw) if _is_valid_png(raw) else None
    if raw.startswith(b"\xff\xd8\xff"):
        return (".jpg", raw) if _is_valid_jpeg(raw) else None
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return (".gif", raw) if _is_valid_gif(raw) else None
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return (".webp", raw) if _is_valid_webp(raw) else None
    if raw.startswith(b"BM"):
        converted = _bmp_to_png(raw)
        return (".png", converted) if converted else None
    return None


def _data_uri_to_bytes(uri: str) -> bytes | None:
    if not uri or not uri.startswith("data:"):
        return None
    comma = uri.find(",")
    if comma < 0:
        return None
    meta = uri[5:comma]
    payload = uri[comma + 1 :]
    if ";base64" not in meta:
        return None
    try:
        return base64.b64decode(payload)
    except Exception:  # noqa: BLE001
        return None


def build_typst_document(
    tpl: PrintTemplate,
    *,
    values: dict | None = None,
    detail_rows: list[dict] | None = None,
    signatures: dict | None = None,
    geometry: dict | None = None,
    detail_ids: frozenset[str] | None = None,
) -> TypstDocument:
    """模板 + 数据 → `TypstDocument(source, images, signature_slots)`。"""
    g = {**GEOMETRY, **(geometry or {})}
    scale = float(g["scale"])
    px2pt = scale * PX_TO_PT
    border_pt = float(g["border_px"]) * PX_TO_PT
    sig_h_pt = float(g["sig_h"]) * px2pt
    values = values or {}
    rows_data = list(detail_rows or [{}])
    signatures = signatures or {}
    det_ids = detail_ids or DS_DETAIL

    colw_pt = [round(tpl.col_width(i) * px2pt, 3) for i in range(tpl.cols)]
    mg = tpl.margin
    mtop = float(mg.get("top") or 5)
    mleft = float(mg.get("left") or 10)
    mright = float(mg.get("right") or 10)
    mdown = mg.get("down")
    mbot = float(mdown if mdown is not None else 5)

    by_row = tpl.cells_by_row()
    expanded_rows: list[tuple[float, list[dict], dict | None]] = []
    for r in range(tpl.rows):
        row_cells = sorted(by_row.get(r, []), key=lambda x: int(x.get("col") or 0))
        if not row_cells:
            continue
        row_h_pt = round(tpl.row_height(r) * px2pt, 3)
        repeats = rows_data if tpl.is_detail_row(r, det_ids) else [None]
        for detail in repeats:
            expanded_rows.append((row_h_pt, row_cells, detail))

    num_rows = len(expanded_rows)
    num_cols = tpl.cols

    h_edges: list[list[str | None]] = [[None] * num_cols for _ in range(num_rows + 1)]
    v_edges: list[list[str | None]] = [[None] * num_rows for _ in range(num_cols + 1)]

    slot_images: dict[str, bytes] = {}
    sig_slots_log: list[tuple] = []
    cell_items: list[str] = []

    for r_idx, (row_h_pt, row_cells, detail) in enumerate(expanded_rows):
        strut_placed = False
        for c in row_cells:
            c_idx = int(c.get("col") or 0)
            cs = int(c.get("colspan") or 1)
            rs = int(c.get("rowspan") or 1)

            borders = c.get("cellBorders") or {}
            for side in ("top", "bottom", "left", "right"):
                spec = borders.get(side)
                if spec is None or spec.get("hide"):
                    continue
                color = _safe_color(spec.get("color"))
                if side == "top" and 0 <= r_idx <= num_rows:
                    for x in range(c_idx, min(c_idx + cs, num_cols)):
                        h_edges[r_idx][x] = color
                elif side == "bottom" and 0 <= r_idx + rs <= num_rows:
                    for x in range(c_idx, min(c_idx + cs, num_cols)):
                        h_edges[r_idx + rs][x] = color
                elif side == "left" and 0 <= c_idx <= num_cols:
                    for y in range(r_idx, min(r_idx + rs, num_rows)):
                        v_edges[c_idx][y] = color
                elif side == "right" and 0 <= c_idx + cs <= num_cols:
                    for y in range(r_idx, min(r_idx + rs, num_rows)):
                        v_edges[c_idx + cs][y] = color

            cn = str(c.get("className") or "")
            h_align = "left" if "htLeft" in cn else "right" if "htRight" in cn else "center"
            v_align = "horizon" if "htMiddle" in cn else "top"
            font_pt = round(_font_px(c, g["font_px"]) * px2pt, 3)
            bold = "htFontWeight_700" in cn

            cd = c.get("cellData") or {}
            if is_image_cell(c):
                node = node_of(c)
                uri = str(signatures.get(node) or "") if node else ""
                raw_bytes = _data_uri_to_bytes(uri) if uri else None
                normalized = _normalize_signature_image(raw_bytes) if raw_bytes else None
                sig_slots_log.append((c.get("row"), c.get("col"), node, bool(normalized)))
                if normalized:
                    ext, img_bytes = normalized
                    slot_key = f"sig_{len(slot_images)}{ext}"
                    slot_images[slot_key] = img_bytes
                    styled = f'image("{slot_key}", height: {sig_h_pt:.2f}pt, fit: "contain")'
                else:
                    styled = "[]"
            else:
                if c.get("cellType") == "field":
                    if detail is not None and cd.get("dataSetId") in det_ids:
                        raw_text = str(detail.get(str(cd.get("fieldId")), "") or "")
                    else:
                        key = f"{cd.get('dataSetId')}.{cd.get('fieldId')}"
                        raw_text = str(values.get(key, "") or "")
                else:
                    raw_text = str(cd.get("value") or "")
                escaped = _typst_escape(raw_text)
                if escaped:
                    weight_arg = ', weight: "bold"' if bold else ""
                    pad_y = round(font_pt * DEFAULT_Y_INSET_EM, 3)
                    styled = (
                        f"pad(y: {pad_y:.2f}pt, "
                        f"text(size: {font_pt:.2f}pt{weight_arg})[{escaped}])"
                    )
                else:
                    styled = "[]"

            if not strut_placed and rs == 1:
                strut_placed = True
                body = (
                    f"grid(columns: (0pt, 1fr), align: (top, {h_align} + {v_align}), "
                    f"box(width: 0pt, height: {row_h_pt:.2f}pt), {styled})"
                )
            else:
                body = styled

            args = [f"x: {c_idx}", f"y: {r_idx}", f"align: {h_align} + {v_align}"]
            if cs > 1:
                args.append(f"colspan: {cs}")
            if rs > 1:
                args.append(f"rowspan: {rs}")
            cell_items.append(f"  table.cell({', '.join(args)}, {body}),")

    lines_items: list[str] = []
    for y in range(num_rows + 1):
        x = 0
        while x < num_cols:
            color = h_edges[y][x]
            if color is None:
                x += 1
                continue
            x0 = x
            while x < num_cols and h_edges[y][x] == color:
                x += 1
            lines_items.append(
                f'  table.hline(y: {y}, start: {x0}, end: {x}, stroke: {border_pt:.2f}pt + rgb("{color}")),'
            )

    for x in range(num_cols + 1):
        y = 0
        while y < num_rows:
            color = v_edges[x][y]
            if color is None:
                y += 1
                continue
            y0 = y
            while y < num_rows and v_edges[x][y] == color:
                y += 1
            lines_items.append(
                f'  table.vline(x: {x}, start: {y0}, end: {y}, stroke: {border_pt:.2f}pt + rgb("{color}")),'
            )

    cols_str = ", ".join(f"{w:.3f}pt" for w in colw_pt)
    default_font_pt = round(float(g["font_px"]) * px2pt, 2)
    doc = "\n".join(
        [
            f'#set page(paper: "a4", margin: (top: {mtop:g}mm, right: {mright:g}mm, bottom: {mbot:g}mm, left: {mleft:g}mm))',
            (
                '#set text(font: ("Microsoft YaHei", "SimSun"), '
                f'size: {default_font_pt:.2f}pt, fill: black, lang: "zh", region: "cn", '
                'cjk-latin-spacing: none, top-edge: "ascender", bottom-edge: "descender")'
            ),
            f"#set par(leading: {DEFAULT_LEADING_EM:.3f}em, justify: false)",
            "#align(center)[#table(",
            f"  columns: ({cols_str}),",
            "  rows: auto,",
            "  stroke: none,",
            "  inset: (x: 1.5pt, y: 0pt),",
            *lines_items,
            *cell_items,
            ")]",
        ]
    )
    return TypstDocument(source=doc, images=slot_images, signature_slots=sig_slots_log)


__all__ = [
    "PX_TO_PT",
    "DEFAULT_LEADING_EM",
    "DEFAULT_Y_INSET_EM",
    "TypstDocument",
    "build_typst_document",
]
