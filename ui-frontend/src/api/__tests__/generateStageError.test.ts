// @vitest-environment jsdom
/**
 * AI 生成失败时，弹窗必须说人话。
 *
 * 实测（2026-09-25 小白走查）：后端把中文原因放在信封里返回，旧代码只认
 * `err.response.data.detail` 一种键名，取不到就退回 axios 的英文原文 →
 * 弹窗写着「Request failed with status code 502」，小白作者完全不知道该做什么。
 *
 * 注：aiClient.post 用普通函数而不是 vi.fn()——vitest 的 spy 会记录 mock 返回的
 * rejected promise，那份记录本身算一条未被消费的拒绝，会把每个用例都判失败。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

let nextRejection: unknown = null;

vi.mock('../client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../client')>();
  return {
    ...actual,
    default: { get: vi.fn(), post: vi.fn() },
    aiClient: {
      get: vi.fn(),
      post: () =>
        nextRejection === null
          ? Promise.resolve({ code: 0, message: 'success', data: { text: 'x' } })
          : new Promise((_resolve, reject) => reject(nextRejection)),
    },
  };
});

import { generateStageStrict } from '../incubate';

/** 后端全局异常处理器把 HTTPException 归一成 200 + {success:false, msg}；少数路径仍给真 5xx + detail */
function httpError(status: number, body: unknown) {
  const err = new Error(`Request failed with status code ${status}`);
  (err as any).request = {};
  (err as any).response = { status, data: body };
  return err;
}

async function messageOf(body: unknown): Promise<string> {
  nextRejection = httpError(502, body);
  try {
    await generateStageStrict('intro', {} as never);
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
  return '(没有抛错)';
}

describe('generateStageStrict 失败原因透出', () => {
  beforeEach(() => {
    nextRejection = null;
  });

  it('detail 之外的 msg/message 键也要认', async () => {
    expect(await messageOf({ success: false, msg: '前置阶段未完成：简介还没有内容' })).toContain(
      '前置阶段未完成：简介还没有内容'
    );
  });

  it('后端只给 detail 时照旧透出', async () => {
    expect(await messageOf({ detail: 'AI 这次给的「简介」只有 7 字' })).toContain('只有 7 字');
  });

  it('拿不到后端文案时不得把 axios 英文原文丢给用户', async () => {
    const msg = await messageOf({});
    expect(msg).not.toContain('Request failed with status code');
    expect(msg).toContain('HTTP 502');
  });
});
