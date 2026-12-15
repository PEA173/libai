// @vitest-environment jsdom
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import {
  extractPlanCardMeta,
  InlinePlanProceedCard,
} from '../InlinePlanProceedCard';

describe('InlinePlanProceedCard', () => {
  it('普通短回复不误判为方案卡', () => {
    expect(extractPlanCardMeta('好的，我明白你的意思了。')).toBeNull();
  });

  it('结构化方案回复能准确提取标题与摘要', () => {
    const md = [
      '## 第一卷升级改造方案',
      '',
      '1. 先完成主角退婚冲突与金手指觉醒的黄金三章。',
      '2. 第四章起切入宗门外门大比，埋下长老暗线伏笔。',
      '',
      '确认无误后回复「继续」即可开始执行。',
    ].join('\n');
    const meta = extractPlanCardMeta(md);
    expect(meta).not.toBeNull();
    expect(meta!.title).toBe('第一卷升级改造方案');
    expect(meta!.summary).toContain('主角退婚冲突');
    expect(meta!.proceedPrompt).toContain('第一卷升级改造方案');
  });

  it('点击继续执行触发一次回调并锁定防重复触发', () => {
    const onProceed = vi.fn();
    const onOpenCanvas = vi.fn();
    render(
      <InlinePlanProceedCard
        meta={{
          title: '三章改稿方案',
          summary: '精简开篇铺垫并强化第一章结尾悬念钩子。',
          proceedPrompt: '同意「三章改稿方案」，请继续执行下一步。',
        }}
        isActive={true}
        onOpenCanvas={onOpenCanvas}
        onProceed={onProceed}
      />,
    );

    const btn = screen.getByTestId('inline-plan-proceed-btn');
    expect(btn.textContent).toContain('继续执行');
    expect(btn.textContent).toContain('Ctrl+↵');

    fireEvent.click(btn);
    expect(onProceed).toHaveBeenCalledTimes(1);
    expect(onOpenCanvas).not.toHaveBeenCalled();
    expect(btn.textContent).toContain('已继续执行');

    fireEvent.click(btn);
    expect(onProceed).toHaveBeenCalledTimes(1);
  });

  it('活跃卡片响应 Ctrl+Enter 快捷键触发继续执行', () => {
    const onProceed = vi.fn();
    render(
      <InlinePlanProceedCard
        meta={{
          title: '大纲续卷方案',
          summary: '追加第二卷北境争霸主线并收束旧伏笔。',
          proceedPrompt: '同意「大纲续卷方案」，请继续执行下一步。',
        }}
        isActive={true}
        onProceed={onProceed}
      />,
    );

    fireEvent.keyDown(window, { key: 'Enter', ctrlKey: true });
    expect(onProceed).toHaveBeenCalledTimes(1);
    expect(onProceed).toHaveBeenCalledWith('同意「大纲续卷方案」，请继续执行下一步。');
  });
});
