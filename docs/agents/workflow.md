# 项目执行绑定

本页保存本项目已采用规则的来源、按动作入口、目录与运行例外及共享记忆身份。个人方法来自lysyscy/My-Skills，按宿主真实入口或Skills Manager登记定位实际安装资源；维护源发布不代表本机已经安装，读取不授权更新个人包。

## 已采用的项目规则

采用来源：lysyscy/My-Skills `9fda2b149097cac1d7b6ab20e8b520f69b37e445`（2026-10-31）。本项目普通实施与收尾直接按 [CONTRIBUTING](../../CONTRIBUTING.md)，资金、权限、写入/恢复等验证直接按[隔离验证](../guides/development-and-verification.md)，界面取舍按[前端设计](../guides/frontend-design.md)，预览按[预览指南](../guides/frontend-preview.md)。

2026-11-26 按 `lysyscy/My-Skills` 的 `setup-solo-workflow` 工作树模板更新新工程任务入口（基于 `f11815e4` 的未发布修订）。当时在 T3 Code 的 Codex 会话中通过钩子进入 `poteto-mode`，实测版本为 `2.7.1`。 <!-- coupling-ignore: t3-runtime 记录采用时实测的宿主。 -->

新工程任务使用宿主实际加载的 `pstack`。

跨票统筹按贡献指南的协作与审查规则执行。发现证据、原始意图与处置条件归相应规格或票，委派由实际宿主按当次授权处理。既有 TAIL 票的状态与依赖沿[票协议](issue-tracker.md)维护。

`setup-solo-workflow` 用于接入、获准更新或专项迁移。维护或分发自有技能时，从宿主入口或已核实的 My-Skills 维护源定位 `skill-package-ops` 的 `references/package-operations.md`。文档维护使用实际安装的 `writing-for-agents`，同步唯一正文、必要引用与消费者。新增或加强长期规则先展示内容与影响并获批。

