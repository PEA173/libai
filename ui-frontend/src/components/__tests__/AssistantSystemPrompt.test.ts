/**
 * 助手 system 的唯一构造点守卫。
 *
 * 之前三处对话路径各自写 `content: GROUNDED_SYSTEM_PROMPT`，同一份提示词散在三个地方——
 * 加任何一段上下文都要改三遍，改漏一处就是两套口径（方法卡这次要注入的就是第三段）。
 * 这里钉两件事：
 *  1. 拼出来的 system 确实带上后端给的方法卡块，且取不到时干净退回基础提示词；
 *  2. 组件里**不许再出现** `content: GROUNDED_SYSTEM_PROMPT`（必须走 buildAssistantSystemPrompt）。
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  GROUNDED_SYSTEM_PROMPT, assistantMethodCardCount, ensureAssistantMethodBlock,
  buildAssistantSystemPrompt, reportAssistantMethodUsage, setAssistantMethodBlock,
  setAssistantMethodBlockLoader, setAssistantMethodUsageReporter,
} from '../GlobalAIAssistant.types';

const BLOCK = '【作者确认过的创作方法卡（从学习来源提炼、经作者裁决，可直接用于检查本作品）】\n- 【信息分流降问答】…';

describe('助手 system 单一构造点', () => {
  it('没拉到块时就是基础提示词，不掺空段', () => {
    setAssistantMethodBlock('', []);
    expect(buildAssistantSystemPrompt()).toBe(GROUNDED_SYSTEM_PROMPT);
    expect(assistantMethodCardCount()).toBe(0);
  });

  it('拉到块后拼在末尾，并记下真正带进去几张', () => {
    setAssistantMethodBlock(BLOCK, [7, 8, 9]);
    const prompt = buildAssistantSystemPrompt();
    expect(prompt.startsWith(GROUNDED_SYSTEM_PROMPT)).toBe(true);
    expect(prompt).toContain('信息分流降问答');
    expect(assistantMethodCardCount()).toBe(3);
    // 只留一段，不许重复堆叠
    expect(prompt.split('作者确认过的创作方法卡')).toHaveLength(2);
  });

  it('纯空白块等于没块（后端无确认卡时返回空串，不许留下孤立换行）', () => {
    setAssistantMethodBlock('   \n ', [5]);
    expect(buildAssistantSystemPrompt()).toBe(GROUNDED_SYSTEM_PROMPT);
  });

  it('组件里不许再直接引用 GROUNDED_SYSTEM_PROMPT 当 system 内容', () => {
    const src = readFileSync(resolve(__dirname, '../../components/GlobalAIAssistant.tsx'), 'utf-8');
    expect(src).not.toMatch(/content:\s*GROUNDED_SYSTEM_PROMPT/);
    const uses = (src.match(/buildAssistantSystemPrompt\(\)/g) || []).length;
    expect(uses).toBeGreaterThanOrEqual(3);
  });

  it('每条发送路径都要先 ensure 注入块（真数据实测过：打开面板就发会抢在响应之前，system 缺段）', () => {
    const src = readFileSync(resolve(__dirname, '../../components/GlobalAIAssistant.tsx'), 'utf-8');
    const awaits = (src.match(/await ensureAssistantMethodBlock\(\);/g) || []).length;
    const builds = (src.match(/buildAssistantSystemPrompt\(\)/g) || []).length;
    expect(builds).toBeGreaterThanOrEqual(3);
    // 有几处拼 system 就有几处等齐，否则就是"某条路径忘了 await"的竞态
    expect(awaits).toBeGreaterThanOrEqual(builds);
  });

  it('ensure 会等一个慢到的 loader，并且只发一次请求', async () => {
    setAssistantMethodBlock('', []);
    let calls = 0;
    let release: () => void = () => {};
    const slow = new Promise<void>((res) => { release = res; });
    setAssistantMethodBlockLoader(async () => {
      calls += 1;
      await slow;
      setAssistantMethodBlock('【作者确认过的创作方法卡】\n- 【慢到的卡】内容', [11]);
    });

    const first = ensureAssistantMethodBlock();
    const second = ensureAssistantMethodBlock();
    expect(buildAssistantSystemPrompt()).not.toContain('慢到的卡'); // 还没到
    release();
    await Promise.all([first, second]);
    expect(calls).toBe(1);
    expect(buildAssistantSystemPrompt()).toContain('慢到的卡');

    // 已经有了就不再取
    await ensureAssistantMethodBlock();
    expect(calls).toBe(1);
    setAssistantMethodBlock('', []);
  });

  it('用量只在"真的发出去"时上报，且带的是这次注入的那几张 id', () => {
    const reported: number[][] = [];
    setAssistantMethodUsageReporter((ids) => reported.push(ids));
    setAssistantMethodBlock('', []);
    expect(reportAssistantMethodUsage()).toBe(0);
    expect(reported).toHaveLength(0); // 没带上任何卡就不该上报

    setAssistantMethodBlock(BLOCK, [7, 8]);
    expect(reportAssistantMethodUsage()).toBe(2);
    expect(reported).toEqual([[7, 8]]);

    // 空块（后端没确认卡）即使给了 ids 也不算带上
    setAssistantMethodBlock('   ', [99]);
    expect(reportAssistantMethodUsage()).toBe(0);
  });

  it('每条发送路径都既等齐又上报（少一处上报就是把"打开过"当"用上过"的反面）', () => {
    const src = readFileSync(resolve(__dirname, '../../components/GlobalAIAssistant.tsx'), 'utf-8');
    const builds = (src.match(/buildAssistantSystemPrompt\(\)/g) || []).length;
    const reports = (src.match(/reportAssistantMethodUsage\(\);/g) || []).length;
    const awaits = (src.match(/await ensureAssistantMethodBlock\(\);/g) || []).length;
    expect(builds).toBeGreaterThanOrEqual(3);
    expect(awaits).toBeGreaterThanOrEqual(builds);
    expect(reports).toBeGreaterThanOrEqual(builds);
  });

  it('注入块走的是 learningMethods.promptBlock（口径留在服务端）', () => {
    const api = readFileSync(resolve(__dirname, '../../api/learningMethods.ts'), 'utf-8');
    expect(api).toContain("client.get('/learning/methods/prompt-block')");
    const comp = readFileSync(resolve(__dirname, '../../components/GlobalAIAssistant.tsx'), 'utf-8');
    expect(comp).toContain('methodCardsApi.promptBlock()');
    // 取失败必须留痕，但不能打断对话
    expect(comp).toMatch(/方法卡注入块没取到/);
  });
});
