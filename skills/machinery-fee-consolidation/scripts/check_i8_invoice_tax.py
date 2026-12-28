"""Read-only i8 equipment rental settlement invoice tax lookup via daily Edge session.

Fetches matching PCM_PAY10 settlement bills and PDF attachments in memory,
extracts invoice type and tax rate with pypdf without leaving files on disk,
and detaches the Edge session cleanly by default.
"""
from __future__ import annotations

import argparse
import base64
from decimal import Decimal, InvalidOperation
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

NON_INVOICE_KEYWORDS = ("外租明细表", "明细表", "汇总表", "结算单", "派车单", "协议", "合同", "签字")


def read_i8_base_url(project_root: Path | None) -> str:
    env_url = os.environ.get("I8_BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    roots: list[Path] = []
    if project_root:
        roots.append(project_root.resolve())
    for base in (Path.cwd().resolve(), Path(__file__).resolve()):
        for candidate in (base, *base.parents):
            if (candidate / "backend/app/mod06_proc/workbench.py").is_file() and candidate not in roots:
                roots.append(candidate)
                break
    for root in roots:
        env_file = root / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "I8_BASE_URL" and v.strip():
                    return v.strip().strip('"').strip("'").rstrip("/")
        backend_dir = root / "backend"
        if backend_dir.is_dir():
            try:
                if str(backend_dir) not in sys.path:
                    sys.path.insert(0, str(backend_dir))
                from app.core.db import session_scope
                from app.mod14_config.repository import read_values
                with session_scope() as session:
                    vals = read_values(session)
                url = str(vals.get("i8_base_url") or "").strip()
                if url:
                    return url.rstrip("/")
            except Exception as err:
                print(f"[warn] 读取工作台数据库 i8_base_url 失败: {err}", file=sys.stderr)
    raise ValueError("未找到 I8_BASE_URL，请传 --base-url 或 --project-root")


def run_playwright_cli(session: str, *args: str, raw: bool = False) -> subprocess.CompletedProcess:
    exe = shutil.which("playwright-cli") or shutil.which("playwright-cli.cmd") or "playwright-cli"
    cmd = [exe, f"-s={session}"]
    if raw:
        cmd.append("--raw")
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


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
        # fallback: last ¥ amount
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


def build_fetch_js(params: dict) -> str:
    cfg = json.dumps(params, ensure_ascii=False)
    return f"""async page => {{
  const cfg = {cfg};
  if (!page.url().startsWith(cfg.baseUrl)) {{
    await page.goto(cfg.baseUrl + '/ngweb/portal/index.html#/', {{ waitUntil: 'domcontentloaded' }});
  }}

  // 1. Read logged-in profile dynamically (never hardcode user/org IDs)
  const profRes = await page.request.get(cfg.baseUrl + '/sup/userProfile/info');
  const profText = await profRes.text();
  let prof;
  try {{
    prof = JSON.parse(profText);
  }} catch (e) {{
    return {{ ok: false, error: 'Edge 当前未登录 i8（userProfile 返回非 JSON），请先在 Edge 登录后再试' }};
  }}
  const uinfo = prof.data || prof.Data || prof || {{}};
  const loginId = String(uinfo.userId || uinfo.UserId || uinfo.phid || uinfo.PhId || '');
  const orgId = String(uinfo.orgId || uinfo.OrgId || uinfo.curOrgId || uinfo.CurOrgId || '3700000000000014');
  const userName = String(uinfo.userName || uinfo.UserName || '');

  // 2. Query PCM_PAY10 settlement list
  const form = new URLSearchParams({{
    page: '0',
    queryfilter: '',
    sortinfo: '',
    clientfilter: JSON.stringify({{ IsFastLoad: '1' }}),
    start: '0',
    limit: String(cfg.limit),
    ng3_logid: loginId,
  }});
  const listRes = await page.request.post(
    cfg.baseUrl + '/PMS/PCM/Contract/PayM/GetCntPayMList?model=10&floatmenuCondition=',
    {{
      headers: {{ 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' }},
      data: form.toString(),
    }}
  );
  const listJson = await listRes.json();
  const records = listJson.Record || listJson.record || [];

  const matched = records.filter(r => {{
    const proj = String(r.PhidPc_EXName || '') + ' ' + String(r.BillName || '');
    const vend = String(r.PhidSettleComp_EXName || '') + ' ' + String(r.BillName || '');
    const bno = String(r.BillNo || '');
    if (cfg.project && !proj.includes(cfg.project)) return false;
    if (cfg.vendor && !vend.includes(cfg.vendor)) return false;
    if (cfg.billNo && !bno.includes(cfg.billNo)) return false;
    if (cfg.amount !== null) {{
      const total = Number(r.TotalSum ?? r.AmtSumAll ?? NaN);
      if (!Number.isFinite(total) || Math.abs(total - cfg.amount) > 0.015) return false;
    }}
    return true;
  }});

  // 3. For each matched bill, fetch attachment list and candidate invoice PDFs
  const bills = [];
  for (const r of matched.slice(0, cfg.maxBills)) {{
    const billOut = {{
      phid: String(r.PhId || ''),
      bill_no: r.BillNo || '',
      bill_name: r.BillName || '',
      bill_dt: r.BillDt || '',
      project: r.PhidPc_EXName || '',
      vendor: r.PhidSettleComp_EXName || '',
      total_sum: r.TotalSum,
      asr_flag: r.AsrFlag,
      attachments: [],
    }};
    if (String(r.AsrFlag) === '1' && billOut.phid) {{
      const guid = (typeof crypto !== 'undefined' && crypto.randomUUID)
        ? crypto.randomUUID()
        : '00000000-0000-4000-8000-' + String(Date.now()).slice(-12);
      const q = new URLSearchParams({{
        asrSessionGuid: guid,
        busTypeCode: 'PCM_PAY10',
        asrFill: loginId,
        asrFillName: userName,
        asrTable: 'pcm3_cnt_pay_m',
        asrCode: billOut.phid,
        orgId: orgId,
        colAttach: '0',
        uCode: '0001',
        showType: '1',
      }});
      const attRes = await page.request.get(cfg.baseUrl + '/JFileSrv/reactAttach/tableAttachInit?' + q.toString());
      const attJson = await attRes.json();
      const files = (attJson.data && attJson.data.attachmentRecordList) || [];
      for (const f of files) {{
        const name = String(f.asrName || '');
        const lower = name.toLowerCase();
        const isPdf = lower.endsWith('.pdf');
        const skipByName = !cfg.allPdfs && cfg.skipKeywords.some(k => name.includes(k));
        const item = {{
          name,
          size: f.asrSize,
          uploaded_at: f.asrFilldt || f.createTime || '',
          skipped: false,
          b64: null,
        }};
        if (!isPdf) {{
          item.skipped = true;
          item.skip_reason = 'non_pdf';
        }} else if (skipByName) {{
          item.skipped = true;
          item.skip_reason = 'likely_non_invoice_filename';
        }} else if (Number(f.asrSize || 0) > 5 * 1024 * 1024) {{
          item.skipped = true;
          item.skip_reason = 'file_too_large';
        }} else {{
          const dq = new URLSearchParams({{
            asrFid: String(f.asrFid || ''),
            asrName: name,
            busTypeCode: 'PCM_PAY10',
            loginId: loginId,
            orgId: orgId,
            asrFilldt: String(f.asrFilldt || ''),
            wmDisabled: '0',
            editingAsrFid: '',
            asrSessionGuid: guid,
          }});
          const dlRes = await page.request.get(cfg.baseUrl + '/FilePreviewService/reactAttach/download?' + dq.toString());
          if (dlRes.status() === 200) {{
            const buf = await dlRes.body();
            item.b64 = buf.toString('base64');
          }} else {{
            item.skipped = true;
            item.skip_reason = 'http_' + dlRes.status();
          }}
        }}
        billOut.attachments.push(item);
      }}
    }}
    bills.push(billOut);
  }}
  return {{ ok: true, scanned: records.length, matched_count: matched.length, bills }};
}}"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, help="已通过 playwright-edge.cmd 挂载的 Edge 会话名")
    parser.add_argument("--project-root", type=Path, default=None, help="材料工作台根目录（用于读取 .env 中 I8_BASE_URL）")
    parser.add_argument("--base-url", default="", help="i8 站点根地址（优先于 .env）")
    parser.add_argument("--project", default="", help="项目名关键词过滤")
    parser.add_argument("--vendor", default="", help="出租单位/结算单位关键词过滤")
    parser.add_argument("--amount", default="", help="含税总金额精确过滤（±0.01）")
    parser.add_argument("--bill-no", default="", help="结算单号过滤（如 SBJS-202612-0318）")
    parser.add_argument("--limit", type=int, default=100, help="扫描最近结算单条数，默认 100")
    parser.add_argument("--max-bills", type=int, default=10, help="最多拉取附件的匹配单据数，默认 10")
    parser.add_argument("--all-pdfs", action="store_true", help="不过滤疑似非发票文件名，解析全部 PDF")
    parser.add_argument("--keep-session", action="store_true", help="查询结束后保持 Edge 会话不 detach（默认自动 detach --close-tabs）")
    args = parser.parse_args()

    try:
        amount_val = None
        if args.amount.strip():
            try:
                amount_val = float(Decimal(args.amount.strip()))
            except InvalidOperation as err:
                raise ValueError(f"无效金额: {args.amount}") from err

        base_url = args.base_url.strip().rstrip("/") if args.base_url.strip() else read_i8_base_url(args.project_root)

        params = {
            "baseUrl": base_url,
            "project": args.project.strip(),
            "vendor": args.vendor.strip(),
            "billNo": args.bill_no.strip(),
            "amount": amount_val,
            "limit": max(1, min(args.limit, 500)),
            "maxBills": max(1, min(args.max_bills, 30)),
            "allPdfs": bool(args.all_pdfs),
            "skipKeywords": list(NON_INVOICE_KEYWORDS),
        }

        with tempfile.TemporaryDirectory(prefix="i8tax_") as tmpdir:
            js_path = Path(tmpdir) / "fetch.js"
            js_path.write_text(build_fetch_js(params), encoding="utf-8")
            proc = run_playwright_cli(args.session, "run-code", f"--filename={js_path}", raw=True)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            print(json.dumps({"ok": False, "error": f"playwright-cli 执行失败: {err}"}, ensure_ascii=False))
            return 1

        stdout_text = proc.stdout.strip()
        try:
            raw_result = json.loads(stdout_text)
        except json.JSONDecodeError:
            print(json.dumps({"ok": False, "error": f"返回非 JSON: {stdout_text[:300]}"}, ensure_ascii=False))
            return 1

        if not raw_result.get("ok"):
            print(json.dumps(raw_result, ensure_ascii=False, indent=2))
            return 1

        cleaned_bills = []
        for bill in raw_result.get("bills", []):
            invoices = []
            for att in bill.get("attachments", []):
                if att.get("b64"):
                    pdf_bytes = base64.b64decode(att["b64"])
                    parsed = parse_pdf_bytes(pdf_bytes)
                    invoices.append({
                        "attachment_name": att["name"],
                        "uploaded_at": att.get("uploaded_at"),
                        **parsed,
                    })
                else:
                    invoices.append({
                        "attachment_name": att["name"],
                        "uploaded_at": att.get("uploaded_at"),
                        "status": "skipped",
                        "reason": att.get("skip_reason"),
                    })
            cleaned_bills.append({
                "bill_no": bill["bill_no"],
                "bill_name": bill["bill_name"],
                "bill_dt": bill["bill_dt"],
                "project": bill["project"],
                "vendor": bill["vendor"],
                "total_sum": bill["total_sum"],
                "invoices": invoices,
            })

        output = {
            "ok": True,
            "scanned": raw_result.get("scanned", 0),
            "matched_count": raw_result.get("matched_count", 0),
            "bills": cleaned_bills,
        }
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    finally:
        if not args.keep_session:
            run_playwright_cli(args.session, "detach", "--close-tabs")


if __name__ == "__main__":
    raise SystemExit(main())
