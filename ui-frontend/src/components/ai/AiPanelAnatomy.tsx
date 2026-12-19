/**
 * AiPanelAnatomy —— 三处 AI 面板（全局 / 封面停靠 / 孵化）共用的「信息结构」，
 * 与 AssistantShell 的分工：
 *   - AssistantShell 给容器与四个槽（header / tools / body / composer）；
 *   - 本文件给槽里的**零件**：面板名、模型选择 + 状态点、工具区（主操作 + 更多）、
 *     输入区的附件 / 发送按钮。
 *
 * 为什么要有这一层（T-329 用户实测）：「三个 ai 面板中都出现布局不合理，功能按钮
 * 图标与实际功能不匹配，功能按钮无明显注释，按钮布局不合理，面板信息混乱，风格不统一」。
 * 根因不是单个面板写错，而是同一件事三处各写一遍：模型选择在全局面板躺在输入条右下、
 * 在孵化面板躺在对话区顶部；清空/新对话在全局面板是两颗行为相同却图标不同的裸图标。
 * 只要零件只有一份，位置与叫法就不会再分叉。
 *
 * 视觉纪律：颜色 / 边框 / 圆角 / 间距 / 字号一律走 var(--ds-*)（verify_style.py 会拦新增
 * 字面量）；控件高度不给死值 —— 由 padding + line-height 令牌撑出来，三处自然一样高。
 */
import React from 'react';
import { Tooltip } from 'antd';
import { AIModelControl } from './AIModelControl';
import { useAiPanelDensity, useAiPanelWidth } from './AssistantShell';
import ModelStatusIndicator from '@/components/ModelStatusIndicator';
import {
  AI_PANEL_MORE,
  AI_PANEL_MORE_HINT,
  AI_PANEL_MORE_HINT_ACTIVE,
  AI_PANEL_TITLE,
} from '@/design-system/copy/plainCopy';

/**
 * 面板分区的唯一顺序（T-329 规范第 ①–④ 条）。
 * 断言用的是它，不是人眼：四个 data-ai-region 节点在 DOM 里的先后必须等于这个数组。
 */
export const AI_PANEL_REGION_ORDER = ['header', 'tools', 'conversation', 'composer'] as const;
export type AiPanelRegion = (typeof AI_PANEL_REGION_ORDER)[number];

/** 打分区标记：壳与面板都只通过它写 data-ai-region，避免手打字符串写错 */
export const aiPanelRegionProps = (region: AiPanelRegion) => ({ 'data-ai-region': region });

/** 读回一个容器里出现过的分区顺序（测试与调试共用） */
export function readAiPanelRegionOrder(root: ParentNode): string[] {
  return [...root.querySelectorAll('[data-ai-region]')].map(
    (el) => el.getAttribute('data-ai-region') || '',
  );
}

/** 面板名：三处头部左侧同一句。「· 当前页面 / 当前阶段」是上下文，不是第二个名字。
 *  Aris 文字承接（2026-12-18）：全局面板传 name/status 后头部是
 *  「Aris · 梨白助手 ● 状态一行」——身份与真实状态同行，无角色/头像。
 *  窄面板只留身份+状态点，状态文字进 title。 */
export const AiPanelTitle: React.FC<{
  context?: string | null;
  /** 身份名（全局面板 = Aris）；不传沿用三处统一面板名 */
  name?: string;
  /** 状态一行（待机/思考中/等你拍板…+承接范围），只展示真实状态 */
  status?: string | null;
  /** 状态点色调：idle 待机 / busy 在干活 / waiting 等用户 / error 出错 */
  statusTone?: 'idle' | 'busy' | 'waiting' | 'error';
}> = ({ context, name, status, statusTone = 'idle' }) => {
  const density = useAiPanelDensity();
  const dotColor =
    statusTone === 'busy'
      ? 'var(--ds-info)'
      : statusTone === 'waiting'
        ? 'var(--ds-warning)'
        : statusTone === 'error'
          ? 'var(--ds-error)'
          : 'var(--ds-success)';
  return (
    <span
      data-testid="ai-panel-title"
      title={status || undefined}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 'var(--ds-space-1)',
        minWidth: 0,
        overflow: 'hidden',
        flexShrink: 1,
      }}
    >
      <span style={{ fontWeight: 600, fontSize: 'var(--ds-text-small)', whiteSpace: 'nowrap' }}>
        {name || AI_PANEL_TITLE}
      </span>
      {status != null && (
        <span
          data-testid="ai-panel-status"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            minWidth: 0,
            fontSize: 'var(--ds-text-caption)',
            fontWeight: 400,
            color: 'var(--ds-text-tertiary)',
            whiteSpace: 'nowrap',
          }}
        >
          <span
            aria-hidden="true"
            style={{ width: 7, height: 7, borderRadius: '50%', background: dotColor, flexShrink: 0 }}
          />
          {density !== 'narrow' && (
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{status}</span>
          )}
        </span>
      )}
      {context && density !== 'narrow' && (
        <span
          data-testid="ai-panel-title-context"
          style={{
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            fontSize: 'var(--ds-text-caption)',
            color: 'var(--ds-text-tertiary)',
          }}
        >
          · {context}
        </span>
      )}
    </span>
  );
};

