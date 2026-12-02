/**
 * 记忆胶囊 —— 三处 AI 面板共用的「触发器 + 弹层」。
 *
 * 分工：
 * - MemoryCapsuleIcon：那颗「书签 + 星」的图标（唯一真源，头部目录与触发器共用）；
 * - MemoryCapsuleTrigger：头部那颗按钮（外观与三处面板头部工具一致）；
 * - MemoryCapsulePopover：锚定在触发按钮下方的弹层（T-348）；
 * - MemoryCapsuleDrawer：弹层的薄封装，供没接入记忆库的面板复用（空态如实说明）。
 *
 * T-348 定下的三条：
 * 1. 图标语义：书/文档在本软件里已经表示「作品 / 文档」，用它指记忆会被读成打开作品；
 *    改成「书签 + 星」（bookmark + sparkle）—— 收藏起来的要点。
 * 2. 定位：不再用裸 position:absolute 挂在 header 里（那种写法会被消息滚动容器裁掉、
 *    还会压住正文并偏出可视区）。现在 portal 到 body + fixed 定位，几何由
 *    computeMemoryPopoverRect 纯函数算：右对齐按钮、越界自动左移、高度不足内部滚动。
 * 3. 行为：点外部关闭、Esc 关闭、高度超视口时面板内部滚动，宽度默认 320。
 *
 * 记忆数据从哪来由调用方决定：全局面板传真实的跨会话记忆；没有接入记忆库的面板
 * 传空内容 —— 弹层会显示「没有记忆」而不是伪造条目。
 */
import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';
import { useAiPanelWidth } from './AssistantShell';
import {
  MEMORY_CAPSULE,
  MEMORY_CAPSULE_CLOSE,
  MEMORY_CAPSULE_EMPTY,
} from '@/design-system/copy/plainCopy';

/* ==================== 1. 图标（唯一真源） ==================== */

/**
 * 记忆 = 书签 + 星。24 网格、描边 2 —— 与目录里其它图标同一套几何，
 * 视觉权重才不会跳出来（同尺寸 / 同描边 / 同 currentColor）。
 */
export const MemoryCapsuleIcon: React.FC<{ size?: number }> = ({ size = 15 }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    data-memory-icon="bookmark-star"
  >
    {/* 书签：收藏起来的要点 */}
    <path d="M17 3H7a2 2 0 0 0-2 2v16l7-4 7 4V5a2 2 0 0 0-2-2z" />
    {/* 四角星：它被记住的「要点」 */}
    <path d="M12 7.4l.95 2.25 2.25.95-2.25.95L12 13.8l-.95-2.25-2.25-.95 2.25-.95z" />
  </svg>
);

/* ==================== 2. 触发器 ==================== */

export interface MemoryCapsuleTriggerProps {
  onClick: () => void;
  /** 弹层是否已打开（按钮高亮） */
  active?: boolean;
  disabled?: boolean;
  title?: string;
  ariaLabel?: string;
  testId?: string;
}

/** 头部工具按钮的统一外观：默认 30px 方钮、极窄面板（<400px）紧凑 26px，令牌配色、悬停用 bg-surface-hover */
export const AssistantHeaderIconButton: React.FC<{
  onClick?: () => void;
  title?: string;
  ariaLabel?: string;
  disabled?: boolean;
  active?: boolean;
  testId?: string;
  /** T-363：共享能力的 DOM 标记（由共享件写，面板不许手写） */
  capability?: string;
  children: React.ReactNode;
}> = ({ onClick, title, ariaLabel, disabled = false, active = false, testId, capability, children }) => {
  const panelWidth = useAiPanelWidth();
  const size = panelWidth < 400 ? 26 : 30;
  return (
  <button
    type="button"
    data-testid={testId}
    data-ai-capability={capability}
    onClick={onClick}
    title={title}
    aria-label={ariaLabel ?? title}
    aria-haspopup="dialog"
    aria-expanded={active}
    disabled={disabled}
    style={{
      width: size,
      height: size,
      padding: 0,
      border: 'none',
      background: active ? 'var(--ds-accent-soft)' : 'transparent',
      color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
      borderRadius: 'var(--ds-radius-control)',
      cursor: disabled ? 'not-allowed' : 'pointer',
      opacity: disabled ? 0.45 : 1,
      display: 'inline-flex',
      alignItems: 'center',
      justifyContent: 'center',
      flexShrink: 0,
      transition: 'background 0.15s ease, color 0.15s ease',
    }}
    onMouseEnter={(e) => {
      if (disabled || active) return;
      e.currentTarget.style.background = 'var(--ds-bg-surface-hover)';
      e.currentTarget.style.color = 'var(--ds-text-primary)';
    }}
    onMouseLeave={(e) => {
      if (disabled || active) return;
      e.currentTarget.style.background = 'transparent';
      e.currentTarget.style.color = 'var(--ds-text-secondary)';
    }}
  >
    {children}
  </button>
  );
};

