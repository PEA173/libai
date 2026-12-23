/**
 * AssistantShell —— 三处 AI 面板（全局 / 孵化 / 创作）共用的「壳」。
 *
 * 只负责四件事：
 *   1. 最外层容器：fixed 右缘全高（top 0 → 窗口底）、宽度、圆角/边框/背景、z-index；
 *   2. 头部工具条：标题位 + 状态 chip 位 + 额外工具位 + 各面板自己的操作按钮 + 收起按钮；
 *   3. 对话/轨迹 tab 条：有 tabs 才渲染，没有就一根线都不多；
 *   4. 底部输入区容器 + 两列（对话列表列 / 主列）左右布局。
 *
 * **不**负责：数据请求、store、消息渲染、任何业务 handler —— 它们全部由调用方以
 * props / children 传进来。本文件不 import 任何 store/api，只 import 设计令牌与图标。
 *
 * 视觉硬约束：颜色/边框/圆角一律走 var(--ds-*)，层级一律走 DS_Z。
 * 本文件**不新增**任何颜色字面量与数字 z-index（verify_style.py 的棘轮会直接拦下）。
 *
 * ===== 第二阶段预留插槽（本阶段只留位置，不填内容）=====
 * - extraHeaderTools：头部额外工具位 —— 第二阶段在这里挂「记忆胶囊」按钮
 *   （全局面板已自备，孵化/创作面板第二阶段补）。
 * - footerMeta：输入区下方辅助行 —— 第二阶段在这里挂「上下文计量」
 *   （ContextBudgetBar / token 计数，孵化/创作面板第二阶段补）。
 * 缺这两个能力的面板因此不必在本阶段补齐功能，第二阶段把节点塞进插槽即可。
 */
import React from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import PanelSidebarToggleIcon from '@/components/icons/PanelSidebarToggleIcon';
import type { PanelFrameDir } from './panelDragGeometry';

/**
 * 面板左右内边距的唯一真源（T-228）。
 *
 * 值写在 design-system/tokens/spacing.css 的 --ai-panel-gutter 里：头部 / tab 条 /
 * 输入区 / 底栏四处全部引用它。任何一处再写死 px（0 12px / 0 16px / 0 2px）就等于
 * 又长出一套边距，用户看到的就是「左边对不齐」。
 */
export const AI_PANEL_GUTTER = 'var(--ai-panel-gutter, 12px)';

/** 窄面板阈值（px）：宽度 ≤ 该值时底栏提示与用量降级成短文案（T-228 ⑤） */
export const AI_PANEL_NARROW_MAX_WIDTH = 700;

export type AiPanelDensity = 'comfortable' | 'narrow';

/**
 * 面板密度：由壳按 width 判定；面板内的共用件（ContextMeter 等）读它决定是否降级。
 * 导出给小屏实测台（t402-harness）：它不挂整只壳（壳是 position:fixed 的停靠面板，
 * 三个并排会被叠在一起），但要**同一个**密度判定，否则窄面板会按宽档渲染、量出假溢出。
 */
export const AiPanelDensityContext = React.createContext<AiPanelDensity>('comfortable');

export function useAiPanelDensity(): AiPanelDensity {
  return React.useContext(AiPanelDensityContext);
}

/** 面板实际宽度（px）：供输入区模型胶囊等在超窄（≤420px）时才隐藏模型名，常规 450~700px 仍显示模型短名 */
export const AiPanelWidthContext = React.createContext<number>(800);

export function useAiPanelWidth(): number {
  return React.useContext(AiPanelWidthContext);
}

/** 一个 tab（badge 之类的装饰请直接放进 label，壳不猜业务语义） */
export interface AssistantShellTab {
  key: string;
  label: React.ReactNode;
}

