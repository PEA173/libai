// @vitest-environment jsdom
/**
 * 简介「形状够了但正文有病句」时必须照样写到脸上，不许被"达标"两个字盖掉。
 *
 * 起因（2026-09-28，读用户提供的 `梨最好食小说提示词/最新整合` 后对账）：
 * 那份提示词的语言纯净度铁律「绝对禁止『故事讲述了…』『本书主角…』」和元词汇禁令，
 * 拿到全榜 2171 条真简介正文上实测是站得住的（这些词 0%~0.18%），
 * 而我们的成品里真有「保证每日爆更，炼丹爽点不断」「书架竟自动 rearranged 成通往禁闭区的通道」——
 * 这两条当时结构分都是 5/7、6/7，界面上显示「达本分类线」，用户根本看不见病句。
 *
 * 所以：缺陷不参与打分（榜上没有对照组，算进分数就是第四次把低先例当缺陷），
 * 但必须①不进推荐、②进下一轮处方、③在界面上点名。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { generateStageStrict } from '@/api/incubate';
import StageAiGenerateButton, {
  boardReached,
  revisePayload,
} from '@/components/incubation/StageAiGenerateButton';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({ generateStageStrict: vi.fn() }));
vi.mock('@/components/incubation/ProseQualityPanel', () => ({ default: () => null }));

const mockGenerate = generateStageStrict as unknown as ReturnType<typeof vi.fn>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const project = {
  project_id: 'ip_defect',
  current_stage: 'intro',
  blueprint: { channel: '男频', category: '玄幻脑洞', title: '丹炉炸了，我拿废丹炼出九转金丹' },
  stage_contents: { category: { draft: '{"channel":"男频","category":"玄幻脑洞"}' } },
  ai_content: { title: { accepted: '丹炉炸了，我拿废丹炼出九转金丹' } },
} as unknown as IncubationProject;

const autoSave = () => ({
  schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn(),
}) as unknown as ReturnType<typeof useAutoSaveIncubation>;

const SCORE_OK = {
  score: 6, max_score: 7, line: 'recommend', percentile: 92,
  missing: [], missing_detail: [],
};
const DEFECTS = [
  '讲述腔：正文出现「爽点」——榜上 2171 条简介正文只有 1 条（0.05%）这么写。简介要演这本书，不是向编辑介绍这本书',
];
const BENCH = {
  available: true, category: '玄幻脑洞', sample_n: 30, synced_at: '2026-09-28 12:00',
  floor_line: 3, median_line: 4, length_band: [237, 374],
};

beforeEach(() => vi.clearAllMocks());

describe('boardReached 要看缺陷，不只看得分', () => {
  it('结构分达标但有讲述腔缺陷：判未达标，不许直接采纳', () => {
    expect(boardReached({
      stage: 'intro', intro_score: SCORE_OK, benchmark: BENCH, intro_defects: DEFECTS,
    } as any)).toBe(false);
  });

  it('结构分达标且零缺陷：才算达标', () => {
    expect(boardReached({
      stage: 'intro', intro_score: SCORE_OK, benchmark: BENCH, intro_defects: [], defect_free: true,
    } as any)).toBe(true);
  });
});

describe('处方回灌', () => {
  it('下一轮的 directive 必须带上缺陷原文，否则重写五轮还在原地打转', () => {
    const p = revisePayload({
      stage: 'intro', text: '保证每日爆更，炼丹爽点不断', intro_score: SCORE_OK, intro_defects: DEFECTS,
    } as any, 'intro');
    expect(p.directive).toContain('爽点');
  });
});

describe('简介面板的缺陷展示', () => {
  const openIntro = async (result: any) => {
    mockGenerate.mockResolvedValueOnce(result);
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="intro" /></App>);
    const trigger = await screen.findByText(/AI 生成作品简介/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
  };

  it('达标但有缺陷时，既要显示达分也要点名缺陷，不许只报喜', async () => {
    await openIntro({
      stage: 'intro', text: '保证每日爆更，炼丹爽点不断', benchmark: BENCH,
      intro_score: SCORE_OK, intro_defects: DEFECTS, defect_free: false, directive: '',
      max_rounds: 5,
    });
    expect(await screen.findByText(/榜上结构分 6\/7/)).toBeTruthy();
    const bad = await screen.findAllByText(/爽点/);
    // 缺陷区 + 红色提醒条两处都要出现，且必须原样带上"榜上只有 0.05%"这个依据
    expect(bad.some((e) => e.textContent!.includes('讲述腔') && e.textContent!.includes('0.05%'))).toBe(true);
    // 缺陷存在时不许出现"已达标"这种只报喜的说法
    expect(screen.queryByText('已达标')).toBeNull();
  });

  it('零缺陷时不给用户看空跑的缺陷区', async () => {
    await openIntro({
      stage: 'intro', text: '正常的简介正文', benchmark: BENCH,
      intro_score: SCORE_OK, intro_defects: [], defect_free: true, directive: '', max_rounds: 5,
    });
    await screen.findByText(/榜上结构分 6\/7/);
    expect(screen.queryByText(/讲述腔/)).toBeNull();
  });
});
