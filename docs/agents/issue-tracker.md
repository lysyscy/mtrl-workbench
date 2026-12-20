# TAIL 票协议（已迁入 `docs/tasks/`）

历史 TAIL 票号高水位保留如下，编号已分配即不回退、不复用，允许跳号：

TAIL_LAST_ISSUED: 510

原 `.scratch/tails/issues/` 与旧票脚本（`_tail_open.py`、`_tail_close.py`、`_list_tails.py`）已退役，历史票件可通过 Git 追溯。现行需要跨会话跟踪的任务与计划统一维护在 `docs/tasks/`，由 `tools/audit/doc_ops.py` 刷新和校验，并在 [当前活动工作](../status.md) 导航。

## 状态与依赖约定

- 状态字段沿用 `needs-info`、`needs-human`、`ready-for-human`、`ready-for-agent`、`waiting-user`、`done`（见 `tools/audit/doc-ops.config.json`）。
- 依赖字段只列真正前置；所有前置任务达 `done` 才视为解除阻塞。
- `done` 表示任务记录按协议达终态，不替代真实测试、人工验收或正式部署回执。
