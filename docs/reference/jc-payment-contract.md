# 集采付款约定接口

供React与既有API调用方接入；业务含义见[集采](../requirements/central-procurement.md)。本页持有现行后端契约，服务实际加载状态按当前运行服务核实。

## 合同字段

迁移 `c432261023`（前置 `c391261021`）只新增 `jc_contract.payment_term`（varchar(32)）和 `payment_method`（varchar(16)），NOT NULL、默认空串。不转换历史 `method`，不改备注、金额、发票和付款。该迁移是字段引入来源；当前迁移目标与服务加载状态按[部署](../guides/deployment.md)及实际运行服务核实。

- `GET /api/m11/list` 的每行、`GET /api/m11/detail?id=` 的data包含这两个同名字符串。
- `POST /api/m11/add` 接受这两个字段；`POST /api/m11/fields` 通过fields只更新传入字段，空串清空。
- 账期接受非负整数 `90±10天`、`90±10`、`60天`，返回规范形式 `x±y天`；格式错误整次不写入。最大天数为x+y自然日。
- `GET /api/m11/list` 的 `payment_methods` 复用实际付款四种候选；合同字段空串表示未约定。旧 `method` 写入保持拒绝。
- 台账columns在备注前增加账期与合同付款方式，普通Excel导出跟随columns；打印模板维持既有列。重抓只刷新原有i8事实白名单。

## 付款窗口上下文

单条关联从 `GET /api/m11/link-recommendations` 读取 `current_links[{contract_id,alloc_order,alloc_amount}]`。向 `POST /api/m11/link` 提交单份 `{notice_id,contract_id}` 或多份 `{notice_id,allocations:[{contract_id,amount},…]}`。多份须同项目、同非空供应商、均纳入且不重复，正金额合计等于审批额，数组顺序即冲抵顺序。列表 `link_count` 为关联份数。

`POST /api/m03/payment-context`，请求`{"ids":[通知书id],"pay_date":"YYYY-MM-DD"}`；只读事实，返回`ok/pay_date/rows`，rows按去重后的请求顺序，未知ID省略。每行有`notice_id/default_pay_method/default_pay_method_source/term_warning`；来源为`plan`、`contract`或`fallback`。无关联合同时不带合同字段，默认仍按计划／现汇。

有关联合同时带`contract_id/contract_no/payment_term/contract_payment_method`。`term_warning`为空表示本次无需提醒；非空包含`message/payment_term/max_days/pay_date/invoice_side/invoices`，invoices逐条包含`invoice_id/invoice_date/remind_through`。`invoice_side`为supplier或trade；异常大账期超出可表达日期范围时remind_through为JSON null，max_days仍保留完整依据。仅返回未满账期的相关日期，不推断付款分摊或到期可付额。

关联行同时带 `contract_amounts`。`settlement` 使用集采台账的自动结算额，空或零以 `null` 返回。`paid` 为合同付款子表累计金额，包含手工付款与通知书有效流水，金额使用十进制字符串。批量付款窗口将当前选中且关联同一合同的拟付款合并，与合同结算额及累计已付核对。超出结算额或结算额未填时显示黄色提示，仍可按原流程确认付款。旧接口缺少 `contract_amounts` 时提示人工核对。

关联行另带 `notice_paid`（通知书统计已付）、`method_conflict`、按冲抵顺序排列的 `contracts` 和 `term_warnings`。每份含合同 ID、编号、材料名、分配顺序与金额、账期、付款方式、结算与已付、账期提醒。多份时顶层合同 ID 指首份，顶层金额是汇总。逐合同用统计已付加拟付与原统计已付两次冲抵的差额合并拟付，末份承接余款。合同详情 `payment_display_rows` 的 `is_split` 标识多合同分摊，按日期和流水 ID 逐笔计算冲抵差额，统计与有效流水不符则展示分摊后的统计累计。

