# 当前架构与工程不变量

FastAPI 承载业务，PostgreSQL 保存事实，NSSM 托管现行单 worker 服务。正式前端源码归`apps/frontend`，`FRONTEND_APP_DIR`将同源`/app`指向完整React发布目录；空值仅保API及可选隔离预览，`/app`返回404。`FRONTEND_PREVIEW_DIR`只启用隔离`/preview`。业务判定、金额与写入归后端，界面回退使用上一套完整React资源并保当前数据库。构建与操作见[部署指南](guides/deployment.md)和[预览指南](guides/frontend-preview.md)。抓取走HTTP，PDF/打印渲染在服务身份下运行。

## 写入、幂等与恢复

改事务、并发、缓存失效、单格保存或恢复时，读[写入、幂等与恢复](architecture/writes-and-history.md)。其中同时包含与保存相关的 React 数据流和过程资料兼容路径。

## 数据库行级变更审计

改审计上下文、触发器覆盖/排除表或事后按审计日志回滚时，读[数据库行级变更审计（黑匣子）](architecture/writes-and-history.md#数据库行级变更审计黑匣子)。

## 运行与资源

改配置、渲染、导入、导出资源或库存投影时，读[运行与资源](architecture/runtime-and-resources.md)。部署与运行操作继续按对应指南。

## React 表格与更新边界

改账号工作区、页面保活、表格布局、列宽或刷新时，读[React 工作区与表格架构](architecture/frontend.md)；界面设计和交互规则仍由[前端设计](guides/frontend-design.md)持有。
