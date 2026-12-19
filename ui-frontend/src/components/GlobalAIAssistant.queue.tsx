import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  MESSAGE_QUEUE_TITLE,
  MESSAGE_QUEUE_NEXT_HINT,
  MESSAGE_QUEUE_PAUSED_HINT,
  MESSAGE_QUEUE_SENDING,
  MESSAGE_QUEUE_EDIT,
  MESSAGE_QUEUE_SEND_NOW,
  MESSAGE_QUEUE_DELETE,
  MESSAGE_QUEUE_EDIT_HINT,
  MESSAGE_QUEUE_ROW_LABEL,
  MESSAGE_QUEUE_EDIT_LABEL,
  MESSAGE_QUEUE_SEND_NOW_LABEL,
  MESSAGE_QUEUE_DELETE_LABEL,
  MESSAGE_QUEUE_COUNT,
  MESSAGE_QUEUE_EXPAND,
  MESSAGE_QUEUE_COLLAPSE,
  MESSAGE_QUEUE_FOLDED_PAUSED,
  MESSAGE_QUEUE_PEEK,
  MESSAGE_QUEUE_TOGGLE_LABEL,
} from '@/design-system/copy/plainCopy';


/**
 * T-354 —— 消息排队（对齐 DSH 本体的排队手感）
 *
 * 用户原话：「优化全局的任务排队，我发现与dsh本体的完全不同」。
 * 本体行为：生成中 Enter = 排队（队列显示在输入框上方、每条可编辑/删除），
 * Ctrl/Cmd + Enter = 插话（打断当前这条并立刻发出）。
 *
 * 三条纪律（改动前务必读）：
 *   1. 队列项 id 必须是稳定唯一值。原来用 queue-拼接 Date.now()，同一毫秒连发两条
 *      就撞 id（React key 冲突、删除会一次删两条）。这里用「进程内自增序号 + UUID」，
 *      序号段保证永不重复，UUID 段保证跨会话唯一。
 *   2. 严格 FIFO，且同一时刻只允许一条「正在发送中」。原来那个 effect 依赖
 *      messageQueue 本身，取队首 → 发出去 → 从队列删掉三步之间只要 React 多跑一次
 *      effect，就会把两条同时发出去（并发重入双发）。
 *   3. 队列按会话隔离（内存级即可）：切会话看到的是那个会话自己的队列。
 */

export interface MessageQueueSendOptions {
  /** 仅本轮请求使用的长上下文，随队列项保存在内存，不持久化。 */
  ephemeralContext?: string;
  displayContent?: string;
}

export interface MessageQueueItem extends MessageQueueSendOptions {
  /** 稳定唯一值，见 createQueueId */
  id: string;
  content: string;
  /** 正在发送中：这一条已经交给发送通道，还没确认进入生成 */
  sending?: boolean;
  /** 入队时带 ephemeral 长上下文（熔炼短指令）：刷新后上下文已丢，
   *  这条不许自动发，须用户确认（立即发送/编辑重发） */
  contextLost?: boolean;
}

let queueSeq = 0;

/** 队列项 id：序号段（严格自增，同毫秒连发也不会撞）+ UUID 段（跨会话唯一） */
export function createQueueId(): string {
  queueSeq += 1;
  const cryptoObj = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  const uuid =
    typeof cryptoObj?.randomUUID === 'function'
      ? cryptoObj.randomUUID()
      : Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2);
  return 'mq-' + queueSeq + '-' + uuid;
}

/**
 * Ctrl/Cmd + Enter 的唯一实现（T-441 改口径）。
 *
 * 本体把「插话」做成 steer —— 这句话塞进**仍在跑的那一轮**（submission-policy.ts:30-39
 * → input/hub.ts:259-267 `updateQueue(id,{kind:'steer'})`）。我们原来是
 * 「先 stop() 再 send()」：同一个键位、反过来的语义，按一下就把已经写出来的回答弄丢。
 *
 * 当前内核**没有** steer 通道：一轮 = 一次 HTTP 流式请求，服务端没有「往在跑的这一轮
 * 追加一句话」的入口（要等 T-434 的每轮参数化之后才可能长出 follow 通道）。所以这里
 * 退回本体的另一半语义：**只入队、不停止**。生成中按 Ctrl+Enter = 这条进队列，
 * 当前这轮照常跑完、自动发出去；停止只由停止按钮负责。
 *
 * 拆成纯函数是为了真跑单测：断言生成中**没有**调 stop、这条进了队列。
 *
 * @returns 'queued'（生成中，只入队）/ 'sent'（空闲，直接发）/ 'ignored'（空文本）
 */
