/**
 * 六大真实采集平台选择器验证：
 * 番茄小说 / 七猫中文网 / 起点中文网 / 飞卢小说 / 晋江文学城 / 盐言故事。
 */
// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { PlatformSourceBar } from '../MarketRadar';
import { useRankingStore } from '../../../stores/useRankingStore';

const EXPECTED_PLATFORMS = [
  { id: 'fanqie', name: '番茄小说' },
  { id: 'qimao', name: '七猫中文网' },
  { id: 'qidian', name: '起点中文网' },
  { id: 'faloo', name: '飞卢小说' },
  { id: 'jjwxc', name: '晋江文学城' },
  { id: 'zhihu_yanyan', name: '盐言故事' },
];

const originalPlatforms = useRankingStore.getState().platforms;

beforeEach(() => {
  useRankingStore.setState({ platforms: originalPlatforms });
});

describe('六大真实采集平台选择器', () => {
  it('store 包含全部 6 个真实采集平台（含七猫中文网）', () => {
    const ids = useRankingStore.getState().platforms.map((p) => p.id);
    expect(ids).toEqual(EXPECTED_PLATFORMS.map((p) => p.id));
  });

  it('PlatformSourceBar 下拉渲染全部 6 个数据源选项', () => {
    render(<PlatformSourceBar />);

    expect(screen.getByText(/番茄小说/)).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole('combobox'));
    for (const p of EXPECTED_PLATFORMS) {
      expect(screen.getAllByText(new RegExp(p.name)).length).toBeGreaterThan(0);
    }
  });
});
