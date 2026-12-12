"""Typst 打印渲染链路单测与回归守卫（离线 · 不连库 · 不碰真实打印机）。"""

from __future__ import annotations

import base64
import io
import json
import os
import struct
import time
import zlib
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.core.errors import ExternalServiceError
from app.mod03_notice.print.fields import build_detail_rows, build_values
from app.mod03_notice.print.render import (
    DEFAULT_MAX_TASKS_PER_CHILD,
    PdfRenderer,
    resolve_static_cjk_fonts,
)
from app.mod03_notice.print.signatures import signature_slots
from app.mod03_notice.print.template import (
    GEOMETRY,
    PrintTemplate,
    is_image_cell,
    node_of,
    parse_design,
)
from app.mod03_notice.print.typst_template import (
    PX_TO_PT,
    TypstDocument,
    build_typst_document,
)
from app.mod03_notice.service import prepare_batch
from tests.m03_helpers import (
    FakeDesignFetcher,
    FakeDetailFetcher,
    FakeSignatureStore,
    field_cell,
    make_notice,
    sign_cell,
    template,
    text_cell,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
NOTICE_FIXTURE = FIXTURES_DIR / "i8_print_design_notice.json"
OTHER_FIXTURE = FIXTURES_DIR / "i8_print_design_sample.json"


def _make_png(w: int = 80, h: int = 30, color: tuple[int, int, int] = (20, 40, 120)) -> bytes:
    raw = bytearray()
    row = bytes(color) * w
    for _ in range(h):
        raw.append(0)
        raw.extend(row)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + chunk(b"IEND", b"")
    )


def _make_bmp_24(w: int = 40, h: int = 20, bgr: tuple[int, int, int] = (120, 40, 20)) -> bytes:
    row_raw = bytes(bgr) * w
    pad = (4 - (len(row_raw) % 4)) % 4
    pixel_data = (row_raw + b"\x00" * pad) * h
    file_size = 14 + 40 + len(pixel_data)
    header = b"BM" + struct.pack("<IHHI", file_size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(pixel_data), 2835, 2835, 0, 0)
    return header + dib + pixel_data


def _hang_worker(_doc_src: str, _slot_images: dict[str, bytes]) -> bytes:
    time.sleep(30)
    return b""


def _sample_data(detail_count: int = 1) -> tuple[dict, list[dict]]:
    info = {
        "PhidBusOrg_EXName": "中铁建工集团材料分公司",
        "PhidPayOrg_EXName": "测试付款单位有限责任公司",
        "PrintCount": 1,
        "BillNo": "FKTZS2026120001",
        "BillName": "2026年12月钢筋混凝土材料结算付款（含特殊符号 #1 $2 *3 _4 [5] <6> @7）",
        "PhidPc_EXName": "XX高速铁路站房及配套基础设施工程一标段项目经理部",
        "ApplyAmt": "123456.78",
        "ApproveAmt": "120000.00",
        "PhidFillPsn_EXName": "张三",
        "PhidApp_EXName": "李四",
        "Remark": "按合同进度付款。",
        "user_rmbje": "0",
    }
    detail = [
        {
            "ResourceType": "材料结算",
            "ResourceBillCode": f"JS202612{i:04d}",
            "ApplyAmt": f"{10000 + i * 100:.2f}",
            "ApplyAmtFc": f"{10000 + i * 100:.2f}",
            "ConAmtFc": "500000.00",
            "RecName": "北京某某建材供应有限公司",
            "RecAccName": "北京某某建材供应有限公司",
            "user_bank_EXName": "中国建设银行北京分行营业部",
            "user_yhzh": "11001023456789012345",
            "Remark": f"第{i + 1}笔明细",
        }
        for i in range(detail_count)
    ]
    return build_values(info, detail), build_detail_rows(detail)