export interface AssistantShellProps {
  /** 头部标题位（ReactNode：文字 + 图标 + 在线徽标都行） */
  title?: React.ReactNode;
  /** 面板宽度 px（全局 800 / 孵化与创作 540） */
  width: number;
  /** 是否展开。false 时整体停在窗口右侧外（全局面板的滑入滑出），默认 true */
  open?: boolean;
  /** 收起/关闭：壳负责画按钮，业务动作由调用方给 */
  onClose: () => void;
  /**
   * 全框 resize 把手（四边 + 四角，窗口式放大缩小）；不传则一根都不渲染
   * （孵化/创作面板不传 = 无把手不回归）。壳只画把手，几何/提交全在调用方。
   * 边/角 = resize、头部 = 移动，窗口惯例，互不抢。
   */
  onFrameResizeStart?: (dir: PanelFrameDir, e: React.PointerEvent<HTMLDivElement>) => void;
  /** 双击任意帧把手复位默认宽高 */
  onFrameResizeReset?: () => void;
  /**
   * 渲染哪几向把手（默认八向全给）。全局面板列表展开时左缘归
   * ChatListResizeHandle 独占，调用方传不含 w/nw/sw 的子集，防双把手。
   */
  frameResizeDirs?: PanelFrameDir[];
  /** 拖拽中：关掉宽度过渡，避免跟手时抖动 */
  resizing?: boolean;
  /** 头部右侧操作区（各面板自己塞：新建 / 对话列表 / 清空 / gear …） */
  headerActions?: React.ReactNode;
  /** 状态 chip 区（模型 chip / 推理 chip / 权限 chip / 连接状态） */
  statusSlot?: React.ReactNode;
  /**
   * 工具区（T-329 规范 ②）：主操作 + 「更多」折叠。
   * 由壳统一挂在「头部」与「内容区」之间 —— 三处面板的工具区因此永远在同一个位置，
   * 不会一处躺在输入条里、一处躺在对话区顶部。
   */
  toolsSlot?: React.ReactNode;
  /** 第二阶段插槽：头部额外工具（记忆胶囊等） */
  extraHeaderTools?: React.ReactNode;
  /** tab 条数据；不传或空数组 = 不渲染 tab 条 */
  tabs?: AssistantShellTab[];
  activeTab?: string;
  onTabChange?: (key: string) => void;
  /**
   * tab 条位置：below（默认，头部下方独占一行）/
   * inline（并进头部这一行——全局面板的对话·轨迹 tab 本来就在标题行里）
   */
  tabsPlacement?: 'inline' | 'below';
  /** 左侧对话列表列（全局面板）。不传 = 单列 */
  sidebar?: React.ReactNode;
  /** 左侧列宽度 px；0 = 收起（列仍在，宽度为 0，折叠按钮才挂得住） */
  sidebarWidth?: number;
  /** 存量 CSS 类（如全局面板的 .ai-panel-sidebar）可继续挂在这一列上，避免本阶段重画视觉 */
  sidebarClassName?: string;
  /** 输入区**内容**（输入框、发送按钮…）；壳只负责底部容器与左右布局 */
  composer?: React.ReactNode;
  /** 第二阶段插槽：底栏（上下文计量等）—— 与 composerHint 同一行，靠右 */
  footerMeta?: React.ReactNode;
  /**
   * 底栏左侧的输入提示（如「Shift + Enter 换行」）。
   *
   * T-228 ②：提示与用量必须是同一行（左提示 / 右用量）。以前提示由调用方单独渲染一行，
   * 底栏于是堆成「提示一行 + 用量一行」，窄面板下用量还会再折一行。
   */
  composerHint?: React.ReactNode;
  /** 消息区 / 面板内容区 */
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  /** 内容区（children）样式补充：各面板自己的 padding / gap 在这里给 */
  bodyStyle?: React.CSSProperties;
  /** 输入区容器样式补充：各面板自己的 padding / 边框在这里给 */
  composerStyle?: React.CSSProperties;
  ariaLabel?: string;
  /** 收起按钮的 title / aria-label */
  closeTitle?: string;
  /** 收起按钮图标（默认右向面板图标） */
  closeIcon?: React.ReactNode;
  testId?: string;
  /** 挂到最外层容器上的 ref（全局面板用它判断选区是否在面板内） */
  shellRef?: React.Ref<HTMLDivElement>;
  /** 头部拖动（悬浮面板移动）：传了头部才可拖，按钮区由调用方在 handler 内放行 */
  onHeaderPointerDown?: (e: React.PointerEvent<HTMLDivElement>) => void;
  onHeaderDoubleClick?: (e: React.MouseEvent<HTMLDivElement>) => void;
}

/** 头部固定高度：紧凑 42px */
export const AI_PANEL_HEADER_HEIGHT = 42;
const HEADER_HEIGHT = AI_PANEL_HEADER_HEIGHT;

interface TabsProps {
  tabs: AssistantShellTab[];
  activeTab?: string;
  onTabChange?: (key: string) => void;
  variant: 'inline' | 'below';
  /** inline 模式下是否用 marginLeft: 'auto' 贴向右侧操作区（单行时为 true，窄屏双行时靠左紧跟标题为 false） */
  pushRight?: boolean;
}

