import React, { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { App } from 'antd';
import client from '../../api/client';
import { DS_Z } from '../../design-system/tokens/layers';
import {
  AI_WRITE_CARD_ALLOWED,
  AI_WRITE_CARD_DENIED,
  AI_WRITE_CARD_GONE,
  AI_WRITE_CARD_PENDING_COLLAPSE,
  AI_WRITE_CARD_TOOL_ALLOWED,
  aiWritePendingMore,
  aiWritePendingWait,
} from '../../design-system/copy/plainCopy';
import { AIWriteApprovalCard, type AIWriteTicket } from './AIWriteApprovalCard';
import { AIUndoChanges, type AIUndoItem } from './AIUndoChanges';

/**
 * 确认卡片宿主（T-332 起，T-347 改版）。
 *
 * 内核是 headless 的：它不能弹窗，只能把「AI 想改什么」变成一张工单交回来。
 * 这个宿主从 /api/agent/write-permission/pending 拉工单（T-393 起是「事件唤醒 + 退避拉」，见下），拿到就渲染卡片，
 * 用户点允许 / 拒绝 / 以后都允许该工具 ⇒ 调对应端点 ⇒ 内核重试那一步时就会执行。
 *
 * T-347 的位置约束（用户指出卡片盖住了输入框）：卡片不再悬浮在右下角，而是
 * **贴在输入区正上方、走布局流** —— 插在 [data-ai-region="composer"] 的前一个兄弟位置，
 * 卡片撑高后对话区自然上移，既不压输入框，也不盖住最新一条消息。
 * 只有连输入区都还没有（面板没开）时才退回右下悬浮。
 *
 * T-393：首卡即时（本体是「同流推来的待审事件」，见 docs/audit/ai-panel-parity.md:344）。
 * 后端**没有**任何「有待审批工单」的推送通道（§ 核对过：ai_write_permission.py 不发事件、
 * /agent/write-permission/pending 只能拉），所以这里用**两条腿**走：
 *   ① 事件唤醒：聊天 SSE 每有工具动静（tool_result / 工具进度）与用户每次发消息时，
 *      面板调 nudgeApprovalPull() 推一次窗口事件，宿主立刻按退避节奏拉：
 *      PULL_BACKOFF_MS（500 / 1000 / 2000 / 4000）——第一拉在 **500ms**，不是「等 4 秒」；
 *   ② 稳态兜底：退避走完（或没有唤醒信号的面板）退到 POLL_MS 一轮，不再当唯一途径。
 * 拉取失败只记日志（静默重试），不弹任何错误提示 —— 这是后台探测，不该打断写作。
 */
const POLL_MS = 4000;
/** 唤醒后的退避序列（毫秒，相对上一次拉取的延迟）。首卡必须 < 1000ms ⇒ 第一档 500。 */
export const PULL_BACKOFF_MS: readonly number[] = [500, 1000, 2000, 4000];
/** 唤醒事件名：面板发消息 / 工具一有动静就推它，宿主据此立刻拉一次 */
export const APPROVAL_NUDGE_EVENT = 'ai-write-approval-nudge';

/* A1：待审批工单计数（模块级真值）——面板态宿主与收起态通知宿主谁在拉工单谁上报，
   悬浮球据此亮 waiting，不再只认提问卡。计数不清零于卸载：两态切换瞬间不丢信号，
   下一宿主拉到新结果会覆盖。 */
let pendingApprovalCount = 0;
const pendingApprovalListeners = new Set<() => void>();
export function setPendingApprovalCount(count: number): void {
  const next = Math.max(0, Math.floor(count) || 0);
  if (next === pendingApprovalCount) return;
  pendingApprovalCount = next;
  pendingApprovalListeners.forEach((fn) => fn());
}
export function getPendingApprovalCount(): number {
  return pendingApprovalCount;
}
export function usePendingApprovalCount(): number {
  return useSyncExternalStore(
    (fn) => {
      pendingApprovalListeners.add(fn);
      return () => pendingApprovalListeners.delete(fn);
    },
    getPendingApprovalCount,
    getPendingApprovalCount,
  );
}
/** 测试用：打回冷启动 */
export function __resetPendingApprovalCountForTest(): void {
  setPendingApprovalCount(0);
}

/** 通知宿主「现在很可能有工单了」。没有 window（SSR/测试）时安静退出。 */
export function nudgeApprovalPull(): void {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return;
  window.dispatchEvent(new CustomEvent(APPROVAL_NUDGE_EVENT));
}

/** 拒绝/允许之后把焦点还给输入框（T-393 ⑥：别让用户的下一句话打在空中） */
export function focusComposerInput(): boolean {
  if (typeof document === 'undefined') return false;
  const region = findVisibleComposer();
  if (!region) return false;
  const editable = region.querySelector(
    'textarea, input, [contenteditable="true"]',
  ) as HTMLElement | null;
  const target = editable || region;
  if (typeof target.focus !== 'function') return false;
  target.focus();
  return true;
}

/**
 * 一屏只铺 1 张（当前这张）：其余收进「还有 N 条待确认」。
 *
 * C-5 / T-406：入口点开是**可展开列表**（每条：工具名 / 目标路径 / 等待时长），
 * 点某一条 ⇒ 它变当前卡，列表随之收起 —— 不再把多余的卡一股脑堆上去把输入区顶飞。
 */
export const MAX_VISIBLE_CARDS = 1;

/**
 * 这张工单已经等了多久（秒）。后端 `created_at` 是服务端时钟（秒，float）。
 *
 * 取不到 / 明显不可信（<=0、负数、超过 7 天 ⇒ 时钟不一致或占位值）一律返回 null：
 * 列表里就不显示「等待时长」这一项，绝不编一个数字充数。
 */
export function waitingSeconds(ticket: AIWriteTicket, nowMs: number = Date.now()): number | null {
  const created = Number(ticket.created_at);
  if (!Number.isFinite(created) || created <= 0) return null;
  const seconds = nowMs / 1000 - created;
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  if (seconds > 7 * 24 * 3600) return null;
  return seconds;
}

/** 输入区容器（AssistantShell 打的标记；卡片插在它前面） */
export const COMPOSER_SELECTOR = '[data-ai-region="composer"]';
/** 列表里工具名用等宽字（与卡片里的工具名同一套观感） */
const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

/** 面板壳标记（AssistantShell 打的；收起时 data-open="false" 且整块推到视口外） */
export const SHELL_SELECTOR = '[data-ai-assistant-shell]';

/**
 * 找**真正看得见**的输入区（批2 D-13：工单卡 portal 锚点与 ApprovalHost
 * placement 共用同一判据，不再选 DOM 第一个 composer 插进隐藏面板）。
 * 判据：①祖先壳没收起；②量得到尺寸时必须落在视口里。
 * 量不到尺寸（jsdom/首帧）只认①。
 */
export function findVisibleComposer(
  doc: Document | null = typeof document === 'undefined' ? null : document,
): HTMLElement | null {
  if (!doc || typeof doc.querySelectorAll !== 'function') return null;
  const nodes = Array.from(doc.querySelectorAll(COMPOSER_SELECTOR)) as HTMLElement[];
  for (const el of nodes) {
    const shell = typeof el.closest === 'function' ? el.closest(SHELL_SELECTOR) : null;
    if (shell && shell.getAttribute('data-open') === 'false') continue;
    const rect = typeof el.getBoundingClientRect === 'function' ? el.getBoundingClientRect() : null;
    if (rect && (rect.width > 0 || rect.height > 0)) {
      const vw = typeof window === 'undefined' ? 0 : window.innerWidth;
      const vh = typeof window === 'undefined' ? 0 : window.innerHeight;
      if (vw > 0 && (rect.right <= 0 || rect.left >= vw)) continue;
      if (vh > 0 && rect.bottom <= 0) continue;
    }
    return el;
  }
  return null;
}

/**
 * 找可见输入区容器。面板开合只改 data-open/style（无 React 事件），
 * observer 必须听 attributes 重选锚点，否则卡片留在已收起的面板里。
 */
export function useComposerAnchor(): HTMLElement | null {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  useEffect(() => {
    const pick = () => findVisibleComposer();
    setAnchor(pick());
    if (typeof MutationObserver === 'undefined') return undefined;
    const observer = new MutationObserver(() => {
      setAnchor((prev) => {
        const next = pick();
        return prev === next ? prev : next;
      });
    });
    observer.observe(document.body, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: ['data-open', 'class', 'style', 'hidden'],
    });
    window.addEventListener('resize', () => setAnchor(pick()));
    return () => observer.disconnect();
  }, []);
  return anchor;
}