React 付款窗口打开时读取默认；未满账期的通知书整行黄底，下方按通知书逐条展示付款项目、合同材料名、本条付款金额、发票日期、账期、提醒截止，并标明可继续付款。同合同多张通知书分别展示；优先逐份展示 `term_warnings` 中的 `material_name`，多份提醒列出合同号，旧响应按 `term_warning` 和合同id读取 `GET /api/m11/detail?id=`，金额及窗口合计随当前付款草稿即时更新，多张相关发票逐行保留日期。日期变化按notice_id同步更新行标记与日期依据，排序或刷新提醒不覆盖手改方式和金额。最终按当前日期重读并可继续确认提醒，所有实际付款仍走原batch-pay端点；该端点缺省方式也按同一后端优先级取值。实际流水仍按通知书记录。

兼容现行旧后端：仅当payment-context端点返回404时，窗口保留既有计划／现汇默认和原付款流程，并明确显示账期提醒未启用、需人工核对；不声称已完成账期判断。认证、网络或服务器错误不走此兼容分支。新后端可用时继续统一读取合同默认和日期依据。前端完整构建与预览按[预览指南](../guides/frontend-preview.md)，正式资源发布按[部署](../guides/deployment.md)，实际加载状态按运行服务核实；分支隔离不等于浏览器发布隔离，新增接口调用保留未加载后端的兼容路径。

## 日期依据的边界与接入依赖

`remind_through` 是录入发票日期加最大账期的提醒截止，不能标为准确应付款日。来源接口没有可信度等级、开票来源核验或到期可付额；不解析备注来猜账期。无法解析的发票日期跳过；空提醒只说明本次规则没有返回提醒，不证明日期真实或合同可付。金额、准入、幂等和事务仍由原 batch-pay 校验。

迁移/模型验证先核明确的专用测试 schema 及实际版本，目标版本按本次变更和现行迁移链确定。在用预览的模型、schema、前端和回退依据分别按[预览指南](../guides/frontend-preview.md)核实，不能仅换前端而沿旧 schema 使用新模型。notice-list、payment-preview 及 batch-pay 的 React 既有字段继续保留；payment-context 不写草稿、关联或流水。

React付款窗口已按上述契约接入。默认只初始化未手改方式，改期不重置金额/备注/方式，最终确认先重读；404明确人工核对，其他错误阻止继续并可重试。材料名读取失败单独提供重读，不冒充已获取材料或完整合同页；付款成功后列表重读失败与未知提交结果分别表述。

<a id="主线原表核对与备注迁移"></a>

## Excel核对与计划回写

现有`GET /api/m03/plan-audit/snapshot`的每条notice增加`jc_contract`，未关联为null；单合同为`{id,contract_no,payment_method}`。多合同另带按顺序排列的 `contracts`（含各份 `alloc_amount`）和 `method_conflict`。非空付款方式只有一种时沿用该值，多种时合并方式为空、冲突为真，付款窗口提示核对，计划回写须 `method_exception_confirmed=true`。无冲突时 payment_method 为空表示合同未约定，包括正式字段尚未迁移的兼容读取；不冒充i8原值或已确认计划。

合同付款方式可选现汇、银行承兑、商业承兑、供应链、其他。合同约定现汇时，计划填供应链也视为相符，按供应链回写，无需确认例外。

默认只预览本月计划金额大于零的行。用户明确指定零金额行时，核对命令加 `--include-zero-planned-row <原Excel行号>`，多行重复传入。仅指定的零金额行携带 `allow_zero_planned: true`，仍须通过其他核对并确认预览。

技能compare比较原Excel方式与此约定，冲突或未填时标原方式格及M列，并跳过本行候选，普通未关联合同行保持原行为。明确确认例外用核对命令`--confirm-method-row`原Excel行号重建预览；金额、归属及既有预览确认仍有效。

现有method-preview每条change附带`jc_contract`及布尔`method_exception_confirmed`。原methods端点在同一事务锁定现有通知书/流水及合同/关联表，再核当前关联、合同方式、原拟方式、金额和状态；合同上下文变更整批拒绝。方式不一致或未约定须有明确例外确认，否则拒绝。旧预览未带上下文时，仅未关联合同的行可按原规则处理；当前有关联的须重新核对。客户端原文件SHA、预览SHA、备份和回执机制保持。

新快照字段依赖后端加载；技能发布/实际安装与工作台后端部署分别核实。
