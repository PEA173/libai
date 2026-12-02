// @vitest-environment jsdom
/**
 * T-442 ② · Ctrl+Enter = steer：不打断当前轮
 *
 * 用户原话：「Ctrl+Enter = steer：不打断当前轮；内核暂不支持 steer 就**只入队不停止**，
 * 并在报告说明卡点。**禁止**「先 stop 再 send」。」
 *
 * 这条用**真挂载**验，不看源码像不像：把共享输入卡 ComposerBar 按面板的真实接法接起来
 * （onInterrupt → 群聊分流 → 单模型那条 → runInterruptSend），在生成中按一次真的
 * Ctrl+Enter，断言「这句话进了队列、这一轮没被停、也没有当场再发一条」。
 *
 * 卡点（写进报告的同一句）：内核一轮 = 一次 HTTP 流式请求，服务端没有「往在跑的这一轮
 * 追加一句话」的入口，所以真正的 steer 做不到；这里退回本体的另一半语义（只入队）。
 */
import { describe, it, expect } from 'vitest';
import { useState } from 'react';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import ComposerBar, { AI_COMPOSER_INPUT_TESTID } from '../ComposerBar';
import { runInterruptSend, runComposerInterrupt } from '../../GlobalAIAssistant.queue';
import { COMPOSER_HINT_QUEUED } from '../../../design-system/copy/plainCopy';

interface Wiring {
  enqueued: string[];
  sent: string[];
  stopped: number;
}

/** 面板里的真实接法：onInterrupt → 群聊分流 → 单模型那条 → runInterruptSend */
function PanelComposer({ busy, wiring }: { busy: boolean; wiring: Wiring }) {
  const [value, setValue] = useState('插一句');
  const enqueue = (text: string) => { wiring.enqueued.push(text); };
  const send = (text: string) => { wiring.sent.push(text); };
  const onStop = () => { wiring.stopped += 1; };
  const interruptAndSend = (text: string) => {
    runInterruptSend({ isStreaming: busy, enqueue, send }, text);
  };
  const onInterrupt = (text: string) => {
    runComposerInterrupt(
      { isGroupMode: false, sendGroup: (t) => { wiring.sent.push(t); }, interruptAndSend },
      text,
    );
  };
  return (
    <ComposerBar
      value={value}
      onChange={setValue}
      onSend={send}
      onEnqueue={enqueue}
      onInterrupt={onInterrupt}
      onStop={onStop}
      busy={busy}
      placeholder="说点什么"
      isDark={false}
    />
  );
}

const wiring = (): Wiring => ({ enqueued: [], sent: [], stopped: 0 });
const input = () => screen.getByTestId(AI_COMPOSER_INPUT_TESTID) as HTMLTextAreaElement;

describe('T-442 ② Ctrl+Enter 在生成中只能入队（真挂载输入卡）', () => {
  it('生成中按 Ctrl+Enter：这句话进队列，当前这一轮不被停止，也不当场再发一条', () => {
    const w = wiring();
    render(<PanelComposer busy wiring={w} />);
    fireEvent.keyDown(input(), { key: 'Enter', ctrlKey: true });
    expect(w.enqueued).toEqual(['插一句']);
    expect(w.sent).toEqual([]);
    expect(w.stopped).toBe(0);
    cleanup();
  });

  it('空闲时按 Ctrl+Enter：直接发，不经过队列（同一颗键，两种状态）', () => {
    const w = wiring();
    render(<PanelComposer busy={false} wiring={w} />);
    fireEvent.keyDown(input(), { key: 'Enter', ctrlKey: true });
    expect(w.sent).toEqual(['插一句']);
    expect(w.enqueued).toEqual([]);
    expect(w.stopped).toBe(0);
    cleanup();
  });

  it('生成中按普通 Enter 也是入队（不打断），停止只归停止按钮', () => {
    const w = wiring();
    render(<PanelComposer busy wiring={w} />);
    fireEvent.keyDown(input(), { key: 'Enter' });
    expect(w.enqueued).toEqual(['插一句']);
    expect(w.stopped).toBe(0);
    cleanup();
  });

  it('文案与口径一致：生成中的提示说「不打断」，输入卡标记 interrupt 通道就绪', () => {
    const w = wiring();
    render(<PanelComposer busy wiring={w} />);
    expect(COMPOSER_HINT_QUEUED).toContain('不打断');
    expect(screen.getByTestId('ai-composer').getAttribute('data-interrupt')).toBe('ctrl-enter');
    expect(screen.getByTestId('ai-composer').getAttribute('data-busy')).toBe('1');
    cleanup();
  });
});
