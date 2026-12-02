// @vitest-environment jsdom
/**
 * T-390：答复下方的「未经过工具验证」一行——真渲染，不是读源码看着像。
 *
 * 为什么要有这一行：用户实测那一轮 /api/agent/audit/stats total=0（零工具调用），
 * 回答里却逐项写「已完成 / 已存储」并编造网址与标题。界面必须让作者看得出来
 * "这轮没调工具"，否则谎报在界面上完全隐形。
 */
import { describe, it, expect, afterEach } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { UnverifiedAnswerHint } from '../UnverifiedAnswerHint';
import { UNVERIFIED_ANSWER_HINT, UNVERIFIED_ANSWER_HINT_TITLE } from '@/design-system/copy/plainCopy';

afterEach(cleanup);

describe('T-390 未验证提示', () => {
  it('show=true ⇒ 渲染一行中性提示，文案来自 plainCopy', () => {
    const { container } = render(<UnverifiedAnswerHint show />);
    expect(container.textContent).toBe(UNVERIFIED_ANSWER_HINT);
    expect(container.querySelector('[title]')?.getAttribute('title')).toBe(UNVERIFIED_ANSWER_HINT_TITLE);
  });

  it('show=false ⇒ 整块不渲染（真调过工具的回答不许挂这一行）', () => {
    const { container } = render(<UnverifiedAnswerHint show={false} />);
    expect(container.innerHTML).toBe('');
  });

  it('文案纪律：不指责模型、不出现内部名词', () => {
    const text = UNVERIFIED_ANSWER_HINT + UNVERIFIED_ANSWER_HINT_TITLE;
    for (const banned of ['撒谎', '幻觉', 'tool_call', 'DSH', 'T-390', '内核']) {
      expect(text.includes(banned)).toBe(false);
    }
  });
});
