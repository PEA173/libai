// @vitest-environment jsdom
/**
 * 阶段生成产物必须注入右侧 AI 助手对话流（双流派融合的第一步）：
 * - run() 成功 → appendStageChat 收到 user「【阶段生成】…」+ assistant 摘要两条消息；
 * - 摘要含候选书名/公式/钩子（title 型）或字段摘要（fields 型）；
 * - 注入消息不带 candidates（对话内不提供采纳按钮——采纳必须回弹窗过撞梗守卫）。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import { App } from 'antd';
import { generateStageStrict } from '@/api/incubate';
import StageAiGenerateButton from '@/components/incubation/StageAiGenerateButton';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import type { StageChatMsg } from '@/stores/useIncubationStore';

// 签名与 store 一致：mock.calls 才能被正确推断为 [string, string, StageChatMsg[]]
const appendStageChat = vi.fn(
  async (_pid: string, _stage: string, _msgs: StageChatMsg[]) => {},
);

vi.mock('@/api/incubate', () => ({ generateStageStrict: vi.fn() }));
vi.mock('@/components/incubation/ProseQualityPanel', () => ({ default: () => null }));
vi.mock('@/stores/useIncubationStore', () => {
  // 工厂内只建 getter（渲染时才求值），避开 hoist TDZ——同 Bookshelf.toolbar.test 口径
  const state = {
    get appendStageChat() {
      return appendStageChat;
    },
  };
  const useMock = (selector?: any) =>
    typeof selector === 'function' ? selector(state) : state;
  (useMock as any).getState = () => state;
  (useMock as any).setState = vi.fn();
  return { useIncubationStore: useMock };
});

const mockGenerate = generateStageStrict as unknown as ReturnType<typeof vi.fn>;

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const project = {
  project_id: 'ip_inject',
  current_stage: 'title',
  blueprint: { channel: '男频', category: '都市高武', title: '旧书名' },
  stage_contents: {
    category: { draft: '{"channel":"男频","category":"都市高武"}' },
    // gold_finger 的前置门禁要求 world 有内容（STAGE_PREREQS）
    world: { fields: { cognition: '单一变量推演' } },
  },
  ai_content: {
    // V28 拆书软门禁：fields 型阶段（world/gold_finger/…）无拆书卡会弹确认框拦住生成
    source_cards: [{ id: 'sc_decon_1', type: 'book_analysis', title: '对标书A' }],
  },
} as unknown as IncubationProject;

const autoSave = () => ({ schedule: vi.fn(), status: 'idle', flushNow: vi.fn(), retry: vi.fn() }) as unknown as
  ReturnType<typeof useAutoSaveIncubation>;

const OK = {
  title: '因为太无敌，我被重生者抢破头？', formula: '反差+悬念', hook: '无敌却被抢',
  score: 6, max_score: 7, line: 'recommend', percentile: 100,
  missing: [], missing_detail: [],
  clash: { sim: 0.09, with: '', threshold: 0.38 }, duplicate_of: null, recommended: true,
};

beforeEach(() => {
  vi.clearAllMocks();
  appendStageChat.mockClear();
});

afterEach(async () => {
  // 预览 Modal 挂在 body portal：cleanup 时机 + scheduler 宏任务残留会污染下一个用例
  // （同 ChapterTreeSaveGuard.test 的拆除竞态修法）
  cleanup();
  await new Promise((resolve) => setTimeout(resolve, 0));
});

describe('阶段生成 → 对话流注入', () => {
  it('书名生成成功后注入两条 stage_gen 消息，摘要含候选书名与钩子', async () => {
    mockGenerate.mockResolvedValueOnce({ stage: 'title', candidates: [OK], text: OK.title });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    const trigger = await screen.findByText(/AI 生成书名/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(mockGenerate).toHaveBeenCalled());
    await screen.findAllByText(/榜上结构分|不进推荐|不给评级|形状合群/);
    await waitFor(() => expect(appendStageChat).toHaveBeenCalledTimes(1));

    const [pid, stage, msgs] = appendStageChat.mock.calls[0];
    expect(pid).toBe('ip_inject');
    expect(stage).toBe('title');
    expect(msgs).toHaveLength(2);
    const [user, assistant] = msgs;
    expect(user.role).toBe('user');
    expect(user.kind).toBe('stage_gen');
    expect(user.content).toContain('【阶段生成】');
    expect(user.content).toContain('书名');
    expect(assistant.role).toBe('assistant');
    expect(assistant.kind).toBe('stage_gen');
    expect(assistant.content).toContain('因为太无敌，我被重生者抢破头？');
    expect(assistant.content).toContain('反差+悬念');
    expect(assistant.content).toContain('无敌却被抢');
    // 不带 candidates：采纳必须回弹窗过撞梗守卫
    expect(assistant.candidates).toBeUndefined();
  });

  it('fields 型阶段注入字段摘要（中文名 + 截断）', async () => {
    const longVal = '核心机制很复杂'.repeat(40);
    mockGenerate.mockResolvedValueOnce({
      stage: 'gold_finger',
      fields: { external_form: '一枚青铜罗盘', mechanism: longVal, limits: '' },
    });
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="gold_finger" /></App>);
    const trigger = await screen.findByText(/AI 生成金手指/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await waitFor(() => expect(appendStageChat).toHaveBeenCalledTimes(1));

    const [, stage, msgs] = appendStageChat.mock.calls[0];
    expect(stage).toBe('gold_finger');
    const assistant = msgs[1];
    expect(assistant.content).toContain('外在构型：一枚青铜罗盘');
    expect(assistant.content).toContain('核心机制：');
    expect(assistant.content).toContain('…');
    // 空字段不进摘要
    expect(assistant.content).not.toContain('限制：');
  });

  it('生成失败不注入（错误留在弹窗内）', async () => {
    mockGenerate.mockRejectedValueOnce(new Error('模型超时'));
    render(<App><StageAiGenerateButton project={project} autoSave={autoSave()} stage="title" /></App>);
    const trigger = await screen.findByText(/AI 生成书名/);
    trigger.closest('button')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await screen.findByText(/模型超时/);
    expect(appendStageChat).not.toHaveBeenCalled();
  });
});