export function runInterruptSend(
  deps: {
    isStreaming: boolean;
    /** 生成中的去向：入队（不打断当前这一轮） */
    enqueue: (content: string) => unknown;
    /** 空闲时的去向：直接发 */
    send: (content: string) => void;
  },
  content: string,
): 'queued' | 'sent' | 'ignored' {
  const text = content.trim();
  if (!text) return 'ignored';
  if (deps.isStreaming) {
    deps.enqueue(text);
    return 'queued';
  }
  deps.send(text);
  return 'sent';
}

/**
 * T-385：Ctrl/Cmd+Enter 在**群聊**里的去向。
 *
 * 群聊那一轮由 sendGroupMessage 发，单模型那条由 sendMessage 发 —— 而插话
 * （runInterruptSend）只会走 sendMessage。T-354 的原始口径是「群聊里 Ctrl+Enter 与 Enter
 * 同义」（旧面板里那句 && !state.isGroupMode 守卫）；T-375 把键位搬进共享件 ComposerBar
 * 之后，共享件只知道 busy、不知道群聊，那道守卫没人接 —— 于是群聊生成中插的那句话会落进
 * 单模型会话。这个纯函数就是补回来的分流，面板只负责把两条通道交给它。
 */
export function runComposerInterrupt(
  deps: {
    isGroupMode: boolean;
    /** 群聊通道（面板传 sendGroupMessage） */
    sendGroup: (content: string) => void;
    /** 单模型那条（面板传 interruptAndSend：生成中只入队，空闲时直接发） */
    interruptAndSend: (content: string) => void;
  },
  content: string,
): 'group' | 'interrupt' | 'ignored' {
  const text = content.trim();
  if (!text) return 'ignored';
  if (deps.isGroupMode) {
    deps.sendGroup(text);
    return 'group';
  }
  deps.interruptAndSend(text);
  return 'interrupt';
}

export interface UseMessageQueueOptions {
  /** 会话键：每个会话一套队列（拿不到会话 id 时用草稿键） */
  sessionKey: string;
  isStreaming: boolean;
  /** 真正把一条内容发出去（组件传 sendMessage） */
  send: (content: string, options?: MessageQueueSendOptions) => unknown;
}

export interface MessageQueueApi {
  /** 当前会话的队列（不含别的会话的） */
  items: MessageQueueItem[];
  /** 当前会话的队列被手动停止过：保留但不再自动发 */
  paused: boolean;
  enqueue: (content: string, options?: MessageQueueSendOptions) => MessageQueueItem | null;
  update: (id: string, content: string) => void;
  remove: (id: string) => void;
  /** 取出某一条（用于「立即发送」），取出即出队 */
  takeForSendNow: (id: string) => MessageQueueItem | null;
  /** 生成中「立即发送」：插到队首、不打断在跑的这一轮（返回是否找到） */
  promoteToFront: (id: string) => boolean;
  /** 点了停止：队列保留，但不再自动发下一条 */
  markStopped: () => void;
  /** 用户继续说话（直接发送 / 插话）：恢复自动发送 */
  resume: () => void;
}

/** 队列持久化（刷新/关前端不丢，批2恢复语义）：
 *  - paused 随队列落盘：停止后刷新不自动开跑；
 *  - ephemeralContext 本体不落盘，但落 contextLost 标记：熔炼短指令
 *    恢复后不自动发（无源书/骨架的裸指令不许静默发出）；
 *  - sending 项落盘，恢复为待确认（paused）而非消失或自动重发。
 *  v2 形状 {queues, paused}；v1 裸 queues 形状兼容读。 */
const QUEUE_STORAGE_KEY = 'lzh:message-queue:v1';

export interface PersistedQueueState {
  queues: Record<string, MessageQueueItem[]>;
  paused: Record<string, boolean>;
}

