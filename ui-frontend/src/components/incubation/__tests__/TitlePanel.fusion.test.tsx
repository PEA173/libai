// @vitest-environment jsdom
/**
 * 书名生成的两个新开关：爆款熔炉融合 + AI 生成数量。
 *
 * 要钉住的不是"控件在不在"，而是三件容易骗人的事：
 * 1. 素材库不够两本时开关必须置灰，并当场说清原因（亮了却按单本跑 = 骗人）；
 * 2. 界面写「将熔《甲》《乙》」，请求里就必须是这两本，不能只喊口号；
 * 3. 选了几条就按几条发，条数要真的进请求体（后端据此覆盖提示词里写死的 12 个）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { generateStageStrict } from '@/api/incubate';
import TitlePanel from '@/components/incubation/TitlePanel';
import { pickFusionBooks, fusionReadiness } from '@/utils/titleFusion';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({ generateStageStrict: vi.fn() }));
vi.mock('@/api/thesis', () => ({ diagnoseThesis: vi.fn() }));
vi.mock('@/components/incubation/ProseQualityPanel', () => ({ default: () => null }));

const mockGenerate = generateStageStrict as unknown as ReturnType<typeof vi.fn>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const ranking = (title: string) => ({ type: 'ranking', book_title: title, category: '都市高武', tags: ['神豪'], heat: '62万', description: '简介' });
const decon = (title: string, extra: Record<string, any>) => ({
  type: 'book_analysis',
  book_title: title,
  coverage: { report: { golden_finger: extra.gold, characters: extra.chars || [] }, opening: extra.opening || {} },
});

const projectWith = (cards: any[]): IncubationProject => ({
  project_id: 'ip_title',
  current_stage: 'title',
  blueprint: { channel: 'male', category: '都市高武', title: '旧书名', story_length: 'long' },
  stage_contents: { category: { draft: '已定分类' } },
  ai_content: { source_cards: cards },
}) as unknown as IncubationProject;

const autoSave = () => ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
  ReturnType<typeof useAutoSaveIncubation>;

const TITLE_RESULT = {
  stage: 'title',
  candidates: [
    { title: '捡垃圾捡成首富', formula: 'A 直球流', hook: '捡垃圾', score: 5, max_score: 7, line: 'recommend', percentile: 80, missing: [], missing_detail: [], recommended: true, fusion: 'A 的机制 + B 的反差' },
  ],
  text: '捡垃圾捡成首富',
  fusion: { enabled: true, books: [{ title: '甲', has_intel: true, materials: ['金手指机制'] }, { title: '乙', has_intel: true, materials: ['人设反差'] }] },
  title_count_target: 6,
};

beforeEach(() => vi.clearAllMocks());

const clickGenerate = async () => {
  const trigger = await screen.findByText(/AI 生成书名/);
  trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
};

describe('书名面板：熔炉融合与生成数量', () => {
  it('对标书只有一本时开关置灰，并说清为什么不能熔', () => {
    render(<App><TitlePanel project={projectWith([ranking('独苗')])} autoSave={autoSave()} /></App>);
    const box = document.querySelector('[data-testid="title-fuse-checkbox"]') as HTMLInputElement;
    expect(box).toBeTruthy();
    expect(box.disabled).toBe(true);
    expect(document.querySelector('[data-testid="title-fuse-books"]')!.textContent).toContain('至少要 2 本');
  });

  it('够两本时默认开启，界面点名会熔哪几本，请求里带的就是这几本', async () => {
    mockGenerate.mockResolvedValueOnce(TITLE_RESULT);
    const cards = [
      ranking('甲'),
      decon('甲', { gold: { name: '捡垃圾换钱', mechanism: '捡到就换钱' } }),
      ranking('乙'),
      decon('乙', { chars: [{ role: '女主', surface: '乖乖女', actual: '资本操盘手' }] }),
    ];
    render(<App><TitlePanel project={projectWith(cards)} autoSave={autoSave()} /></App>);
    expect(document.querySelector('[data-testid="title-fuse-books"]')!.textContent).toContain('《甲》');
    expect(document.querySelector('[data-testid="title-fuse-books"]')!.textContent).toContain('《乙》');

    await clickGenerate();
    const extra = mockGenerate.mock.calls[0][4];
    expect(extra).toMatchObject({ fuse: true, titleCount: 12 });
    // A 必须是带金手指机制的那本：熔法第一步就取 A 的机制
    expect(extra.fuseBooks[0]).toBe('甲');
    expect(extra.fuseBooks).toContain('乙');
  });

  it('没勾熔炉时请求里不带 fuse，后端按单本借鉴跑', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [], text: '某书名', fusion: { enabled: false, books: [] } });
    const cards = [ranking('甲'), decon('甲', { gold: { name: '读心' } }), ranking('乙')];
    render(<App><TitlePanel project={projectWith(cards)} autoSave={autoSave()} /></App>);
    const box = document.querySelector('[data-testid="title-fuse-checkbox"]') as HTMLInputElement;
    fireEvent.click(box);
    await clickGenerate();
    expect(mockGenerate.mock.calls[0][4]).toMatchObject({ fuse: false });
  });

  it('选了 3 条就按 3 条发：数量必须真进请求，不能只改界面文案', async () => {
    mockGenerate.mockResolvedValueOnce({ ...TITLE_RESULT, title_count_target: 3 });
    const cards = [ranking('甲'), decon('甲', { gold: { name: '读心' } }), ranking('乙')];
    render(<App><TitlePanel project={projectWith(cards)} autoSave={autoSave()} /></App>);
    const host = document.querySelector('[data-testid="title-count-select"]') as HTMLElement;
    expect(host).toBeTruthy();
    fireEvent.mouseDown(host.querySelector('.ant-select-selector') ?? host);
    const option = [...document.querySelectorAll('.ant-select-item-option')].find((el) =>
      (el.textContent ?? '').includes('3 条')
    ) as HTMLElement;
    expect(option).toBeTruthy();
    fireEvent.click(option);
    await clickGenerate();
    expect(mockGenerate.mock.calls[0][4]).toMatchObject({ titleCount: 3 });
  });

  it('预览弹窗如实显示熔了几本、每本带什么料', async () => {
    mockGenerate.mockResolvedValueOnce(TITLE_RESULT);
    const cards = [ranking('甲'), decon('甲', { gold: { name: '读心' } }), ranking('乙')];
    render(<App><TitlePanel project={projectWith(cards)} autoSave={autoSave()} /></App>);
    await clickGenerate();
    const line = await screen.findByTestId('stage-fusion-line');
    expect(line.textContent).toContain('《甲》（金手指机制）');
    expect(line.textContent).toContain('《乙》');
    // 候选上的「熔：…」也要在，不能只报总数
    expect(await screen.findByText('熔：A 的机制 + B 的反差')).toBeTruthy();
  });
});

describe('挑书规则（与后端同一套）', () => {
  it('A 优先给有金手指机制的书，没料的书垫底且标 hasIntel=false', () => {
    const books = pickFusionBooks({
      source_cards: [
        ranking('丙'),
        decon('乙', { chars: [{ role: '女主', surface: '乖乖女', actual: '资本操盘手' }] }),
        decon('甲', { gold: { name: '捡垃圾换钱' } }),
      ],
    });
    expect(books.map((b) => b.title)).toEqual(['甲', '乙', '丙']);
    expect(books[2].hasIntel).toBe(false);
  });

  it('同一本书的多张拆书卡只算一本；点名不存在的书不会被塞进来', () => {
    const books = pickFusionBooks(
      { source_cards: [ranking('甲'), decon('甲', { gold: { name: '读心' } }), decon('甲', { opening: { opening_summary: '开局打脸' } })] },
      ['查无此书', '甲']
    );
    expect(books.map((b) => b.title)).toEqual(['甲']);
    expect(books[0].materials).toEqual(['金手指机制', '开篇钩子']);
  });

  it('少于两本不给开熔炉，原因里写清数量', () => {
    expect(fusionReadiness([]).ok).toBe(false);
    expect(fusionReadiness([]).reason).toContain('还没有对标书');
    expect(fusionReadiness([{ title: '独苗', hasIntel: false, materials: [] }]).reason).toContain('只有 1 本');
  });
});
