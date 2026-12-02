/**
 * ApprovalHost —— 三处 AI 面板**共用的审批入口**（T-363），T-471 起按用户裁定分两态：
 *
 *   面板展开 ⇒ 卡片仍插在面板输入区正上方（原样交给 AIWriteApprovalHost，一个字不改）；
 *   面板收起 ⇒ 右下角一张**通知弹窗**承接同一张工单（面板不在，卡片没地方插）。
 *
 * 用户原话：「全局ai面板展开时放在面板中，面板收起时用通知弹窗」。
 * 同一张工单**同一时刻只出现在一处**：两态是同一个组件的两个分支，互斥是结构性的，
 * 不靠"记得关掉另一个"，也不会出现两份卡片抢同一个工单。
 *
 * 为什么需要「可见」判据而不是「存在」判据：三个面板收起时是把壳整体推到视口外
 * （AssistantShell 的 right: -width + data-open="false"），输入区 DOM 还在 document 里，
 * 只是看不见。纯 querySelector 会把卡片插到那块屏幕外的空位上 —— 用户什么也看不到。
 * 所以这里量一次「这个输入区是不是真的在视口里」。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { App } from 'antd';
import client from '../../api/client';
import { DS_Z } from '../../design-system/tokens/layers';
import {
  AI_WRITE_CARD_ALLOWED,
  AI_WRITE_CARD_DENIED,
  AI_WRITE_CARD_GONE,
  AI_WRITE_NOTICE_ALLOW,
  AI_WRITE_NOTICE_DENY,
  AI_WRITE_NOTICE_DISMISS,
  AI_WRITE_NOTICE_HINT,
  AI_WRITE_NOTICE_TITLE,
  aiWritePendingMore,
} from '../../design-system/copy/plainCopy';
import { AIWriteApprovalHost, APPROVAL_NUDGE_EVENT, COMPOSER_SELECTOR } from './AIWriteApprovalHost';
import type { AIWriteTicket } from './AIWriteApprovalCard';

type Claimant = { token: symbol; promote: () => void };

/** 已挂载的宿主（按挂载顺序）；只有第一个是真在渲染的那个 */
const claimants: Claimant[] = [];

/** 独占槽位：同一时刻只有一个宿主为 true */
export function useExclusiveHostSlot(): boolean {
  const [owns, setOwns] = useState(false);
  const ownsRef = useRef(false);
  ownsRef.current = owns;

  useEffect(() => {
    const token = Symbol('approval-host');
    const claimant: Claimant = { token, promote: () => setOwns(true) };
    const isFirst = claimants.length === 0;
    claimants.push(claimant);
    if (isFirst) setOwns(true);
    return () => {
      const idx = claimants.findIndex((c) => c.token === token);
      if (idx >= 0) claimants.splice(idx, 1);
      // 当值者走了：把槽位交给还在的那个，别让卡片一起消失
      if (ownsRef.current && claimants.length > 0) claimants[0].promote();
    };
  }, []);

  return owns;
}

/** 卡片该落在哪儿：面板里（输入区上方）还是通知弹窗 */
export type ApprovalPlacement = 'panel' | 'notice';

/** 面板壳的标记（AssistantShell 打的；收起时 data-open="false" 且整块推到视口外） */
const SHELL_SELECTOR = '[data-ai-assistant-shell]';

/**
 * 找**真正看得见**的输入区。
 *
 * 判据两条，缺一不可：
 *   ① 祖先壳没说自己收起（data-open !== 'false'）；
 *   ② 量得到尺寸时，必须落在视口里 —— 收起的面板是 right: -width，量出来 rect.left >= innerWidth。
 * 量不到尺寸（jsdom / 首帧未排版）时只认 ①：没有布局引擎就别假装自己量过。
 */
export function findVisibleComposer(doc: Document | null = typeof document === 'undefined' ? null : document): HTMLElement | null {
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

/** 面板开合是没有 React 事件可听的（壳只改 data-open / style）⇒ 盯 DOM 与窗口尺寸 */
export function useApprovalPlacement(): ApprovalPlacement {
  const read = () => (findVisibleComposer() ? 'panel' : 'notice') as ApprovalPlacement;
  const [placement, setPlacement] = useState<ApprovalPlacement>(read);

  useEffect(() => {
    const pick = () => setPlacement((prev) => {
      const next = read();
      return prev === next ? prev : next;
    });
    pick();
    const observer = typeof MutationObserver === 'undefined'
      ? null
      : new MutationObserver(pick);
    observer?.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['data-open', 'class', 'style', 'hidden'],
    });
    window.addEventListener('resize', pick);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', pick);
    };
  }, []);

  return placement;
}

/** 通知层自己的轮询节奏（面板态由 AIWriteApprovalHost 负责，两者不会同时活着） */
export const NOTICE_POLL_MS = 4000;

