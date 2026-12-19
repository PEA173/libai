// @vitest-environment jsdom
/**
 * T-354 —— 消息排队（对齐 DSH 本体）
 *
 * 用户原话：「优化全局的任务排队，我发现与dsh本体的完全不同」。
 * 本文件锁住交付里的每一条（a–j），每条都真跑，不靠源码看着像：
 *   a. 生成中 Enter ⇒ 入队且**不**立即发送；
 *   b. 同毫秒连发 3 条 ⇒ 三个 id 互不相同（防 Date.now 撞 id）；
 *   c. 当前生成结束后**只发一条**（防并发重入双发）；
 *   d. 严格 FIFO；
 *   e. Ctrl+Enter ⇒ **只入队、不停止**（T-441 改口径：内核没有 steer 通道，禁止「先 stop 再 send」）；
 *   f. 队列项编辑生效；Esc 取消不改；
 *   g. 单条「立即发送」只取出那一条；
 *   h. 停止生成后队列仍在；切换会话队列隔离；
 *   i. 布局：队列在输入框上方、走布局流（不与审批卡片重叠）、空队列整块不渲染；
 *   j. 文案来自 plainCopy、尺寸/颜色走令牌、id 不碰 Date.now。
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { useCallback, useState } from 'react';
import { render, cleanup, act, fireEvent, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import {
  useMessageQueue,
  createQueueId,
  runInterruptSend,
  MessageQueuePanel,
  type MessageQueueApi,
  type MessageQueueItem,
} from './GlobalAIAssistant.queue';

const SRC = resolve(__dirname, '..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');
/** 只看真正会执行的代码：注释里允许写内部叫法与旧实现对比 */
const stripComments = (src: string) =>
  src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');

beforeEach(() => {
  // 队列持久化落地后必须隔离存储，否则同 sessionKey 跨用例累积（批2 B19）
  try { localStorage.removeItem('lzh:message-queue:v1'); } catch { /* ignore */ }
});

afterEach(async () => {
  cleanup();
  try { localStorage.removeItem('lzh:message-queue:v1'); } catch { /* ignore */ }
  await new Promise((r) => setTimeout(r, 0));
});

/**
 * 一台会真的「进入生成」的台架：
 * send 被调用时立刻把 isStreaming 打上（与真实 sendMessage 一致），
 * 测试用 endTurn() 手动结束这一轮 —— 只有这样才测得出「结束后只发一条」。
 */
interface Harness {
  queue: MessageQueueApi | null;
  sends: string[];
  sendOptions: Array<{ ephemeralContext?: string; displayContent?: string } | undefined>;
  endTurn: () => void;
  startTurn: () => void;
  switchSession: (key: string) => void;
}

function renderQueueHarness(opts?: {
  sessionKey?: string;
  streaming?: boolean;
  streamOnSend?: boolean;
  /** send 立刻返回（发送通道当场收尾），用来测"不许静默吞掉排队消息、也不许连发" */
  settleImmediately?: boolean;
}) {
  const harness: Harness = {
    queue: null,
    sends: [],
    sendOptions: [],
    endTurn: () => {},
    startTurn: () => {},
    switchSession: () => {},
  };

  function HarnessView() {
    const [streaming, setStreaming] = useState(opts?.streaming ?? false);
    const [sessionKey, setSessionKey] = useState(opts?.sessionKey ?? 's1');
    harness.endTurn = () => setStreaming(false);
    harness.startTurn = () => setStreaming(true);
    harness.switchSession = (key: string) => setSessionKey(key);
    const streamOnSend = opts?.streamOnSend !== false;
    const settleImmediately = opts?.settleImmediately === true;
    const send = useCallback((content: string, options?: { ephemeralContext?: string; displayContent?: string }) => {
      harness.sends.push(content);
      harness.sendOptions.push(options);
      if (streamOnSend) setStreaming(true);
      // 真实的这一轮会一直跑到结束；这里用永不 resolve 的 Promise 表示「还在生成」
      if (settleImmediately) return Promise.resolve();
      return new Promise<void>(() => {});
    }, [streamOnSend, settleImmediately]);
    harness.queue = useMessageQueue({ sessionKey, isStreaming: streaming, send });
    return null;
  }

  render(<HarnessView />);
  return harness;
}

const contents = (api: MessageQueueApi | null) => (api?.items ?? []).map((it) => it.content);

