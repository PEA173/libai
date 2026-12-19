// @vitest-environment jsdom
/**
 * T-429 · A+C-full 主次视觉分级（用户拍板）：一级入口 = 竖条 + 600 + 实心图标
 *
 * 这一单把「用户拍板的三处视觉改动」钉成断言，其余全部钉成**不许动**：
 * a. 7 个一级入口：font-weight 600、左侧 3px 主色竖条、实心图标（filled-*）；
 * b. 选中行竖条满色（不是 45%），未选中行 45%（弱屏下「选中」才仍是最好认的一行）；
 * c. 子功能（分组标题 + 子页）保持 400、无竖条、线框图标；
 * d. 几何一个都不许顺手改：面板行 min-height 32 / padding 5px 8px / gap 8px /
 *    字号 --ds-text-small(13px) / 图标 16；子功能行 min-height 36 / padding 7px 8px / 缩进 24。
 * e. 两个「16px 下会糊」的图标的重切参数不许被改回去（调色板色点 ≥1.8、场记板刀宽 ≥2.6 且 butt 端帽）。
 *
 * 为什么 CSS 断言扫源码文本：jsdom 不加载 components.css，getComputedStyle 拿不到
 * 真实规则；本仓库既有做法（sideBarT418.test.tsx）就是读 components.css 里的规则体。
 * 真机侧（计算样式、省略号、光栅化可辨性）另有可执行门禁：
 * scripts/t429-visual-hierarchy-check.mjs（自带 dev server + Chrome）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App } from 'antd';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import SideBar from '../SideBar';
import { FilledIcon } from '@/design-system/icons';
import { FILLED_ICON_GEOMETRY, type FilledIconKey } from '@/design-system/icons/filled';
import { ACTIVITY_ITEMS, tabIconFor } from '@/workspace/activityRegistry';
import { SIDEBAR_DEFAULT, useLayoutStore } from '@/stores/useLayoutStore';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('../sidebarViews/NovelExplorerView', () => ({ default: () => <div data-testid="novel-list">作品列表</div> }));
vi.mock('../sidebarViews/ProjectListView', () => ({ default: () => <div data-testid="project-list">项目列表</div> }));

const HERE = path.dirname(fileURLToPath(import.meta.url));
const read = (rel: string) => readFileSync(path.resolve(HERE, rel), 'utf8').replace(/\r\n/g, '\n');
const COMPONENTS_CSS = read('../../../design-system/components.css');

/** 取 CSS 里某条规则的声明体（纯字符串扫描，不做正则转义） */
function cssRuleBody(css: string, selector: string): string {
  const at = css.indexOf(selector + ' {');
  if (at < 0) return '';
  const start = css.indexOf('{', at) + 1;
  return css.slice(start, css.indexOf('}', start));
}

function renderAt(pathname: string) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <App><SideBar /></App>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useLayoutStore.setState({ sideBarCollapsed: false, sideBarWidth: SIDEBAR_DEFAULT, collapsedSections: {} });
});

