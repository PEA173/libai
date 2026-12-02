// @vitest-environment jsdom
/**
 * T-123 模型悬停卡：定位不越视口 + 层级压过 antd 下拉层。
 *
 * jsdom 没有排版引擎，getBoundingClientRect 一律返回 0 —— 所以这里给卡片元素装一个
 * 「按 inline left/top + 固定宽高算盒子」的 getBoundingClientRect，模拟真实排版；
 * 组件侧测量与用例侧断言读的是同一个盒子，等价于浏览器里量出来的矩形。
 *
 * T-216 补「假绿」：卡里那一行「提供商」原来读的是本地 PROVIDER_LOGOS 的名字表，
 * 所以**不给目录也照样绿**。名字表已删，展示名只从后端目录来；用例补上目录快照，
 * 并断言「改 mock 里的名字 ⇒ 卡里跟着改」，否则这条断言等于没测（f 组）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup, act } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

vi.mock('@/api/client', () => ({
  default: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
  aiClient: { get: vi.fn(async () => ({ data: {} })), post: vi.fn(async () => ({ data: {} })) },
}));

/** 供应商目录（T-195 之后前端无本地表）：只把"目录接口"换成固定快照 */
const catalogMock = vi.fn();
vi.mock('@/api/providers', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return { ...actual, fetchProviderCatalog: (...args: any[]) => catalogMock(...args) };
});

import {
  ModelSelectDropdown,
  computeHoverCardPlacement,
  HOVER_CARD_FALLBACK_SIZE,
  type Rect4,
} from '../ModelSelectDropdown';
import { useSettingsStore, type ModelConfig } from '@/stores/useSettingsStore';
import { DS_Z } from '@/design-system/tokens/layers';
import { catalogSnapshot } from '@/test/providerCatalogMock';

// antd 依赖的浏览器 API 在 jsdom 中缺失，按项目既有组件测试约定 mock
if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}
if (typeof window !== 'undefined' && !(window as any).ResizeObserver) {
  (window as any).ResizeObserver = class {
    observe() {} unobserve() {} disconnect() {}
  };
}

const CARD = HOVER_CARD_FALLBACK_SIZE;

const rectOf = (left: number, top: number, width: number, height: number): DOMRect => ({
  x: left, y: top, left, top, width, height,
  right: left + width, bottom: top + height,
  toJSON: () => ({}),
} as DOMRect);

const setViewport = (width: number, height: number) => {
  Object.defineProperty(window, 'innerWidth', { value: width, configurable: true, writable: true });
  Object.defineProperty(window, 'innerHeight', { value: height, configurable: true, writable: true });
};

const realGBCR = Element.prototype.getBoundingClientRect;

/** 目录是异步到的：等它落地再展开下拉，否则卡片/行上拿到的是空目录 */
const settleCatalog = async () => {
  await act(async () => {
    await new Promise<void>((resolve) => setTimeout(resolve, 0));
  });
};

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, json: async () => ({}) })));
  catalogMock.mockReset();
  catalogMock.mockResolvedValue(catalogSnapshot());
  Element.prototype.getBoundingClientRect = function (this: Element) {
    if (this.getAttribute('data-testid') === 'model-hover-card') {
      const el = this as HTMLElement;
      return rectOf(parseFloat(el.style.left) || 0, parseFloat(el.style.top) || 0, CARD.width, CARD.height);
    }
    return rectOf(0, 0, 0, 0);
  };
});

afterEach(() => {
  Element.prototype.getBoundingClientRect = realGBCR;
  vi.unstubAllGlobals();
});

const MODEL_A: ModelConfig = {
  id: 'a', name: '模型甲', provider: 'openai', model: 'gpt-a',
  maxTokens: 8192, temperature: 0.7, capabilities: ['chat'], isDefault: true,
};
const MODEL_B: ModelConfig = {
  id: 'b', name: '模型乙', provider: 'deepseek', model: 'ds-b',
  maxTokens: 4096, temperature: 0.7, capabilities: ['chat', 'image'],
};

/** 渲染下拉 → 展开 → 给第 2 行装上指定矩形 → 悬停，返回行与卡片元素 */
const hoverSecondRow = (rowRect: Rect4, viewport: { width: number; height: number }) => {
  setViewport(viewport.width, viewport.height);
  useSettingsStore.setState({
    models: [MODEL_A, MODEL_B],
    currentModelId: 'a',
    setCurrentModel: vi.fn(),
  } as never);
  render(<ModelSelectDropdown />);
  fireEvent.click(screen.getByTestId('model-select-trigger'));
  const row = screen.getAllByTestId('model-select-row')[1];
  Object.defineProperty(row, 'getBoundingClientRect', {
    configurable: true,
    value: () => rectOf(rowRect.left, rowRect.top, rowRect.right - rowRect.left, rowRect.bottom - rowRect.top),
  });
  fireEvent.mouseEnter(row);
  return { row, card: screen.getByTestId('model-hover-card') };
};

