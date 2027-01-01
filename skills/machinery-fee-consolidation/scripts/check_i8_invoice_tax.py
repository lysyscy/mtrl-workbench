"""Parse i8 settlement attachment PDFs for invoice type and tax rate.

The host obtains attachment bytes through the current read-only i8 session.
This script only reads local PDF files or a JSON bundle of base64 attachments
and extracts invoice fields in memory. It does not open a browser, log in,
or write business data.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
from pathlib import Path
import re


def parse_invoice_text(text: str) -> dict:
    compact = re.sub(r"\s+", " ", text or "").strip()
    if len(compact) < 20:
        return {"status": "scan_or_image", "reason": "PDF 无有效文字层（疑似扫描件或图片）"}

    is_special = bool(re.search(r"增值税专用发票|专用发票", compact))
    is_normal = bool(re.search(r"普通发票", compact))

    rates = []
    for m in re.findall(r"(?<!\d)(\d{1,2}(?:\.\d+)?)\s*%", compact):
        if m not in rates:
            rates.append(m)

    inv_no_m = re.search(r"(?:发票号码[：:\s]*|(?<!\d))(\d{20}|\d{8})(?!\d)", compact)
    date_m = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2})", compact)
    total_m = re.search(r"[（(]小写[）)]\s*[¥￥]?\s*([0-9]+(?:\.[0-9]{1,2})?)", compact)
    if not total_m:
        all_yuan = re.findall(r"[¥￥]\s*([0-9]+(?:\.[0-9]{1,2})?)", compact)
        total_val = all_yuan[-1] if all_yuan else None
    else:
        total_val = total_m.group(1)

    result = {
        "invoice_no": inv_no_m.group(1) if inv_no_m else None,
        "invoice_date": date_m.group(1) if date_m else None,
        "total_with_tax": total_val,
        "face_tax_rates": [f"{r}%" for r in rates],
    }

    if is_normal and not is_special:
        result.update({
            "status": "verified",
            "invoice_type": "普通发票",
            "workbench_tax": "普票",
            "note": "普通发票（含带征收率普票）按工作台规则不含税金额等于含税金额",
        })
    elif is_special and not is_normal:
        if len(rates) == 1:
            result.update({
                "status": "verified",
                "invoice_type": "增值税专用发票",
                "workbench_tax": f"{rates[0]}%专票",
            })
        else:
            result.update({
                "status": "ambiguous",
                "invoice_type": "增值税专用发票",
                "workbench_tax": None,
                "reason": f"专票提取到多个或缺失税率: {result['face_tax_rates']}",
            })
    else:
        result.update({
            "status": "ambiguous",
            "invoice_type": None,
            "workbench_tax": None,
            "reason": "未明确识别为普通发票或增值税专用发票",
        })
    return result


def parse_pdf_bytes(raw_bytes: bytes) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(raw_bytes))
    chunks = []
    for page in reader.pages[:3]:
        chunks.append(page.extract_text() or "")
    return parse_invoice_text("\n".join(chunks))


def parse_named_pdf(name: str, raw_bytes: bytes | None, skip_reason: str | None = None) -> dict:
    item = {"attachment_name": name}
    if skip_reason:
        item.update({"status": "skipped", "reason": skip_reason})
        return item
    if not raw_bytes:
        item.update({"status": "skipped", "reason": "missing_bytes"})
        return item
    item.update(parse_pdf_bytes(raw_bytes))
    return item


def load_json_attachments(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    rows: list[dict] = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict) and isinstance(payload.get("attachments"), list):
        rows = payload["attachments"]
    elif isinstance(payload, dict) and isinstance(payload.get("bills"), list):
        for bill in payload["bills"]:
            for att in bill.get("attachments") or []:
                rows.append({
                    **att,
                    "bill_no": bill.get("bill_no"),
                    "vendor": bill.get("vendor"),
                    "project": bill.get("project"),
                })
    else:
        raise ValueError("JSON 须为附件数组，或含 attachments / bills 的对象")
    parsed = []
    for att in rows:
        name = str(att.get("name") or att.get("attachment_name") or "")
        b64 = att.get("b64")
        skip = None
        if att.get("skipped"):
            skip = str(att.get("skip_reason") or "skipped")
        elif not str(name).lower().endswith(".pdf"):
            skip = "non_pdf"
        raw = base64.b64decode(b64) if b64 else None
        item = parse_named_pdf(name, raw, skip)
        for key in ("bill_no", "vendor", "project", "uploaded_at"):
            if att.get(key) is not None:
                item[key] = att[key]
        parsed.append(item)
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", action="append", default=[], help="待解析的 PDF 路径，可重复")
    parser.add_argument("--json", type=Path, default=None, help="含附件 base64 的 JSON，不落盘解析")
    args = parser.parse_args()
    if not args.pdf and args.json is None:
        parser.error("请提供 --pdf 或 --json")

    results = []
    try:
        for pdf in args.pdf:
            path = Path(pdf)
            results.append(parse_named_pdf(path.name, path.read_bytes()))
        if args.json is not None:
            results.extend(load_json_attachments(args.json))
    except (OSError, ValueError, json.JSONDecodeError) as err:
        print(json.dumps({"ok": False, "error": str(err)}, ensure_ascii=False))
        return 1

    print(json.dumps({"ok": True, "attachments": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
