// @vitest-environment jsdom
/**
 * 书名候选必须带「本分类榜上结构分」与撞梗判定，重写按钮必须真的多轮并把处方端回去。
 *
 * 起因（2026-09-26 对比 7 个孵化项目与 34 分类 2220 本榜单）：弹窗一次铺 3 条候选，
 * 榜上第 6 百分位的《兵王签到：从被退婚到镇压众生》和第 100 百分位的长得一模一样，
 * 新手没有任何依据点「采纳」；「重新生成」也只是同一份提示词再赌一次。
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
  project_id: 'ip_score',
  current_stage: 'title',
  blueprint: { channel: '男频', category: '都市高武', title: '旧书名' },
  stage_contents: { category: { draft: '{"channel":"男频","category":"都市高武"}' } },
  ai_content: {},
} as unknown as IncubationProject;

const autoSave = () => ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
  ReturnType<typeof useAutoSaveIncubation>;

const BELOW = {
  title: '兵王签到：从被退婚到镇压众生', formula: '反差+悬念', hook: '退婚打脸',
  score: 2, max_score: 7, line: 'below', percentile: 6,
  missing: ['第一人称'], missing_detail: ['第一人称｜榜上 52% 书名带「我/咱」视角'],
  clash: { sim: 0.1, with: '', threshold: 0.38 }, duplicate_of: null, recommended: false,
};
const OK = {
  title: '因为太无敌，我被重生者抢破头？', formula: '反差+悬念', hook: '无敌却被抢', image: '重生者',
  image_ok: true, score: 6, max_score: 7, line: 'recommend', percentile: 100,
  missing: [], missing_detail: [],
  clash: { sim: 0.09, with: '', threshold: 0.38 }, duplicate_of: null, recommended: true,
};
const CLONE = {
  title: '开箱必出神话级，阁下该如何应对', formula: '一句话梗概', hook: '开箱',
  score: 4, max_score: 7, line: 'floor', percentile: 40, missing: [], missing_detail: [],
  clash: { sim: 0.96, with: '开箱必出神话级，阁下如何应对？', threshold: 0.38 },
  duplicate_of: null, recommended: false,
};
const BENCH = { available: true, category: '都市高武', sample_n: 31, synced_at: '2026-09-24 12:00', floor_line: 3, median_line: 4, length_band: [12, 15] };

const openWith = async (result: any) => {
  mockGenerate.mockResolvedValueOnce(result);
  render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
  const trigger = await screen.findByText(/AI 生成书名/);
  trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
  await screen.findAllByText(/榜上结构分|不进推荐|不给评级/);
};

beforeEach(() => vi.clearAllMocks());

describe('书名候选的榜上评级展示', () => {
  it('基准本身要说清：按哪个分类、多少本、快照哪天', async () => {
    await openWith({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH });
    const line = await screen.findByText(/评级基准/);
    expect(line.textContent).toContain('都市高武');
    expect(line.textContent).toContain('31');
    expect(line.textContent).toContain('2026-09-24');
  });

  it('线下候选标「不进推荐」并列出缺项依据', async () => {
    await openWith({ stage: 'title', candidates: [BELOW, OK], text: OK.title, benchmark: BENCH });
    expect(await screen.findAllByText('不进推荐')).toHaveLength(1);
    expect(screen.getByText('形状合群')).toBeTruthy();
    expect(screen.getByText(/榜上 52% 书名带/)).toBeTruthy();
  });

  it('撞梗候选要点名撞的是哪一本', async () => {
    await openWith({ stage: 'title', candidates: [CLONE, OK], text: OK.title, benchmark: BENCH });
    const why = await screen.findByText(/换皮：与在榜/);
    expect(why.textContent).toContain('开箱必出神话级，阁下如何应对？');
    expect(why.textContent).toContain('0.96');
  });

  it('本分类没基准时不给评级，也不假装达标', async () => {
    mockGenerate.mockResolvedValueOnce({
      stage: 'title', candidates: [{ ...OK, score: null, line: null, recommended: null }],
      text: OK.title, benchmark: { available: false, reason: '分类「都市高武」在榜样本不足' },
    });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    const trigger = await screen.findByText(/AI 生成书名/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const warn = await screen.findByText(/书名这次不给评级/);
    expect(warn).toBeTruthy();
    // 说不评级必须同时说清为什么：只留一句"不给评级"，用户会以为是软件坏了
    expect(await screen.findByText(/在榜样本不足/)).toBeTruthy();
    expect(screen.queryByText('形状合群')).toBeNull();
  });
});

describe('重写到合群', () => {
  it('第一轮线下就再来一轮，第二轮把缺项处方与被否书名端回去', async () => {
    mockGenerate
      .mockResolvedValueOnce({ stage: 'title', candidates: [BELOW], text: BELOW.title, benchmark: BENCH, directive: '第一人称：改成主角自己的口吻', max_rounds: 5 })
      .mockResolvedValueOnce({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH, max_rounds: 5 });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    const trigger = await screen.findByText(/AI 生成书名/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(1));
    const fix = await screen.findByText(/重写到合群/);
    fix.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(2));
    const second = mockGenerate.mock.calls[1][2];
    expect(second.directive).toContain('第一人称');
    expect(second.rejected).toEqual([BELOW.title]);
    await waitFor(() => expect(screen.getByText('形状合群')).toBeTruthy());
  });

  it('已经达标时不再多烧一次调用', async () => {
    await openWith({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH, max_rounds: 5 });
    expect(boardReached({ stage: 'title', candidates: [OK], benchmark: BENCH })).toBe(true);
    expect(mockGenerate).toHaveBeenCalledTimes(1);
  });

  it('达标后「重写到达标」按钮变灰并说明原因，不诱导重复付费', async () => {
    await openWith({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH, max_rounds: 5 });
    const btn = screen.getByText('形状已合群').closest('button')!;
    expect(btn.disabled).toBe(true);
    expect(mockGenerate).toHaveBeenCalledTimes(1);
  });

  it('这批不如现有书名时，弹窗必须写"不比现在这条更好"', async () => {
    await openWith({
      stage: 'title',
      candidates: [{ ...OK, score: 4, percentile: 55, recommended: true }],
      text: OK.title, benchmark: BENCH,
      incumbent: { title: '武考零分？我靠被讨厌登顶江城', score: 6, max_score: 7, line: 'recommend', percentile: 100 },
      downgrade: true,
      downgrade_note: '这批最高只有 4/7，不比现在这条（6/7）更好——保留现名，别换更差的',
    });
    expect(await screen.findByText('这批书名不比现在这条更好')).toBeTruthy();
    expect(screen.getByText(/不比现在这条（6\/7）更好/)).toBeTruthy();
  });

  it('无基准 = null：既不判达标也不判不达标（不白烧 5 轮）', () => {
    expect(boardReached({ stage: 'title', candidates: [OK], benchmark: { available: false } })).toBeNull();
  });

  it('书名才回灌被否书名，简介不该把整篇正文当《》塞回去', () => {
    const r = { stage: 'intro', text: '一段很长的简介', intro_score: { score: 1, max_score: 7, line: 'below', percentile: 3, missing: [], missing_detail: ['字数分位｜榜上简介 P25-P75 = 279-452 字'] } };
    expect(revisePayload(r as any, 'title').rejected).toEqual(['一段很长的简介']);
    const intro = revisePayload(r as any, 'intro');
    expect(intro.rejected).toEqual([]);
    expect(intro.directive).toContain('字数分位');
  });
});

describe('工单-103 再次点「AI 生成X」不许静默复用上次结果', () => {
  const openModal = async () => {
    const trigger = await screen.findByText(/AI 生成书名/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  };

  it('第一次点：没有上次结果，直接开跑', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    await openModal();
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(1));
  });

  it('已有上次结果时再点：先问一句再花钱，不静默铺旧内容', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    await openModal();
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(1));
    // 关掉预览
    [...document.querySelectorAll('.ant-modal-footer button')].find((b) => b.textContent.includes('取'))!
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await openModal();
    // 关键：不能再"看起来生成完了"却 0 次调用——必须出现"重新生成一份"的确认
    const ask = await screen.findByRole('button', { name: /重新生成一份/ });
    expect(ask).toBeTruthy();
    expect(mockGenerate).toHaveBeenCalledTimes(1);
  });

  it('确认重跑后真的再调一次', async () => {
    mockGenerate.mockResolvedValue({ stage: 'title', candidates: [OK], text: OK.title, benchmark: BENCH });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    await openModal();
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(1));
    [...document.querySelectorAll('.ant-modal-footer button')].find((b) => b.textContent.includes('取'))!
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await openModal();
    const ok = await screen.findByText('重新生成一份');
    ok.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(mockGenerate).toHaveBeenCalledTimes(2));
  });
});
