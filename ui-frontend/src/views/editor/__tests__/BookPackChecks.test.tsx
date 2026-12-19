// @vitest-environment jsdom
/** 建书包三组课堂检查渲染：包装/封面/验证期，无问题简洁通过、无数据不渲染。 */
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import BookPackChecks from '../BookPackChecks';

const theme = { textPrimary: '#111', textSecondary: '#555', textTertiary: '#999', accent: '#06c' };

describe('BookPackChecks', () => {
  // 并行线负载下首个 render 冷启动慢，放宽超时

  it('包装有问题：人话级别+规则去标记+证据+建议', () => {
    render(
      <BookPackChecks
        theme={theme}
        border="#ddd"
        packagingChecks={[
          { level: 'P1', rule: '标签精准分发(F)', evidence: '无标签', fix: '选与正文强相关的主标签+副标签' },
        ]}
        coverChecklist={['书名最大、品类符号第二、笔名最小可辨']}
        verification={{ stage: 'before', message: '', word_count: 50000, gap_to_apply: 30000, gap_to_auto: 100000 }}
      />,
    );
    expect(screen.getByText(/包装检查/)).toBeTruthy();
    expect(screen.getByText(/建议改 · 标签精准分发/)).toBeTruthy();
    expect(screen.getByText(/建议：选与正文强相关/)).toBeTruthy();
    expect(screen.getByText(/封面自查清单/)).toBeTruthy();
    expect(screen.getByText(/书名最大/)).toBeTruthy();
    expect(screen.getByText(/还差 30,000 字到 8 万字/)).toBeTruthy();
    expect(screen.getByText(/距 15 万字自动进入还差 100,000 字/)).toBeTruthy();
    expect(screen.getByText(/连 3 日日更/)).toBeTruthy();
  }, 90000);

  it('包装无问题：简洁通过态；已过8万显示可申请与距15万差距', () => {
    render(
      <BookPackChecks
        theme={theme}
        border="#ddd"
        packagingChecks={[]}
        verification={{ stage: 'apply', message: '', word_count: 90000, gap_to_apply: 0, gap_to_auto: 60000 }}
      />,
    );
    expect(screen.getByText(/没发现明显问题/)).toBeTruthy();
    expect(screen.getByText(/可以申请推荐验证期/)).toBeTruthy();
    expect(screen.getByText(/距 15 万字自动进入还差 60,000 字/)).toBeTruthy();
    expect(screen.queryByText(/封面自查清单/)).toBeNull();
  });

  it('三组全无数据不渲染', () => {
    const { container } = render(<BookPackChecks theme={theme} border="#ddd" />);
    expect(container.textContent).toBe('');
  });
});
