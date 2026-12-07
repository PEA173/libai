// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import PreferenceControlSection from '../PreferenceControlSection';

const mockGet = vi.fn();
const mockPost = vi.fn();

vi.mock('../../api/client', () => ({
  aiClient: {
    get: (...args: any[]) => mockGet(...args),
    post: (...args: any[]) => mockPost(...args),
  },
}));

describe('PreferenceControlSection 白屏回归保护', () => {
  beforeEach(() => {
    mockGet.mockReset();
    mockPost.mockReset();
  });

  it('后端 /ai/preferences/status 返回非数组 asks 对象时不会崩溃白屏', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/ai/preferences/status')) {
        return Promise.resolve({
          data: {
            success: true,
            active: [],
            candidates: [],
            // 复现 v1.0.47 真实后端返回：asks 为 dict 而不是数组
            asks: {
              auto_applied: [],
              ask: { kind: 'confirm', key: 'genre', value: '都市高武', message: '是否记住该偏好？', actions: ['confirm', 'reject'], require_confirm: true },
              understanding: [],
              suppressed: [],
            },
            understanding: [],
          },
        });
      }
      if (url.includes('/ai/preferences/control')) {
        return Promise.resolve({
          data: {
            success: true,
            proactiveEnabled: true,
            askEnabled: false,
          },
        });
      }
      return Promise.resolve({ data: { success: true } });
    });

    render(<PreferenceControlSection isDark={false} textSecondary="var(--ds-text-secondary)" />);

    await waitFor(() => {
      expect(screen.getByTestId('pref-control-section')).toBeTruthy();
      expect(screen.getByTestId('pref-ask-card-genre-都市高武')).toBeTruthy();
    });
    expect(screen.getByTestId('pref-proactive-toggle').textContent).toContain('开');
    expect(screen.getByTestId('pref-toggle-ask').textContent).toContain('关');
  });

  it('空状态且点击开关时正常渲染不抛出异常', async () => {
    mockGet.mockImplementation((url: string) => {
      if (url.includes('/ai/preferences/status')) {
        return Promise.resolve({
          data: { success: true, active: [], candidates: [], asks: [], understanding: [] },
        });
      }
      return Promise.resolve({
        data: { success: true, control: { proactive_enabled: true, ask_enabled: true, updated_at: null } },
      });
    });
    mockPost.mockResolvedValue({
      data: { success: true, control: { proactive_enabled: false, ask_enabled: true, updated_at: 123 } },
    });

    render(<PreferenceControlSection isDark={false} textSecondary="var(--ds-text-secondary)" />);

    await waitFor(() => {
      expect(screen.getByText('暂无长期偏好与待确认候选')).toBeTruthy();
    });

    fireEvent.click(screen.getByTestId('pref-proactive-toggle'));
    await waitFor(() => {
      expect(mockPost).toHaveBeenCalledWith('/ai/preferences/control', { proactive_enabled: false });
    });
  });
});
