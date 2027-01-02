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
- The 桌面与鼠标基线 Rule. 仅验桌面四档（2560/1920/1440/960），无手机端；鼠标基线，禁退役快捷键与方向键拦截。
- The 唯一主色与完整数值 Rule. 同工作区唯一 `type="primary"` 右置；自动布局严禁裁断金额、合计与标识。
- The 静默保存与三模式弹窗 Rule. 逐格保存全程静默禁整页弃稿钮；弹窗走 `BusinessModal`（compact/scroll-body/pane）。
Elevation:
- 轻表面：--shadow（非普通容器默认使用）。
- 定位浮层：菜单、选择与时间面板（--shadow-pop）。
- (+2 more)
Don't:
- Don't 按移动端（390×844）改造或验收桌面工作台，或超出桌面四档视口（2560×1440@1.12× / 1920×1080@1.0× / 1440×900@1.4× / 960×1000@1.0×）做无依据适配。
- Don't 恢复已退役的自定义业务快捷键、全站自写 Tab 跨格导航、方向键选择或专用键盘焦点模式（机械费明细本行 `Tab` 除外）。
- Don't 在同一活动工作区放置多个 `type="primary"` 主色按钮、使用旧 `className="primary"`，或用底部悬浮批量条遮挡数据行。
- Don't 为密度缩小文字、自动隐藏必要列或在自动布局中裁断金额、合计及指定单据标识。
- Don't 为正常逐格保存增加闪动、布局跳变、持续成功提示或整页弃稿按钮，或绕过 `BusinessModal` 三模式（compact/scroll-body/pane）私改 `.ant-modal-body` 滚动。
- Don't 复制色值表、把指定页面的单行策略推广到全站，或只靠颜色表达重要状态。
Map: backend/app/core/ui_theme.py
Map: backend/app/mod15_user/domain.py
Map: apps/frontend/src/app/ui-provider.tsx
Map: docs/requirements.md
Map: PRODUCT.md
Map: apps/frontend/src/app/page-layout.css
Map: apps/frontend/src/shared/ui/ui.css
Map: apps/frontend/src/shared/ui/business-modal.css
Full: .impeccable/design-full.md (read a section when you need its detail)