function AssistantTabs({ tabs, activeTab, onTabChange, variant, pushRight = true }: TabsProps) {
  const inline = variant === 'inline';
  return (
    <div
      role="tablist"
      data-testid="assistant-shell-tabs"
      style={
        inline
          ? {
              display: 'flex',
              alignItems: 'stretch',
              alignSelf: 'stretch',
              flexShrink: 0,
              gap: pushRight ? 18 : 14,
              marginLeft: pushRight ? 'auto' : 4,
            }
          : {
              display: 'flex',
              alignItems: 'center',
              flexShrink: 0,
              gap: 18,
              height: 36,
              paddingTop: 0,
              paddingRight: AI_PANEL_GUTTER,
              paddingBottom: 0,
              paddingLeft: AI_PANEL_GUTTER,
              borderBottom: '1px solid var(--ds-border)',
            }
      }
    >
      {tabs.map((t) => {
        const active = t.key === activeTab;
        return (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={active}
            data-testid={`assistant-shell-tab-${t.key}`}
            onClick={() => onTabChange?.(t.key)}
            style={{
              position: 'relative',
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              alignSelf: 'stretch',
              // T-228 ③：tab 按钮不再自带 2px 横向内边距（那正是「0 2px」这一套边距）
              padding: 0,
              background: 'none',
              border: 'none',
              outline: 'none',
              cursor: 'pointer',
              fontSize: 13,
              fontWeight: active ? 600 : 450,
              color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
              whiteSpace: 'nowrap',
              transition: 'color 0.15s ease',
            }}
          >
            {t.label}
            {active && (
              <span
                style={{
                  position: 'absolute',
                  bottom: 0,
                  left: 0,
                  right: 0,
                  height: 2,
                  background: 'var(--ds-accent)',
                  borderRadius: 2,
                }}
              />
            )}
          </button>
        );
      })}
    </div>
  );
}

/** 全框把手几何：边 8px 条（两端让出角区）、角 16px 方块，cursor 按窗口惯例 */
const FRAME_HANDLE_EDGE = 8;
const FRAME_HANDLE_CORNER = 16;
const FRAME_HANDLES: Record<PanelFrameDir, { cursor: string; style: React.CSSProperties; hoverShadow?: string }> = {
  n: { cursor: 'ns-resize', style: { top: 0, left: FRAME_HANDLE_CORNER, right: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_EDGE } },
  s: { cursor: 'ns-resize', style: { bottom: 0, left: FRAME_HANDLE_CORNER, right: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_EDGE } },
  e: { cursor: 'ew-resize', style: { right: 0, top: FRAME_HANDLE_CORNER, bottom: FRAME_HANDLE_CORNER, width: FRAME_HANDLE_EDGE } },
  w: { cursor: 'ew-resize', style: { left: 0, top: FRAME_HANDLE_CORNER, bottom: FRAME_HANDLE_CORNER, width: FRAME_HANDLE_EDGE } },
  ne: { cursor: 'nesw-resize', style: { top: 0, right: 0, width: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_CORNER }, hoverShadow: 'inset -2px 2px 0 var(--ds-accent)' },
  sw: { cursor: 'nesw-resize', style: { bottom: 0, left: 0, width: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_CORNER }, hoverShadow: 'inset 2px -2px 0 var(--ds-accent)' },
  nw: { cursor: 'nwse-resize', style: { top: 0, left: 0, width: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_CORNER }, hoverShadow: 'inset 2px 2px 0 var(--ds-accent)' },
  se: { cursor: 'nwse-resize', style: { bottom: 0, right: 0, width: FRAME_HANDLE_CORNER, height: FRAME_HANDLE_CORNER }, hoverShadow: 'inset -2px -2px 0 var(--ds-accent)' },
};
const ALL_FRAME_DIRS = Object.keys(FRAME_HANDLES) as PanelFrameDir[];