2026-11-18增量采用 My-Skills [预览模板](https://github.com/lysyscy/My-Skills/blob/48efd9b6e99c7bfe43b469f459dd955ce168b454/skills/setup-solo-workflow/templates/preview.md)中的既有页面评审规则。项目执行见[界面评审规则](../guides/frontend-preview.md#界面改版何时需要评审)。

在途任务沿原规格的业务、验收和授权基线；必要的规则切换在原记录写明来源及采用点。主预览只在原计划的验收点提供，记录实际版本和待用户判断事项；仍供验收时保留，资源按本项目指南退出。

React 重写已签收，现行业务和界面约束归 requirements 与 frontend-design，原任务材料按 Git 追溯。开发、隔离验证、人工验收、正式切换和旧版退役分别判定；主线状态不能覆盖独立工作树进度。跨任务文档在安全批次边界整合，遇修改/删除冲突先将独有有效知识迁到现行主人，保护双方内容。

## 目录与退出

目录审计脚本由 My-Skills 的 `deploy_workflow_tools.py --module directory-governance` 管理。来源版本和脚本哈希见[部署登记](../../tools/audit/.setup-directory-governance.json)。项目维护自己的[目录清单](../../tools/audit/directory-manifest.json)。

本项目沿用 `backend/app`、`backend/tests`、`backend/alembic`、`backend/app/resources` 的 Python 组件契约，React 组件沿 `apps/frontend/{src,tests}` 及组件根依赖/锁/构建契约；网页字体、模板按运行消费者保留。`.scratch/<effort>`只放活动Markdown/票；默认开发输出由`tools/audit/workspace_paths.py`自动登记到项目`.artifacts/runs`，短命计算文件用系统TEMP。现有自动生产者按原收尾约定运行，新增和迁移后的留存规则见产物生命周期；未知、在用与恢复资料继续保护。setup负责随仓固定版本部署，实际路径、显式任务和失败分支见[实际接入](../guides/artifact-lifecycle.md#本项目实际接入)。旧AgentArtifacts登记区和显式`.artifacts/active`运行沿原入口与期限；未迁移旧运行才执行旧workspace_check，不扩扫历史目录。无相关产物的简单任务不造effort/run；仍供验收的主预览按原用途保留，不能因回复结束停服。

pstack 需要落盘时，按项目产物指南登记、租用和结项。[pstack 临时产物](../guides/artifact-lifecycle.md#pstack-临时产物)

历史有效独有知识先归现行正文；可达Git提交及原路径足够追溯且无活动用途时，旧正文退出。本项目仍保活动依赖、验收和范围裁决所需最小集合，终态不推定缺票已完成。恢复用可达提交及原路径，核后续修改后只取所需内容。

`.env`、`var`、`.codex-attachments`、原始输入、成品、在用构建、非 Git/忽略资料及他人未提交内容由各自用途决定生命周期。本次处理直接相关且已无用途的产物，包含前序会话遗留；他人修改与在用原件保持受保护，专项清理逐文件核 Git 可恢复性。

### 任务文件退出

采用 My-Skills `709a9001f3c8c1e67fa0e28f45d000d032308a4e` 的独立只读检查；原生命周期登记和固定旧运行保持。收尾范围从现有任务记录取得，不新建清理台账。使用实际安装的脚本，重复`--path`列本任务目录及散置票，先固定已保存的完整提交：

```text
backend/.venv/Scripts/python.exe -B -X utf8 C:/Users/Administrator/.skills-manager/skills/setup-solo-workflow/scripts/task_files.py --root D:/dev/mtrl-workbench --path .scratch/<effort> --path .scratch/tails/issues/<本任务票>.md --revision <已保存提交>
```

首查核在场文件、未保存增量和仓内内联Markdown链接/代码字面路径。负责人确认现行知识归位、Git可恢复性及活动消费者后，按授权处置；处置后用同一范围/提交加`--closed`，仍有路径或本地引用时非零。另运行`tools/oneoff/_list_tails.py --all`核余下票的实际依赖。动态路径、外部脚本及历史聊天等消费者不由文本扫描证明，具名保留的材料在原记录说明用途与解除条件。检查不删除、不判业务结项、不按年龄清理、不接每次提交钩子，也不替代运行组/预览/schema/工作树的各自退出核验。

### 文档运维与阶段收尾试点

项目通过 My-Skills 的 `deploy_workflow_tools.py --module doc-ops` 管理 `tools/audit/doc_ops.py` 和 `tools/audit/doc_ops/`，固定使用提交 `9a2cb0dc16bf7924097b56cea2a78ac256c314f2`。部署来源及文件哈希见 [doc-ops 部署清单](../../tools/audit/.setup-doc-ops.json)。项目直接维护 `tools/audit/doc-ops.config.json` 和 `comment_guard.py`。

从[当前活动工作](../status.md)进入试点任务。试点任务的状态和验收写在 `docs/tasks/`。frontmatter 采用 YAML 顶层字段，列表用 JSON 形式（如 `["任务标识"]`）或缩进的 `-` 条目。工作树已退场时，将 `worktree` 和 `branch` 置空，`worktree_state` 记为 `retired`。

现有 TAIL 命令仍读取 `.scratch/tails/issues/`。旧票退出前按上节核对实际依赖、引用和 Git 恢复位置。

更新任务或取得正式发布回执后，在主检出运行：

```text
backend/.venv/Scripts/python.exe -B -X utf8 tools/audit/doc_ops.py refresh --config tools/audit/doc-ops.config.json
backend/.venv/Scripts/python.exe -B -X utf8 tools/audit/doc_ops.py check --config tools/audit/doc-ops.config.json
```

核对刷新后的状态页。以 Git 索引识别任务和仓内链接的目标。历史运行从状态页的 Git 历史及本机发布回执追溯。

没有待删远端分支时，合入本地主线即可满足本地工作树和分支的合并条件。删除远端分支还须确认提交已合入远端主线。退出前核实任务、消费者和保留证据。附加工作树新开的默认开发运行直接登记到主检出的 `.artifacts/runs/`，运行记录保留来源工作树。

收尾时在主检出运行 `closeout-plan --config tools/audit/doc-ops.config.json`。核对 `actions`、`blocked`、`retained`、`review` 和 `disk_orphans`。需执行时，用 `--out <新 JSON 路径>` 保存待审批计划。得到当次授权后，执行 `closeout-apply --config tools/audit/doc-ops.config.json --plan <JSON 路径>`。遇到 `PLAN_STALE` 或 `APPLY_STEP_FAILED`，根据当前现场重新生成计划并核对变化。

复跑 `closeout-plan --config tools/audit/doc-ops.config.json --strict`。有待执行动作、阻碍、待定归属、磁盘孤儿目录、尚未确认退出的运行或配置的远端无法核实时，退出码为 1。身份与 Git 登记核对通过的在用工作树在 `worktrees` 中标为 `in-use`，可通过严格检查。核对其余阻碍和保留理由，再确认应删 refs、Git 登记及原目录已退出，保留证据仍可读。

## 共享记忆

共同记忆政策由宿主已部署指令直接提供；setup 模板只用于布置，不是日常回读入口。本项目固定 bank ID 为 `coding-agent::mtrl-workbench`；子目录和同项目其他工作树沿用此身份，分支相关记录保留来源分支、必要版本及合并/部署状态。无有效内容不建空库。

普通业务按已有业务入口和显式技能执行，记忆使用不触发工程实施、票务或额外收尾；开发代码、辅助工具或技能才读取本页实施方法。现行规则、关键理由与活动状态仍由项目文件持有，偏好、决定背景及验证经验按共同政策留存。首次完整接入和专项内容迁移才读取同源 `references/memory-adoption.md`，平常任务不重跑筛选。

本仓历史React重写分支沿用同一记忆库。2026-10-28用户已签收正式React入口并批准旧版退役，原React与切换候选两棵冻结工作树在必要本机资料保全后均已退出；分支提交仍可达。源码退役、现场加载和资源退出分别记录，当前状态回status；[退役回执](https://github.com/lysyscy/mtrl-workbench/blob/040bbdc2b9462a264490de2e9fd5add19ba96ffe/.scratch/tails/issues/TAIL-424-旧前端退役与清理.md)按Git追溯，后续任务的预览按实际登记由对应owner持有。

## 已接入的个人产物生命周期

新接入或获准迁移的生产者采用个人包 `c4f1b57dc596216774c23628678dc36d0cfb5121` 的结项退出规则，分类与实际入口见[产物生命周期](../guides/artifact-lifecycle.md#本项目实际接入)；现有自动生产者、旧登记及固定运行沿原基线。

2026-11-06按[ADR](../adr/0001-development-artifact-ownership.md)采用个人包`2e0e153c0b434da03a2b1363b45945599a76b0c9`的项目内默认与setup固定版本部署。实际CLI、保留分支、调度验收和旧运行边界统一见[产物生命周期](../guides/artifact-lifecycle.md)，其他项目不因此切换。