export const MemoryCapsuleTrigger: React.FC<MemoryCapsuleTriggerProps> = ({
  onClick,
  active = false,
  disabled = false,
  title = MEMORY_CAPSULE,
  ariaLabel,
  testId = 'memory-capsule-trigger',
}) => (
  <AssistantHeaderIconButton
    onClick={onClick}
    title={title}
    ariaLabel={ariaLabel ?? title}
    disabled={disabled}
    active={active}
    testId={testId}
    capability="memory"
  >
    <MemoryCapsuleIcon />
  </AssistantHeaderIconButton>
);

/* ==================== 3. 弹层几何（纯函数，可单独断言） ==================== */

/** 弹层与视口边缘的最小留白 */
export const MEMORY_POPOVER_VIEWPORT_PAD = 8;
/** 弹层与按钮之间的缝 */
export const MEMORY_POPOVER_GAP = 6;
/** 默认宽度（用户要求可保留 320） */
export const MEMORY_POPOVER_WIDTH = 320;

export interface AnchorRectLike {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface ViewportLike {
  width: number;
  height: number;
}

export interface MemoryPopoverRect {
  top: number;
  left: number;
  width: number;
  maxHeight: number;
  /** 是否因为贴右边而被左推（测试与自检用） */
  shifted: boolean;
}

/**
 * 算弹层落在哪。
 *
 * - 横向：默认与按钮**右对齐**（面板长在按钮左边，绝不盖住按钮本身）；
 *   若右对齐会越出视口右沿，就整体左移，最左不超过 8px 留白。
 * - 纵向：贴按钮下沿 + 6px；高度上限取「视口底」与「输入框顶」（avoidTop）中更近的一个，
 *   再减 8px 留白 —— 于是长列表在面板**内部**滚动，既不撑破窗口也不压输入框。
 */
export function computeMemoryPopoverRect(
  anchor: AnchorRectLike | null,
  viewport: ViewportLike,
  options: { width?: number; avoidTop?: number } = {},
): MemoryPopoverRect {
  const width = options.width ?? MEMORY_POPOVER_WIDTH;
  const vw = Math.max(0, viewport.width || 0);
  const vh = Math.max(0, viewport.height || 0);

  /* 没有按钮可依（面板还没挂好 / 独立渲染）⇒ 贴视口右上角，仍然是弹层而不是抽屉 */
  if (!anchor) {
    const left = Math.max(MEMORY_POPOVER_VIEWPORT_PAD, vw - width - MEMORY_POPOVER_VIEWPORT_PAD);
    return {
      top: 56,
      left,
      width,
      maxHeight: Math.max(160, vh - 56 - MEMORY_POPOVER_VIEWPORT_PAD),
      shifted: false,
    };
  }

  const rightAligned = Math.round(anchor.right - width);
  const maxLeft = vw - MEMORY_POPOVER_VIEWPORT_PAD - width;
  const left = Math.max(MEMORY_POPOVER_VIEWPORT_PAD, Math.min(rightAligned, maxLeft));

  const top = Math.round(anchor.bottom + MEMORY_POPOVER_GAP);
  const bottomLimit =
    options.avoidTop != null
      ? Math.min(vh - MEMORY_POPOVER_VIEWPORT_PAD, options.avoidTop - MEMORY_POPOVER_VIEWPORT_PAD)
      : vh - MEMORY_POPOVER_VIEWPORT_PAD;
  const available = bottomLimit - top;
  /* 极端窄/矮窗口下至少留 160px，其余情况严格不越界 */
  const maxHeight = Math.max(160, Math.min(available, vh - top - MEMORY_POPOVER_VIEWPORT_PAD));

  return { top, left, width, maxHeight, shifted: left !== rightAligned };
}

/* ==================== 4. 弹层 ==================== */

export interface MemoryCapsulePopoverProps {
  open: boolean;
  onClose: () => void;
  /** 锚点：头部那颗触发按钮 */
  anchor?: HTMLElement | null;
  title?: string;
  width?: number;
  /**
   * 输入区选择器：面板高度不超过它 —— 弹出再长也压不到输入框。
   * 传空字符串则只按视口算。
   */
  avoidSelector?: string;
  /** 内容自己管滚动（面板里已有 scroll 容器）时传 false */
  bodyScroll?: boolean;
  children?: React.ReactNode;
  testId?: string;
}

/** 默认让位对象：AI 面板的输入区（AssistantShell 打的标记） */
export const MEMORY_AVOID_SELECTOR = '[data-ai-region="composer"]';

export const MemoryCapsulePopover: React.FC<MemoryCapsulePopoverProps> = ({
  open,
  onClose,
  anchor = null,
  title = MEMORY_CAPSULE,
  width = MEMORY_POPOVER_WIDTH,
  avoidSelector = MEMORY_AVOID_SELECTOR,
  bodyScroll = true,
  children,
  testId = 'memory-capsule-panel',
}) => {
  const [rect, setRect] = React.useState<MemoryPopoverRect>(() =>
    computeMemoryPopoverRect(null, { width: 0, height: 0 }, { width }),
  );
  const surfaceRef = React.useRef<HTMLDivElement | null>(null);

  const measure = React.useCallback(() => {
    const viewport = {
      width: typeof window === 'undefined' ? 0 : window.innerWidth,
      height: typeof window === 'undefined' ? 0 : window.innerHeight,
    };
    let avoidTop: number | undefined;
    if (avoidSelector && typeof document !== 'undefined') {
      const avoid = document.querySelector(avoidSelector) as HTMLElement | null;
      if (avoid) {
        const r = avoid.getBoundingClientRect();
        if (r && r.height > 0) avoidTop = r.top;
      }
    }
    const box = anchor ? anchor.getBoundingClientRect() : null;
    setRect(
      computeMemoryPopoverRect(
        box ? { left: box.left, right: box.right, top: box.top, bottom: box.bottom } : null,
        viewport,
        { width, avoidTop },
      ),
    );
  }, [anchor, avoidSelector, width]);

  /* 打开时先算一次；窗口变化 / 页面滚动时重算，面板始终贴着按钮 */
  React.useLayoutEffect(() => {
    if (!open) return undefined;
    measure();
    if (typeof window === 'undefined') return undefined;
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [open, measure]);

  /* Esc 关闭 + 点外部关闭（点在按钮上交给按钮自己 toggle，免得关了又开） */
  React.useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    const onPointerDown = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (surfaceRef.current && surfaceRef.current.contains(target)) return;
      if (anchor && anchor.contains(target)) return;
      onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    document.addEventListener('mousedown', onPointerDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      document.removeEventListener('mousedown', onPointerDown);
    };
  }, [open, onClose, anchor]);

