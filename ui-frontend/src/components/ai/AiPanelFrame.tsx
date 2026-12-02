/**
 * AiPanelFrame —— 三处 AI 面板（全局 / 孵化 / 创作）**唯一**的四段骨架。
 *
 * 用户原话（T-363）：「我说的是这三个 ai 的面板布局」「孵化ai、创作ai，总是和全局ai不一样」。
 * 之前的问题是：分区顺序虽然有壳兜着（AssistantShell 给四个槽），但每个面板各自给
 * bodyStyle / composerStyle 覆盖间距 —— 孵化写 「0 12px 14px」、全局交给 CSS、创作什么都不给，
 * 于是三处的左右内边距、分区间距、输入卡圆角三套值，肉眼一看就「不是同一个面板」。
 *
 * 本文件把间距与分区顺序**收成一份**：
 *   ① header       — 面板名 + 对话/轨迹 + 工具图标组（壳负责）
 *   ② tools        — 主操作 ≤3 + 「更多」（面板给内容，位置由壳固定）
 *   ③ conversation — 消息流（含步骤卡，位置由面板内容决定，分区框由壳固定）
 *   ④ composer     — 输入卡（ComposerBar：附件 · 模型+强度 · 发送）
 *
 * 三条硬约束（改之前先读）：
 *   1. **间距只能从这里出去**。面板不许再传 bodyStyle / composerStyle —— 本项目类型层面
 *      已经把它们 Omit 掉了，传了也编译不过，这是故意的。
 *   2. **分区顺序由壳的 DOM 决定**，面板不许自己写 data-ai-region（写了就出现两套顺序）。
 *   3. 业务差异只允许出现在 ② 的内容与 ③ 的消息里；一旦某面板想挪动 ④ 的位置，
 *      正确做法是给本文件加能力，不是在自己那边写一套 style。
 *
 * ===== 用法（三个面板各一行不同，其余全部相同）=====
 *
 * 槽位名与顺序（DOM 顺序就是它，不要重新排列）：
 *   header → tools → conversation → composer
 *   ④ 之后还有一条 footer-meta（提示 / 上下文用量），它不属于四个分区，只是底栏。
 *
 * 【A 全局 / 孵化：输入区内容自己给】
 *   <AiPanelFrame
 *     width={w} onClose={...} title={<AiPanelTitle context={...} />}
 *     headerActions={<AssistantHeaderTools ... />}
 *     toolsSlot={<AiPanelToolGroup primary={...} more={...} />}   // ② 只放内容
 *     composer={<ComposerBar ... />}                              // ④ 只放内容
 *     footerMeta={<ContextMeter ... />}
 *   >
 *     {消息流}
 *   </AiPanelFrame>
 *
 * 【B 创作：输入区深埋在子组件里，用 portal 落进 ④】
 *   // 外层（ChapterEditor）——不给 composer，本文件自动开宿主
 *   <AiPanelFrame ... toolsSlot={<AiPanelToolGroup .../>}>{<AIChatPanel .../>}</AiPanelFrame>
 *   // 内层（AIChatPanel）——把输入区节点 portal 进 ④ 区
 *   const slot = useAiPanelComposerSlot();
 *   return slot ? (slot.host ? createPortal(composerNode, slot.host) : null) : composerNode;
 *   注意：slot 存在但 host 还没挂上时（第一帧）必须返回 null 而不是原地渲染，
 *   否则同一块输入区会先出现在 ③ 里、再跳到 ④ 里（闪一下）。
 *
 * 间距令牌（唯一真源；面板不许再传 bodyStyle / composerStyle，本文件已 Omit 掉）：
 *   gutter            16px（--ai-panel-gutter）  四个分区的左右内边距，三处同一份
 *   headerHeight      48px                        头部固定高度（原三处都是 48）
 *   bodyPadding       8 16 0                      ③ 会话区
 *   regionGap         8px（--ds-space-2）         ②③ 之间与消息之间的行距
 *   composerPadding   0 16 8                      ④ 输入区
 *   footerPadding     0 16 12                     底栏（提示 / 用量）
 *   composerCardRadius 12px（--ds-radius-card）   输入卡圆角（全局面板原写死 14px）
 *   composerCardPadding 8px                       输入卡内边距
 *   composerRowGap     4px（--ds-space-1）        输入框与「附件·模型·发送」那一行之间
 *   iconButtonSize    28px                        附件按钮直径
 *   sendButtonSize    32px                        发送按钮直径
 */
import React from 'react';
import { AssistantShell, AI_PANEL_HEADER_HEIGHT, type AssistantShellProps } from './AssistantShell';

