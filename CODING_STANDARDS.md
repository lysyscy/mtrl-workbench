# 编码规范

这些约束适用于本项目开发。React界面与交互约束另读[前端设计](docs/guides/frontend-design.md)；业务金额含义从[需求](docs/requirements.md)选择对应主题。

## 分层与装配

core 保存金额、时间、配置、身份和共用机制。需要业务数据时，由 core_bindings 注入 loader，取数实现归数据主人。mod 包间调用 service。手写 SQL 同样遵守表的归属，分层例外见[分层检查](backend/tests/test_layering.py)。页面按钮和表单的 HTML 不进入 API 导出。

操作人使用 core/identity.py 的 current_operator。金额规范回 [需求](docs/requirements.md)，唯一计算出口 core/money.py，数据库使用 numeric(18,2)，不引入整数分列或 float。月份展示可用 substr，月份过滤用日期闭区间以利用索引。模型写在业务包的 `models.py` 以外时，核对 `models_registry` 是否已加载它。模型漏声明默认值或约束时先修模型，避免迁移误删真实结构。

改变事务、恢复、操作历史或保存数据流时，读[写入与历史机制](docs/architecture/writes-and-history.md)；改变工作区、表格布局或刷新时，读[前端架构](docs/architecture/frontend.md)。

## 注释

用命名和结构表达代码意图。新增注释只记录公共契约、工具指令或代码无法表达的外部约束。
