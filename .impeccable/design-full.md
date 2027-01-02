---
name: 材料工作台
description: 专业、安静、有秩序的材料科专业案台
colors:
  primary: "var(--pri)"
  primary-hover: "var(--pri-d)"
  primary-soft: "var(--pri-l)"
  on-primary: "var(--on)"
  canvas: "var(--bg)"
  surface: "var(--sf)"
  surface-muted: "var(--sf2)"
  border: "var(--bd)"
  border-strong: "var(--bd3)"
  text: "var(--tx)"
  text-secondary: "var(--tx2)"
  success: "var(--ok-d)"
  warning: "var(--wn-d)"
  warning-soft: "var(--wn-l)"
  danger: "var(--dg-d)"
  info: "var(--bl-d)"
  sidebar: "var(--sb)"
  sidebar-text: "var(--sb-tx)"
  sidebar-selected: "var(--sb-on)"
  sidebar-selected-text: "var(--sb-on-hl)"
typography:
  title:
    fontFamily: "var(--fs)"
    fontSize: "calc(18px * var(--fscale, 1))"
    fontWeight: 600
  body:
    fontFamily: "var(--fs)"
    fontSize: "calc(var(--font-ui-size, 13.5) * 1px * var(--fscale, 1))"
    fontWeight: 400
    fontFeature: "tnum"
  label:
    fontFamily: "var(--fs)"
    fontSize: "calc(12px * var(--fscale, 1))"
    fontWeight: 500
  control:
    fontFamily: "var(--fs)"
    fontSize: "calc(12px * var(--fscale, 1))"
    fontWeight: 400
rounded:
  input: "var(--radius-input, 6px)"
  card: "var(--radius-card, 8px)"
  inner: "var(--radius-inner, 6px)"
  tag: "4px"
spacing:
  group-small: "8px"
  group: "16px"
  section: "24px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.control}"
    rounded: "{rounded.input}"
    height: "var(--control-h)"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.control}"
    rounded: "{rounded.input}"
    height: "var(--control-h)"
  button-danger:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.danger}"
    typography: "{typography.control}"
    rounded: "{rounded.input}"
    height: "var(--control-sm)"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.control}"
    rounded: "{rounded.input}"
    height: "var(--control-h)"
  navigation:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.sidebar-text}"
    typography: "{typography.body}"
    rounded: "{rounded.input}"
  status-pending:
    backgroundColor: "{colors.warning-soft}"
    textColor: "{colors.warning}"
    typography: "{typography.control}"
    rounded: "{rounded.tag}"
    padding: ".1em .5em"
  container:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.card}"
  grid-summary:
    backgroundColor: "{colors.surface-muted}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
---

# Design System: 材料工作台

## Overview

**Creative North Star: "材料科专业案台"**

面向材料科熟手的 Windows 桌面专业案台（Operate 模式）：安静、克制、高信息密度，按任务区分表区与弹窗结构，关键对象、金额与下一步操作清楚可达。

**Key Characteristics:**

- **桌面四档验收、非移动端**：仅面向 Windows 桌面 Chrome / Edge，按 `2560×1440 @ 1.12×`、`1920×1080 @ 1.0×`、`1440×900 @ 1.4×`（含展开外观面板）、`960×1000 @ 1.0×`（半屏）验收；手机 `390×844` 不在维护范围。
- **鼠标与普通文本输入基线**：保留中文输入法、回车确认、原生选择/复制粘贴与组件原生行为；已退役自定义业务快捷键、全站自写 Tab 跨格/跨行导航（机械费明细编辑行本行 `Tab`/`Shift+Tab` 除外）、方向键选择与专用键盘焦点模式。
- **语义唯一真源**：色值唯一真源 [ui_theme.py](../backend/app/core/ui_theme.py)，四档字号缩放归 [domain.py](../backend/app/mod15_user/domain.py)，React 令牌映射归 [ui-provider.tsx](../apps/frontend/src/app/ui-provider.tsx)，业务规则与单页布局归 [需求分册](../docs/requirements.md)，背景定位见 [PRODUCT.md](../PRODUCT.md)。

**The 桌面与鼠标基线 Rule.** 仅验桌面四档（2560/1920/1440/960），无手机端；鼠标基线，禁退役快捷键与方向键拦截。

## Colors

唯一主题为新版「松绿」（精工深墨松绿），全站色值由 [ui_theme.py](../backend/app/core/ui_theme.py) 唯一持有（受后端 WCAG AA 与前端零字面量单测锁死）。未设置、退役或未知偏好统一回落「松绿」。

- **Primary**：主强调色承担唯一主操作、编辑焦点与当前选择。
- **Neutral**：画布、表面与轻边界平稳分层；侧栏消费深墨松绿专属角色。
- **Semantic**：成功、警告、危险、信息与类别各自使用深字+软底；重要状态同时通过文字、位置或形状表达；合计靠位置、字重与底色，金额正负不自动刷红绿；普通有效文字及占位 ≥ 4.5:1，控件边界 ≥ 3:1。

## Typography

登录页与工作台共用系统字体栈（Windows 优先 Microsoft YaHei UI，400/500 常规、600–700 粗体），全站数字启用 `tabular-nums` 且金额右对齐。正文 `13.5px`、标题 `18px`、表头/辅助文字 ≥ `12px`，随 `--fscale`（`1/1.12/1.25/1.4`）等比缩放。

## Layout

页面根节点配对声明 `data-page-layout` 与 `page-shell--*`（`flow` / `fill` / `split`，实现见 [page-layout.css](../apps/frontend/src/app/page-layout.css)）；限高表格复用 `BoundedGrid`（短表贴合、长表内滚、表头置顶、合计置底）。