/**
 * 三个面板共用的布局数值 —— **唯一真源**。
 *
 * 全部走设计令牌（verify_style.py 会拦新增颜色/层级字面量）；数值型字段（headerHeight /
 * iconButtonSize / sendButtonSize）是纯尺寸，供测试读数与窄屏降级判断，不参与渲染取值。
 */
export const AI_PANEL_LAYOUT = {
  /** 左右内边距：四个分区同一份（design-system/tokens/spacing.css 的 --ai-panel-gutter） */
  gutter: 'var(--ai-panel-gutter, 12px)',
  /** 头部高度 */
  headerHeight: AI_PANEL_HEADER_HEIGHT,
  /** ③ 会话区：上留 6px 与头部/工具区拉开，左右与头部对齐 */
  bodyPadding: '6px var(--ai-panel-gutter, 12px) 0',
  /** ② 与 ③ 之间的行间（消息之间的 gap 也用它） */
  regionGap: 'var(--ds-space-2)',
  /** ④ 输入区：下留 6px，左右与头部对齐 */
  composerPadding: '4px var(--ai-panel-gutter, 12px) 6px',
  /** 底栏（提示 / 用量）与输入区同一行内边距 */
  footerPadding: '0 var(--ai-panel-gutter, 12px) 6px',
  /** 输入卡圆角（三处同一颗令牌；全局原来写死 14px，孵化/创作没有卡片） */
  composerCardRadius: 'var(--ds-radius-card)',
  /** 输入卡内边距 */
  composerCardPadding: 'var(--ds-space-2)',
  /** 输入卡里「输入框」与「底部一行」的间距 */
  composerRowGap: 'var(--ds-space-1)',
  /** 附件图标按钮直径 */
  iconButtonSize: 28,
  /** 发送按钮直径 */
  sendButtonSize: 32,
} as const;

/**
 * 参数化测试读的那组值：把「该相等的值」列成一张表，
 * 三处面板各读一遍，任何一处被改就会立刻红。
 */
export const AI_PANEL_LAYOUT_KEYS = [
  'gutter',
  'bodyPadding',
  'regionGap',
  'composerPadding',
  'composerCardRadius',
  'composerCardPadding',
  'composerRowGap',
  'iconButtonSize',
  'sendButtonSize',
] as const;

/** ④ 区的宿主节点：面板内组件拿到它，把输入区 portal 进来 */
export interface AiPanelComposerSlot {
  host: HTMLElement | null;
  setHost: (el: HTMLElement | null) => void;
}

const ComposerSlotContext = React.createContext<AiPanelComposerSlot | null>(null);

/** 在面板内部读 ④ 区的宿主。返回 null = 本面板把 composer 直接交给壳（全局 / 孵化）。 */
export function useAiPanelComposerSlot(): AiPanelComposerSlot | null {
  return React.useContext(ComposerSlotContext);
}

export interface AiPanelFrameProps
  extends Omit<AssistantShellProps, 'bodyStyle' | 'composerStyle'> {
  /** ② 区内容（主操作 + 更多）。不传 = 本面板没有工具区，② 区不占位 */
  toolsSlot?: React.ReactNode;
}

export const AiPanelFrame: React.FC<AiPanelFrameProps> = ({
  toolsSlot,
  composer,
  children,
  ...rest
}) => {
  const [host, setHost] = React.useState<HTMLElement | null>(null);
  /* 只有「面板自己不给 composer」时才对外开槽：否则槽里的组件会 portal 到一个永远不存在的宿主，
     内容会静默消失（比渲染错位置更难查）。 */
  const slot = React.useMemo<AiPanelComposerSlot | null>(
    () => (composer != null ? null : { host, setHost }),
    [composer, host],
  );

  /* composer 由调用方直接给（全局 / 孵化）时不需要宿主；
     否则开一个宿主，等面板内的输入区 portal 进来。 */
  const composerNode =
    composer ??
    React.createElement('div', {
      ref: setHost,
      'data-ai-composer-host': '1',
      style: { display: 'contents' } as React.CSSProperties,
    });

  return (
    <AssistantShell
      {...rest}
      toolsSlot={toolsSlot}
      composer={composerNode}
      /* 间距只从这里出去：面板不许再各写一套 padding（T-363） */
      bodyStyle={{ padding: AI_PANEL_LAYOUT.bodyPadding, gap: AI_PANEL_LAYOUT.regionGap }}
      composerStyle={{ padding: AI_PANEL_LAYOUT.composerPadding }}
    >
      <ComposerSlotContext.Provider value={slot}>{children}</ComposerSlotContext.Provider>
    </AssistantShell>
  );
};

export default AiPanelFrame;
