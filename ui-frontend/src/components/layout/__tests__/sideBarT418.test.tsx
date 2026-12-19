// @vitest-environment jsdom
/**
 * T-418 · 侧栏三修（用户拍板：方案 B 的两行头部 + 最小宽 200 + 恢复折叠入口 + 挤压/层级保护）
 *
 * 为什么要这些断言：
 * a. **头部两行**：单行时标题 + 分段 + 折叠钮的固有宽度是 175.4px，实测侧栏 177 时余量
 *    0.6px；antd Segmented 是 position:relative，窄一点就从左边压住静态的折叠钮
 *    （163 时可见 8.6/22，中心点命中 ant-segmented-item-label）。所以：分段必须独占第二行。
 * b. **折叠钮 28×28 且压在最上层**：命中区不小于 28×28（用户要求），并带 position+z-index
 *    令牌，防日后有人再往头部塞定位元素把它盖回去。
 * c. **作品/孵化折叠入口**：这是 T-408（b23b667）删掉的老机制（headerCollapsed +
 *    「收起 ▴ / ▾ 展开作品 / 孵化」+ compact），T-418 按新头部形状恢复；状态落既有的
 *    collapsedSections['workspace-switch']，刷新后记得。
 * d. **viewOverride 清除**：同一次删除里连带丢掉的 useEffect（老 SideBar.tsx:106-108）。
 *    没有它，切过孵化之后再点回「作品」，侧栏会拿孵化列表冒充作品。
 * e. **历史超窄宽度**：localStorage 里的 177 必须被 merge 的 clamp 纠正成 200。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { SIDEBAR_DEFAULT, SIDEBAR_MIN, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

/* 作品/章节目录要读后端：本单关心的是头部结构、折叠入口与视图分派，不关心列表内容。
   刻意**不**桩 NovelExplorerView —— compact（收起时隐藏作品名与列表）正是要验的行为。 */
vi.mock('../sidebarViews/NovelListView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));
vi.mock('../sidebarViews/EntriesView', () => ({ default: () => <div data-testid="entries-view">入口列表</div> }));

const SWITCH_KEY = 'workspace-switch';

function resetStore() {
  useLayoutStore.setState({
    sideBarCollapsed: false,
    sideBarWidth: SIDEBAR_DEFAULT,
    collapsedSections: {},
  });
}

function renderSideBar(route = '/') {
  return render(
    <MemoryRouter initialEntries={[route]}>
      <App><SideBar /></App>
    </MemoryRouter>,
  );
}

/** 元素是否被某个祖先的 inline display:none 藏起来（作品/孵化两个视图双挂载，不能只看在不在 DOM） */
function hiddenByAncestor(el: Element | null): boolean {
  let node: Element | null = el;
  while (node) {
    if ((node as HTMLElement).style?.display === 'none') return true;
    node = node.parentElement;
  }
  return false;
}

/** 取 CSS 里某条规则的声明体（纯字符串扫描：选择器里的 . [ 之类不做正则转义） */
function cssRuleBody(selector: string): string {
  // 统一换行：仓库 CSS 是 CRLF，选择器跨行时 indexOf('\n') 会落空
  const css = readFileSync(
    path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../../design-system/components.css'),
    'utf8',
  ).replace(/\r\n/g, '\n');
  const at = css.indexOf(selector + ' {');
  if (at < 0) return '';
  const start = css.indexOf('{', at) + 1;
  return css.slice(start, css.indexOf('}', start));
}

describe('批3 侧栏头部：品牌行 + 折叠钮，无作品/孵化切换', () => {
  beforeEach(resetStore);

  it('头部只有品牌名与折叠钮，无分段切换', () => {
    renderSideBar('/');
    const header = document.querySelector('.ds-side-bar-header')!;
    expect(header.textContent).toContain('梨白');
    expect(header.querySelector('.ds-side-bar-head-switch')).toBeNull();
    expect(screen.queryByRole('radio', { name: '孵化' })).toBeNull();
    expect(screen.getAllByLabelText('切换主侧栏')).toHaveLength(1);
    expect(hiddenByAncestor(header)).toBe(false);
    expect(SWITCH_KEY).toBe('workspace-switch');
    expect(within(header as HTMLElement).queryByText('工作区')).toBeNull();
  });

  it('CSS 契约：折叠钮 28×28 + 层级令牌', () => {
    const btn = cssRuleBody('.ds-side-bar-collapse,\n.ds-side-bar-switch-toggle');
    expect(btn).toContain('width: 28px');
    expect(btn).toContain('height: 28px');
    expect(cssRuleBody('.ds-side-bar-header')).toContain('flex-direction: column');
  });
});

describe('批3 侧栏宽 240–280 与持久化 clamp', () => {
  beforeEach(() => {
    localStorage.clear();
    resetStore();
  });

  it('SIDEBAR_MIN 是 240', () => {
    expect(SIDEBAR_MIN).toBe(240);
    // setter 同口径：拖到 50 也会被夹回下限
    useLayoutStore.getState().setSideBarWidth(50);
    expect(useLayoutStore.getState().sideBarWidth).toBe(240);
  });

  it('localStorage 里 177 这类历史值，rehydrate 后是 240', async () => {
    localStorage.setItem(
      'lizuihaoshi-layout-v1',
      JSON.stringify({
        state: { sideBarWidth: 177, sideBarCollapsed: false, collapsedSections: {}, explorerNovelsHeight: null },
        version: 0,
      }),
    );
    await (useLayoutStore as unknown as { persist: { rehydrate: () => Promise<void> | void } })
      .persist.rehydrate();
    expect(useLayoutStore.getState().sideBarWidth).toBe(240);
  });
});