- **表上方工具栏**：统一消费 `.wb-toolbar`（左筛选与视图切换、`重置` 紧跟筛选末；右 `.wb-toolbar-actions` 固定排序「辅助/配置 → i8 抓取/同步 → 次级导出/打印 → 批量动作 → 唯一主操作最右端」；勾选批量条紧贴表头，禁止底部悬浮遮挡数据行）。
- **密集表格单行边界**：仅通知书、集采台账、机械费与设备分布主表采用单行策略（`36px` 行高，长文本设上限省略并在截断时提供可复制全文提示），不得推广成全站禁止换行。
- **自动列宽与偏好**：编辑、离格、滚动与保存读回期间不重拟列宽，仅范围、字号、容器实际变化或显式复位时重适配；手调列宽按账号与表格存本机 `localStorage`，经统一列设置面板提供「恢复自动列宽」。

**The 唯一主色与完整数值 Rule.** 同工作区唯一 `type="primary"` 右置；自动布局严禁裁断金额、合计与标识。

## Elevation & Depth

普通容器以背景、边界和间距平稳分层，不给业务卡片加悬浮阴影；仅浮层、弹窗与短回执使用主题阴影角色。

- **轻表面**：`--shadow`（非普通容器默认使用）。
- **定位浮层**：菜单、选择与时间面板（`--shadow-pop`）。
- **业务弹窗**：对话框（`--shadow-md`），遮罩沿 `--mask`。
- **短回执**：独立动作的底部居中短消息（`--shadow-toast`），避开合计与滚动条。

## Shapes

输入/按钮 `6px`（`--r`），卡片/弹窗 `8px`（`--r2`），标签 `4px`；共享控件尺寸 `--control-h`（`32px`）/ `--control-sm`（`28px`）归 [ui.css](../apps/frontend/src/shared/ui/ui.css)，业务 CSS 不重复硬编码按钮高度、字号或覆盖主色边框。

## Components

- **Buttons & Views**：一级页签用下划线 `Tabs`，二级视图切换用 `Segmented`；非表单按钮统一 `htmlType="button"`，禁用态用原生 `disabled`；破坏/回退动作（删除、剔除、撤销、取消确认）用 AntD `danger`；新增按钮无 `+`/`＋` 前缀，开二级弹窗带 `…`；异步动作统一 `loading` prop。
- **Business Dialogs**：统一使用 `BusinessModal` + `DialogContents` + [business-modal.css](../apps/frontend/src/shared/ui/business-modal.css) 三模式（`compact` 短表单/轻确认、`scroll-body` 固定头尾中段纵滚、`pane` 限高 `88dvh` 主舞台/双表 `65%:35%` 接 `BoundedGrid`），禁止业务 CSS 私改 `.ant-modal-body` 滚动；有实际输入变更时复用统一弃稿确认（「放弃未保存的修改？」/「继续编辑 / 放弃并关闭」）。
- **Motion & Silent Save**：保活切页与弹窗动效归 [workspace-motion.tsx](../apps/frontend/src/shared/ui/workspace-motion.tsx) 与 [ui-theme.css](../apps/frontend/src/app/ui-theme.css)（控件反馈 `130ms`、状态 `240ms`、浮层 `320ms/180ms`）；筛选、排序、刷新和网格内控件不做过渡或整表重播；普通格内编辑与逐格保存全程静默（保草稿、输入位置、滚动与列宽），自动保存页禁止整页「取消未保存修改」按钮，失败/待核实就近保留原因、重试与取消。
- **Copy**：熟手文案面向业务对象与结果，不用中点分隔，避免后端字段、URL、异常类名与内部规则编号；技术原文归日志或排障提示；区分未知、未加载、空白与真实零。

**The 静默保存与三模式弹窗 Rule.** 逐格保存全程静默禁整页弃稿钮；弹窗走 `BusinessModal`（compact/scroll-body/pane）。

## Do's and Don'ts

### Do:

- **Do** 消费 `ui_theme.py` 主题变量与 `.wb-toolbar` / `BusinessModal` / `BoundedGrid` 共享壳，按任务保关键内容与操作可达。
- **Do** 在编辑与保存读回期间保持草稿、输入位置、滚动位置和实际列宽稳定。
- **Do** 区分未知、未加载、空白、真实零、失败、部分结果与已完成；单页布局与业务口径见 [需求分册](../docs/requirements.md)。

### Don't:

- **Don't** 按移动端（390×844）改造或验收桌面工作台，或超出桌面四档视口（2560×1440@1.12× / 1920×1080@1.0× / 1440×900@1.4× / 960×1000@1.0×）做无依据适配。
- **Don't** 恢复已退役的自定义业务快捷键、全站自写 Tab 跨格导航、方向键选择或专用键盘焦点模式（机械费明细本行 `Tab` 除外）。
- **Don't** 在同一活动工作区放置多个 `type="primary"` 主色按钮、使用旧 `className="primary"`，或用底部悬浮批量条遮挡数据行。
- **Don't** 为密度缩小文字、自动隐藏必要列或在自动布局中裁断金额、合计及指定单据标识。
- **Don't** 为正常逐格保存增加闪动、布局跳变、持续成功提示或整页弃稿按钮，或绕过 `BusinessModal` 三模式（compact/scroll-body/pane）私改 `.ant-modal-body` 滚动。
- **Don't** 复制色值表、把指定页面的单行策略推广到全站，或只靠颜色表达重要状态。
