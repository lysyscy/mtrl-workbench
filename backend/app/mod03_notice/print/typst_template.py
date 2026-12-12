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
_TYPST_ESC_RE = re.compile(r"([\\#\$*_\[\]<>@`\"/~])")
_COLOR_HEX_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")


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


def _typst_escape(text: str) -> str:
    """转义 Typst 语法字符，并在连续 ASCII 字符间插零宽空格以对齐 CSS `word-break: break-all`。"""
    if not text:
        return ""
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    n = len(s)
    for i, ch in enumerate(s):
        if ch == "\n":
            out.append(" \\\n")
            continue
        out.append("\\" + ch if _TYPST_ESC_RE.match(ch) else ch)
        if i + 1 < n:
            nxt = s[i + 1]
            if ch.isascii() and not ch.isspace() and nxt.isascii() and not nxt.isspace():
                out.append("\u200b")
    return "".join(out)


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
                img_bytes = _data_uri_to_bytes(uri) if uri else None
                sig_slots_log.append((c.get("row"), c.get("col"), node, bool(img_bytes)))
                if img_bytes:
                    slot_key = f"sig_{len(slot_images)}.png"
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