export interface AIWriteApprovalStackProps {
  tickets: AIWriteTicket[];
  /** AI 最近改动（可撤回记录，40簇线A）：与工单同区，单一入口 */
  undoItems?: AIUndoItem[];
  undoKeepRecent?: number;
  onUndoRefresh?: () => void;
  busy?: boolean;
  onAllow: (ticketId: string) => void;
  onDeny: (ticketId: string, reason?: string) => void;
  onAllowTool: (ticketId: string, tool: string) => void;
}

/**
 * 卡片栈：最多铺 MAX_VISIBLE_CARDS 张，其余收进「还有 N 条」。
 * 有输入区 ⇒ portal 到输入区前一个兄弟位置（走布局流）；没有 ⇒ 右下悬浮。
 */
export const AIWriteApprovalStack: React.FC<AIWriteApprovalStackProps> = ({
  tickets,
  undoItems = [],
  undoKeepRecent = 5,
  onUndoRefresh,
  busy = false,
  onAllow,
  onDeny,
  onAllowTool,
}) => {
  const anchor = useComposerAnchor();
  const [dock, setDock] = useState<HTMLElement | null>(null);
  /** 「还有 N 条待确认」的列表是否展开。会话内记住：宿主每轮拉取换数组也不会把它重置回收起 */
  const [listOpen, setListOpen] = useState(false);
  /** 用户在列表里点了哪一条 ⇒ 它就是当前卡（null = 就按最上面那张） */
  const [pickedId, setPickedId] = useState<string | null>(null);
  /** 整摞卡片（含 portal 后的那层 div）：键盘拦截靠它判断「这一下是不是打在卡上」 */
  const stackRef = useRef<HTMLDivElement | null>(null);

  /* T-393 ⑤：卡片在的时候，输入区的 Enter 不许发消息。
     实现方式 = 捕获阶段拦（document 捕获比 React 挂在容器上的冒泡先跑）：
       · 只拦「裸 Enter」（Ctrl/Cmd/Alt/Shift 各有用处，不抢；合成态不抢）；
       · 目标在卡片里 ⇒ 放行（那是卡片自己的键）；在输入区（[data-ai-region="composer"]）里 ⇒ 拦；
       · 拦下来的那一下**不是白按**：把焦点交给最上面那张卡 —— 于是「想批准」按 Enter 不会发出消息，
         再按一次才批准（这就是安全缓冲的第一步，见 AIWriteApprovalCard 的 Enter 判据）。 */
  useEffect(() => {
    if (tickets.length === 0) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key !== 'Enter') return;
      if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (event.isComposing || event.keyCode === 229) return;
      const target = event.target as HTMLElement | null;
      if (!target || typeof target.closest !== 'function') return;
      if (stackRef.current && stackRef.current.contains(target)) return;
      if (!target.closest(COMPOSER_SELECTOR)) return;
      event.preventDefault();
      event.stopPropagation();
      const top = stackRef.current?.querySelector(
        '[data-testid="ai-write-approval-card"]',
      ) as HTMLElement | null;
      top?.focus();
    };
    document.addEventListener('keydown', onKeyDown, true);
    return () => document.removeEventListener('keydown', onKeyDown, true);
  }, [tickets.length]);

  useEffect(() => {
    const parent = anchor?.parentElement;
    if (!anchor || !parent) {
      setDock(null);
      return undefined;
    }
    const element = document.createElement('div');
    element.setAttribute('data-testid', 'ai-write-approval-dock');
    element.setAttribute('data-placement', 'above-composer');
    parent.insertBefore(element, anchor);
    setDock(element);
    return () => {
      element.remove();
      setDock(null);
    };
  }, [anchor]);

  /* 当前卡 = 列表里点过的那张；没点过就是最上面那张（MAX_VISIBLE_CARDS 恒为 1） */
  const current = useMemo(() => {
    const picked = pickedId ? tickets.find((item) => item.ticket_id === pickedId) : null;
    return picked || tickets.slice(0, MAX_VISIBLE_CARDS)[0] || null;
  }, [pickedId, tickets]);
  /** 其余待确认（列表内容）；当前卡不在其中，所以「还有 N 条」的 N 就是它 */
  const others = useMemo(
    () => (current ? tickets.filter((item) => item.ticket_id !== current.ticket_id) : []),
    [current, tickets],
  );

  /* 点过的那张没了（被拒绝/过期/被别处处理掉）⇒ 收回选择，别留一个对不上号的当前卡 */
  useEffect(() => {
    if (pickedId && !tickets.some((item) => item.ticket_id === pickedId)) {
      setPickedId(null);
      setListOpen(false);
    }
  }, [pickedId, tickets]);

  if (tickets.length === 0 && undoItems.length === 0) return null;
  /* 有输入区但 dock 还没插进 DOM（首帧）⇒ 什么都不画，避免先闪一下悬浮再跳位置 */
  if (anchor && !dock) return null;

  const cards = (
    <>
      {current && (
        <AIWriteApprovalCard
          key={current.ticket_id}
          ticket={current}
          busy={busy}
          /* 屏上只有这一张 ⇒ 键盘归它 */
          active
          onAllow={onAllow}
          onDeny={onDeny}
          onAllowTool={onAllowTool}
        />
      )}
      {others.length > 0 && (
        <button
          type="button"
          data-testid="ai-write-approval-more"
          aria-expanded={listOpen}
          onClick={() => setListOpen((value) => !value)}
          style={{
            alignSelf: 'flex-start',
            border: '1px solid var(--ds-border-default)',
            background: 'var(--ds-bg-surface-hover)',
            color: 'var(--ds-text-primary)',
            borderRadius: 8,
            fontSize: 11.5,
            padding: '3px 9px',
            cursor: 'pointer',
          }}
        >
          {listOpen ? AI_WRITE_CARD_PENDING_COLLAPSE : aiWritePendingMore(others.length)}
        </button>
      )}
      {listOpen && others.length > 0 && (
        /* C-5：展开的是「清单」不是卡片 —— 每条只说三件事：什么工具 / 动哪个路径 / 等了多久 */
        <ul
          data-testid="ai-write-approval-pending-list"
          style={{
            listStyle: 'none',
            margin: 0,
            padding: 0,
            display: 'flex',
            flexDirection: 'column',
            gap: 2,
            maxHeight: 168,
            overflowY: 'auto',
            border: '1px solid var(--ds-border-default)',
            borderRadius: 8,
            background: 'var(--ds-bg-surface)',
          }}
        >
          {others.map((item) => {
            const waited = waitingSeconds(item);
            return (
              <li key={item.ticket_id} style={{ minWidth: 0 }}>
                <button
                  type="button"
                  data-testid="ai-write-approval-pending-item"
                  data-ticket-id={item.ticket_id}
                  onClick={() => {
                    setPickedId(item.ticket_id);
                    setListOpen(false);
                  }}
                  style={{
                    width: '100%',
                    minWidth: 0,
                    display: 'flex',
                    alignItems: 'baseline',
                    gap: 8,
                    padding: '5px 9px',
                    border: 'none',
                    borderBottom: '1px solid var(--ds-border-default)',
                    background: 'transparent',
                    color: 'var(--ds-text-primary)',
                    fontSize: 11.5,
                    lineHeight: 1.5,
                    textAlign: 'left',
                    cursor: 'pointer',
                  }}
                >
                  <span
                    data-testid="ai-write-approval-pending-tool"
                    style={{ fontFamily: MONO, flex: '0 0 auto', color: 'var(--ds-text-secondary)' }}
                  >
                    {item.tool}
                  </span>
                  <span
                    data-testid="ai-write-approval-pending-target"
                    style={{ flex: '1 1 auto', minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                  >
                    {item.target_path || item.tool_label}
                  </span>
                  {waited !== null && (
                    <span
                      data-testid="ai-write-approval-pending-wait"
                      style={{ flex: '0 0 auto', color: 'var(--ds-text-tertiary)' }}
                    >
                      {aiWritePendingWait(waited)}
                    </span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      )}
      {undoItems.length > 0 && (
        <AIUndoChanges
          items={undoItems}
          keepRecent={undoKeepRecent}
          onRefresh={() => onUndoRefresh?.()}
        />
      )}
    </>
  );

  const stackStyle: React.CSSProperties = {
    display: 'flex',
    flexDirection: 'column',
    gap: 8,
    minWidth: 0,
    width: '100%',
    boxSizing: 'border-box',
  };

  if (dock) {
    return createPortal(
      <div
        ref={stackRef}
        data-testid="ai-write-approval-list"
        data-ai-capability="approval"
        style={stackStyle}
      >
        {cards}
      </div>,
      dock,
    );
  }

  /* 没有输入区（AI 面板没开）：退回右下悬浮 —— 此时没有输入框可压 */
  return (
    <div
      ref={stackRef}
      data-testid="ai-write-approval-list"
      data-ai-capability="approval"
      data-placement="floating"
      style={{
        position: 'fixed',
        right: 18,
        bottom: 18,
        width: 340,
        maxWidth: 'calc(100vw - 36px)',
        zIndex: DS_Z.panel,
        ...stackStyle,
      }}
    >
      {cards}
    </div>
  );
};

export const AIWriteApprovalHost: React.FC = () => {
  const { message: antdMessage } = App.useApp();
  const [tickets, setTickets] = useState<AIWriteTicket[]>([]);
  const [undoItems, setUndoItems] = useState<AIUndoItem[]>([]);
  const [undoKeepRecent, setUndoKeepRecent] = useState(5);
  const [busy, setBusy] = useState(false);
  const aliveRef = useRef(true);
  useEffect(() => {
    setPendingApprovalCount(tickets.length);
  }, [tickets.length]);
  /** 退避窗口的入口：决定之后要「立刻给下一张卡让路」，但 wake 活在下面的 effect 里 */
  const wakeRef = useRef<(() => void) | null>(null);

  /** 拉一次待确认工单：返回「有没有工单」（决定下一步该退避还是回稳态）。失败静默。 */
  const load = useCallback(async (): Promise<boolean> => {
    /* AI 改动记录与工单同轮拉（40簇线A）：记录落库，刷新后还在；
       拉不到只保留旧列表，不弹错、不清掉已上屏的撤回入口。 */
    void client.get('/agent/undo/list', { params: { limit: 5 } })
      .then((resp: any) => {
        const data = resp?.data?.data ?? resp?.data ?? {};
        if (!aliveRef.current) return;
        if (Array.isArray(data.items)) setUndoItems(data.items as AIUndoItem[]);
        if (Number(data.keep_recent) > 0) setUndoKeepRecent(Number(data.keep_recent));
      })
      .catch(() => { /* 后台探测，静默 */ });
    try {
      const resp: any = await client.get('/agent/write-permission/pending');
      const data = resp?.data?.data ?? resp?.data ?? {};
      const items = Array.isArray(data.items) ? data.items : [];
      if (aliveRef.current) setTickets(items as AIWriteTicket[]);
      return items.length > 0;
    } catch (err) {
      /* 静默重试：这是后台探测，拉不到就下一轮再来，绝不弹错打断写作 */
      console.warn('[AIWriteApprovalHost] 读取待确认工单失败:', err);
      return false;
    }
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    let timer: number | null = null;
    /** 退避游标（PULL_BACKOFF_MS 的下标） */
    let step = 0;
    /** 是否处在「被唤醒后的退避窗口」里 */
    let bursting = false;

    const clear = () => {
      if (timer !== null) {
        window.clearTimeout(timer);
        timer = null;
      }
    };
    const arm = (delay: number) => {
      clear();
      timer = window.setTimeout(tick, delay);
    };
    const planNext = () => {
      if (bursting && step < PULL_BACKOFF_MS.length) {
        arm(PULL_BACKOFF_MS[step]);
        step += 1;
        return;
      }
      bursting = false;
      arm(POLL_MS);
    };
    const tick = () => {
      void load().then((hasTicket) => {
        if (!aliveRef.current) return;
        /* 卡片已经上屏：这一轮「找首卡」的任务结束，回稳态 */
        if (hasTicket) bursting = false;
        planNext();
      });
    };
    const wake = () => {
      if (!aliveRef.current) return;
      if (bursting) return; /* 已在退避窗口里，不叠加 */
      bursting = true;
      step = 0;
      planNext();
    };
    wakeRef.current = wake;

    window.addEventListener(APPROVAL_NUDGE_EVENT, wake);
    tick(); /* 挂载即拉一次：面板刚打开就可能已经有积压工单 */
    return () => {
      aliveRef.current = false;
      wakeRef.current = null;
      window.removeEventListener(APPROVAL_NUDGE_EVENT, wake);
      clear();
    };
  }, [load]);

  const decide = useCallback(
    async (
      ticketId: string,
      action: 'approve' | 'deny' | 'allow-tool',
      tool?: string,
      reason?: string,
    ) => {
      setBusy(true);
      try {
        const url = '/agent/write-permission/tickets/' + encodeURIComponent(ticketId) + '/' + action;
        const body = action === 'allow-tool' ? { tool } : action === 'deny' ? { reason } : {};
        const resp: any = await client.post(url, body);
        const ok = (resp?.data?.success ?? true) !== false;
        if (!ok) {
          antdMessage.warning(AI_WRITE_CARD_GONE);
        } else if (action === 'approve') {
          antdMessage.success(AI_WRITE_CARD_ALLOWED);
        } else if (action === 'deny') {
          antdMessage.info(AI_WRITE_CARD_DENIED);
        } else {
          antdMessage.success(AI_WRITE_CARD_TOOL_ALLOWED);
        }
      } catch (err) {
        console.error('[AIWriteApprovalHost] 提交决定失败:', err);
        antdMessage.error(AI_WRITE_CARD_GONE);
      } finally {
        setBusy(false);
        await load();
        /* 决定完立刻给下一张卡让路：新一轮退避从这里起算（追单也不许再等满 4 秒） */
        wakeRef.current?.();
        /* T-393 ⑥：拒绝之后焦点回到输入框，别让下一句话打在空中 */
        if (action === 'deny') window.setTimeout(() => focusComposerInput(), 0);
      }
    },
    [antdMessage, load],
  );

  if (tickets.length === 0 && undoItems.length === 0) return null;

  return (
    <AIWriteApprovalStack
      tickets={tickets}
      undoItems={undoItems}
      undoKeepRecent={undoKeepRecent}
      onUndoRefresh={() => { void load(); }}
      busy={busy}
      onAllow={(id) => void decide(id, 'approve')}
      onDeny={(id, reason) => void decide(id, 'deny', undefined, reason)}
      onAllowTool={(id, tool) => void decide(id, 'allow-tool', tool)}
    />
  );
};

export default AIWriteApprovalHost;