export interface AIWriteApprovalNoticeProps {
  /** 待确认工单，第一条就是当前展示的那张 */
  tickets: AIWriteTicket[];
  busy?: boolean;
  onAllow: (ticketId: string) => void;
  onDeny: (ticketId: string) => void;
  /** 手动收起（收起 ≠ 拒绝：工单仍在后台列表里等下一次机会） */
  onDismiss: (ticketId: string) => void;
}

const NOTICE_WIDTH = 320;
/** 与窗口留的间距（左右下各 12px）：红线是任何卡片都不得越过窗口边界 */
const NOTICE_GAP = 12;

/**
 * 通知弹窗（**只负责画**，数据和动作由外面的 AIWriteApprovalNotifier 给）。
 *
 * 一屏只画 1 张：其余收成一行「还有 N 条待确认」（用户裁定：多条不同时铺开）。
 * 不抢焦点、不做 aria-modal —— 它出现在用户可能正在打字/滚动的时候，
 * 弹窗只是"告知 + 两个按钮"，不是把用户从写作里拽出来。
 */
export const AIWriteApprovalNotice: React.FC<AIWriteApprovalNoticeProps> = ({
  tickets,
  busy = false,
  onAllow,
  onDeny,
  onDismiss,
}) => {
  const current = tickets[0] || null;
  const others = tickets.length - 1;
  const target = current?.target_path || current?.tool_label || '';
  const mono = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

  useEffect(() => {
    if (!current) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onDismiss(current.ticket_id);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [current?.ticket_id, onDismiss]);

  if (!current) return null;

  const button = (label: string, onClick: () => void, kind: 'allow' | 'deny', testId: string) => (
    <button
      type="button"
      data-testid={testId}
      disabled={busy}
      onClick={onClick}
      style={{
        height: 28,
        padding: '0 14px',
        borderRadius: 8,
        fontSize: 12.5,
        fontWeight: kind === 'allow' ? 600 : 500,
        cursor: busy ? 'progress' : 'pointer',
        border: '1px solid ' + (kind === 'allow' ? 'transparent' : 'var(--ds-border-default)'),
        background: kind === 'allow' ? 'var(--ds-interactive-bg)' : 'transparent',
        color: kind === 'allow' ? 'var(--ds-text-on-brand)' : 'var(--ds-status-error-fg)',
      }}
    >
      {label}
    </button>
  );

  return createPortal(
    <div
      role="alertdialog"
      aria-label={AI_WRITE_NOTICE_TITLE}
      data-testid="ai-write-approval-notice"
      data-ticket-id={current.ticket_id}
      data-placement="notice"
      style={{
        position: 'fixed',
        right: NOTICE_GAP,
        bottom: NOTICE_GAP,
        width: NOTICE_WIDTH,
        /* 红线：窗口再窄也只许缩，不许溢出 */
        maxWidth: 'calc(100vw - ' + NOTICE_GAP * 2 + 'px)',
        maxHeight: 'calc(100vh - ' + NOTICE_GAP * 2 + 'px)',
        overflowY: 'auto',
        boxSizing: 'border-box',
        zIndex: DS_Z.topmost,
        padding: '11px 12px',
        borderRadius: 12,
        border: '1px solid var(--ds-border-default)',
        background: 'var(--ds-bg-surface)',
        color: 'var(--ds-text-primary)',
        boxShadow: 'var(--ds-shadow-floating)',
        display: 'flex',
        flexDirection: 'column',
        gap: 7,
        minWidth: 0,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, minWidth: 0 }}>
        <div data-testid="ai-write-approval-notice-title" style={{ fontSize: 13, fontWeight: 600, flex: '1 1 auto', minWidth: 0 }}>
          {AI_WRITE_NOTICE_TITLE}
        </div>
        <button
          type="button"
          data-testid="ai-write-approval-notice-dismiss"
          aria-label={AI_WRITE_NOTICE_DISMISS}
          title={AI_WRITE_NOTICE_DISMISS}
          onClick={() => onDismiss(current.ticket_id)}
          style={{
            flex: '0 0 auto',
            border: 'none',
            background: 'transparent',
            color: 'var(--ds-text-tertiary)',
            fontSize: 14,
            lineHeight: 1,
            padding: '0 2px',
            cursor: 'pointer',
          }}
        >
          ×
        </button>
      </div>

      <div
        data-testid="ai-write-approval-notice-tool"
        style={{ fontFamily: mono, fontSize: 11, color: 'var(--ds-text-secondary)', overflowWrap: 'anywhere' }}
      >
        {current.tool}
      </div>

      <div
        data-testid="ai-write-approval-notice-target"
        title={target}
        style={{
          fontFamily: mono,
          fontSize: 11.5,
          lineHeight: 1.55,
          color: 'var(--ds-text-primary)',
          overflowWrap: 'anywhere',
          maxHeight: 52,
          overflow: 'hidden',
        }}
      >
        {target}
      </div>

      <div data-testid="ai-write-approval-notice-hint" style={{ fontSize: 11.5, lineHeight: 1.6, color: 'var(--ds-text-secondary)' }}>
        {AI_WRITE_NOTICE_HINT}
      </div>

      {others > 0 && (
        <div data-testid="ai-write-approval-notice-more" style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          {aiWritePendingMore(others)}
        </div>
      )}

      <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
        {button(AI_WRITE_NOTICE_DENY, () => onDeny(current.ticket_id), 'deny', 'ai-write-approval-notice-deny')}
        {button(AI_WRITE_NOTICE_ALLOW, () => onAllow(current.ticket_id), 'allow', 'ai-write-approval-notice-allow')}
      </div>
    </div>,
    document.body,
  );
};

/**
 * 通知态宿主：面板收起时它接管轮询与裁决。
 *
 * 拉工单的节奏与面板态一致（挂载即拉一次 + 每 4 秒一轮 + 面板推来的唤醒事件），
 * 所以「面板刚收起」或「面板里刚发出指令」时，弹窗不会等满一轮才出现。
 */
export const AIWriteApprovalNotifier: React.FC = () => {
  const { message: antdMessage } = App.useApp();
  const [tickets, setTickets] = useState<AIWriteTicket[]>([]);
  const [busy, setBusy] = useState(false);
  /** 用户手动收起过的工单（收起 ≠ 拒绝：不进后台状态，只是这张先不显示） */
  const [dismissed, setDismissed] = useState<string[]>([]);
  const aliveRef = useRef(true);

  const load = useCallback(async () => {
    try {
      const resp: any = await client.get('/agent/write-permission/pending');
      const data = resp?.data?.data ?? resp?.data ?? {};
      const items = Array.isArray(data.items) ? data.items : [];
      if (aliveRef.current) setTickets(items as AIWriteTicket[]);
    } catch (err) {
      /* 后台探测：拉不到就下一轮再来，绝不弹错打断写作 */
      console.warn('[ApprovalHost] 读取待确认工单失败:', err);
    }
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    let timer: number | null = null;
    const tick = () => {
      void load();
      timer = window.setTimeout(tick, NOTICE_POLL_MS);
    };
    const wake = () => { void load(); };
    window.addEventListener(APPROVAL_NUDGE_EVENT, wake);
    tick();
    return () => {
      aliveRef.current = false;
      window.removeEventListener(APPROVAL_NUDGE_EVENT, wake);
      if (timer !== null) window.clearTimeout(timer);
    };
  }, [load]);

  /* 工单处理掉之后把「收起」记录一起清掉，别让名单无限长（新工单 id 本来就不在里面） */
  useEffect(() => {
    setDismissed((prev) => {
      const next = prev.filter((id) => tickets.some((item) => item.ticket_id === id));
      return next.length === prev.length ? prev : next;
    });
  }, [tickets]);

  const decide = useCallback(async (ticketId: string, action: 'approve' | 'deny') => {
    setBusy(true);
    try {
      const url = '/agent/write-permission/tickets/' + encodeURIComponent(ticketId) + '/' + action;
      const resp: any = await client.post(url, {});
      const ok = (resp?.data?.success ?? true) !== false;
      if (!ok) {
        antdMessage.warning(AI_WRITE_CARD_GONE);
      } else if (action === 'approve') {
        antdMessage.success(AI_WRITE_CARD_ALLOWED);
      } else {
        antdMessage.info(AI_WRITE_CARD_DENIED);
      }
    } catch (err) {
      console.error('[ApprovalHost] 提交决定失败:', err);
      antdMessage.error(AI_WRITE_CARD_GONE);
    } finally {
      setBusy(false);
      await load();
    }
  }, [antdMessage, load]);

  const visible = useMemo(
    () => tickets.filter((item) => dismissed.indexOf(item.ticket_id) < 0),
    [dismissed, tickets],
  );

  if (visible.length === 0) return null;

  return (
    <AIWriteApprovalNotice
      tickets={visible}
      busy={busy}
      onAllow={(id) => void decide(id, 'approve')}
      onDeny={(id) => void decide(id, 'deny')}
      onDismiss={(id) => setDismissed((prev) => (prev.indexOf(id) >= 0 ? prev : [...prev, id]))}
    />
  );
};

export const ApprovalHost: React.FC = () => {
  const owns = useExclusiveHostSlot();
  const placement = useApprovalPlacement();
  if (!owns) return null;
  /* 面板开着 ⇒ 卡片在面板里；面板收起 ⇒ 通知弹窗。两个分支只有一个会挂载。 */
  return placement === 'panel' ? <AIWriteApprovalHost /> : <AIWriteApprovalNotifier />;
};

export { AIWriteApprovalHost };
export default ApprovalHost;
