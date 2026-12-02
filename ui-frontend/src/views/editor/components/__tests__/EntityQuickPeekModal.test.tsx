/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { EntityQuickPeekModal } from '../EntityQuickPeekModal';
import type { HighlightEntity } from '../../extensions/EntityHighlighter';

// Mock creative APIs
vi.mock('@/api/creative', () => ({
  charactersApi: {
    create: vi.fn().mockResolvedValue({ data: { id: 'char_101', name: '叶天' } }),
    update: vi.fn().mockResolvedValue({ data: { id: 'char_101', name: '叶天' } }),
  },
  worldApi: {
    create: vi.fn().mockResolvedValue({ data: { id: 'world_101', name: '九霄剑宗' } }),
    update: vi.fn().mockResolvedValue({ data: { id: 'world_101', name: '九霄剑宗' } }),
  },
  foreshadowingsApi: {
    create: vi.fn().mockResolvedValue({ data: { id: 'fore_101', title: '神秘古剑' } }),
    update: vi.fn().mockResolvedValue({ data: { id: 'fore_101', title: '神秘古剑' } }),
  },
}));

describe('EntityQuickPeekModal (Entity Quick Peek & Lore Sinker)', () => {
  const dummyTheme: any = {
    cardBg: 'var(--ds-card-bg)',
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    border: 'var(--ds-border)',
    hoverBg: 'var(--ds-hover-bg)',
    accent: 'var(--ds-accent)',
  };

  const sampleCharacter: HighlightEntity = {
    id: 'char_1',
    name: '林动',
    type: 'character',
    role: '主角',
    description: '青阳镇林家子弟，身怀祖符。',
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('在 peek 模式下正确渲染实体名称与详细描述', () => {
    render(
      <EntityQuickPeekModal
        visible={true}
        onClose={vi.fn()}
        mode="peek"
        entity={sampleCharacter}
        novelId="1001"
        theme={dummyTheme}
      />
    );

    expect(screen.getAllByText('林动').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('主角')).toBeDefined();
    expect(screen.getByText('青阳镇林家子弟，身怀祖符。')).toBeDefined();
    expect(screen.getByText('编辑设定')).toBeDefined();
  });

  it('在 peek 模式下点击编辑设定可切换至就地编辑并保存', async () => {
    const onUpdated = vi.fn();
    render(
      <EntityQuickPeekModal
        visible={true}
        onClose={vi.fn()}
        mode="peek"
        entity={sampleCharacter}
        novelId="1001"
        theme={dummyTheme}
        onEntityUpdated={onUpdated}
      />
    );

    fireEvent.click(screen.getByText('编辑设定'));
    expect(screen.getByText('保存更新')).toBeDefined();

    fireEvent.click(screen.getByText('保存更新'));
    await waitFor(() => {
      expect(onUpdated).toHaveBeenCalled();
    });
  });

  it('在 sink 模式下自动填入划词名称与上下文语境并一键沉淀', async () => {
    const onCreated = vi.fn();
    const onClose = vi.fn();

    render(
      <EntityQuickPeekModal
        visible={true}
        onClose={onClose}
        mode="sink"
        initialName="九霄剑诀"
        contextText="只见他反手拔出长剑，赫然正是九霄剑诀的起手式。"
        novelId="1001"
        theme={dummyTheme}
        onEntityCreated={onCreated}
      />
    );

    // 默认角色，点击世界观
    fireEvent.click(screen.getByText('世界观法则'));

    // 点击立即沉淀
    fireEvent.click(screen.getByText('立即沉淀并高亮'));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(
        expect.objectContaining({
          name: '九霄剑诀',
          type: 'world',
        })
      );
      expect(onClose).toHaveBeenCalled();
    });
  });
});
