// @vitest-environment jsdom
/**
 * T-463 · 封面生成 400 之后界面**真的**说出「哪一步不行 + 下一步做什么」。
 *
 * 断点背景（T-450 L9，隔离实例复验）：/api/cover/generate 回 400，界面没有任何
 * 可执行提示。根因不在界面，而在缝上 —— T-451 把步骤标记放进响应头
 * X-Cover-Failure-Kind，但全局 HTTPException 拦截器重建响应体时不转交 exc.headers，
 * 浏览器侧读不到标记，只能按状态码猜成 request_invalid。
 *
 * 本文件锁两件事：
 *  a. 后端真的给了标记 ⇒ 常驻那一行（不是会消失的 toast）照标记说话；
 *  b. 标记丢了 ⇒ 按状态码保守归类，也仍然是「哪一步不行 + 下一步做什么」，
 *     绝不退回一句「请稍后再试」。
 */
import { describe, it, expect, vi, beforeAll, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

const h = vi.hoisted(() => ({
  models: [] as any[],
  novels: [] as any[],
  generateText2Image: vi.fn(),
}));

vi.mock('@/stores/useSettingsStore', () => ({
  useSettingsStore: () => ({ theme: 'light', models: h.models }),
}));
vi.mock('@/stores/useNovelStore', () => ({
  useNovelStore: () => ({ novels: h.novels, loadNovels: vi.fn() }),
}));
vi.mock('@/services/rankingApi', () => ({ getRanking: vi.fn(async () => ({ books: [] })) }));
vi.mock('@/api/cover', () => ({
  getCoverStylePresets: vi.fn(async () => []),
  analyzeCoverStyle: vi.fn(),
  coverDirector: vi.fn(),
  generateText2Image: h.generateText2Image,
  generateImage2Image: vi.fn(),
  generateCoverV2: vi.fn(),
  generateCoverPrompt: vi.fn(),
  trainCoverStylePreset: vi.fn(),
  listCoverRecords: vi.fn(async () => []),
  saveCoverRecord: vi.fn(async () => ({ id: 'rec-1' })),
  deleteCoverRecord: vi.fn(async () => true),
  clearCoverRecords: vi.fn(async () => true),
}));
vi.mock('@/utils/idb', () => ({ STORES: { NOVELS: 'novels' }, put: vi.fn(async () => undefined) }));

import CoverStudio from '../CoverStudio';
import { coverFailureCopy } from '../../../design-system/copy/plainCopy';

const IMAGE_MODEL = {
  id: 'c-image', name: '生图模型', model: 'agnes-image-2.5-flash', provider: 'agnes',
  maxTokens: 4096, temperature: 1, capabilities: ['image'],
};

/** 形状照抄 axios 的错误对象（前端就是从这里读 status 与 headers） */
const httpError = (status: number, headers: Record<string, string> = {}) =>
  Object.assign(new Error('Request failed with status code ' + status), {
    response: { status, headers, data: { success: false, msg: '封面生成暂时失败，请稍后再试' } },
  });

beforeAll(() => {
  (globalThis as any).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  if (!window.matchMedia) {
    (window as any).matchMedia = () => ({
      matches: false, media: '', addListener() {}, removeListener() {},
      addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
    });
  }
  (Element.prototype as any).scrollIntoView = vi.fn();
});

beforeEach(() => {
  h.models = [IMAGE_MODEL];
  h.novels = [{ id: 'n1', title: '长夜行', author: '甲作者' }];
  h.generateText2Image.mockReset();
  sessionStorage.clear();
  localStorage.clear();
});

const renderStudio = () =>
  render(
    <MemoryRouter>
      <CoverStudio />
    </MemoryRouter>,
  );

const generateAndFail = async (err: unknown) => {
  h.generateText2Image.mockRejectedValueOnce(err);
  renderStudio();
  fireEvent.click(screen.getByTestId('cover-generate-button'));
  return screen.findByTestId('cover-generate-failure');
};

describe('L9 · 封面失败必须给出可执行的下一步', () => {
  it('后端给了标记（no_image_model）⇒ 常驻那一行照标记说话', async () => {
    const box = await generateAndFail(httpError(400, { 'x-cover-failure-kind': 'no_image_model' }));
    const copy = coverFailureCopy('no_image_model');
    expect(box).toHaveAttribute('role', 'alert');
    expect(box).toHaveTextContent(copy.step);
    expect(box).toHaveTextContent(copy.next);
    // 界面纪律：不出现内部词与状态码
    expect(box.textContent || '').not.toMatch(/baseUrl|provider|HTTP|400|500|状态码|cover\//i);
  });

  it('标记丢了也照样给出下一步（按状态码保守归类，不回退成「请稍后再试」）', async () => {
    const box = await generateAndFail(httpError(400));
    const copy = coverFailureCopy('request_invalid');
    expect(box).toHaveTextContent(copy.step);
    expect(box).toHaveTextContent(copy.next);
    expect(box.textContent || '').not.toContain('稍后再试');
  });

  it('连响应都没有（网络断了）也给出「出图服务这边失败了」那一句', async () => {
    const box = await generateAndFail(new Error('Network Error'));
    const copy = coverFailureCopy('upstream_failed');
    expect(box).toHaveTextContent(copy.step);
    expect(box).toHaveTextContent(copy.next);
  });
});
