// @vitest-environment jsdom
/**
 * T-385 —— 「Ctrl/Cmd+Enter = 插话」这条链的**行为**闸门（真挂载 + 真 keydown）。
 *
 * 为什么要有它：T-375 把 Enter 的语义从面板搬进共享输入卡 ComposerBar 之后，
 * 这一段只剩两处「源码字符串包含」的断言（面板里有 onInterrupt={interruptAndSend}、
 * 输入卡里有 resolveComposerKey 那行字面量）。字符串能证明"写了"，证明不了"按下去真走那条路"：
 * busy 传错、onInterrupt 与 onEnqueue 对调、分支写成 else-if 吃掉——字符串一个都不会变短。
 * 所以这里真挂载输入卡、真发 keydown，用回调桩判语义（谁被调用、带什么参数）。
 *
 * 锁四件事：
 *   a. 生成中 Ctrl+Enter ⇒ onInterrupt（不是入队、也不是直接再发）；
 *   b. 生成中 Cmd+Enter（macOS 习惯键）同义；
 *   c. 空闲 Ctrl+Enter ⇒ onSend（插话通道只对"正在生成"有意义）；
 *   d. 没有插话通道的面板（不传 onInterrupt）⇒ 退化为 onEnqueue，字不许丢。
 * 另加源码断言把「面板段」接上（面板 → interruptFromComposer → runComposerInterrupt），
 * 与本文件的运行时断言合成整条链。f 段是 T-385 补的群聊边角：群聊里 Ctrl+Enter 必须与
 * Enter 同义（sendGroupMessage），不许落进单模型那条路。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { ComposerBar } from '@/components/ai/ComposerBar';
import { runComposerInterrupt } from '../GlobalAIAssistant.queue';

const SRC = resolve(__dirname, '../..');
const read = (rel: string) => readFileSync(resolve(SRC, rel), 'utf-8');

function mount(opts: { busy: boolean; withInterrupt?: boolean; text?: string }) {
  const onSend = vi.fn();
  const onEnqueue = vi.fn();
  const onInterrupt = vi.fn();
  const utils = render(
    <ComposerBar
      value={opts.text ?? '插一句：这里改成第三人称'}
      onChange={() => {}}
      onSend={onSend}
      onEnqueue={onEnqueue}
      onInterrupt={opts.withInterrupt === false ? undefined : onInterrupt}
      busy={opts.busy}
      placeholder="问点什么"
      isDark={false}
      inputTestId="t385-input"
    />,
  );
  return { ...utils, onSend, onEnqueue, onInterrupt };
}

describe('a/b 生成中 Ctrl/Cmd+Enter = 插话（打断当前这轮再发）', () => {
  it('Ctrl+Enter：只走 onInterrupt，参数是输入框里那一段原文', () => {
    const h = mount({ busy: true });
    fireEvent.keyDown(h.getByTestId('t385-input'), { key: 'Enter', ctrlKey: true });
    expect(h.onInterrupt).toHaveBeenCalledTimes(1);
    expect(h.onInterrupt).toHaveBeenCalledWith('插一句：这里改成第三人称');
    // 插话不是"排队等这轮结束"，也不是"再发一条"——两条通道都不许同时响
    expect(h.onEnqueue).not.toHaveBeenCalled();
    expect(h.onSend).not.toHaveBeenCalled();
  });

  it('Cmd+Enter（macOS 的 metaKey）与 Ctrl+Enter 等价', () => {
    const h = mount({ busy: true });
    fireEvent.keyDown(h.getByTestId('t385-input'), { key: 'Enter', metaKey: true });
    expect(h.onInterrupt).toHaveBeenCalledWith('插一句：这里改成第三人称');
    expect(h.onSend).not.toHaveBeenCalled();
    expect(h.onEnqueue).not.toHaveBeenCalled();
  });

  it('生成中的纯 Enter 仍是入队（插话不许把排队这条路顶掉）', () => {
    const h = mount({ busy: true });
    fireEvent.keyDown(h.getByTestId('t385-input'), { key: 'Enter' });
    expect(h.onEnqueue).toHaveBeenCalledWith('插一句：这里改成第三人称');
    expect(h.onInterrupt).not.toHaveBeenCalled();
  });
});

describe('c 空闲时 Ctrl+Enter = 直接发（插话通道只对"正在生成"有意义）', () => {
  it('没在生成：走 onSend，不碰 onInterrupt', () => {
    const h = mount({ busy: false });
    fireEvent.keyDown(h.getByTestId('t385-input'), { key: 'Enter', ctrlKey: true });
    expect(h.onSend).toHaveBeenCalledWith('插一句：这里改成第三人称');
    expect(h.onInterrupt).not.toHaveBeenCalled();
    expect(h.onEnqueue).not.toHaveBeenCalled();
  });
});

describe('d 没有插话通道的面板：Ctrl+Enter 退化为入队，字不丢', () => {
  it('不传 onInterrupt 时仍然把这段文字交出去（入队），不是静默吞掉', () => {
    const h = mount({ busy: true, withInterrupt: false });
    fireEvent.keyDown(h.getByTestId('t385-input'), { key: 'Enter', ctrlKey: true });
    expect(h.onEnqueue).toHaveBeenCalledWith('插一句：这里改成第三人称');
    expect(h.onSend).not.toHaveBeenCalled();
  });
});

describe('f 群聊：生成中 Ctrl+Enter 与 Enter 同义（不许落进单模型那条路）', () => {
  /* 为什么要有这一段：插话（interruptAndSend）只会走 sendMessage —— 那是单模型那条。
     T-354 的原始口径是「群聊里 Ctrl+Enter 与 Enter 同义」（旧面板 && !state.isGroupMode 守卫）；
     T-375 把键位搬进共享件后，共享件只知道 busy、不知道群聊，守卫没人接 ——
     群聊生成中插的那句话会落进单模型会话（发到错的地方）。这里真挂载输入卡、
     真发 keydown，用两个通道桩断言"到底走了哪条"。 */
  function mountGroupChat(isGroupMode: boolean) {
    const sendGroup = vi.fn(); // 桩 sendGroupMessage（群聊通道）
    const sendSingle = vi.fn(); // 桩 interruptAndSend（内部走 sendMessage，单模型通道）
    const onSend = vi.fn();
    const onEnqueue = vi.fn();
    const utils = render(
      <ComposerBar
        value="群聊里插一句：换个说法"
        onChange={() => {}}
        onSend={onSend}
        onEnqueue={onEnqueue}
        onInterrupt={(t) => runComposerInterrupt(
          { isGroupMode, sendGroup, interruptAndSend: sendSingle },
          t,
        )}
        busy
        placeholder="问点什么"
        isDark={false}
        inputTestId="t385-group-input"
      />,
    );
    return { ...utils, sendGroup, sendSingle, onSend, onEnqueue };
  }

  it('群聊 + 生成中 + Ctrl+Enter ⇒ 只调 sendGroupMessage，sendMessage 那条一次都没调', () => {
    const h = mountGroupChat(true);
    fireEvent.keyDown(h.getByTestId('t385-group-input'), { key: 'Enter', ctrlKey: true });
    expect(h.sendGroup).toHaveBeenCalledTimes(1);
    expect(h.sendGroup).toHaveBeenCalledWith('群聊里插一句：换个说法');
    expect(h.sendSingle).not.toHaveBeenCalled();
    // 别的通道也不许跟着响（插话不是入队、不是再发一条）
    expect(h.onSend).not.toHaveBeenCalled();
    expect(h.onEnqueue).not.toHaveBeenCalled();
  });

  it('同一按键在非群聊里走插话（分组本身就是判据，不是把插话整体关掉）', () => {
    const h = mountGroupChat(false);
    fireEvent.keyDown(h.getByTestId('t385-group-input'), { key: 'Enter', ctrlKey: true });
    expect(h.sendSingle).toHaveBeenCalledWith('群聊里插一句：换个说法');
    expect(h.sendGroup).not.toHaveBeenCalled();
  });

  it('空白内容两种模式下都不发（不留一条空消息给任何通道）', () => {
    expect(runComposerInterrupt({ isGroupMode: true, sendGroup: vi.fn(), interruptAndSend: vi.fn() }, '   ')).toBe('ignored');
    expect(runComposerInterrupt({ isGroupMode: false, sendGroup: vi.fn(), interruptAndSend: vi.fn() }, '')).toBe('ignored');
  });
});

describe('e 面板段：插话手势接到群聊分流包装 / 停止接到 stopGeneration', () => {
  it('全局面板把 onInterrupt 接到群聊分流包装、onStop 接到 handleStopClick', () => {
    const panel = read('components/GlobalAIAssistant.tsx');
    // T-385：手势接的是 group-aware 包装（群聊 → sendGroupMessage），不是裸的 interruptAndSend
    expect(panel).toContain('onInterrupt={interruptFromComposer}');
    expect(panel).not.toContain('onInterrupt={interruptAndSend}');
    expect(panel).toContain('onStop={handleStopClick}');
    // 契约变化（T-442）：生成中按 Ctrl+Enter 不再 stop、也不再绕过队列，只入队一句
    // （用户裁定：插话不许打断当前轮）。旧断言要求 stopGeneration() + bypassQueue:true，已作废。
    const fn = panel.slice(panel.indexOf('const interruptAndSend = useCallback('));
    const body = fn.slice(0, 600);
    expect(body).not.toContain('stopGeneration()');
    expect(body).toContain('runInterruptSend');
  });
});
