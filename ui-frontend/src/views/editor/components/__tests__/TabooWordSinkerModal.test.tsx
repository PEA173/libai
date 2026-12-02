/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { TabooWordSinkerModal } from '../TabooWordSinkerModal';

const mockAddGovernanceRule = vi.fn().mockReturnValue({
  id: 'custom_taboo_1',
  pattern: '违禁词汇',
  severity: 'high',
});

vi.mock('@/utils/governance', () => ({
  addGovernanceRule: (...args: any[]) => mockAddGovernanceRule(...args),
}));

vi.mock('@/api/policy', () => ({
  policyApi: {
    get: vi.fn().mockResolvedValue({
      data: {
        novel_id: '1001',
        forbidden_phrases: ['原有禁用词'],
      },
    }),
    save: vi.fn().mockResolvedValue({ code: 0 }),
  },
}));

describe('TabooWordSinkerModal (Author Taboo & Blacklist Sinker)', () => {
  const dummyTheme: any = {
    cardBg: 'var(--ds-card-bg)',
    textPrimary: 'var(--ds-text-primary)',
    border: 'var(--ds-border)',
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('正确展示划词填入的避讳词并支持提交保存', async () => {
    const onSuccess = vi.fn();
    const onClose = vi.fn();

    render(
      <TabooWordSinkerModal
        visible={true}
        onClose={onClose}
        initialWord="血腥虐杀"
        novelId="1001"
        theme={dummyTheme}
        onSuccess={onSuccess}
      />
    );

    // 验证词汇输入框默认填入
    const input = screen.getByPlaceholderText('输入要避讳或防剧透的词汇') as HTMLInputElement;
    expect(input.value).toBe('血腥虐杀');

    // 填写建议替换词
    const replaceInput = screen.getByPlaceholderText('例如：输入更优雅或合规的替代词');
    fireEvent.change(replaceInput, { target: { value: '果断斩落' } });

    // 点击提交
    const submitBtn = screen.getByText('加入避讳库并高亮');
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(mockAddGovernanceRule).toHaveBeenCalledWith(
        expect.objectContaining({
          pattern: '血腥虐杀',
          severity: 'high',
          replacement: '果断斩落',
        })
      );
      expect(onSuccess).toHaveBeenCalledWith(
        expect.objectContaining({
          word: '血腥虐杀',
          replacement: '果断斩落',
        })
      );
      expect(onClose).toHaveBeenCalled();
    });
  });
});
