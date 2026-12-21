// @vitest-environment jsdom
/**
 * 世界观地图/时间线抽屉直达落位（资料树三图入口）：
 * - requestedTab='map' 打开即落世界观地图页签；'timeline' 落时间线页签
 * - 用户手动切页签后，父级普通重渲染（信号不变）不把页签拽回
 * - 同入口再点（信号递增）重新落位到指定页签
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { WorldTimelineDrawer } from '../WorldTimelineDrawer';
import { getThemedColors } from '../../editorTypes';

vi.mock('@/api/novel', () => ({
  novelApi: {
    listTimelineEvents: vi.fn().mockResolvedValue([]),
    listTimelineBranches: vi.fn().mockResolvedValue(['主线']),
    listTimelineForeshadows: vi.fn().mockResolvedValue([]),
    getWorldMapOverview: vi
      .fn()
      .mockResolvedValue({ nodes: [], edges: [], layers: [], spatialGaps: [] }),
    createTimelineEvent: vi.fn(),
    updateTimelineEvent: vi.fn(),
    deleteTimelineEvent: vi.fn(),
  },
}));
vi.mock('@/api/creative', () => ({
  characterGraph3DApi: { getGraph: vi.fn().mockResolvedValue({ data: { nodes: [] } }) },
  storySandboxApi: {},
  outlinesApi: { list: vi.fn().mockResolvedValue({ data: [] }) },
}));
vi.mock('@/api/client', () => ({ zhErr: (e: unknown) => String(e) }));
vi.mock('../CausalChainView', () => ({
  CausalChainView: () => <div data-testid="causal-stub" />,
}));

const theme = getThemedColors(false);

function drawerEl(requestedTab: 'map' | 'timeline', signal: number) {
  return (
    <App>
      <WorldTimelineDrawer
        open
        onClose={() => {}}
        novelId="42"
        theme={theme}
        currentChapterNo={1}
        requestedTab={requestedTab}
        requestedTabSignal={signal}
      />
    </App>
  );
}

function selectedTabText(): string {
  const tab = screen
    .getAllByRole('tab')
    .find((t) => t.getAttribute('aria-selected') === 'true');
  return tab?.textContent || '';
}

beforeEach(() => {
  (window as any).matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
});

describe('WorldTimelineDrawer 直达落位', () => {
  it('requestedTab=map 打开落世界观地图；手动切走不拽回；信号递增重新落位', async () => {
    const { rerender } = render(drawerEl('map', 1));
    expect(await screen.findByText(/世界观地图 \(0\)/)).toBeInTheDocument();
    expect(selectedTabText()).toContain('世界观地图');

    // 用户手动切到时间线
    fireEvent.click(screen.getByRole('tab', { name: /时间线/ }));
    expect(selectedTabText()).toContain('时间线');

    // 父级普通重渲染（requestedTab/信号不变）不拽回地图
    rerender(drawerEl('map', 1));
    expect(selectedTabText()).toContain('时间线');

    // 再点「世界观地图」入口：信号递增，重新落位
    rerender(drawerEl('map', 2));
    expect(selectedTabText()).toContain('世界观地图');

    // 点「时间线」入口：落时间线页签
    rerender(drawerEl('timeline', 3));
    expect(selectedTabText()).toContain('时间线');
  });
});
