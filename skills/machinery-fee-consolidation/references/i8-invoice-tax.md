# i8 附件查税率（无落盘）

项目原报的票种或税率**漏填、有歧义或疑似错填**时，直接复用用户日用 Edge 的 i8 登录态，查询「设备租入协议结算（`PCM_PAY10`）」附件发票并内存解析，**不下载到磁盘、不留临时文件、自动关闭会话标签**。

## 触发条件

- 零租/包月原报票种或税率空白、填 `/`、仅写税率未标普票/专票，或同出租单位口径冲突。
- 用户要求按项目或供应商复核/抽查原报税率是否填错。

## 执行步骤（两步完成）

1. 后台挂载日用 Edge（沿用全局规则，绝不登录或顶掉在线会话）：

```text
playwright-edge.cmd i8tax -InteractiveDesktop
```

2. 运行单命令查税率脚本（使用材料工作台 `backend` 虚拟环境，脚本自带 `pypdf` 内存解析，结束自动 `detach --close-tabs`）：

```text
backend/.venv/Scripts/python.exe -X utf8 scripts/check_i8_invoice_tax.py --session i8tax --project 安徽国风 --vendor 倬然 --amount 131300
```

- 常用筛选参数（可组合）：`--project`（项目关键词）、`--vendor`（出租单位关键词）、`--amount`（含税总额 ±0.01）、`--bill-no`（结算单号）、`--limit`（扫描最近条数，默认 100）。
- 一次复核同一项目的多个供应商时，先只传 `--project <项目名>` 批量扫出近期结算单及附件；如需连续多次调用，前几次加 `--keep-session`，最后一次不加即可自动收尾。
- 脚本默认跳过文件名含「明细表/汇总表/协议/合同」的非发票 PDF；若发票命名不规范导致跳过，补加 `--all-pdfs`。

## 口径判定与兜底

- `status = "verified"`：
  - `workbench_tax = "普票"`：电子/增值税普通发票（即使票面写 `1%` 或 `3%` 征收率），不含税金额一律等于含税金额。
  - `workbench_tax = "<税率>%专票"`：增值税专用发票，按 `含税 / (1 + 税率)` 计算。
- `status = "scan_or_image"` / `"ambiguous"`，或未找到对应结算单、Edge 未登录 i8：停止猜测，将该条保留在整批待确认清单中请用户确认。
- 查得的发票号、开票日期与结算单号记入 `review.json` 对应行的 `reason` 和 `issue_resolutions`，作为可追溯依据。
