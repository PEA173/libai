// @vitest-environment jsdom
/**
 * T-210 缺陷① 的闸门：上下文计量必须跟真实用量一致，且拿不到数据时不许画假 0%。
 *
 * 用户截图现场：右下角「AI 用量: 77.9k tkn」，同一屏输入区下方却是「上下文 0% (2k/1M)」。
 * 根因不是请求失败，是分子口径：百分比只用「服务端装配估算 + 前端字符估算」，
 * 服务商真实返回的 usage 从来没进过分母上方的那个数字。
 *
 *   a. 真实用量 77900 / 上限 1M ⇒ ≈8%，不是 0%（反向验证：把计量改回恒 0，这条立刻红）
 *   b. /context/budget 失败 ⇒ 不出现 0%，显示「用量未知」并可点击重试
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

/* T-214 起上限只认模型声明的窗口：1M 窗口 − 8k 预留 = 992k 可用上限（来源 model:<id>）。
   旧 mock 写的是 limit_source:'default' + 1M —— 那是「假装 1M」，现在会显示「未知」。 */
const budgetOk = {
  data: {
    context_limit: 992_000,
    window: 1_000_000,
    window_known: true,
    reserved: 8000,
    used: 1,
    remaining: 991_999,
    usage_pct: 0,
    compression_status: 'normal',
    auto_clear: true,
    details: { sections: 1, truncated: false, section_types: ['user_instruction'] },
    limit_source: 'model:m-t210',
  },
};

const getMock = vi.fn(async (): Promise<any> => budgetOk);

vi.mock('@/api/client', () => ({
  default: { get: (...args: unknown[]) => getMock(...(args as [])) },
}));

import { ContextMeter, sumInflightOutputTokens, sumMessageUsageTokens } from '../ContextMeter';
import { computeContextUsage } from '@/components/ContextBudgetBar';

/** 与 UI 真实消息同形：服务商 usage 落在每条消息上（editorTypes.AIMessage.usage） */
const realMessages = [
  { content: '正文一千字…'.repeat(30), usage: { promptTokens: 51_000, completionTokens: 12_400, totalTokens: 63_400, cachedTokens: 0 } },
  { content: '继续', usage: { promptTokens: 12_000, completionTokens: 2_500, totalTokens: 14_500, cachedTokens: 0 } },
];

beforeEach(() => {
  cleanup();
  getMock.mockReset();
  getMock.mockImplementation(async () => budgetOk);
});

describe('T-210 ① 上下文计量与真实用量一致', () => {
  it('a) 已发生 77900 tokens / 上限 1M ⇒ 约 8%，不是 0%', async () => {
    const messages = [
      ...realMessages,
      { content: '再一轮', usage: { promptTokens: 0, completionTokens: 0, totalTokens: 0, cachedTokens: 0 } },
    ];
    // 真实累计 = 63400 + 14500 = 77900
    expect(sumMessageUsageTokens(messages)).toBe(77_900);

    render(<ContextMeter messages={messages} />);

    const meter = await screen.findByTestId('context-meter');
    await waitFor(() => expect(meter.textContent).toContain('8%'));

    expect(meter.textContent).not.toContain('0%');
    expect(meter.textContent).not.toContain('用量未知');
    // 文案说的是「用量」，不是长度设置
    expect(meter.textContent).toContain('上下文用量');
  });

  it('a2) 纯函数口径：真实用量大于装配估算时取真实用量', () => {
    expect(computeContextUsage({ serverUsed: 1, activeTokenCount: 2000, actualTokens: 77_900, contextLimit: 1_000_000 }))
      .toEqual({ used: 77_900, pct: 8 });
    // 估算大于真实（罕见）时仍取两者最大，不吃掉任何一份已发生的消耗
    expect(computeContextUsage({ serverUsed: 0, activeTokenCount: 40_000, actualTokens: 1000, contextLimit: 1_000_000 }).pct).toBe(4);
  });

  it('a3) 模型还在输出时：流式正文计入已用，读数随输出增长而不是等 done 才跳', async () => {
    // 只估「还没进任何已完成 usage」的消息：streaming / tool-running 才算
    expect(sumInflightOutputTokens([
      { content: '甲'.repeat(300), status: 'streaming' },
      { content: '乙'.repeat(300), status: 'tool-running' },
      { content: '丙'.repeat(300), status: 'done' },
      { content: '丁'.repeat(300) },
    ])).toBe(200);

    const doneMsg = {
      content: '已完成的一轮',
      usage: { promptTokens: 51_000, completionTokens: 12_400, totalTokens: 63_400 },
    };
    const { rerender } = render(
      <ContextMeter messages={[{ ...doneMsg, content: '甲'.repeat(3_000), status: 'streaming' }]} />,
    );
    const meter = await screen.findByTestId('context-meter');
    // 63400 已完成 + 3000 字流式 ≈ 1000 tok ⇒ 64400/992000 ≈ 6%
    await waitFor(() => expect(meter.textContent).toContain('6%'));

    rerender(
      <ContextMeter messages={[{ ...doneMsg, content: '甲'.repeat(300_000), status: 'streaming' }]} />,
    );
    // 流式涨到 300000 字 ≈ 100000 tok ⇒ ~163400/992000 ≈ 16%，读数不再冻住
    await waitFor(() => expect(meter.textContent).toContain('16%'));
  });

  it('b) /context/budget 失败 ⇒ 不显示 0%，显示「用量未知」', async () => {
    getMock.mockImplementation(async () => {
      throw new Error('network down');
    });

    render(<ContextMeter messages={realMessages} />);

    const unknown = await screen.findByTestId('context-meter-unknown');
    // T-219：没指定模型时读不到，终态是「未选择模型」（不再停在读取中，也不再只写「未知」）
    await waitFor(() => expect(unknown.textContent).toContain('未选择模型'));
    // 关键：一个百分号都不许出现（0% 是假数字）
    expect(document.body.textContent || '').not.toContain('%');
    expect(document.body.textContent || '').not.toContain('0k');
  });

  it('b2) 服务端返回空荷载（没有 context_limit）同样按「未知」处理', async () => {
    getMock.mockImplementation(async () => ({ data: { success: false, data: null } }));

    render(<ContextMeter messages={realMessages} />);

    const unknown = await screen.findByTestId('context-meter-unknown');
    await waitFor(() => expect(unknown.textContent).toContain('未选择模型'));
    expect(document.body.textContent || '').not.toContain('%');
  });
});