export const AssistantShell: React.FC<AssistantShellProps> = ({
  title,
  width,
  open = true,
  onClose,
  onFrameResizeStart,
  onFrameResizeReset,
  frameResizeDirs,
  resizing = false,
  headerActions,
  statusSlot,
  toolsSlot,
  extraHeaderTools,
  tabs,
  activeTab,
  onTabChange,
  tabsPlacement = 'below',
  sidebar,
  sidebarWidth = 0,
  sidebarClassName,
  composer,
  footerMeta,
  composerHint,
  children,
  className,
  style,
  bodyStyle,
  composerStyle,
  ariaLabel = 'AI 助手',
  closeTitle = '收起 AI 助手',
  closeIcon,
  testId,
  shellRef,
  onHeaderPointerDown,
  onHeaderDoubleClick,
}) => {
  const hasTabs = !!tabs && tabs.length > 0;
  const shellWidth = Math.max(320, Math.round(width) || 320);
  const mainWidth = Math.max(0, shellWidth - (sidebar != null ? sidebarWidth : 0));
  const density: AiPanelDensity = mainWidth <= AI_PANEL_NARROW_MAX_WIDTH ? 'narrow' : 'comfortable';
  const hasHeaderTools = extraHeaderTools != null || headerActions != null;
  // 主列较窄时把顶部工具按钮拆到头部第二行：
  // 第 1 行仅留「标题 + Tab + 关闭按钮」（绝不与标题重叠，关闭按钮永不被挤出），
  // 第 2 行自然排布全部工具按钮（可折行，不裁切、不藏进隐形滚动条）。
  const stackHeaderTools =
    hasHeaderTools &&
    (hasTabs && tabsPlacement === 'inline' ? mainWidth < 420 : mainWidth < 380);
  return (
    <aside
      ref={shellRef}
      data-testid={testId}
      data-ai-assistant-shell="1"
      data-open={open ? 'true' : 'false'}
      className={className}
      aria-label={ariaLabel}
      style={{
        position: 'fixed',
        top: 0,
        bottom: 0,
        right: open ? 0 : -(shellWidth + 24),
        width: shellWidth,
        minWidth: shellWidth,
        visibility: open ? 'visible' : 'hidden',
        pointerEvents: open ? undefined : 'none',
        height: '100vh',
        boxSizing: 'border-box',
        zIndex: DS_Z.drawer,
        display: 'flex',
        flexDirection: 'row',
        background: 'var(--ds-bg-canvas)',
        /* 左缘分隔线用 inset 阴影画，不用 borderLeft（T-414 ①）。
           width/minWidth 是**外框**宽度（computeEffectivePanelWidth 按 AI_CHAT_MIN_WIDTH
           算的就是外框），border-box 下 1px 边框要从外框里吃掉 1px —— 实测 1000 视口
           壳 320 / 聊天列 319，契约「聊天列 ≥ 320」当场破。
           inset 阴影同样画在左缘 1px、颜色仍走 --ds-border，但不占布局宽度：
           旧 .ai-panel 用的就是 box-shadow，T-411 换形成 borderLeft 才带出这 1px。
           不选「调用处传 AI_CHAT_MIN_WIDTH + 1」：那会把常量从「聊天列下限」改成
           「外框下限」，三处面板各传一次 +1，下一个调用方漏一次就复发同一个 bug。 */
        boxShadow: 'inset 1px 0 0 var(--ds-border)',
        overflow: 'hidden',
        transition: resizing ? 'none' : 'width 0.2s ease, min-width 0.2s ease, right 0.3s ease, visibility 0s linear ' + (open ? '0s' : '0.3s'),
        ...style,
      }}
    >
      {sidebar != null && (
        <div
          data-testid="assistant-shell-sidebar"
          className={sidebarClassName}
          style={{
            width: sidebarWidth,
            flexShrink: 0,
            height: '100%',
            display: 'flex',
            flexDirection: 'column',
            position: 'relative',
            borderRight: sidebarWidth > 0 ? '1px solid var(--ds-border)' : 'none',
            transition: 'width 0.25s cubic-bezier(0.4, 0, 0.2, 1)',
          }}
        >
          {sidebar}
        </div>
      )}

      <div
        data-testid="assistant-shell-main"
        style={{
          flex: 1,
          minWidth: 0,
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          background: 'var(--ds-bg-canvas)',
          overflow: 'hidden',
        }}
      >
        <AiPanelDensityContext.Provider value={density}>
        <AiPanelWidthContext.Provider value={mainWidth}>
        <div
          data-testid="assistant-shell-header"
          onPointerDown={onHeaderPointerDown}
          onDoubleClick={onHeaderDoubleClick}
          /* 分区顺序（T-329）：header → tools → conversation → composer。
             四个标记与 AiPanelAnatomy.AI_PANEL_REGION_ORDER 同序，测试按 DOM 顺序断言。 */
          data-ai-region="header"
          data-header-stacked={stackHeaderTools ? '1' : undefined}
          style={
            stackHeaderTools
              ? {
                  display: 'flex',
                  flexDirection: 'column',
                  paddingTop: 0,
                  paddingRight: AI_PANEL_GUTTER,
                  paddingBottom: 0,
                  paddingLeft: AI_PANEL_GUTTER,
                  flexShrink: 0,
                  borderBottom: '1px solid var(--ds-border)',
                  cursor: onHeaderPointerDown ? 'grab' : undefined,
                  touchAction: onHeaderPointerDown ? 'none' : undefined,
                  userSelect: onHeaderPointerDown ? 'none' : undefined,
                }
              : {
                  display: 'flex',
                  alignItems: 'center',
                  gap: density === 'narrow' ? 6 : 8,
                  height: HEADER_HEIGHT,
                  minHeight: HEADER_HEIGHT,
                  paddingTop: 0,
                  paddingRight: AI_PANEL_GUTTER,
                  paddingBottom: 0,
                  paddingLeft: AI_PANEL_GUTTER,
                  flexShrink: 0,
                  borderBottom: '1px solid var(--ds-border)',
                  cursor: onHeaderPointerDown ? 'grab' : undefined,
                  touchAction: onHeaderPointerDown ? 'none' : undefined,
                  userSelect: onHeaderPointerDown ? 'none' : undefined,
                }
          }
        >
          {stackHeaderTools ? (
            <>
              <div
                data-testid="assistant-shell-header-row"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  height: HEADER_HEIGHT,
                  minHeight: HEADER_HEIGHT,
                  minWidth: 0,
                }}
              >
                {title != null && (
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                      minWidth: 0,
                      overflow: 'hidden',
                      flexShrink: 1,
                      fontWeight: 600,
                      fontSize: 13.5,
                      color: 'var(--ds-text-primary)',
                    }}
                  >
                    {title}
                  </div>
                )}
                {statusSlot != null && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>{statusSlot}</div>
                )}
                {hasTabs && tabsPlacement === 'inline' && (
                  <AssistantTabs
                    tabs={tabs!}
                    activeTab={activeTab}
                    onTabChange={onTabChange}
                    variant="inline"
                    pushRight={false}
                  />
                )}
                <button
                  type="button"
                  data-testid="assistant-shell-close"
                  onClick={onClose}
                  title={closeTitle}
                  aria-label={closeTitle}
                  style={{
                    marginLeft: 'auto',
                    flexShrink: 0,
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    width: 28,
                    height: 28,
                    padding: 0,
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--ds-text-tertiary)',
                    borderRadius: 'var(--ds-radius-control)',
                    cursor: 'pointer',
                  }}
                >
                  {closeIcon ?? <PanelSidebarToggleIcon panelSide="right" size={13} />}
                </button>
              </div>
              <div
                data-testid="assistant-shell-header-tools-row"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                  rowGap: 4,
                  columnGap: 2,
                  paddingTop: 4,
                  paddingBottom: 6,
                  borderTop: '1px solid var(--ds-border)',
                  minWidth: 0,
                }}
              >
                {extraHeaderTools}
                {headerActions}
              </div>
            </>
          ) : (
            <>
              {title != null && (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    minWidth: 0,
                    overflow: 'hidden',
                    flexShrink: 1,
                    fontWeight: 600,
                    fontSize: 13.5,
                    color: 'var(--ds-text-primary)',
                  }}
                >
                  {title}
                </div>
              )}
              {statusSlot != null && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>{statusSlot}</div>
              )}
              {hasTabs && tabsPlacement === 'inline' && (
                <AssistantTabs tabs={tabs!} activeTab={activeTab} onTabChange={onTabChange} variant="inline" />
              )}
              <div
                style={{
                  // tab 条并进头部时，让 tab 贴着操作区（title ... tabs | actions），
                  // 与全局面板"标题 flex:1 → tab → 操作"的原布局一致；没有 tab 时操作区自己靠右。
                  marginLeft: hasTabs && tabsPlacement === 'inline' ? 8 : 'auto',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 2,
                  flexShrink: 0,
                }}
              >
                {extraHeaderTools}
                {headerActions}
                <button
                  type="button"
                  data-testid="assistant-shell-close"
                  onClick={onClose}
                  title={closeTitle}
                  aria-label={closeTitle}
                  style={{
                    flexShrink: 0,
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    width: 28,
                    height: 28,
                    padding: 0,
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--ds-text-tertiary)',
                    borderRadius: 'var(--ds-radius-control)',
                    cursor: 'pointer',
                  }}
                >
                  {closeIcon ?? <PanelSidebarToggleIcon panelSide="right" size={13} />}
                </button>
              </div>
            </>
          )}
        </div>

        {hasTabs && tabsPlacement === 'below' && (
          <AssistantTabs tabs={tabs!} activeTab={activeTab} onTabChange={onTabChange} variant="below" />
        )}

        {toolsSlot != null && (
          <div data-testid="assistant-shell-tools" data-ai-region="tools" style={{ flexShrink: 0 }}>
            {toolsSlot}
          </div>
        )}

        <div
          data-testid="assistant-shell-body"
          data-ai-region="conversation"
          style={{
            flex: 1,
            minHeight: 0,
            display: 'flex',
            flexDirection: 'column',
            ...bodyStyle,
          }}
        >
          {children}
        </div>

        {composer != null && (
          <div
            data-testid="assistant-shell-composer"
            data-ai-region="composer"
            style={{
              flexShrink: 0,
              position: 'relative',
              // 上内边距为 0：内容区自己的下内边距（16px）已经给足了间距，
              // 这里再叠 8px 就是用户截图里「输入框上方那块空档」的来源（T-228 ①）。
              paddingTop: 4,
              paddingRight: AI_PANEL_GUTTER,
              paddingBottom: 4,
              paddingLeft: AI_PANEL_GUTTER,
              borderTop: '1px solid var(--ds-border)',
              background: 'var(--ds-bg-canvas)',
              ...composerStyle,
            }}
          >
            {composer}
          </div>
        )}

        {(composerHint != null || footerMeta != null) && (
          // T-228 ②：底栏只有一行 —— 左「输入提示」/ 右「上下文用量」。
          // 两段都吃掉 flex 剩余空间的下限（minWidth:0），窄面板优先截提示，绝不横向滚。
          <div
            data-testid="assistant-shell-footer-meta"
            data-density={density}
            style={{
              flexShrink: 0,
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              // 底部 10px 与头部内容到上边框的 10px 对称（T-228 ④）
              paddingTop: 0,
              paddingRight: AI_PANEL_GUTTER,
              paddingBottom: 6,
              paddingLeft: AI_PANEL_GUTTER,
              fontSize: 11,
              color: 'var(--ds-text-tertiary)',
              minWidth: 0,
            }}
          >
            {composerHint != null && (
              <span
                data-testid="assistant-shell-footer-hint"
                style={{
                  minWidth: 0,
                  flexShrink: 1,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {composerHint}
              </span>
            )}
            {footerMeta != null && (
              <div
                data-testid="assistant-shell-footer-usage"
                style={{
                  marginLeft: 'auto',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  minWidth: 0,
                  flexShrink: 0,
                }}
              >
                {footerMeta}
              </div>
            )}
          </div>
        )}
        </AiPanelWidthContext.Provider>
        </AiPanelDensityContext.Provider>
      </div>
      {open && onFrameResizeStart && (frameResizeDirs ?? ALL_FRAME_DIRS).map((dir) => {
        const h = FRAME_HANDLES[dir];
        return (
          <div
            key={dir}
            data-testid={`assistant-shell-frame-${dir}`}
            data-frame-dir={dir}
            title="拖拽放大缩小面板（双击恢复默认宽高）"
            onPointerDown={(e) => {
              if (e.button !== 0) return;
              e.preventDefault();
              e.stopPropagation();
              onFrameResizeStart(dir, e);
            }}
            onDoubleClick={(e) => { e.preventDefault(); e.stopPropagation(); onFrameResizeReset?.(); }}
            onMouseEnter={(e) => {
              e.currentTarget.style.background = 'var(--ds-accent-soft)';
              if (h.hoverShadow) e.currentTarget.style.boxShadow = h.hoverShadow;
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.background = 'transparent';
              e.currentTarget.style.boxShadow = 'none';
            }}
            style={{
              position: 'absolute',
              ...h.style,
              cursor: h.cursor,
              zIndex: DS_Z.panel,
              touchAction: 'none',
              userSelect: 'none',
              background: 'transparent',
              transition: 'background 0.15s ease',
            }}
          />
        );
      })}
    </aside>
  );
};

export default AssistantShell;
