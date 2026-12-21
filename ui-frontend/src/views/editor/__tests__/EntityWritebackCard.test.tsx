// @vitest-environment jsdom
/** 抽取结果去重（2026-12-21）：同一人物出现两次合并一条并标注提及次数。 */
import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import EntityWritebackCard from '../EntityWritebackCard';

const theme = {
  border: '#ddd', textPrimary: '#111', textSecondary: '#555', textTertiary: '#999',
} as any;

describe('EntityWritebackCard 去重', () => {
  it('同一人物两次只显示一条，标注提及2次，总数按去重算', () => {
    render(
      <EntityWritebackCard
        theme={theme}
        characters={[
          { name: '陈然', description: '主角' } as any,
          { name: '陈然', identity: '玩家' } as any,
          { name: '林家贝' } as any,
        ]}
        worldNodes={[
          { name: '密室' } as any,
          { name: '密室', category: '地点' } as any,
        ]}
        onWriteback={vi.fn(async () => {})}
        onDismiss={() => {}}
      />,
    );
    expect(screen.getAllByText('陈然')).toHaveLength(1);
    expect(screen.getAllByText('密室')).toHaveLength(1);
    expect(screen.getAllByText('提及2次')).toHaveLength(2);
    expect(screen.getByText(/出现了 3 个/)).toBeTruthy();
  });
});
