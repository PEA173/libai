// @vitest-environment jsdom
/**
 * 界面不许把"形状合群"说成"达标/能爆"。
 *
 * 依据（2026-09-28 三条实测，全部 0 token 或本机真数据）：
 * - 我们的 7 条形状判据在榜上前十与第 21-30 名之间无差异：书名 3.63 vs 3.67、简介 3.73 vs 3.72；
 * - 9 个单特征（长度/数字/问号/第一人称/转折/独有 2-gram…）效果量全部 |差/σ| ≤ 0.11；
 * - 让模型当签约编辑从 12 个真书名里挑出前十，命中率 42%（随机基线 50%）。
 * 所以结构分只能回答"像不像本分类"，不能回答"会不会爆"。
 * 旧文案「达本分类线 / 已达标 / 已经过本分类榜上线」把一个形状判定包装成了质量承诺，
 * 用户明确要求"必须达爆款"时，这种措辞就是误导。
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
  project_id: 'ip_claim',
  current_stage: 'title',
  blueprint: { channel: '男频', category: '都市高武', title: '旧书名' },
  stage_contents: { category: { draft: '{"channel":"男频","category":"都市高武"}' } },
  ai_content: {},
} as unknown as IncubationProject;

const autoSave = () => ({
  schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn(),
}) as unknown as ReturnType<typeof useAutoSaveIncubation>;

const OK = {
  title: '开箱必出神话级，阁下如何应对？', formula: '反差+悬念', hook: '开箱', image: '神话级',
  image_ok: true, score: 6, max_score: 7, line: 'recommend', percentile: 84,
  missing: [], missing_detail: [],
  clash: { sim: 0.09, with: '', threshold: 0.38 }, duplicate_of: null, recommended: true,
};
const BENCH = {
  available: true, category: '都市高武', sample_n: 31, synced_at: '2026-09-28 12:00',
  floor_line: 4, median_line: 4, length_band: [12, 15],
};

beforeEach(() => vi.clearAllMocks());

const open = async () => {
  mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH, max_rounds: 5 });
  render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
  const trigger = await screen.findByText(/AI 生成书名/);
  trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
  await screen.findAllByText(/形状合群|不合群/);
};

describe('不许把形状判定说成质量承诺', () => {
  it('过中位的候选标「形状合群」，不再出现「达本分类线」', async () => {
    await open();
    expect(await screen.findByText('形状合群')).toBeTruthy();
    expect(screen.queryByText('达本分类线')).toBeNull();
  });

  it('要写明这条分不证明会爆，并给出实测依据', async () => {
    await open();
    // 免责声明与它的实测依据必须在同一句里（只写"不证明会爆"不给数字，等于换一种说法唬人）
    const nodes = await screen.findAllByText(/不证明会爆/);
    const near = nodes.map((n) => (n.parentElement?.textContent || '') + (n.textContent || ''));
    expect(near.some((t) => /21-30/.test(t) && /3\.6/.test(t))).toBe(true);
  });

  it('按钮不许再出现「已达标」这种说法', async () => {
    await open();
    expect(screen.queryByText('已达标')).toBeNull();
    expect(screen.getByText(/形状已合群/)).toBeTruthy();
  });
});