describe('T-123 纯函数 computeHoverCardPlacement：翻向与夹边', () => {
  it('a. 行贴右边缘时翻到行左侧（card.left < row.left）', () => {
    const row: Rect4 = { left: 1100, right: 1240, top: 100, bottom: 128 };
    const p = computeHoverCardPlacement(row, CARD, { width: 1440, height: 900 });
    expect(p.side).toBe('left');
    expect(p.left).toBeLessThan(row.left);
    expect(p.left + CARD.width).toBeLessThanOrEqual(1440); // 右边界不再溢出（旧写法这里会是 1248+250=1498）
  });

  it('b. 行贴左边缘时仍落在右侧，且不越出左边', () => {
    const row: Rect4 = { left: 0, right: 140, top: 100, bottom: 128 };
    const p = computeHoverCardPlacement(row, CARD, { width: 1440, height: 900 });
    expect(p.side).toBe('right');
    expect(p.left).toBeGreaterThanOrEqual(row.right);
    expect(p.left).toBeGreaterThanOrEqual(0);
  });

  it('c. 行贴底时卡片上翻（card.bottom <= 视口高）', () => {
    const row: Rect4 = { left: 600, right: 740, top: 700, bottom: 728 };
    const p = computeHoverCardPlacement(row, CARD, { width: 1440, height: 800 });
    expect(p.vertical).toBe('up');
    expect(p.top + CARD.height).toBeLessThanOrEqual(800);
    expect(p.top).toBeGreaterThanOrEqual(0);
  });
});

describe('T-123 组件实测：四条边界都不越视口', () => {
  it('e1. 面板贴右：整张卡落在左侧且四边都在视口内', () => {
    const row: Rect4 = { left: 1100, right: 1240, top: 300, bottom: 328 };
    const { row: rowEl, card } = hoverSecondRow(row, { width: 1440, height: 900 });
    const c = card.getBoundingClientRect();
    const r = rowEl.getBoundingClientRect();
    expect(c.left).toBeLessThan(r.left);           // 翻到行左侧
    expect(c.left).toBeGreaterThanOrEqual(0);      // 左边界
    expect(c.right).toBeLessThanOrEqual(1440);     // 右边界
    expect(c.top).toBeGreaterThanOrEqual(0);       // 上边界
    expect(c.bottom).toBeLessThanOrEqual(900);     // 下边界
  });

  it('e2. 面板贴左下：仍在右侧，四边都在视口内', () => {
    const row: Rect4 = { left: 4, right: 144, top: 700, bottom: 728 };
    const { row: rowEl, card } = hoverSecondRow(row, { width: 1440, height: 800 });
    const c = card.getBoundingClientRect();
    const r = rowEl.getBoundingClientRect();
    expect(c.left).toBeGreaterThanOrEqual(r.right);
    expect(c.left).toBeGreaterThanOrEqual(0);
    expect(c.right).toBeLessThanOrEqual(1440);
    expect(c.top).toBeGreaterThanOrEqual(0);
    expect(c.bottom).toBeLessThanOrEqual(800);     // 贴底 ⇒ 上翻
  });

  it('d. 卡片 z-index 高于 antd 下拉层（取 DS_Z 常量，不写死数字）', () => {
    const { card } = hoverSecondRow({ left: 600, right: 740, top: 300, bottom: 328 }, { width: 1440, height: 900 });
    const z = parseInt(card.style.zIndex, 10);
    // antd 下拉弹层落在 antdPopupBase/inPanel 这一族里；卡片必须整族都压住
    const antdPopupFamily = Math.max(DS_Z.antdPopupBase, DS_Z.inPanel);
    expect(Number.isFinite(z)).toBe(true);
    expect(z).toBeGreaterThan(antdPopupFamily);
    expect(z).toBeGreaterThan(DS_Z.panel);            // 旧的 1003 档：必须不再是它
    expect(z).toBeLessThan(DS_Z.topmostBackdrop);     // 但不能压过全局确认层
    expect(z).toBe(DS_Z.slashMenu);
  });
});

describe('T-216 f. 悬停卡里的提供商名只来自目录', () => {
  const hoverFirstRow = async (rowRect: Rect4) => {
    setViewport(1440, 900);
    useSettingsStore.setState({
      models: [MODEL_A, MODEL_B],
      currentModelId: 'a',
      setCurrentModel: vi.fn(),
    } as never);
    render(<ModelSelectDropdown />);
    await settleCatalog();
    fireEvent.click(screen.getByTestId('model-select-trigger'));
    const row = screen.getAllByTestId('model-select-row')[0];
    Object.defineProperty(row, 'getBoundingClientRect', {
      configurable: true,
      value: () => rectOf(rowRect.left, rowRect.top, rowRect.right - rowRect.left, rowRect.bottom - rowRect.top),
    });
    fireEvent.mouseEnter(row);
    return screen.getByTestId('model-hover-card');
  };

  it('目录里叫 OpenAI ⇒ 卡里写 OpenAI；把目录改名 ⇒ 卡里跟着改', async () => {
    catalogMock.mockResolvedValue(catalogSnapshot(['openai', 'deepseek']));
    const card = await hoverFirstRow({ left: 600, right: 740, top: 300, bottom: 328 });
    expect(card).toHaveTextContent('提供商');
    // 逐字等于目录里的名字：本地名字表已删，做到这一步只能靠目录
    expect(card.textContent).toContain('OpenAI');
    cleanup();

    const renamed = catalogSnapshot(['openai', 'deepseek']);
    renamed.providers = renamed.providers.map((p) =>
      p.id === 'openai' ? { ...p, name: '改名后的供应商甲' } : p,
    );
    catalogMock.mockResolvedValue(renamed);
    const card2 = await hoverFirstRow({ left: 600, right: 740, top: 300, bottom: 328 });
    expect(card2.textContent).toContain('改名后的供应商甲');
    expect(card2.textContent).not.toContain('OpenAI');
  });

  it('目录为空 ⇒ 卡里显示标识本身，不凭空造一个名字', async () => {
    catalogMock.mockResolvedValue(catalogSnapshot([]));
    const card = await hoverFirstRow({ left: 600, right: 740, top: 300, bottom: 328 });
    expect(card.textContent).toContain('openai');
    expect(card.textContent).not.toContain('OpenAI');
  });
});