export function loadPersistedQueueState(): PersistedQueueState {
  try {
    const raw = localStorage.getItem(QUEUE_STORAGE_KEY);
    if (!raw) return { queues: {}, paused: {} };
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const rawQueues = (parsed && typeof parsed === 'object' && 'queues' in parsed
      ? (parsed as { queues?: unknown }).queues
      : parsed) as Record<string, unknown>;
    const rawPaused = (parsed as { paused?: unknown })?.paused as
      Record<string, unknown> | undefined;
    const queues: Record<string, MessageQueueItem[]> = {};
    const paused: Record<string, boolean> = {};
    for (const [key, list] of Object.entries(rawQueues || {})) {
      if (!Array.isArray(list)) continue;
      let needsPause = Boolean(rawPaused && rawPaused[key]);
      const items = list
        .filter((it): it is MessageQueueItem =>
          Boolean(it) && typeof (it as MessageQueueItem).content === 'string')
        .map((it) => {
          const restored: MessageQueueItem = {
            id: String(it.id || createQueueId()),
            content: it.content,
            displayContent: it.displayContent,
          };
          if ((it as MessageQueueItem).contextLost) {
            restored.contextLost = true;
            needsPause = true;
          }
          if ((it as MessageQueueItem).sending) needsPause = true;
          return restored;
        });
      if (items.length > 0) {
        queues[key] = items;
        if (needsPause) paused[key] = true;
      }
    }
    return { queues, paused };
  } catch {
    return { queues: {}, paused: {} };
  }
}

export function loadPersistedQueues(): Record<string, MessageQueueItem[]> {
  return loadPersistedQueueState().queues;
}

export function persistQueueState(
  queues: Record<string, MessageQueueItem[]>,
  paused: Record<string, boolean>,
): void {
  try {
    const slim: Record<string, MessageQueueItem[]> = {};
    for (const [key, list] of Object.entries(queues)) {
      const items = list.map((it) => ({
        id: it.id,
        content: it.content,
        displayContent: it.displayContent,
        ...(it.contextLost || it.ephemeralContext ? { contextLost: true } : {}),
        ...(it.sending ? { sending: true } : {}),
      }));
      if (items.length > 0) slim[key] = items;
    }
    if (Object.keys(slim).length === 0) localStorage.removeItem(QUEUE_STORAGE_KEY);
    else localStorage.setItem(QUEUE_STORAGE_KEY, JSON.stringify({ queues: slim, paused }));
  } catch {
    /* 存储不可用时队列退回内存级，不打断发送 */
  }
}

export function persistQueues(queues: Record<string, MessageQueueItem[]>): void {
  persistQueueState(queues, loadPersistedQueueState().paused);
}

