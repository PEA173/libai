/* ========================================
 * Design System V1 — 统一出口
 * 新页面/新组件一律从这里取用，禁止直连第三方 UI 库
 * ======================================== */

/* Tokens */
export { dsJsTokens, dsJsTokensDark } from './tokens';
/* 三层视觉令牌（static → alias → component）：页面只准引这些，禁止写颜色字面量 */
export {
  dsStatic, dsStaticDark, dsAlias, dsAliasDark, dsComponent, dsVar, dsCssVars,
} from './tokens';

/* Icons */
export { Icon, iconRegistry, iconNames } from './icons';
export type { IconName, IconProps, IconTone } from './icons';

/* Motion */
export { Motion, MotionGlyph, useReducedMotion, glyphNames, glyphRegistry, springPresets, easingPresets, durationTokens } from './motion';
export type { GlyphName, GlyphProps, MotionKind } from './motion';

/* Primitives */
export {
  Button, IconButton, Input, Textarea, Select, Switch, Checkbox, Slider, Separator, HighlightMatch,
} from './primitives';
export type {
  ButtonProps, ButtonVariant, IconButtonProps,
  DSInputProps, DSTextareaProps, DSSelectProps, DSSwitchProps, DSCheckboxProps, DSSliderProps, DSSeparatorProps,
  HighlightMatchProps,
} from './primitives';

/* Surfaces */
export { Surface, Card, Panel, GlassPanel, FloatingPanel } from './surfaces';
export type { SurfaceProps, SurfaceVariant, PanelProps, GlassPanelProps, FloatingPanelProps } from './surfaces';

/* Feedback */
export { useToast, Alert, Progress, Spinner, PanelLoading, InlineLoading, ListSkeleton, CardSkeleton, EmptyState, ErrorState } from './feedback';
export type { ToastApi, EmptyStateProps, ErrorStateProps } from './feedback';

/* Overlays */
export { Dialog, Sheet, Popover, Tooltip } from './overlays';
export type { DialogProps, SheetProps, DSPopoverProps, DSTooltipProps } from './overlays';

/* Navigation */
export { AppSidebar } from './navigation/AppSidebar';
export type { AppSidebarProps } from './navigation/AppSidebar';
export { TopBar, Tabs, Breadcrumb } from './navigation/TopBar';

/* Layout */
export { AppShell, SplitView, SplitPane, Stack } from './layout';
export type { AppShellProps, SplitViewProps, SplitPaneProps, StackProps } from './layout';

/* Patterns */
export { PageHeader, Section, InfoRow, StatGrid, SettingsLayout, CompactNote } from './patterns';
export type { CompactNoteProps } from './patterns/CompactNote';
export type { PageHeaderProps, SectionProps, InfoRowProps, StatGridItem, SettingsLayoutProps } from './patterns';