def test_typst_几何换算_零宽撑杆_无幽灵框线_禁image_decode():
    cells = [
        {
            "cellType": "text",
            "row": 0,
            "col": 0,
            "colspan": 2,
            "className": "htCenter htMiddle htFontSize_26 htFontWeight_700",
            "cellData": {"value": "标题 #1 $2 *3 _4 [5] <6>"},
            "cellBorders": {"bottom": {"color": "#000000"}, "top": {"hide": True}},
        },
        {
            "cellType": "field",
            "row": 1,
            "col": 0,
            "className": "htLeft",
            "cellData": {"dataSetId": "DET", "fieldId": "单据号"},
            "cellBorders": {"left": {"color": "#000000"}, "right": {"hide": True}},
        },
        {
            "cellType": "field",
            "row": 1,
            "col": 1,
            "className": "htCenter",
            "cellData": {
                "dataSetId": "DS1",
                "fieldId": "签名",
                "otherShowType": "image",
                "dataFilter": [{"fieldId": "task_des", "value": "核算部部长"}],
            },
            "cellBorders": {},
        },
    ]
    tpl = PrintTemplate(
        print_id="T1",
        print_name="测试",
        sheet_name="表1",
        cols=2,
        rows=2,
        widths={0: 100.0, 1: 80.0},
        heights={0: 40.0, 1: 30.0},
        cells=cells,
        margin={"top": 5, "left": 10, "right": 10, "down": 5},
    )
    png = _make_png()
    sig_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    doc = build_typst_document(
        tpl,
        values={},
        detail_rows=[{"单据号": "D1"}],
        signatures={"核算部部长": sig_uri},
        detail_ids=frozenset({"DET"}),
    )

    px2pt = GEOMETRY["scale"] * PX_TO_PT
    assert f"{round(100.0 * px2pt, 3):.3f}pt" in doc.source
    assert f"{round(80.0 * px2pt, 3):.3f}pt" in doc.source
    assert "rows: auto," in doc.source
    assert "stroke: none," in doc.source
    assert "box(width: 0pt, height:" in doc.source
    assert "cjk-latin-spacing: none" in doc.source
    assert "image.decode" not in doc.source
    assert list(doc.images.keys()) == ["sig_0.png"]
    assert doc.images["sig_0.png"] == png
    assert 'image("sig_0.png",' in doc.source
    assert "table.hline(y: 0," not in doc.source
    assert 'table.hline(y: 1, start: 0, end: 2, stroke: 0.75pt + rgb("#000000"))' in doc.source
    assert 'table.vline(x: 0, start: 1, end: 2, stroke: 0.75pt + rgb("#000000"))' in doc.source
    assert "table.vline(x: 1," not in doc.source


@pytest.mark.parametrize("fixture_path", [NOTICE_FIXTURE, OTHER_FIXTURE])
def test_真机双模板覆盖办理节点与task_des且零漏印(fixture_path: Path):
    tpl = parse_design(json.loads(fixture_path.read_text(encoding="utf-8")))
    vals, dets = _sample_data(2)
    png = _make_png()
    sig_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    slots = signature_slots(tpl)
    sigs = {name: sig_uri for name in slots}

    doc = build_typst_document(tpl, values=vals, detail_rows=dets, signatures=sigs)

    expected_count = sum(
        1 for c in tpl.field_cells() if is_image_cell(c) and node_of(c) in sigs
    )
    actual_filled = sum(1 for _, _, _, ok in doc.signature_slots if ok)
    assert expected_count > 0
    assert actual_filled == expected_count
    assert len(doc.images) == expected_count
    assert all(k == f"sig_{i}.png" for i, k in enumerate(doc.images))
    assert "image.decode" not in doc.source


def test_静态CJK字体隔离排除可变字体():
    fonts = resolve_static_cjk_fonts()
    assert fonts, "Windows 环境应解析到至少一个静态 CJK 字体（msyh/simsun）"
    assert all("VF" not in Path(p).name.upper() for p in fonts)


def test_typst_子进程池端到端出PDF_无豆腐块_多页一致():
    tpl_notice = parse_design(json.loads(NOTICE_FIXTURE.read_text(encoding="utf-8")))
    tpl_other = parse_design(json.loads(OTHER_FIXTURE.read_text(encoding="utf-8")))
    png = _make_png()
    sig_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")

    renderer = PdfRenderer(max_tasks_per_child=DEFAULT_MAX_TASKS_PER_CHILD)
    try:
        vals1, dets1 = _sample_data(1)
        pdf_notice = renderer.render_template_to_pdf(
            tpl_notice,
            values=vals1,
            detail_rows=dets1,
            signatures={s: sig_uri for s in signature_slots(tpl_notice)},
        )
        assert pdf_notice.startswith(b"%PDF-")
        reader = PdfReader(io.BytesIO(pdf_notice))
        assert len(reader.pages) == 1
        text = reader.pages[0].extract_text() or ""
        assert "\x00" not in text
        assert "付款通知书" in text
        assert "中铁建工集团材料分公司" in text

        vals25, dets25 = _sample_data(25)
        pdf_other_multi = renderer.render_template_to_pdf(
            tpl_other,
            values=vals25,
            detail_rows=dets25,
            signatures={s: sig_uri for s in signature_slots(tpl_other)},
        )
        assert pdf_other_multi.startswith(b"%PDF-")
        reader2 = PdfReader(io.BytesIO(pdf_other_multi))
        assert len(reader2.pages) == 2
        assert "\x00" not in "".join(p.extract_text() or "" for p in reader2.pages)
    finally:
        renderer.close()


