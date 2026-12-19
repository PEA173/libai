// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { QuestionCard } from '../QuestionCard';
import type { ChatUserQuestion } from '@/api/ai';

const single: ChatUserQuestion[] = [
  {
    id: 'target',
    header: '确认',
    question: '这次要改哪一部作品？',
    options: [
      { label: '《别叫我恶魔》', description: '当前作品' },
      { label: '《我不是戏神》' },
    ],
  },
];

describe('QuestionCard 主动提问卡片（分步 + 独立其他步）', () => {
  it('渲染问题、分步指示器（N+1 含末尾独立其他）与字母编号选项', () => {
    render(<QuestionCard questions={single} onAnswer={() => {}} />);
    expect(screen.getByText('确认')).toBeInTheDocument();
    expect(screen.getByText('这次要改哪一部作品？')).toBeInTheDocument();
    expect(screen.getByTestId('question-step-indicator')).toHaveTextContent('1 of 2');
    expect(screen.getByRole('button', { name: /A.*《别叫我恶魔》/ })).toBeInTheDocument();
    const inlineOther = screen.getByLabelText('问题 1 的其他输入');
    expect(inlineOther).not.toHaveAttribute('maxlength');
  });

  it('选中选项后进入末尾其他步并提交，回调返回所选文本', () => {
    const onAnswer = vi.fn();
    render(<QuestionCard questions={single} onAnswer={onAnswer} />);
    fireEvent.click(screen.getByRole('button', { name: /B.*《我不是戏神》/ }));
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    expect(screen.getByTestId('question-step-indicator')).toHaveTextContent('2 of 2');
    fireEvent.click(screen.getByRole('button', { name: /提交/ }));
    expect(onAnswer).toHaveBeenCalledWith('《我不是戏神》');
  });

  it('不选前面任何选项，直接跳到末尾独立「其他」自由输入（无字数上限）并提交', () => {
    const onSubmit = vi.fn();
    render(<QuestionCard questions={single} onAnswer={() => {}} onSubmit={onSubmit} />);
    fireEvent.click(screen.getByRole('button', { name: /直接写「其他」/ }));
    expect(screen.getByTestId('question-step-indicator')).toHaveTextContent('2 of 2');
    const textarea = screen.getByLabelText('其他自由输入');
    expect(textarea).not.toHaveAttribute('maxlength');
    const longText = '超长自由说明'.repeat(200);
    fireEvent.change(textarea, { target: { value: longText } });
    fireEvent.click(screen.getByRole('button', { name: /提交/ }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit.mock.calls[0][1]).toBe(longText);
  });

  it('多选：先勾选多个选项再提交，答案用顿号连接', () => {
    const onAnswer = vi.fn();
    render(
      <QuestionCard
        questions={[{ id: 'scope', question: '要包含哪些？', multi_select: true, options: ['角色', '大纲', '伏笔'] }]}
        onAnswer={onAnswer}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /角色/ }));
    fireEvent.click(screen.getByRole('button', { name: /伏笔/ }));
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    fireEvent.click(screen.getByRole('button', { name: /提交/ }));
    expect(onAnswer).toHaveBeenCalledWith('角色、伏笔');
  });

  it('disabled 时不可作答（流式进行中防重复提交）', () => {
    const onAnswer = vi.fn();
    render(<QuestionCard questions={single} onAnswer={onAnswer} disabled />);
    fireEvent.click(screen.getByRole('button', { name: /《别叫我恶魔》/ }));
    fireEvent.click(screen.getByRole('button', { name: /下一步/ }));
    expect(onAnswer).not.toHaveBeenCalled();
  });

  it('空问题列表不渲染任何东西', () => {
    const { container } = render(<QuestionCard questions={[]} onAnswer={() => {}} />);
    expect(container.textContent).toBe('');
  });

  it('卡片可收起/展开：收起后隐藏选项与操作栏，展开后恢复', () => {
    render(<QuestionCard questions={single} onAnswer={() => {}} />);
    const collapseBtn = screen.getByRole('button', { name: '收起提问卡片' });
    expect(collapseBtn).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(collapseBtn);
    expect(screen.queryByRole('button', { name: /《别叫我恶魔》/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('问题 1 的其他输入')).not.toBeInTheDocument();
    // 标题仍在，便于识别是哪道题
    expect(screen.getByText('这次要改哪一部作品？')).toBeInTheDocument();
    const expandBtn = screen.getByRole('button', { name: '展开提问卡片' });
    expect(expandBtn).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(expandBtn);
    expect(screen.getByRole('button', { name: /《别叫我恶魔》/ })).toBeInTheDocument();
  });

  it('选项描述完整展示（不截断省略）并带悬停完整文案', () => {
    const longDesc = '抽卡为壳·合成为核（推荐）：抽卡开出的是合成装置及其产出，抽卡负责惊喜，合成负责成长。';
    render(
      <QuestionCard
        questions={[{ id: 'q', header: '金手指形态', question: '走哪种形态？', options: [{ label: '抽卡', description: longDesc }] }]}
        onAnswer={() => {}}
      />,
    );
    const opt = screen.getByRole('button', { name: /抽卡/ });
    expect(opt).toHaveAttribute('title', `抽卡：${longDesc}`);
    const descEl = screen.getByText(longDesc);
    expect(descEl).toHaveStyle({ whiteSpace: 'normal' });
    expect(descEl.style.textOverflow).not.toBe('ellipsis');
  });
});
