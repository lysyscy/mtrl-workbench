# 开发工具入口

按实际任务使用对应命令，先读源码/--help确认输入、输出和副作用。脚本在场不构成真实业务写入或删除授权。

| 用途 | 入口与边界 |
|---|---|
| OpenAPI 契约导出 | dev/export_openapi.py 离线导出 FastAPI 契约。 |
| 后端隔离pytest | dev/backend_verify.py；明确来源配置及backend内测试节点，独占临时schema、退出码/清理日志；见开发与验证指南 |
| React 验看与失败截图 | dev/frontend_capture.py；对已存在预览页采集截图和身份JSON；React失败自动截图与按需截图fixture共用，不创建服务或写业务数据。 |
| React布局采集 | dev/frontend_layout.py；指定本任务run并核唯一最新可丢弃副本，从真实导航采目标视口/字号与可见网格，未就绪/空样本/溢出非零；见预览指南布局入口。 |
| React 副本预览与复制 | dev/frontend_preview.py、dev/frontend_preview_copy.py，配套模块为 dev/frontend_preview_server.py 和 dev/frontend_preview_runtime.py。操作与保护见[预览指南](../docs/guides/frontend-preview.md)。 |
| 预览通知单专项核验 | dev/frontend_preview_browser_check.py 仅在单独授权的全新可丢弃副本上运行。 |
| 暂存检查 | ops/hooks/pre-commit 调用 prek。规则见仓根 .pre-commit-config.yaml，含凭据与业务原件保护、基础校验、Ruff 和 Betterleaks。 |
| 运行输出路径 | dev/workspace_paths.py 统一将自动工具运行输出写入主检出 `.scratch/run-<id>/`，子进程继承父轮，成功关闭释放 `work/` |
| 付款计划核对 | dev/_build_plan_audit_runtime.py 打包局域网客户端使用的核对规则。 |
| 单据渲染与打印 | probe/print_bills.py 按单据号登录 i8 取数，可能强踢现有会话。默认提交真实打印作业，传 `--no-print` 可跳过打印。登录和打印均需明确授权。 |

历史工具通过 Git 追溯。油卡首次接续的回执和恢复入口见[油卡需求](../docs/requirements/oil-cards.md#首次接续)。可弃的一次性脚本使用系统临时目录；跨进程或需留证时放登记run的work，独有实现先保留或归正式工具。用途结束按消费者释放，不为同义检查建通用治理平台。

命令、隔离及产物路径见docs/guides/development-and-verification.md，服务/备份脚本在ops。