describe('百书熔炉长上下文排队', () => {
  it('章节正文与展示文案随队列保留，自动发送时不丢', async () => {
    const h = renderQueueHarness({ streaming: true, streamOnSend: false });
    act(() => {
      h.queue!.enqueue('开始熔炼', { ephemeralContext: '第一章完整正文', displayContent: '开始熔炼（已附章节）' });
    });
    expect(h.sends).toEqual([]);
    act(() => { h.endTurn(); });
    await waitFor(() => expect(h.sends).toEqual(['开始熔炼']));
    expect(h.sendOptions[0]).toMatchObject({
      ephemeralContext: '第一章完整正文',
      displayContent: '开始熔炼（已附章节）',
    });
  });
});

describe('a 生成中入队：不立即发送', () => {
  it('生成中按 Enter ⇒ 进队列、send 一次都没调用', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('第二条想法');
    });
    expect(h.sends).toEqual([]);
    expect(contents(h.queue)).toEqual(['第二条想法']);
    expect(h.queue!.items[0].sending).toBeFalsy();
  });
});

describe('b id 稳定唯一：同毫秒连发不撞', () => {
  it('同一个 act 里连发 3 条（必然同一毫秒）⇒ id 互不相同', () => {
    const h = renderQueueHarness({ streaming: true });
    const ids: string[] = [];
    act(() => {
      ids.push(createQueueId(), createQueueId(), createQueueId());
      h.queue!.enqueue('一');
      h.queue!.enqueue('二');
      h.queue!.enqueue('三');
    });
    const all = [...ids, ...h.queue!.items.map((it) => it.id)];
    expect(all).toHaveLength(6);
    expect(new Set(all).size).toBe(6);
  });

  it('旧写法（用 Date.now 拼 id）已经彻底不在队列模块里', () => {
    const src = stripComments(read('components/GlobalAIAssistant.queue.tsx'));
    expect(src).not.toContain('Date.now');
  });
});

describe('c 一轮结束只发一条（防并发重入双发）', () => {
  it('队列 2 条：生成结束 ⇒ 只发队首，另一条留在队里', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
    });
    expect(h.sends).toEqual([]);
    act(() => h.endTurn());
    expect(h.sends).toEqual(['A']);
    expect(contents(h.queue)).toEqual(['B']);
  });

  it('一次结束只发一条：发送通道当场收尾（还没进生成）时，effect 第二拍被"发送中"铁门挡住，绝不再连发', async () => {
    // streamOnSend:false = 这条发出去之后 isStreaming 还没落地（最短的那段真空期）
    const h = renderQueueHarness({ streaming: true, streamOnSend: false });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
    });
    act(() => h.endTurn());
    // 闸门打开的这一拍：队列长度变了，effect 会再跑一次 —— 必须被铁门挡住
    await act(async () => {
      await new Promise((r) => setTimeout(r, 5));
    });
    // 只发了一条；且这一条仍挂在队首标着「发送中」（还没确认进入生成，不许从界面消失）
    expect(h.sends).toEqual(['A']);
    expect(contents(h.queue)).toEqual(['A', 'B']);
    expect(h.queue!.items[0].sending).toBe(true);
    expect(h.queue!.items[1].sending).toBeFalsy();
  });

  it('发送通道当场收尾（根本没进生成）⇒ 这条被放回队首，不静默丢掉，也不连发下一条', async () => {
    const h = renderQueueHarness({ streaming: true, streamOnSend: false, settleImmediately: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
    });
    act(() => h.endTurn());
    await act(async () => {
      await new Promise((r) => setTimeout(r, 10));
    });
    expect(h.sends).toEqual(['A']);
    expect(contents(h.queue)).toEqual(['A', 'B']);
    expect(h.queue!.items[0].sending).toBeFalsy();
  });
});

describe('d 严格 FIFO', () => {
  it('3 条排队 ⇒ 发送顺序就是入队顺序，一条一条来', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('第一');
      h.queue!.enqueue('第二');
      h.queue!.enqueue('第三');
    });
    act(() => h.endTurn());
    expect(h.sends).toEqual(['第一']);
    act(() => h.endTurn());
    expect(h.sends).toEqual(['第一', '第二']);
    act(() => h.endTurn());
    expect(h.sends).toEqual(['第一', '第二', '第三']);
    expect(contents(h.queue)).toEqual([]);
  });
});

/* 旧契约（T-354）：Ctrl+Enter = 先 stop（abort）再 send —— 按一下就把已经写出来的回答弄丢。
   新契约（T-441）：本体把插话做成 steer（塞进仍在跑的那一轮）。当前内核**没有** steer 通道
   （一轮 = 一次 HTTP 流式请求，服务端没有追加通道），于是退回本体的另一半语义：
   **只入队、不停止**。停止只由停止按钮负责。
   所以 runInterruptSend 的依赖里根本没有 stop 可传 —— 传了连编译都过不去，这是刻意的。 */
