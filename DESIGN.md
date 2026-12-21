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

<!-- impeccable:design-map -->
Name: 材料工作台
Colors: primary: primary var(--pri); neutral: on-primary var(--on); semantic: success var(--ok-d); primary: primary-hover var(--pri-d); primary: primary-soft var(--pri-l) (+15 more in the sidecar)
Fonts: var(--fs) (title, body, label, control)
Spacing: group-small 8px, group 16px, section 24px
Radius: input var(--radius-input, 6px), card var(--radius-card, 8px), inner var(--radius-inner, 6px), tag 4px
North Star: "材料科专业案台"
Rules:
- The 单一主题来源 Rule. 色值由[主题主人](backend/app/core/ui_theme.py)维护，[React主题消费](backend/app/mod03_notice/theme_react.py)同时服务整页和主题预览；新组件引用角色，不在业务CSS复制配色表。
- The 语义稳定 Rule. 成功、警告、危险、信息和类别各自使用专用角色。重要状态同时通过文字、位置或形状表达。
- The 完整数值 Rule. 不借字号、排版或省略改变金额精度、单位和业务口径；自动布局保护完整金额/合计及指定标识，用户主动手调列宽的例外按原规范执行。
- The 平稳表面 Rule. 普通背景、边界和间距负责分组，浮层用层叠、边界及必要阴影区分前后关系，不给每张业务卡片增加独立悬浮层。
Elevation:
- 轻表面: 现有低阴影角色（--shadow）；并非普通容器默认都使用。
- 定位浮层: 菜单、选择面板及时间面板（--shadow-pop）。
- 业务弹窗: 较高层的对话框（--shadow-md），背景遮罩沿--mask。
- (+1 more)
Don't:
- Don't 复制业务配色表、让主色换义或只靠颜色表达重要状态。
- Don't 为密度缩小文字、自动隐藏必要字段或在自动布局裁断金额。
- Don't 把指定页面的单行策略推广到全站，或擅自恢复用户已放开的手调列宽限制。
- Don't 为正常逐格保存增加闪动、布局跳变或持续成功提示。
- Don't 恢复已退役的自定义业务快捷键、跨格导航或专用键盘焦点模式。
Map: docs/guides/frontend-design.md
Map: docs/requirements.md
Map: PRODUCT.md
Map: backend/app/core/ui_theme.py
Map: backend/app/mod03_notice/theme_react.py
Map: backend/app/mod15_user/domain.py
Map: apps/frontend/src/shared/ui/ui.css
Map: apps/frontend/src/app/page-layout.css
Full: .impeccable/design-full.md (read a section when you need its detail)