def test_子进程池按max_tasks_per_child回收且超时后自愈(monkeypatch):
    tpl = parse_design(json.loads(NOTICE_FIXTURE.read_text(encoding="utf-8")))
    vals, dets = _sample_data(1)
    doc = build_typst_document(tpl, values=vals, detail_rows=dets, signatures={})

    renderer = PdfRenderer(max_tasks_per_child=2, timeout_seconds=15.0)
    try:
        for _ in range(5):
            pdf = renderer.render_typst_to_pdf(doc)
            assert pdf.startswith(b"%PDF-")

        class _TimeoutFuture:
            def result(self, timeout=None):
                raise TimeoutError("simulated timeout")

        class _TimeoutPool:
            def __init__(self) -> None:
                self.killed = False
                self.shut_down = False

            def submit(self, *args, **kwargs):
                return _TimeoutFuture()

            def kill_workers(self) -> None:
                self.killed = True

            def shutdown(self, wait=False, cancel_futures=True):
                self.shut_down = True

        workdir_path = Path(renderer._workdir_tmp.name) if renderer._workdir_tmp else None
        assert workdir_path is not None and workdir_path.exists()

        fake_pool = _TimeoutPool()
        renderer._pool = fake_pool  # type: ignore[assignment]
        with pytest.raises(ExternalServiceError, match="PDF 渲染失败"):
            renderer.render_typst_to_pdf(doc)
        assert fake_pool.killed is True
        assert fake_pool.shut_down is True
        assert renderer._pool is None
        assert renderer._workdir_tmp is None
        assert not workdir_path.exists()

        recovered = renderer.render_typst_to_pdf(doc)
        assert recovered.startswith(b"%PDF-")
    finally:
        renderer.close()


def test_typst_超时强杀真实子进程并清理父进程字体目录(monkeypatch):
    import app.mod03_notice.print.render as render_mod

    tpl = template([text_cell(0, 0, "超时强杀测试")], cols=1, rows=1)
    doc = build_typst_document(tpl, values={}, detail_rows=[{}], signatures={})

    renderer = PdfRenderer(timeout_seconds=0.5)
    try:
        warmup = renderer.render_typst_to_pdf(doc)
        assert warmup.startswith(b"%PDF-")
        assert renderer._pool is not None
        assert renderer._workdir_tmp is not None
        workdir_path = Path(renderer._workdir_tmp.name)
        assert (workdir_path / "fonts").is_dir()
        worker_procs = list((getattr(renderer._pool, "_processes", None) or {}).values())
        assert worker_procs
        assert all(proc.is_alive() for proc in worker_procs)

        monkeypatch.setattr(render_mod, "_compile_typst_in_worker", _hang_worker)
        with pytest.raises(ExternalServiceError, match="PDF 渲染失败"):
            renderer.render_typst_to_pdf(doc)

        assert renderer._pool is None
        assert renderer._workdir_tmp is None
        assert not workdir_path.exists()
        for proc in worker_procs:
            assert not proc.is_alive()
            assert proc.exitcode is not None
    finally:
        renderer.close()


def test_typst_字符串字面量转义阻断行首与换行后全部标记语法():
    payloads = [
        "- 100.00",
        "+ 100.00",
        "= test",
        "/ term: def",
        "#foo",
        "$x$",
        "@ref",
        "*bold*",
        "_italic_",
        "<label>",
        'a\\b "quoted"',
    ]
    cells = [text_cell(idx, 0, text) for idx, text in enumerate(payloads)]
    cells.append(text_cell(len(payloads), 0, "prefix\n" + "\n".join(payloads)))
    tpl = template(cells, cols=1, rows=len(cells))

    renderer = PdfRenderer()
    try:
        pdf = renderer.render_template_to_pdf(tpl)
    finally:
        renderer.close()

    assert pdf.startswith(b"%PDF-")
    extracted = (PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or "").replace("\u200b", "")
    assert "\x00" not in extracted
    assert "• 100.00" not in extracted
    assert "1. 100.00" not in extracted
    for item in payloads:
        assert extracted.count(item) >= 2, f"missing verbatim {item!r} in {extracted!r}"