/**
 * 模型选择 + 思考强度（T-343 合并成一个控件）。
 *
 * T-343 起位置约定变了：**全局面板把它放在输入框底行左侧**（附件按钮右边），
 * 顶栏不再有模型控件（用户原话：「把模型选择放在对话框中」）。孵化面板仍放在它的输入区，
 * 用的是同一个零件，因此两处不会分叉。
 *
 * `composer` 是给它用的形态：圆角胶囊贴着输入区，窄面板只显示当前强度（全名进 tooltip）。
 */
export const AiPanelModelBar: React.FC<{
  isDark: boolean;
  modelId?: string | null;
  onChange?: (modelId: string) => void;
  /** 状态点：默认显示（三处都显示，避免「同时有已连接与状态灯」） */
  showStatus?: boolean;
  /** 输入区形态（T-343）：跟附件/发送同一行，超窄面板（≤420px）压缩成只显示强度 */
  composer?: boolean;
}> = ({ isDark, modelId, onChange, showStatus = true, composer = false }) => {
  const panelWidth = useAiPanelWidth();
  const isUltraNarrow = panelWidth <= 420;
  return (
    <span
      data-testid="ai-panel-model-bar"
      data-ai-capability="model-effort"
      data-composer={composer ? '1' : undefined}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 'var(--ds-space-1)',
        minWidth: 0,
        // 超窄面板给模型胶囊一个上限：宁可截断模型名，也不许把同行挤出行外
        maxWidth: isUltraNarrow ? 150 : 260,
      }}
    >
      <AIModelControl
        isDark={isDark}
        modelId={modelId}
        onChange={onChange}
        capabilityFilter="chat"
        /** 仅超窄面板（≤420px）时模型名让位给强度，全名进 tooltip；常规侧栏宽度正常显示模型短名 */
        dense={composer && isUltraNarrow}
        style={{ minWidth: 0 }}
      />
      {showStatus && <ModelStatusIndicator modelId={modelId || ''} isDark={isDark} compact={true} />}
    </span>
  );
};

/** 工具区里的一颗按钮：有图标、有可见文案、有 tooltip（规范：裸图标一律不许） */
export interface AiPanelTool {
  key: string;
  /** 可见文案（≤4 字）。它同时是无障碍名的一部分，不许省 */
  label: string;
  /** 悬停说清「点一下会怎样」 */
  hint: string;
  icon?: React.ReactNode;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
}

/** 工具区按钮外观的唯一真源：复合节点（下拉、权限选择器）也用它，三处因此同一颗样 */
export const aiPanelToolButtonStyle = (
  active: boolean | undefined,
  disabled: boolean | undefined,
): React.CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  gap: 'var(--ds-space-1)',
  padding: 'var(--ds-space-1) var(--ds-space-2)',
  borderRadius: 'var(--ds-radius-pill)',
  border: '1px solid ' + (active ? 'var(--ds-accent)' : 'var(--ds-border)'),
  background: active ? 'var(--ds-accent-soft)' : 'transparent',
  color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
  fontSize: 'var(--ds-text-caption)',
  lineHeight: 'var(--ds-leading-tight)',
  cursor: disabled ? 'not-allowed' : 'pointer',
  opacity: disabled ? 0.5 : 1,
  whiteSpace: 'nowrap',
  flexShrink: 0,
});

const AiPanelToolButton: React.FC<{ tool: AiPanelTool }> = ({ tool }) => (
  <Tooltip title={tool.hint} placement="bottom">
    <button
      type="button"
      data-chip
      data-tooltip={tool.hint}
      aria-label={tool.label + '：' + tool.hint}
      aria-pressed={tool.active === undefined ? undefined : !!tool.active}
      disabled={tool.disabled}
      onClick={tool.onClick}
      style={aiPanelToolButtonStyle(tool.active, tool.disabled)}
    >
      {tool.icon}
      <span>{tool.label}</span>
    </button>
  </Tooltip>
);