export function useMessageQueue({
  sessionKey,
  isStreaming,
  send,
}: UseMessageQueueOptions): MessageQueueApi {
  const [initialPersisted] = useState<PersistedQueueState>(() => loadPersistedQueueState());
  const [queues, setQueues] = useState<Record<string, MessageQueueItem[]>>(
    initialPersisted.queues,
  );
  const [pausedMap, setPausedMap] = useState<Record<string, boolean>>(initialPersisted.paused);

  /** ref 是唯一真源：drain 在同一个 tick 里要读到「刚刚入队 / 刚刚出队」的结果 */
  const queuesRef = useRef<Record<string, MessageQueueItem[]>>(queues);
  const pausedRef = useRef<Record<string, boolean>>(pausedMap);
  const inflightRef = useRef<Record<string, string>>({});
  const streamingRef = useRef(isStreaming);
  const sendRef = useRef(send);
  const sessionKeyRef = useRef(sessionKey);

  useEffect(() => {
    sendRef.current = send;
  }, [send]);

  useEffect(() => {
    sessionKeyRef.current = sessionKey;
  }, [sessionKey]);

  const applyQueue = useCallback(
    (key: string, fn: (list: MessageQueueItem[]) => MessageQueueItem[]): MessageQueueItem[] => {
      const prev = queuesRef.current;
      const nextList = fn(prev[key] ?? []);
      const next: Record<string, MessageQueueItem[]> = { ...prev };
      if (nextList.length > 0) next[key] = nextList;
      else delete next[key];
      queuesRef.current = next;
      setQueues(next);
      persistQueueState(next, pausedRef.current);
      return nextList;
    },
    [],
  );

  const setPaused = useCallback((key: string, value: boolean) => {
    const next: Record<string, boolean> = { ...pausedRef.current };
    if (value) next[key] = true;
    else delete next[key];
    pausedRef.current = next;
    setPausedMap(next);
    persistQueueState(queuesRef.current, next);
  }, []);

  /** 这条发送已经收尾：放开铁门，把它从「正在发送中」摘掉 */
  const releaseSend = useCallback(
    (key: string, id: string) => {
      if (inflightRef.current[key] === id) {
        const next: Record<string, string> = { ...inflightRef.current };
        delete next[key];
        inflightRef.current = next;
      }
      applyQueue(key, (list) => list.filter((it) => it.id !== id));
    },
    [applyQueue],
  );

  /**
   * 发下一条。四道门（任何一道都直接 return）：
   * 正在生成 / 这个会话被停止过 / 这个会话已有一条在发送中 / 队列空。
   * 先上锁、再标「发送中」、再发，三步之间不给第二次 effect 留插队窗口。
   */
  const drain = useCallback(
    (key: string) => {
      if (streamingRef.current) return;
      if (pausedRef.current[key]) return;
      if (inflightRef.current[key]) return;
      const head = (queuesRef.current[key] ?? [])[0];
      if (!head) return;
      // 上下文已失效的短指令不自动发：暂停等用户确认（批2）
      if (head.contextLost && !head.ephemeralContext) {
        setPaused(key, true);
        return;
      }

      inflightRef.current = { ...inflightRef.current, [key]: head.id };
      applyQueue(key, (list) => list.map((it) => (it.id === head.id ? { ...it, sending: true } : it)));

      let pending: unknown;
      try {
        pending = sendRef.current(head.content, {
          ephemeralContext: head.ephemeralContext,
          displayContent: head.displayContent,
        });
      } catch (err) {
        console.warn('[MessageQueue] 排队消息没能发出去', err);
        releaseSend(key, head.id);
        return;
      }

      void Promise.resolve(pending)
        .catch((err) => {
          console.warn('[MessageQueue] 排队消息发送失败', err);
        })
        .then(() => {
          // 等一拍：让 React 先把 isStreaming 落地，再判断这条有没有真的开始生成。
          // 只有"发送通道当场就结束了"（例如命令被就地执行、模型守卫拦下）才走到这里：
          // 把它放回队首（不能被静默吞掉），铁门放开，但**绝不自动发下一条** ——
          // 宁可等用户下一次动作，也不许一次回合外连发。
          setTimeout(() => {
            if (inflightRef.current[key] !== head.id) return;
            if (streamingRef.current) return;
            releaseSend(key, head.id);
            applyQueue(key, (list) => [{ ...head, sending: undefined }, ...list]);
          }, 0);
        });
    },
    [applyQueue, releaseSend, setPaused],
  );

  /* 流式开始 = 这一条真的变成了一次生成：铁门交给「流式结束」那一拍。 */
  useEffect(() => {
    streamingRef.current = isStreaming;
    if (!isStreaming) return;
    for (const [key, id] of Object.entries(inflightRef.current)) releaseSend(key, id);
  }, [isStreaming, releaseSend]);

  const queueLength = (queues[sessionKey] ?? []).length;

  /* 流式结束（自然完成，或被停止）时看一次队首；停止时 pausedRef 拦着，队列原样保留。 */
  useEffect(() => {
    if (isStreaming) return;
    drain(sessionKey);
  }, [isStreaming, sessionKey, queueLength, drain]);

  const enqueue = useCallback(
    (raw: string, options?: MessageQueueSendOptions): MessageQueueItem | null => {
      const content = raw.trim();
      if (!content) return null;
      const item: MessageQueueItem = { id: createQueueId(), content, ...options };
      const key = sessionKeyRef.current;
      setPaused(key, false);
      applyQueue(key, (list) => [...list, item]);
      return item;
    },
    [applyQueue, setPaused],
  );

  const update = useCallback(
    (id: string, content: string) => {
      const text = content.trim();
      if (!text) return;
      applyQueue(sessionKeyRef.current, (list) =>
        list.map((it) => (it.id === id ? { ...it, content: text } : it)),
      );
    },
    [applyQueue],
  );

  const remove = useCallback(
    (id: string) => {
      applyQueue(sessionKeyRef.current, (list) => list.filter((it) => it.id !== id));
    },
    [applyQueue],
  );

  const takeForSendNow = useCallback(
    (id: string): MessageQueueItem | null => {
      const key = sessionKeyRef.current;
      const found = (queuesRef.current[key] ?? []).find((it) => it.id === id) ?? null;
      if (!found) return null;
      applyQueue(key, (list) => list.filter((it) => it.id !== id));
      setPaused(key, false);
      return found;
    },
    [applyQueue, setPaused],
  );

  /**
   * 插到队首（「立即发送」在**生成中**的去向）。
   *
   * 用户口径（2026-12-11）：「排队任务立即发送后不要打断原有任务」。
   * 所以这里只调顺序、不停止、不出队：当前这一轮照常写完整，
   * 本轮结束后队列按 FIFO 从队首取出——这一条就是下一条。
   * 真正停止只由停止按钮负责。
   *
   * @returns 是否找到并前移了（找不到返回 false，调用方据此提示）
   */
  const promoteToFront = useCallback(
    (id: string): boolean => {
      const key = sessionKeyRef.current;
      const found = (queuesRef.current[key] ?? []).find((it) => it.id === id);
      if (!found) return false;
      applyQueue(key, (list) => {
        const idx = list.findIndex((it) => it.id === id);
        if (idx <= 0) return list;
        return [list[idx], ...list.slice(0, idx), ...list.slice(idx + 1)];
      });
      // 被停止过（paused）时点「立即发送」也是明确的继续意图
      setPaused(key, false);
      return true;
    },
    [applyQueue, setPaused],
  );

  const markStopped = useCallback(() => {
    setPaused(sessionKeyRef.current, true);
  }, [setPaused]);

  const resume = useCallback(() => {
    setPaused(sessionKeyRef.current, false);
  }, [setPaused]);

  return {
    items: queues[sessionKey] ?? [],
    paused: Boolean(pausedMap[sessionKey]),
    enqueue,
    update,
    remove,
    takeForSendNow,
    promoteToFront,
    markStopped,
    resume,
  };
}