def test_typst_BMP签名自动转PNG可编译且坏图安全跳过():
    bmp = _make_bmp_24()
    bmp_uri = "data:image/bmp;base64," + base64.b64encode(bmp).decode("ascii")
    corrupt_uri = "data:image/bmp;base64," + base64.b64encode(b"BMcorrupt").decode("ascii")
    tpl = template(
        [
            text_cell(0, 0, "签名图格式回归"),
            sign_cell(1, 0, "项目经理"),
            sign_cell(2, 0, "坏图节点"),
        ],
        cols=1,
        rows=3,
    )
    doc = build_typst_document(
        tpl,
        values={},
        detail_rows=[{}],
        signatures={"项目经理": bmp_uri, "坏图节点": corrupt_uri},
    )
    assert list(doc.images.keys()) == ["sig_0.png"]
    assert doc.images["sig_0.png"].startswith(b"\x89PNG\r\n\x1a\n")
    assert doc.signature_slots == [(1, 0, "项目经理", True), (2, 0, "坏图节点", False)]

    renderer = PdfRenderer()
    try:
        pdf = renderer.render_typst_to_pdf(doc)
    finally:
        renderer.close()
    assert pdf.startswith(b"%PDF-")
    text = (PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or "").replace("\n", "")
    assert "签名图格式回归" in text


def _make_truncated_pixel_png() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 10, 10, 8, 2, 0, 0, 0)
    short_idat = zlib.compress(b"\x00\x00\x00\x00")
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", short_idat) + _chunk(b"IEND", b"")


def _make_vp8x_only_webp() -> bytes:
    vp8x = b"VP8X" + struct.pack("<I", 10) + b"\x00" * 10
    body = b"WEBP" + vp8x
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _make_animated_webp() -> bytes:
    vp8x_payload = b"\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    vp8x = b"VP8X" + struct.pack("<I", len(vp8x_payload)) + vp8x_payload
    anim_payload = b"\x00\x00\x00\x00\x00\x00"
    anim = b"ANIM" + struct.pack("<I", len(anim_payload)) + anim_payload
    vp8l_payload = bytes([0x2F, 0x00, 0x00, 0x00, 0x00, 0x88, 0x88, 0x08, 0x00])
    vp8l_chunk = b"VP8L" + struct.pack("<I", len(vp8l_payload)) + vp8l_payload + b"\x00"
    anmf_header = b"\x00" * 16
    anmf_payload = anmf_header + vp8l_chunk
    anmf = b"ANMF" + struct.pack("<I", len(anmf_payload)) + anmf_payload
    body = b"WEBP" + vp8x + anim + anmf
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_typst_坏图伪造文件头均被安全跳过且可正常编译():
    garbage = b"X" * 2048
    corrupt_samples = {
        "假PNG": "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + garbage).decode("ascii"),
        "假JPEG": "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + garbage).decode("ascii"),
        "假GIF": "data:image/gif;base64," + base64.b64encode(b"GIF89a" + garbage).decode("ascii"),
        "假WEBP": "data:image/webp;base64," + base64.b64encode(b"RIFF\x08\x08\x00\x00WEBP" + garbage).decode("ascii"),
        "缺像素PNG": "data:image/png;base64," + base64.b64encode(_make_truncated_pixel_png()).decode("ascii"),
        "无帧VP8X": "data:image/webp;base64," + base64.b64encode(_make_vp8x_only_webp()).decode("ascii"),
    }
    tpl = template(
        [
            text_cell(0, 0, "坏图过滤回归"),
            sign_cell(1, 0, "假PNG"),
            sign_cell(2, 0, "假JPEG"),
            sign_cell(3, 0, "假GIF"),
            sign_cell(4, 0, "假WEBP"),
            sign_cell(5, 0, "缺像素PNG"),
            sign_cell(6, 0, "无帧VP8X"),
        ],
        cols=1,
        rows=7,
    )
    doc = build_typst_document(tpl, values={}, detail_rows=[{}], signatures=corrupt_samples)
    assert doc.images == {}
    assert all(has_img is False for *_head, has_img in doc.signature_slots)

    anim_uri = "data:image/webp;base64," + base64.b64encode(_make_animated_webp()).decode("ascii")
    anim_tpl = template([text_cell(0, 0, "动画WebP回归"), sign_cell(1, 0, "动画签名")], cols=1, rows=2)
    anim_doc = build_typst_document(anim_tpl, values={}, detail_rows=[{}], signatures={"动画签名": anim_uri})
    assert list(anim_doc.images.keys()) == ["sig_0.webp"]
    assert anim_doc.signature_slots == [(1, 0, "动画签名", True)]

    nested = b""
    for _ in range(1200):
        inner = b"\x00" * 16 + nested
        nested = b"ANMF" + struct.pack("<I", len(inner)) + inner
    vp8x_nested = b"VP8X" + struct.pack("<I", 10) + b"\x02" + b"\x00" * 9
    nested_body = b"WEBP" + vp8x_nested + nested
    nested_webp = b"RIFF" + struct.pack("<I", len(nested_body)) + nested_body
    nested_uri = "data:image/webp;base64," + base64.b64encode(nested_webp).decode("ascii")
    nested_doc = build_typst_document(anim_tpl, values={}, detail_rows=[{}], signatures={"动画签名": nested_uri})
    assert nested_doc.images == {}
    assert nested_doc.signature_slots == [(1, 0, "动画签名", False)]

    renderer = PdfRenderer()
    try:
        pdf = renderer.render_typst_to_pdf(doc)
        fallback_doc = TypstDocument(
            source='#set text(font: ("Microsoft YaHei", "SimSun"))\n降级兜底测试 #image("sig_0.png", width: 20pt)',
            images={"sig_0.png": _make_truncated_pixel_png()},
            signature_slots=[(0, 0, "坏图", True)],
        )
        fallback_pdf = renderer.render_typst_to_pdf(fallback_doc)
    finally:
        renderer.close()
    assert pdf.startswith(b"%PDF-")
    text = (PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or "").replace("\n", "")
    assert "坏图过滤回归" in text
    assert fallback_pdf.startswith(b"%PDF-")
    fallback_text = (PdfReader(io.BytesIO(fallback_pdf)).pages[0].extract_text() or "").replace("\n", "")
    assert "降级兜底测试" in fallback_text