/**
 * 工具区（规范 ②）：主操作最多 3 个且都带文案，其余收进「更多」。
 *
 * 「更多」是就地展开而不是浮层菜单，两个原因：320px 宽的面板里浮层会盖住会话区；
 * 展开后的按钮仍在同一个 role="toolbar" 里，测试与键盘 Tab 都能按 DOM 顺序走到。
 */
export const AiPanelToolGroup: React.FC<{
  /** 主操作（≤3）：超过 3 个是排版错误，测试会拦 */
  primary: AiPanelTool[];
  /** 次要操作：折叠在「更多」里 */
  more?: AiPanelTool[];
  /** 复合节点，排在最前（如「引用上下文」下拉、操作权限选择器） */
  leading?: React.ReactNode;
  /** 复合节点，排在「更多」之后（保持主次顺序） */
  trailing?: React.ReactNode;
  ariaLabel?: string;
  testId?: string;
}> = ({ primary, more, leading, trailing, ariaLabel = '面板工具', testId }) => {
  const [expanded, setExpanded] = React.useState(false);
  const moreTools = more ?? [];
  return (
    <div
      role="toolbar"
      aria-label={ariaLabel}
      data-testid={testId}
      data-total={primary.length + moreTools.length}
      style={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 'var(--ds-space-1)',
        padding: '6px var(--ai-panel-gutter, 12px)',
        borderBottom: '1px solid var(--ds-border)',
        flexShrink: 0,
      }}
    >
      {leading}
      {primary.map((tool) => (
        <AiPanelToolButton key={tool.key} tool={tool} />
      ))}
      {moreTools.length > 0 && (
        <Tooltip title={expanded ? AI_PANEL_MORE_HINT_ACTIVE : AI_PANEL_MORE_HINT} placement="bottom">
          <button
            type="button"
            data-testid="ai-panel-more"
            data-tooltip={expanded ? AI_PANEL_MORE_HINT_ACTIVE : AI_PANEL_MORE_HINT}
            aria-label={AI_PANEL_MORE}
            aria-expanded={expanded}
            onClick={() => setExpanded((v) => !v)}
            style={aiPanelToolButtonStyle(expanded, false)}
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              {expanded ? <polyline points="18 15 12 9 6 15" /> : <polyline points="6 9 12 15 18 9" />}
            </svg>
            <span>{AI_PANEL_MORE}</span>
          </button>
        </Tooltip>
      )}
      {expanded && moreTools.map((tool) => <AiPanelToolButton key={tool.key} tool={tool} />)}
      {trailing}
    </div>
  );
};

/**
 * 输入卡底行的**尺寸令牌**（T-402）：一组，四件零件共用。
 *
 * 为什么收成一组：T-343 起附件写死 28、发送写死 32、联网又自己写一遍 `height: 28`，
 * 图标三种边长（14 / 16 / 12）散在三个文件里 —— 改一个就错一个。
 * 这里只留一份数值真源，零件只能读它，不许自己写像素。
 *
 * 圆角与间距**不落数字**，仍走 var(--ds-*)（verify_style.py 的口径是「颜色 / 层号不许
 * 写字面量」，间距令牌同一口径）；控件直径与图标边长没有对应的 CSS 变量，
 * 因此在 JS 里给唯一一份。
 */
export const AI_COMPOSER_METRICS = {
  /** 行内小圆钮直径（附件 / 联网）：对齐本体 .add 的 28px 圆 */
  controlSize: 28,
  /** 主动作圆钮直径（发送 / 停止）：对齐本体 .primary 的 34px 圆 */
  actionSize: 34,
  /** 行内图标边长（附件 / 联网） */
  iconSize: 14,
  /**
   * 语音按钮距输入框边框的内缩（右 / 下同一值）。
   * 4px 时按钮 hover 圆底几乎贴着边框线、圆角处看着像压在框上（用户 2026-12-19
   * 截图）；6px 让圆底与边框之间留出可辨的缝，单行框高也容得下 28px 按钮。
   */
  voiceInset: 6,
  /** 主动作图标边长（发送 / 停止） */
  actionIconSize: 16,
  /** 圆角：胶囊（与全站圆钮同一令牌） */
  radius: 'var(--ds-radius-pill)',
  /** 底行两端之间的间距（左组 ↔ 右组；中间还有弹性空隙，故只用于最小间隙） */
  rowGap: 'var(--ds-space-2)',
  /**
   * 同一组内部的间距：本体 .tools / .trailing 宽面板 12px，≤560px 的紧凑档 8px
   * （InputBar.module.css:290-316）。我们的面板默认宽度就落在紧凑档，故统一取 8px。
   */
  itemGap: 'var(--ds-space-2)',
  /** 输入框与底行之间的间距 */
  rowPaddingTop: 'var(--ds-space-1)',
  /** 输入框字号（三处同一档） */
  inputFont: 'var(--ds-text-small)',
  /** 提示行字号（三处同一档） */
  hintFont: 'var(--ds-text-caption)',
} as const;