export interface MessageQueuePanelProps {
  items: MessageQueueItem[];
  paused?: boolean;
  onEdit: (id: string, content: string) => void;
  onSendNow: (id: string) => void;
  onDelete: (id: string) => void;
}

/**
 * 排队区：在输入框外部正上方，走布局流、不做绝对定位
 * （只有绝对定位才会跟审批卡片叠在一起；这里靠 DOM 顺序 + flex 列排开）。
 * 层级（从下往上）：输入框 → 排队区 → 审批卡片。空队列时整块不渲染。
 *
 * 折叠（2026-12-11 用户反馈：「排队任务面板增加折叠功能，避免大量排队任务遮挡对话页面」）：
 *   · 条数 ≥ 4 时自动收起一次，只留一行摘要；用户自己点过「展开/收起」之后，
 *     就完全按用户的选择来（不因为又排进一条就自己弹开）。
 *   · 收起只是隐藏列表，队列本身、暂停态、正在发送的那条都不受影响。
 *   · 展开时列表限高 + 内部滚动，避免几十条把页面顶穿。
 */
const QUEUE_AUTO_COLLAPSE_AT = 4;

export function MessageQueuePanel({ items, paused, onEdit, onSendNow, onDelete }: MessageQueuePanelProps) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [collapsed, setCollapsed] = useState(() => items.length >= QUEUE_AUTO_COLLAPSE_AT);
  const cancelRef = useRef(false);
  /** 用户手动点过折叠按钮之后，就不再自动展开/收起 */
  const userToggledRef = useRef(false);
  const listId = useId();

  useEffect(() => {
    if (userToggledRef.current) return;
    setCollapsed(items.length >= QUEUE_AUTO_COLLAPSE_AT);
  }, [items.length]);

  useEffect(() => {
    if (editingId && !items.some((it) => it.id === editingId)) setEditingId(null);
  }, [editingId, items]);

  const startEdit = (item: MessageQueueItem) => {
    cancelRef.current = false;
    setEditingId(item.id);
    setDraft(item.content);
  };

  const commitEdit = (id: string) => {
    if (cancelRef.current) {
      cancelRef.current = false;
      setEditingId(null);
      return;
    }
    onEdit(id, draft);
    setEditingId(null);
  };

  const cancelEdit = () => {
    cancelRef.current = true;
    setEditingId(null);
  };

  /** 收起前先把正在编辑的草稿落盘：input 一旦卸载，那份修改就再也没机会保存 */
  const toggleCollapsed = () => {
    userToggledRef.current = true;
    if (editingId) commitEdit(editingId);
    setCollapsed((prev) => !prev);
  };

  if (items.length === 0) return null;

  return (
    <div
      data-testid="message-queue-panel"
      data-ai-capability="queue"
      data-placement="above-input"
      data-queue-length={items.length}
      data-collapsed={collapsed ? '1' : '0'}
      role="group"
      aria-label={MESSAGE_QUEUE_TITLE}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 'var(--ds-space-1)',
        padding: 'var(--ds-space-2)',
        borderRadius: 'var(--ds-radius-card)',
        border: '1px solid var(--ds-border-subtle)',
        background: 'var(--ds-bg-surface-hover)',
        position: 'relative',
      }}
    >
      <button
        type="button"
        data-testid="message-queue-toggle"
        aria-expanded={!collapsed}
        aria-controls={collapsed ? undefined : listId}
        aria-label={MESSAGE_QUEUE_TOGGLE_LABEL(items.length, collapsed)}
        title={MESSAGE_QUEUE_TOGGLE_LABEL(items.length, collapsed)}
        onClick={toggleCollapsed}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 'var(--ds-space-2)',
          width: '100%',
          margin: 0,
          padding: 0,
          border: 'none',
          background: 'transparent',
          cursor: 'pointer',
          font: 'inherit',
          fontSize: 11,
          textAlign: 'left',
          color: 'var(--ds-text-secondary)',
        }}
      >
        <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>{MESSAGE_QUEUE_TITLE}</span>
        <span data-testid="message-queue-count" style={{ flexShrink: 0, fontVariantNumeric: 'tabular-nums' }}>
          {MESSAGE_QUEUE_COUNT(items.length)}
        </span>
        <span
          data-testid="message-queue-hint"
          style={{
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {collapsed
            ? paused
              ? MESSAGE_QUEUE_FOLDED_PAUSED
              : MESSAGE_QUEUE_PEEK(items[0].content)
            : paused
              ? MESSAGE_QUEUE_PAUSED_HINT
              : MESSAGE_QUEUE_NEXT_HINT}
        </span>
        <span
          style={{
            marginLeft: 'auto',
            flexShrink: 0,
            display: 'flex',
            alignItems: 'center',
            gap: 'var(--ds-space-1)',
            color: 'var(--ds-text-primary)',
          }}
        >
          {collapsed ? MESSAGE_QUEUE_EXPAND : MESSAGE_QUEUE_COLLAPSE}
          <span aria-hidden="true">{collapsed ? '▸' : '▾'}</span>
        </span>
      </button>
      {!collapsed && (
        <ul
          id={listId}
          style={{
            listStyle: 'none',
            margin: 0,
            padding: 0,
            display: 'flex',
            flexDirection: 'column',
            gap: 'var(--ds-space-1)',
            maxHeight: '30vh',
            overflowY: 'auto',
          }}
        >
          {items.map((item, idx) => (
            <li
              key={item.id}
              tabIndex={0}
              data-testid={'message-queue-item-' + idx}
              data-sending={item.sending ? '1' : '0'}
              aria-label={MESSAGE_QUEUE_ROW_LABEL(idx + 1)}
              onKeyDown={(e) => {
                if (editingId === item.id) return;
                if (e.key === 'Delete' || e.key === 'Backspace') {
                  e.preventDefault();
                  onDelete(item.id);
                }
              }}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: 'var(--ds-space-2)',
                padding: 'var(--ds-space-1) var(--ds-space-2)',
                borderRadius: 'var(--ds-radius-control)',
                background: 'var(--ds-bg-surface)',
                fontSize: 12,
                color: 'var(--ds-text-primary)',
              }}
            >
            <span aria-hidden="true" style={{ flexShrink: 0, color: 'var(--ds-text-tertiary)', fontVariantNumeric: 'tabular-nums' }}>
              {'#' + (idx + 1)}
            </span>
            {editingId === item.id ? (
              <input
                autoFocus
                aria-label={MESSAGE_QUEUE_EDIT_LABEL}
                data-testid={'message-queue-edit-' + idx}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onBlur={() => commitEdit(item.id)}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing || (e as any).isComposing) return;
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    commitEdit(item.id);
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    cancelEdit();
                  }
                }}
                style={{
                  flex: 1,
                  minWidth: 0,
                  padding: '2px 6px',
                  borderRadius: 'var(--ds-radius-small)',
                  border: '1px solid var(--ds-interactive-bg)',
                  background: 'var(--ds-bg-surface)',
                  color: 'var(--ds-text-primary)',
                  fontSize: 'inherit',
                  fontFamily: 'inherit',
                }}
              />
            ) : (
              <span
                data-testid={'message-queue-text-' + idx}
                title={item.content}
                style={{
                  flex: 1,
                  minWidth: 0,
                  display: '-webkit-box',
                  WebkitLineClamp: 2,
                  WebkitBoxOrient: 'vertical',
                  overflow: 'hidden',
                  overflowWrap: 'anywhere',
                  lineHeight: 1.5,
                }}
              >
                {item.content}
                {item.contextLost && !item.ephemeralContext && (
                  <span style={{ display: 'block', color: 'var(--ds-status-warning-fg)', fontSize: 11 }}>
                    上下文已失效，发送前请确认内容
                  </span>
                )}
              </span>
            )}
            {item.sending ? (
              <span style={{ flexShrink: 0, color: 'var(--ds-text-secondary)', fontSize: 11 }}>
                {MESSAGE_QUEUE_SENDING}
              </span>
            ) : (
              <span style={{ display: 'flex', alignItems: 'center', gap: 'var(--ds-space-1)', flexShrink: 0 }}>
                <QueueAction
                  testId={'message-queue-edit-btn-' + idx}
                  label={MESSAGE_QUEUE_EDIT}
                  ariaLabel={MESSAGE_QUEUE_EDIT_LABEL}
                  onClick={() => startEdit(item)}
                />
                <QueueAction
                  testId={'message-queue-send-now-' + idx}
                  label={MESSAGE_QUEUE_SEND_NOW}
                  ariaLabel={MESSAGE_QUEUE_SEND_NOW_LABEL}
                  onClick={() => onSendNow(item.id)}
                />
                <QueueAction
                  testId={'message-queue-delete-' + idx}
                  label={MESSAGE_QUEUE_DELETE}
                  ariaLabel={MESSAGE_QUEUE_DELETE_LABEL}
                  tone="danger"
                  onClick={() => onDelete(item.id)}
                />
              </span>
            )}
          </li>
        ))}
        </ul>
      )}
      {!collapsed && editingId !== null && (
        <div data-testid="message-queue-edit-hint" style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
          {MESSAGE_QUEUE_EDIT_HINT}
        </div>
      )}
    </div>
  );
}

function QueueAction({
  testId,
  label,
  ariaLabel,
  tone,
  onClick,
}: {
  testId: string;
  label: string;
  ariaLabel: string;
  tone?: 'danger';
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      data-testid={testId}
      aria-label={ariaLabel}
      title={ariaLabel}
      onClick={onClick}
      style={{
        padding: '1px 6px',
        borderRadius: 'var(--ds-radius-small)',
        border: '1px solid var(--ds-border-subtle)',
        background: 'transparent',
        color: tone === 'danger' ? 'var(--ds-status-error-fg)' : 'var(--ds-text-secondary)',
        fontSize: 11,
        lineHeight: 1.6,
        cursor: 'pointer',
        fontFamily: 'inherit',
      }}
    >
      {label}
    </button>
  );
}