describe('e Ctrl+Enter = 只入队（不停止当前这一轮）', () => {
  it('生成中：这条进队列，当前这轮不被打断（没有 stop 通道可调）', () => {
    const enqueue = vi.fn();
    const send = vi.fn();
    const outcome = runInterruptSend({ isStreaming: true, enqueue, send }, '  插一句  ');
    expect(outcome).toBe('queued');
    expect(enqueue).toHaveBeenCalledWith('插一句');
    // 生成中绝不直接发：直接发就是老路「先 stop 再 send」的那一半
    expect(send).not.toHaveBeenCalled();
  });

  it('没在生成时：直接发，不经过队列', () => {
    const enqueue = vi.fn();
    const send = vi.fn();
    expect(runInterruptSend({ isStreaming: false, enqueue, send }, '普通一条')).toBe('sent');
    expect(enqueue).not.toHaveBeenCalled();
    expect(send).toHaveBeenCalledWith('普通一条');
  });

  it('空内容不入队、也不发', () => {
    const enqueue = vi.fn();
    const send = vi.fn();
    expect(runInterruptSend({ isStreaming: true, enqueue, send }, '   ')).toBe('ignored');
    expect(enqueue).not.toHaveBeenCalled();
    expect(send).not.toHaveBeenCalled();
  });

  it('真接线：Ctrl/Cmd+Enter → 群聊分流 → 单模型那条只入队；停止只归停止按钮', () => {
    /* T-375：Enter 的提交语义搬进了共享输入卡 ComposerBar（三处面板同一份），
       面板里不再有那段 if (e.ctrlKey || e.metaKey) 的 keydown 块。
       T-385：手势也不能直接接到 interruptAndSend —— 那条路是 sendMessage（单模型），
       群聊里插的话会落进错的会话。面板接的是 group-aware 的 interruptFromComposer。
       T-441：这条链上**不许**再出现 stop —— 三段一起验，任何一段松了都算断线：
         面板段 —— onInterrupt 接到 interruptFromComposer，且它内部按 isGroupMode 分流；
         插话段 —— 单模型那条走 runInterruptSend，依赖里只有 enqueue / send，没有 stop；
         输入卡段 —— Ctrl/Cmd+Enter 在生成中被解析成 'interrupt' 并调到 onInterrupt。 */
    const panel = read('components/GlobalAIAssistant.tsx');
    const composer = read('components/ai/ComposerBar.tsx');
    const queueSrc = read('components/GlobalAIAssistant.queue.tsx');
    // 面板段：群聊分流包装 → 两条通道各就各位
    expect(panel).toContain('onInterrupt={interruptFromComposer}');
    expect(panel).not.toContain('onInterrupt={interruptAndSend}');
    const wrapper = panel.slice(panel.indexOf('const interruptFromComposer = useCallback('));
    const wrapperBody = wrapper.slice(0, 700);
    expect(wrapperBody).toContain('runComposerInterrupt(');
    expect(wrapperBody).toContain('isGroupMode: stateRef.current.isGroupMode');
    expect(wrapperBody).toContain('sendGroup: (t: string) => {');
    expect(wrapperBody).toContain('void sendGroupMessage(t);');
    // 插话段：单模型那条 = 只入队（enqueue → sendMessage 走队列），绝不先停
    const interruptFn = panel.slice(panel.indexOf('const interruptAndSend = useCallback('));
    const interruptBody = interruptFn.slice(0, 900);
    expect(interruptBody).toContain('runInterruptSend(');
    expect(interruptBody).toContain('enqueue:');
    expect(interruptBody).not.toContain('stopGeneration');
    expect(interruptBody).not.toContain('stop:');
    // 纯函数层也没有 stop/abort 通道（禁止「先 stop 再 send」写在这一层）
    const pure = stripComments(queueSrc);
    const pureBody = pure.slice(pure.indexOf('export function runInterruptSend(')).slice(0, 900);
    expect(pureBody).toContain('deps.enqueue(text)');
    expect(pureBody).not.toContain('stop');
    expect(pureBody).not.toContain('abort');
    // 停止只由停止按钮负责（这条链路没被拆掉）
    expect(panel).toContain('onStop={handleStopClick}');
    const stopClickFn = panel.slice(panel.indexOf('const handleStopClick = useCallback('));
    expect(stopClickFn.slice(0, 400)).toContain('stopGeneration()');
    const stopFn = panel.slice(panel.indexOf('const stopGeneration = useCallback('));
    expect(stopFn.slice(0, 1200)).toContain('abortControllerRef.current.abort()');
    // 输入卡段：生成中 Ctrl/Cmd+Enter = 走 onInterrupt（该面板把它接到「只入队」那条）
    expect(composer).toContain("if (e.ctrlKey || e.metaKey) return busy ? 'interrupt' : 'send';");
    expect(composer).toContain('(onInterrupt ?? onEnqueue)(trimmed)');
  });
});