/** T-343 起的两个尺寸常量：值只从上面那一组派生，不许再写第二份数字 */
export const AI_PANEL_ICON_BUTTON_SIZE = AI_COMPOSER_METRICS.controlSize;
export const AI_PANEL_SEND_BUTTON_SIZE = AI_COMPOSER_METRICS.actionSize;

/**
 * 输入区的一行（规范 ④；T-402 按本体布局镜像，InputBar.tsx:439-518）。
 *
 * 本体底行：左边 ＋ 命令 / 权限 / 计划槽，右边 **右补充槽 → 模型选择槽（:476）→
 * 活动区 → 停止或发送（:481-516）**，也就是「模型在右下、紧贴发送」。
 * 我们的同一行因此是：
 *
 *   左：附件 → 联网（→ 面板私有节点 / 字数）
 *   ──────── 弹性空隙（data-composer-spacer，吃掉全部剩余宽度）────────
 *   右：模型 · 强度 → 发送（生成中变停止）
 *
 * T-343 当时把模型放左下，理由是「窄面板里贴附件更省地方」；T-402 用户拍板按本体对齐，
 * 取舍写在 docs/audit/t402-composer-parity.md。
 */
export const AiPanelComposerRow: React.FC<{
  left?: React.ReactNode;
  right?: React.ReactNode;
  testId?: string;
}> = ({ left, right, testId }) => (
  <div
    data-testid={testId}
    data-ai-capability="composer-row"
    data-composer-row="1"
    style={{
      display: 'flex',
      alignItems: 'center',
      // 正常宽度保持一行；极端窄宽度且右组本身放不下时，允许右组整组换行，避免按钮重叠。
      flexWrap: 'wrap',
      gap: AI_COMPOSER_METRICS.rowGap,
      paddingTop: AI_COMPOSER_METRICS.rowPaddingTop,
      flexShrink: 0,
      minWidth: 0,
    }}
  >
    {/* 左侧组：附件 + 联网 + 规则，紧凑排在一行 */}
    <div
      data-composer-left="1"
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: AI_COMPOSER_METRICS.itemGap,
        minWidth: 0,
        // 窄面板先让左侧辅助按钮区让位，保证模型选择与发送按钮不被挤出/裁掉。
        flex: '1 1 auto',
        overflow: 'hidden',
      }}
    >
      {left}
    </div>
    <div data-composer-spacer="1" aria-hidden="true" style={{ flex: '1 1 auto', minWidth: 0 }} />
    {/* 右组：模型选择 + 发送按钮，同一行右对齐，模型名过长时内部省略号裁切而不折成两行 */}
    <div
      data-composer-right="1"
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: AI_COMPOSER_METRICS.itemGap,
        minWidth: 0,
        flexShrink: 0,
        marginLeft: 'auto',
      }}
    >
      {right}
    </div>
  </div>
);

const attachIcon = (
  <svg
    data-icon="attach"
    width={AI_COMPOSER_METRICS.iconSize}
    height={AI_COMPOSER_METRICS.iconSize}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
  </svg>
);

/**
 * 附件按钮（T-343）：**紧凑图标按钮**，回形针 + 28×28 圆形 hover 底色。
 * 不再是大胶囊 + 文字 —— 输入区一行只有三件东西，文字会把它挤爆。
 * 无障碍名仍给全（aria-label「添加附件」），悬停 tooltip 同句。
 */
