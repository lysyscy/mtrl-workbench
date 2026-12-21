# 开发工具入口

按实际任务使用对应命令，先读源码/--help确认输入、输出和副作用。脚本在场不构成真实业务写入或删除授权。

| 用途 | 入口与边界 |
|---|---|
| React 性能测量/原件口径检查 | dev/frontend_measure.py；小样筛查后完整84组，复用在用只读预览；见docs/guides/frontend-preview.md的性能测量入口 |
| 后端隔离pytest | dev/backend_verify.py；明确来源配置及backend内测试节点，独占临时schema、退出码/清理日志；见开发与验证指南 |
| React 验看与失败截图 | dev/frontend_capture.py；对已存在预览页采集截图和身份JSON；React失败自动截图与按需截图fixture共用，不创建服务或写业务数据。 |
| React布局采集 | dev/frontend_layout.py；指定本任务run并核唯一最新可丢弃副本，从真实导航采目标视口/字号与可见网格，未就绪/空样本/溢出非零；见预览指南布局入口。 |
| React 真实副本预览/复制及历史冻结样本 | dev/frontend_preview.py（运行与排他实现在同目录server/runtime模块）、frontend_preview_copy.py；操作与目标保护见docs/guides/frontend-preview.md |
| 暂存检查 | ops/hooks/pre-commit 调用 prek。规则见仓根 .pre-commit-config.yaml，含目录、凭据、文本、Ruff、Oxlint、文档路径和运维脚本入口检查。 |
| 工作区目录审计 | `tools/audit/directory_audit.py --root . --manifest tools/audit/directory-manifest.json --dry-run` 从仓根执行只读巡检。目录归属与阈值见[目录清单](audit/directory-manifest.json)，清理边界见 [ADR-0002](../docs/adr/0002-workspace-directory-governance.md)。 |
| 现行文档的仓库文件路径 | `tools/audit/doc_path_guard.py --root .` 从仓根只读检查。完成计划 `docs/tasks/` 与设计档案 `.impeccable/` 不参与；代码块、占位符、通配符和本地虚拟环境路径不判缺失。 |
| 运维脚本入口 | `tools/audit/ops_readme_guard.py --root .` 从仓根只读检查。已跟踪的 `ops/` 可运行脚本须以仓库相对路径写入 `ops/README.md`。 |
| 工作树退出证据 | audit/worktree_check.py；仅任务收尾按需调用，只读输出JSON，0表示扫描完整、2表示失败/不完整；不决定删除资格。退出判据由CONTRIBUTING持有 |
| 运行输出路径 | audit/workspace_paths.py 统一将自动工具运行输出写入主检出 `.scratch/run-<id>/`，子进程继承父轮，成功关闭释放 `work/` |
| 疑似未调用公共定义 | audit/wiring_audit.py，只保W2候选提示，不自动判缺陷或删代码 |
| 已有业务反例 | mut对应当前靶；先核隔离，再按实际风险显式运行，不作日常全量义务 |
| 浏览器/i8专项探测 | probe对应入口；真实登录、抓取、打印按当前明确授权 |

旧静态壳 UI 探针、专属注册表与已完成的单次补丁已退出；React 验证使用上表 dev 入口。probe/_shell_live.py 仍保留现行后端路由与通用导入退役的只读契约检查。

dev保留仍有迁移/诊断/分发用途的实际入口，副作用以各脚本为准；真实回写另需确认摘要与授权，不能为证明历史结束而执行迁移。历史工具通过 Git 追溯。油卡首次接续的回执和恢复入口见[油卡需求](../docs/requirements/oil-cards.md#首次接续)。可弃的一次性脚本使用系统临时目录；跨进程或需留证时放登记run的work，独有实现先保留或归正式工具。用途结束按消费者释放，不为同义检查建通用治理平台。

命令、隔离及产物路径见docs/guides/development-and-verification.md，服务/备份脚本在ops。
