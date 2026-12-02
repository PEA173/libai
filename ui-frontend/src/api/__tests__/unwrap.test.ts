/**
 * 响应解包口径回归 —— 锁住「信封只有一层 data」这个事实。
 *
 * 事故来源（T-265 实测）：api/cover.ts analyzeCoverStyle 写完 `const d = res?.data ?? res`
 * 又去取 `d.data`，而 responseInterceptor 已经 return response.data，于是第二层恒为
 * undefined —— 每次分析都返回空 style，界面显示「没读到可用字段」，后端数据却是完整的。
 * 这里用同一份样例数据把「旧写法拿不到 / 新写法拿得到」钉成断言。
 */
// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { unwrapPayload, unwrapData } from '../unwrap';

const post = vi.fn();
const get = vi.fn();

vi.mock('../client', async (importOriginal) => {
  // 只替掉网络层，保留 client 自身导出（zhErr / unwrapData 等）
  const actual = await importOriginal<typeof import('../client')>();
  return {
    ...actual,
    default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
    aiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
  };
});

/** 后端真实信封：拦截器已 return response.data，故调用方看到的就是这一层 */
function envelope<T>(payload: T) {
  return { code: 0, message: 'success', data: payload };
}

describe('unwrapPayload —— 拦截器已解包口径', () => {
  it('a. 从信封里取出负载', () => {
    expect(unwrapPayload({ code: 0, message: 'ok', data: { a: 1 } })).toEqual({ a: 1 });
  });

  it('b. 没有 data 键的裸对象原样返回', () => {
    expect(unwrapPayload({ a: 1 })).toEqual({ a: 1 });
    expect(unwrapPayload([{ id: 'c1' }])).toEqual([{ id: 'c1' }]);
  });

  it('c. data 为 null 时如实返回 null，不是 undefined 也不是整个信封', () => {
    const res = unwrapPayload({ code: 0, data: null });
    expect(res).toBeNull();
    expect(res).not.toBeUndefined();
    expect(res).not.toEqual({ code: 0, data: null });
  });

  it('d. 事故回归：同一份数据，旧写法 d.data 为 undefined，新写法拿得到 style', () => {
    // 后端 /cover 风格分析真实返回的负载形状（与 T-265 实测一致）
    const payload = {
      style: { name: '冷硬白描', tags: ['短句', '少形容词'], confidence: 0.82 },
      sample_size: 12,
    };
    const res = envelope(payload);

    // 旧写法：先 const d = res?.data ?? res（= payload，正确），再 d.data（第三层，恒 undefined）
    const legacy = legacyDoubleUnpack(res);
    // 旧写法把「信封里的负载」又当信封解了一次 → 整块负载直接变成 undefined
    expect(legacy, '旧写法拿不到负载——这正是界面「没读到可用字段」的根因').toBeUndefined();
    expect(res.data.style.name, '后端确实返回了完整数据').toBe('冷硬白描');

    // 新写法：一次到位
    const fixed = unwrapPayload<typeof payload>(res);
    expect(fixed.style.name).toBe('冷硬白描');
    expect(fixed.style.tags).toEqual(['短句', '少形容词']);
    expect(fixed.sample_size).toBe(12);
  });
});

/** 复刻 api/cover.ts analyzeCoverStyle 事故前的取值方式（不修改 cover.ts，仅在此复现） */
function legacyDoubleUnpack(res: unknown): any {
  const d = (res as any)?.data ?? res;
  return d?.data;
}

describe('unwrapData —— 兼容未过拦截器的原始 AxiosResponse', () => {
  it('e. 原始 AxiosResponse 形状取到业务负载；unwrapPayload 不会误把 status 当 data', () => {
    const payload = { reply: '好', action: 'chat' };
    const rawResponse = {
      // axios 的 HTTP body 就是信封（拦截器在此之上 return response.data）
      data: envelope(payload),
      status: 200,
      statusText: 'OK',
      headers: { 'content-type': 'application/json' },
      config: { url: '/incubate/assistant' },
    };

    expect(unwrapData(rawResponse)).toEqual(payload);
    // 已经解包过的信封传进 unwrapData 也安全
    expect(unwrapData(envelope(payload))).toEqual(payload);

    // unwrapPayload 只回信封那一层（AxiosResponse 的 data），不会把 status 当 data 返回，
    // 所以「未过拦截器」的响应必须用 unwrapData —— 这正是两个函数的分工。
    expect(unwrapPayload(rawResponse)).toEqual(envelope(payload));
    expect(unwrapPayload(rawResponse)).not.toBe(200);
  });
});

describe('f. incubate.ts 替换后真实调用仍正确（桩测试）', () => {
  beforeEach(() => {
    post.mockReset();
    get.mockReset();
  });

  it('f1. generateStage 取到单层负载，不被吞成 null', async () => {
    post.mockResolvedValue(envelope({ stage: 'title', text: '都市高武：我靠吞噬嫉妒成神', degraded: false }));
    const { generateStage } = await import('../incubate');
    const res = await generateStage('title' as never, {} as never);
    expect(res).not.toBeNull();
    expect(res?.text).toBe('都市高武：我靠吞噬嫉妒成神');
    expect(res?.stage).toBe('title');
  });

  it('f2. aiQualityCheck 取到 checks/passed/summary', async () => {
    post.mockResolvedValue(
      envelope({ checks: [{ name: '一致性', passed: true, detail: '主线与设定一致' }], passed: true, summary: '可开书' })
    );
    const { aiQualityCheck } = await import('../incubate');
    const res = await aiQualityCheck({}, {});
    expect(res).not.toBeNull();
    expect(res?.passed).toBe(true);
    expect(res?.summary).toBe('可开书');
    expect(res?.checks).toHaveLength(1);
  });

  it('f3. getPoolSourceProgress 取到 message（负载里没有 data 键）', async () => {
    get.mockResolvedValue(envelope({ message: '已生成 12 秒' }));
    const { getPoolSourceProgress } = await import('../incubate');
    await expect(getPoolSourceProgress('req-1')).resolves.toEqual({ message: '已生成 12 秒' });
  });

  it('f4. aiFuse 在空负载时仍按原逻辑返回 null（不把信封当业务对象）', async () => {
    post.mockResolvedValue(envelope(null));
    const { aiFuse } = await import('../incubate');
    await expect(aiFuse([], {})).resolves.toBeNull();
  });
});