describe('P0-2 a · 7 个一级入口统一线条图标（取代 T-429 实心图标）', () => {
  it('七个面板行都是线条图标（无 data-filled-icon），分组小标题齐全', () => {
    renderAt('/market');
    const rows = [...document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item')];
    expect(rows).toHaveLength(7);
    for (const row of rows) {
      const svg = row.querySelector('svg')!;
      expect(svg.getAttribute('data-filled-icon')).toBeNull();
    }
    /* C-1：分组标题文字已删（与条目语义重复），分组只剩 aria-label */
    expect(document.querySelectorAll('.ds-side-panel-group-label')).toHaveLength(0);
    const groups = [...document.querySelectorAll('.ds-side-panel-group')].map((e) => e.getAttribute('aria-label'));
    expect(groups).toEqual(['创作', '工具', '系统']);
  });

  it('功能页标签继续用线框 icon（子功能不许跟着变实心）', () => {
    const pageIds = ['cover', 'market', 'drama', 'materials', 'system'];
    for (const id of pageIds) {
      const item = ACTIVITY_ITEMS.find((a) => a.id === id)!;
      expect(tabIconFor('page', id)).toBe(item.icon);
      expect(String(tabIconFor('page', id))).not.toContain('filled-');
    }
  });

  it('每个实心图标自己一张遮罩（同页两个实例的 mask id 不相同）', () => {
    const { container } = render(
      <div>
        <FilledIcon name="palette" size={16} />
        <FilledIcon name="palette" size={16} />
      </div>,
    );
    const ids = [...container.querySelectorAll('mask')].map((m) => m.id);
    expect(ids).toHaveLength(2);
    expect(ids[0]).not.toBe(ids[1]);
  });
});

describe('P0-2 b/c · 激活单强调：浅蓝软底，无橙竖条', () => {
  it('面板行没有 ::before 竖条规则', () => {
    expect(COMPONENTS_CSS).not.toContain('.ds-side-panel-item::before');
    expect(COMPONENTS_CSS).not.toContain('.ds-side-panel-item-active::before');
  });

  it('选中行只用 accent-soft 软底，不叠粗字重', () => {
    const active = cssRuleBody(COMPONENTS_CSS, '.ds-side-panel-item-active');
    expect(active).toContain('background: var(--ds-accent-soft)');
    expect(active).not.toContain('font-weight');
    expect(active).not.toContain('brand-pear');
  });

  it('选中行仍然是 aria-current="page" 的那一行（结构没被视觉改动带偏）', () => {
    renderAt('/market');
    const activeRows = document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item[aria-current="page"]');
    expect(activeRows).toHaveLength(1);
    expect(activeRows[0].getAttribute('data-activity-id')).toBe('market');
  });
});

describe('P0-2 C · 字重：菜单 medium，激活不加粗', () => {
  it('面板行声明 medium（取令牌，不写字面量）', () => {
    const body = cssRuleBody(COMPONENTS_CSS, '.ds-side-panel-item');
    expect(body).toContain('font-weight: var(--ds-weight-medium)');
  });

  it('子项容器 / 段标题不声明字重', () => {
    for (const selector of ['.ds-side-row', '.ds-side-nav-children', '.ds-side-section-title']) {
      expect(cssRuleBody(COMPONENTS_CSS, selector)).not.toContain('font-weight');
    }
  });

  it('令牌：--ds-weight-semibold = 600，--ds-text-small = 13px', () => {
    const typography = read('../../../design-system/tokens/typography.css');
    expect(typography).toMatch(/--ds-weight-semibold:\s*600;/);
    expect(typography).toMatch(/--ds-text-small:\s*13px;/);
  });
});

describe('P0-2 d · 菜单密度收紧', () => {
  it('面板行：min-height 32 / padding 4px 8px / gap 8px / 字号 13px', () => {
    const body = cssRuleBody(COMPONENTS_CSS, '.ds-side-panel-item');
    expect(body).toContain('min-height: 32px');
    expect(body).toContain('padding: 4px 8px');
    expect(body).toContain('gap: 8px');
    expect(body).toContain('font-size: 13px');
  });

  it('子功能行图标位 16，图标单色（徽章无底无边框）', () => {
    expect(cssRuleBody(COMPONENTS_CSS, '\n.ds-side-nav-row-glyph')).toContain('width: 16px');
    const badge = cssRuleBody(COMPONENTS_CSS, '.ds-side-panel-badge');
    expect(badge).toContain('background: transparent');
    expect(badge).toContain('color: var(--ds-text-tertiary)');
    expect(COMPONENTS_CSS).not.toMatch(/data-activity-id="\w+"\] \.ds-side-panel-badge \{ background: var\(--ds-(info|error|success|warning)-soft\)/);
  });

  it('面板行图标统一 16×16 线条', () => {
    renderAt('/market');
    const svgs = [...document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item svg')];
    expect(svgs).toHaveLength(7);
    for (const svg of svgs) {
      expect(svg.getAttribute('width')).toBe('16');
      expect(svg.getAttribute('height')).toBe('16');
    }
  });
});

describe('T-429 e · 重切参数不许被改回去', () => {
  const keys = Object.keys(FILLED_ICON_GEOMETRY) as FilledIconKey[];

  it('7 个实心图标都有几何（少一个就少一行图标）', () => {
    expect(keys.sort()).toEqual(['book', 'clapperboard', 'compass', 'lightbulb', 'palette', 'settings', 'trophy']);
  });

  it('调色板：4 个色点半径都 ≥ 1.8（1.3 时 16px 下 4 点并成 2 团，实测会糊）', () => {
    const cuts = FILLED_ICON_GEOMETRY.palette.cutouts;
    expect(cuts).toHaveLength(4);
    for (const cut of cuts) {
      expect(cut.shape.kind).toBe('circle');
      if (cut.shape.kind === 'circle') expect(cut.shape.r).toBeGreaterThanOrEqual(1.8);
    }
  });

  it('场记板：两道斜纹刀宽都 ≥ 2.6 且 butt 端帽（round 端帽会把刀口捅穿斜盖，孔洞归零）', () => {
    const cuts = FILLED_ICON_GEOMETRY.clapperboard.cutouts;
    expect(cuts).toHaveLength(2);
    for (const cut of cuts) {
      expect(cut.shape.kind).toBe('path');
      expect(cut.width).toBeGreaterThanOrEqual(2.6);
      expect(cut.cap).toBe('butt');
    }
  });

  it('奖杯：保持 T-428 原样（三种加负空间的画法实测都不如原样，理由写在 filled.ts）', () => {
    expect(FILLED_ICON_GEOMETRY.trophy.cutouts).toHaveLength(0);
    expect(FILLED_ICON_GEOMETRY.trophy.strokeWidth).toBe(2.6);
  });

  it('其余四个（作品/孵化/素材灯管/设置齿轮）保持可辨的原有几何', () => {
    expect(FILLED_ICON_GEOMETRY.book.cutouts).toHaveLength(1);
    expect(FILLED_ICON_GEOMETRY.compass.cutouts).toHaveLength(1);
    expect(FILLED_ICON_GEOMETRY.settings.cutouts).toHaveLength(1);
    expect(FILLED_ICON_GEOMETRY.lightbulb.cutouts).toHaveLength(0);
  });
});

describe('P0-2 行结构', () => {
  it('渲染出来的 7 行仍是图标位 + label（分组标题不在行内）', () => {
    renderAt('/market');
    for (const row of document.querySelectorAll('.ds-side-panel-list .ds-side-panel-item')) {
      expect(row.querySelector('.ds-side-panel-badge svg')).not.toBeNull();
      expect(row.querySelector('.ds-side-panel-label')).not.toBeNull();
      expect(screen.getByLabelText(row.querySelector('.ds-side-panel-label')!.textContent!)).toBe(row);
    }
  });
});