  if (!open || typeof document === 'undefined') return null;

  const surface = (
    <div
      ref={surfaceRef}
      data-testid={testId}
      data-anchored="true"
      role="dialog"
      aria-label={title}
      style={{
        position: 'fixed',
        top: rect.top,
        left: rect.left,
        width: rect.width,
        maxHeight: rect.maxHeight,
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        background: 'var(--ds-bg-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 'var(--ds-radius-panel, 10px)',
        boxShadow: 'var(--ds-shadow-floating)',
        zIndex: DS_Z.panel,
      }}
    >
      <div
        style={{
          flexShrink: 0,
          padding: '10px 12px',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <span style={{ fontSize: 13.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{title}</span>
        <button
          type="button"
          onClick={onClose}
          aria-label={MEMORY_CAPSULE_CLOSE}
          title={MEMORY_CAPSULE_CLOSE}
          style={{
            background: 'none',
            border: 'none',
            cursor: 'pointer',
            fontSize: 14,
            lineHeight: 1,
            padding: 4,
            color: 'var(--ds-text-tertiary)',
            borderRadius: 'var(--ds-radius-control)',
          }}
        >
          ✕
        </button>
      </div>
      <div
        data-testid={`${testId}-body`}
        style={{
          flex: 1,
          minHeight: 0,
          display: 'flex',
          flexDirection: 'column',
          overflowY: bodyScroll ? 'auto' : 'hidden',
          overflowX: 'hidden',
          padding: bodyScroll ? '10px 14px' : 0,
        }}
      >
        {children}
      </div>
    </div>
  );

  return createPortal(surface, document.body);
};

/* ==================== 5. 抽屉薄封装（旧 API 保留） ==================== */

export interface MemoryCapsuleDrawerProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  /** 记忆条目数：为空内容时用于判定空态 */
  count?: number;
  /** 空态主文案（默认「没有记忆」） */
  emptyText?: string;
  /** 空态补充说明：讲清这个面板为什么没有记忆，别让用户以为坏了 */
  hint?: string;
  width?: number;
  children?: React.ReactNode;
  testId?: string;
}

/** 找页面里那颗记忆按钮（面板没有把 ref 传进来时的兜底锚点） */
function findTriggerElement(): HTMLElement | null {
  if (typeof document === 'undefined') return null;
  return document.querySelector('[data-testid="memory-capsule-trigger"]') as HTMLElement | null;
}

export const MemoryCapsuleDrawer: React.FC<MemoryCapsuleDrawerProps> = ({
  open,
  onClose,
  title = MEMORY_CAPSULE,
  count = 0,
  emptyText = MEMORY_CAPSULE_EMPTY,
  hint,
  width = MEMORY_POPOVER_WIDTH,
  children,
  testId = 'memory-capsule-drawer',
}) => {
  const [anchor, setAnchor] = React.useState<HTMLElement | null>(null);
  React.useEffect(() => {
    if (!open) return;
    setAnchor(findTriggerElement());
  }, [open]);

  const hasContent = children != null && count > 0;
  return (
    <MemoryCapsulePopover open={open} onClose={onClose} title={title} width={width} anchor={anchor} testId={testId}>
      {hasContent ? (
        children
      ) : (
        <div data-testid="memory-capsule-empty" style={{ padding: '10px 2px' }}>
          <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-secondary)', marginBottom: 6 }}>
            {emptyText}
          </div>
          {hint && (
            <div style={{ fontSize: 11.5, lineHeight: 1.6, color: 'var(--ds-text-tertiary)' }}>{hint}</div>
          )}
        </div>
      )}
    </MemoryCapsulePopover>
  );
};

export default MemoryCapsuleTrigger;
