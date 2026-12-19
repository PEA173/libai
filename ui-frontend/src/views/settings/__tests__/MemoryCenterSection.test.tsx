// @vitest-environment jsdom
/** Aris 记忆合并列表（2026-12-19 瘦身）：一条一行、摘要折叠、无胶囊/注册表黑话。 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import MemoryCenterSection from '../MemoryCenterSection';
import { memoryCenterApi } from '@/api/memoryCenter';

vi.mock('@/api/memoryCenter', () => ({
  memoryCenterApi: {
    overview: vi.fn(),
    registry: vi.fn(),
    setStatus: vi.fn(),
    saveCapsule: vi.fn(),
    rederiveCapsule: vi.fn(),
  },
}));

const overview = {
  enabled: true,
  sync: { curated: 2, preference: 1, episodic: 0, errors: [] },
  registry: {
    total: 3,
    by_kind: { curated: 2, preference: 1 },
    by_status: { active: 3 },
    by_scope: { global: 1, 'project:p1': 2 },
    evidence: 2,
  },
  capsules: [
    {
      scope_key: 'global', kind: 'global', content: '【作者全局胶囊】\n先报体量再动手',
      sections: {}, locked: false, version: 1, chars: 12, budget: 1500, updated_at: 0,
    },
    {
      scope_key: 'project:p1', kind: 'project', content: '【孵化项目胶囊】\n废土合成流',
      sections: {}, locked: true, version: 2, chars: 14, budget: 2000, updated_at: 0,
    },
  ],
};

const entries = [
  {
    id: 'mr-1', kind: 'decision', scope_key: 'project:p1', topic_key: '拍板决定',
    title: '拍板决定', excerpt: '主角怕死苟', status: 'active', confidence: 1,
    author_confirmed: 1, source_type: 'curated_memory', source_ref: 'cm-1',
    version: 1, updated_at: 0,
  },
];

beforeEach(() => {
  vi.mocked(memoryCenterApi.overview).mockResolvedValue(overview as never);
  vi.mocked(memoryCenterApi.registry).mockResolvedValue({ entries } as never);
  vi.mocked(memoryCenterApi.setStatus).mockResolvedValue({ ok: true });
});

describe('MemoryCenterSection（合并列表）', () => {
  it('记忆一条一行直接可见，摘要折叠且无黑话', async () => {
    render(<App><MemoryCenterSection /></App>);
    expect(await screen.findByText(/主角怕死苟/)).toBeInTheDocument();
    expect(screen.getByText(/共 3 条/)).toBeInTheDocument();
    expect(screen.getByText(/自动整理的摘要（2 份）/)).toBeInTheDocument();
    expect(screen.getByText('你改过并锁定')).toBeInTheDocument();
    expect(screen.queryByText(/胶囊/)).not.toBeInTheDocument();
    expect(screen.queryByText(/注册表/)).not.toBeInTheDocument();
  });

  it('不再使用一条记忆走 setStatus rejected', async () => {
    render(<App><MemoryCenterSection /></App>);
    await screen.findByText(/主角怕死苟/);
    fireEvent.click(screen.getByText('不再使用'));
    await waitFor(() =>
      expect(memoryCenterApi.setStatus).toHaveBeenCalledWith('mr-1', 'rejected'));
  });
});