describe('f 队列项编辑：Enter 保存、Esc 取消', () => {
  const items: MessageQueueItem[] = [
    { id: 'q1', content: '第一条内容' },
    { id: 'q2', content: '第二条内容' },
  ];

  function renderPanel() {
    const onEdit = vi.fn();
    const onSendNow = vi.fn();
    const onDelete = vi.fn();
    render(<MessageQueuePanel items={items} onEdit={onEdit} onSendNow={onSendNow} onDelete={onDelete} />);
    return { onEdit, onSendNow, onDelete };
  }

  it('点编辑 ⇒ 就地变成输入框，Enter 保存改后的内容', () => {
    const { onEdit } = renderPanel();
    fireEvent.click(screen.getByTestId('message-queue-edit-btn-0'));
    const input = screen.getByTestId('message-queue-edit-0') as HTMLInputElement;
    expect(input.value).toBe('第一条内容');
    fireEvent.change(input, { target: { value: '改过的内容' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onEdit).toHaveBeenCalledWith('q1', '改过的内容');
    expect(screen.queryByTestId('message-queue-edit-0')).toBeNull();
  });

  it('Esc 取消 ⇒ onEdit 一次都不调用，原文还在', () => {
    const { onEdit } = renderPanel();
    fireEvent.click(screen.getByTestId('message-queue-edit-btn-0'));
    const input = screen.getByTestId('message-queue-edit-0') as HTMLInputElement;
    fireEvent.change(input, { target: { value: '不该生效' } });
    fireEvent.keyDown(input, { key: 'Escape' });
    expect(onEdit).not.toHaveBeenCalled();
    expect(screen.getByTestId('message-queue-text-0').textContent).toBe('第一条内容');
  });

  it('hook 层：编辑只改这一条，顺序不变', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
    });
    const firstId = h.queue!.items[0].id;
    act(() => h.queue!.update(firstId, 'A 改过'));
    expect(contents(h.queue)).toEqual(['A 改过', 'B']);
  });
});

describe('g 单条「立即发送」', () => {
  it('面板：点第 2 条的立即发送 ⇒ 只把这一条报给上层', () => {
    const onSendNow = vi.fn();
    render(
      <MessageQueuePanel
        items={[
          { id: 'q1', content: '一' },
          { id: 'q2', content: '二' },
        ]}
        onEdit={() => {}}
        onSendNow={onSendNow}
        onDelete={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId('message-queue-send-now-1'));
    expect(onSendNow).toHaveBeenCalledTimes(1);
    expect(onSendNow).toHaveBeenCalledWith('q2');
  });

  it('hook：takeForSendNow 只取出这一条，其余原顺序留着', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
      h.queue!.enqueue('C');
    });
    const target = h.queue!.items[1];
    let taken: MessageQueueItem | null = null;
    act(() => {
      taken = h.queue!.takeForSendNow(target.id);
    });
    expect((taken as MessageQueueItem | null)!.content).toBe('B');
    expect(contents(h.queue)).toEqual(['A', 'C']);
  });

  it('hook：promoteToFront 插到队首但不丢、不打断当前这一轮（2026-12-11 口径）', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
      h.queue!.enqueue('C');
    });
    const target = h.queue!.items[2];
    let moved = false;
    act(() => {
      moved = h.queue!.promoteToFront(target.id);
    });
    expect(moved).toBe(true);
    // 三条都还在，只是 C 排到了最前
    expect(contents(h.queue)).toEqual(['C', 'A', 'B']);
    // 关键：没有把任何一条发出去（生成中不发 == 不打断）
    expect(h.sends).toEqual([]);
  });

  it('Delete 键删除当前焦点那条', () => {
    const onDelete = vi.fn();
    render(
      <MessageQueuePanel
        items={[{ id: 'q1', content: '焦点在这' }]}
        onEdit={() => {}}
        onSendNow={() => {}}
        onDelete={onDelete}
      />,
    );
    fireEvent.keyDown(screen.getByTestId('message-queue-item-0'), { key: 'Delete' });
    expect(onDelete).toHaveBeenCalledWith('q1');
  });
});