export const AiPanelAttachButton: React.FC<{
  /** 无障碍名 / tooltip（默认「添加附件」） */
  label: string;
  hint: string;
  onClick: () => void;
  disabled?: boolean;
  testId?: string;
}> = ({ label, hint, onClick, disabled, testId }) => (
  <Tooltip title={hint} placement="top">
    <button
      type="button"
      data-testid={testId}
      data-tooltip={hint}
      data-ai-capability="attach"
      data-icon-button="attach"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      onMouseEnter={(e) => {
        if (!disabled) e.currentTarget.style.backgroundColor = 'var(--ds-bg-canvas-secondary)';
      }}
      onMouseLeave={(e) => {
        e.currentTarget.style.backgroundColor = 'transparent';
      }}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        width: AI_COMPOSER_METRICS.controlSize,
        height: AI_COMPOSER_METRICS.controlSize,
        padding: 0,
        border: 0,
        borderRadius: AI_COMPOSER_METRICS.radius,
        background: 'transparent',
        color: 'var(--ds-text-secondary)',
        cursor: disabled ? 'not-allowed' : 'pointer',
        opacity: disabled ? 0.45 : 1,
        flexShrink: 0,
        transition: 'background-color 0.15s ease',
      }}
    >
      {attachIcon}
    </button>
  </Tooltip>
);

/**
 * 发送 / 停止（T-343；T-402 形态对齐本体 InputBar.tsx:497-516）：**圆形实心图标按钮**，
 * 直径取 AI_COMPOSER_METRICS.actionSize，图标 16×16 —— **空闲 = 向上箭头，生成中 = 圆角方块**，
 * 与本体同一套几何（方块是 viewBox 16 里的 rect x3 y3 10×10 rx3）。
 *
 * 本体在可打断时同时给「停止」与「主按钮」，主按钮本身也切成方块（:506-509）；
 * 我们只有一个通道，所以是同一颗按钮换形态：aria-label / tooltip / 图标三者一起变，
 * 断言看 data-streaming 与 data-icon（tests: t402.composerBottomRow）。
 * 两个状态的差异靠 底色（可用=强调色 / 禁用=灰）+ 图标 + tooltip 表达，不靠文字。
 */
export const AiPanelSendButton: React.FC<{
  /** 正在生成 = 显示「停止生成」 */
  streaming?: boolean;
  disabled?: boolean;
  onClick: () => void;
  /** 无障碍名（可用态） */
  sendLabel: string;
  /** 无障碍名（生成中） */
  stopLabel: string;
  /** 悬停提示（可用态） */
  sendHint: string;
  /** 悬停提示（生成中） */
  stopHint: string;
  testId?: string;
}> = ({ streaming = false, disabled, onClick, sendLabel, stopLabel, sendHint, stopHint, testId }) => {
  const label = streaming ? stopLabel : sendLabel;
  const hint = streaming ? stopHint : sendHint;
  const inactive = !!disabled && !streaming;
  return (
    <Tooltip title={hint} placement="top">
      <button
        type="button"
        data-testid={testId}
        data-tooltip={hint}
        data-ai-capability="send"
        data-icon-button="send"
        data-streaming={streaming ? '1' : '0'}
        data-action={streaming ? 'stop' : 'send'}
        aria-label={label}
        disabled={disabled}
        onClick={onClick}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: AI_COMPOSER_METRICS.actionSize,
          height: AI_COMPOSER_METRICS.actionSize,
          padding: 0,
          border: 0,
          borderRadius: AI_COMPOSER_METRICS.radius,
          // 可用 = 强调色实心；禁用 = 强调色软底（主色可辨但明确不可点，不再灰成背景）
          background: inactive ? 'var(--ds-accent-soft)' : 'var(--ds-accent)',
          color: inactive ? 'var(--ds-accent)' : 'var(--ds-text-on-brand)',
          opacity: inactive ? 0.55 : 1,
          cursor: disabled ? 'not-allowed' : 'pointer',
          flexShrink: 0,
          transition: 'background-color 0.15s ease, opacity 0.15s ease',
        }}
      >
        {streaming ? (
          <svg
            data-icon="stop"
            width={AI_COMPOSER_METRICS.actionIconSize}
            height={AI_COMPOSER_METRICS.actionIconSize}
            viewBox="0 0 16 16"
            fill="currentColor"
            aria-hidden="true"
          >
            <rect x="3" y="3" width="10" height="10" rx="3" />
          </svg>
        ) : (
          <svg
            data-icon="send"
            width={AI_COMPOSER_METRICS.actionIconSize}
            height={AI_COMPOSER_METRICS.actionIconSize}
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <line x1="8" y1="13" x2="8" y2="3.5" />
            <polyline points="4 7 8 3 12 7" />
          </svg>
        )}
      </button>
    </Tooltip>
  );
};