def test_缺失静态CJK字体或无中文字形字体立即抛RuntimeError(tmp_path: Path):
    assert resolve_static_cjk_fonts(windows_fonts_dir=tmp_path) == ()
    with pytest.raises(RuntimeError, match="静态 CJK 字体"):
        PdfRenderer(font_paths=())
    with pytest.raises(RuntimeError, match="静态 CJK 字体"):
        PdfRenderer(font_paths=(str(tmp_path / "missing.ttc"),))
    fake_font = tmp_path / "fake.ttf"
    fake_font.write_bytes(b"not-a-valid-sfnt-font")
    with pytest.raises(RuntimeError, match="静态 CJK 字体"):
        PdfRenderer(font_paths=(str(fake_font),))
    arial = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf"
    if arial.is_file():
        assert resolve_static_cjk_fonts(font_paths=(str(arial),)) == ()
        with pytest.raises(RuntimeError, match="静态 CJK 字体"):
            PdfRenderer(font_paths=(str(arial),))
    msyh = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "msyh.ttc"
    if msyh.is_file():
        truncated = tmp_path / "msyh_truncated.ttc"
        truncated.write_bytes(msyh.read_bytes()[:256 * 1024])
        assert resolve_static_cjk_fonts(font_paths=(str(truncated),)) == ()
        with pytest.raises(RuntimeError, match="静态 CJK 字体"):
            PdfRenderer(font_paths=(str(truncated),))


def test_prepare_batch走render_typst主路径():
    tpl = template(
        [
            text_cell(0, 0, "付款通知书"),
            field_cell(1, 0, "项目名称"),
            sign_cell(2, 0, "核算部部长"),
        ],
        cols=1,
        rows=3,
    )
    png = _make_png()
    sig_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    outcomes = []
    prepared = []

    renderer = PdfRenderer()
    try:
        prepare_batch(
            [make_notice(1, "FKTZS2026120001", "material")],
            mode="export_pdf",
            design_fetcher=FakeDesignFetcher({"material": tpl}),
            detail_fetcher=FakeDetailFetcher(
                info={"PhidPc_EXName": "测试工程项目"},
                flow=[{"task_des": "核算部部长", "signature": "sig-path"}],
            ),
            signature_store=FakeSignatureStore({"sig-path": sig_uri}),
            render_pdf=lambda _html: (_ for _ in ()).throw(AssertionError("不应回落到 HTML 路径")),
            render_typst=renderer.render_typst_to_pdf,
            on_start=lambda *_: None,
            on_item=lambda o, p: (outcomes.append(o), prepared.append(p)),
        )
    finally:
        renderer.close()

    assert len(outcomes) == 1 and outcomes[0].ok is True
    assert prepared[0] is not None and prepared[0].content.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(prepared[0].content))
    text = reader.pages[0].extract_text() or ""
    assert "测试工程项目" in text
    assert "\x00" not in text
