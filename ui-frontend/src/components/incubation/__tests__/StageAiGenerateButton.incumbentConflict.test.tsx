// @vitest-environment jsdom
/**
 * 「换名不许换得更差」的护栏不许护住一条软件自己判「不进推荐」的现名。
 *
 * 起因（2026-09-28 玄幻脑洞 ip_mugtpymt_s2qkyy 实测）：现名《我就解析个废丹，怎么满级了》
 * 结构分 5/7，却被异源词判成「不进推荐」；降级守卫只比分数，于是把同批 3 条 4/7 的干净候选
 * 全挡在门外，界面还写着「保留现名，别换更差的」。用户看到的是一个两头矛盾的决定。
 *
 * 后端现在会区分两种提示：真降级（这批更差）与现名自身有病（要你拍板）。
 * 界面必须照这两种文案分开显示，不许把后者也套上「不比现在这条更好」。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { App } from 'antd';
import { generateStageStrict } from '@/api/incubate';
import StageAiGenerateButton from '@/components/incubation/StageAiGenerateButton';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

vi.mock('@/api/incubate', () => ({ generateStageStrict: vi.fn() }));
vi.mock('@/components/incubation/ProseQualityPanel', () => ({ default: () => null }));

const mockGenerate = generateStageStrict as unknown as ReturnType<typeof vi.fn>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const project = {
  project_id: 'ip_incumbent',
  current_stage: 'title',
  blueprint: { channel: '男频', category: '玄幻脑洞', title: '我就解析个废丹，怎么满级了' },
  stage_contents: { category: { draft: '{"channel":"男频","category":"玄幻脑洞"}' } },
  ai_content: { title: { accepted: '我就解析个废丹，怎么满级了' } },
} as unknown as IncubationProject;

const autoSave = () => ({
  schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn(),
}) as unknown as ReturnType<typeof useAutoSaveIncubation>;

const BENCH = {
  available: true, category: '玄幻脑洞', sample_n: 34, synced_at: '2026-09-28 12:00',
  floor_line: 4, median_line: 4, length_band: [12, 15],
};
const SCORE = (score: number) => ({
  score, max_score: 7, line: 'recommend', percentile: 88,
  missing: [], missing_detail: [],
});
const CAND = (title: string, recommended = true) => ({
  title, formula: 'A 直球流', hook: '钩子', image: '',
  ...SCORE(recommended ? 4 : 7), recommended, clash: { sim: null, with: '', threshold: 0.38 },
  duplicate_of: null, library_repeats: [], image_ok: false, soul_defects: [], truncated: false,
});

const openTitle = async (result: any) => {
  mockGenerate.mockResolvedValueOnce(result);
  render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
  const trigger = await screen.findByText(/AI 生成书名/);
  trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
};

beforeEach(() => vi.clearAllMocks());

describe('书名面板的换名提示分两种', () => {
  it('现名自身不进推荐时，显示「要你拍板」而不是「这批不比现在好」', async () => {
    await openTitle({
      stage: 'title', text: '废丹换满级，我一剑开仙门', benchmark: BENCH,
      candidates: [CAND('废丹换满级，我一剑开仙门')],
      incumbent: { title: '我就解析个废丹，怎么满级了', ...SCORE(5) },
      downgrade: false,
      downgrade_head: '现在这条书名自己就不进推荐',
      downgrade_note: '异源词：「解析」……同批有 1 条不带这个词的候选，比现名低 1 项形状分——这条得你拍。',
      directive: '', max_rounds: 5,
    });
    expect(await screen.findByText(/现在这条书名自己就不进推荐/)).toBeTruthy();
    expect(screen.queryByText(/这批书名不比现在这条更好/)).toBeNull();
  });

  it('真降级时仍显示「不比现在这条更好」（放行新情况不许拆掉旧护栏）', async () => {
    await openTitle({
      stage: 'title', text: '我就解析个废丹，怎么满级了', benchmark: BENCH,
      candidates: [CAND('废丹换满级，我一剑开仙门', false)],
      incumbent: { title: '我就解析个废丹，怎么满级了', ...SCORE(6) },
      downgrade: true,
      downgrade_head: '这批书名不比现在这条更好',
      downgrade_note: '这批最高只有 4/7，不比现在这条（6/7）更好——保留现名，别换更差的',
      directive: '', max_rounds: 5,
    });
    expect(await screen.findByText(/这批书名不比现在这条更好/)).toBeTruthy();
    expect(screen.queryByText(/现在这条书名自己就不进推荐/)).toBeNull();
  });
});