describe('h 停止保留队列；会话之间队列隔离', () => {
  it('点停止 ⇒ 队列一条不少，且不会自动开始下一轮', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
      h.queue!.enqueue('B');
    });
    act(() => h.queue!.markStopped());
    act(() => h.endTurn());
    expect(h.sends).toEqual([]);
    expect(contents(h.queue)).toEqual(['A', 'B']);
    expect(h.queue!.paused).toBe(true);
  });

  it('停止后用户继续说话（resume）⇒ 下一轮结束后队列继续走', () => {
    const h = renderQueueHarness({ streaming: true });
    act(() => {
      h.queue!.enqueue('A');
    });
    act(() => h.queue!.markStopped());
    act(() => h.queue!.resume());
    act(() => h.endTurn());
    expect(h.sends).toEqual(['A']);
  });

  it('切换会话 ⇒ 各看各的队列，切回来原队列还在', () => {
    const h = renderQueueHarness({ streaming: true, sessionKey: 's1' });
    act(() => {
      h.queue!.enqueue('s1 的消息');
    });
    act(() => h.switchSession('s2'));
    expect(contents(h.queue)).toEqual([]);
    act(() => {
      h.queue!.enqueue('s2 的消息');
    });
    expect(contents(h.queue)).toEqual(['s2 的消息']);
    act(() => h.switchSession('s1'));
    expect(contents(h.queue)).toEqual(['s1 的消息']);
  });
});

describe('i 布局：在输入框上方、走布局流、空队列不渲染', () => {
  it('空队列 ⇒ 整块不渲染（没有空白条）', () => {
    const { container } = render(
      <MessageQueuePanel items={[]} onEdit={() => {}} onSendNow={() => {}} onDelete={() => {}} />,
    );
    expect(container.innerHTML).toBe('');
  });

  it('队列区不做绝对定位（不与审批卡片重叠），并标明自己在输入区上方', () => {
    render(
      <MessageQueuePanel
        items={[{ id: 'q1', content: '一' }]}
        onEdit={() => {}}
        onSendNow={() => {}}
        onDelete={() => {}}
      />,
    );
    const panel = screen.getByTestId('message-queue-panel');
    expect(panel.getAttribute('data-placement')).toBe('above-input');
    expect(['absolute', 'fixed', 'sticky']).not.toContain(panel.style.position);
  });

  it('全局面板的 DOM 顺序：审批卡片 → 排队区 → 输入区，排队区在 composer 槽里（输入框外部）', () => {
    const src = read('components/GlobalAIAssistant.tsx') + read('components/ai/assistant/AssistantComposerArea.tsx');
    const composerAt = src.indexOf('composer={');
    const approvalAt = src.indexOf('data-testid="agent-action-dock-stack"');
    const queueAt = src.indexOf('<MessageQueuePanel');
    // T-375：输入卡本体是共享的 ComposerBar（testid 落在它上面）
    const composerRowAt = src.indexOf('testId="global-composer"');
    expect(composerAt).toBeGreaterThan(-1);
    expect(approvalAt).toBeGreaterThan(composerAt);
    expect(queueAt).toBeGreaterThan(approvalAt);
    expect(composerRowAt).toBeGreaterThan(queueAt);
  });

  it('队列项最多两行、超出省略', () => {
    const src = read('components/GlobalAIAssistant.queue.tsx');
    expect(src).toContain('WebkitLineClamp: 2');
    expect(src).toContain("WebkitBoxOrient: 'vertical'");
  });
});

describe('j 文案与令牌', () => {
  it('文案只在 plainCopy 里定义，排队组件只引用常量', () => {
    const src = stripComments(read('components/GlobalAIAssistant.queue.tsx'));
    expect(src).toContain("from '@/design-system/copy/plainCopy'");
    expect(src).toContain('MESSAGE_QUEUE_NEXT_HINT');
    expect(src).not.toContain('下一条将在当前回复结束后发送');
    expect(src).not.toContain('立即发送');
    expect(src).not.toContain('排队中');
  });

  it('颜色/尺寸走设计令牌：排队组件里没有硬编码颜色', () => {
    const src = read('components/GlobalAIAssistant.queue.tsx');
    expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(src).not.toMatch(/rgba?\(\s*\d/);
    expect(src).toContain('var(--ds-space-2)');
    expect(src).toContain('var(--ds-text-secondary)');
  });
});
