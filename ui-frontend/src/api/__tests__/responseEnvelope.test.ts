// @vitest-environment jsdom
/**
 * 响应拦截器已经把 axios 的 response.data 解包返回（client.ts:155），
 * 所以调用方拿到的对象就是后端信封 {code, message, data}。
 * 此时再写 `resp.data?.data` 取的是不存在的第三层 → 永远 undefined。
 *
 * 实测后果（2026-09-25 小白走查）：
 * - thesis.diagnoseThesis 静默 return null →「AI 商业诊断书名/简介/一致性」在界面上
 *   从来没渲染过结果（点了有"正在诊断…"，2 秒后什么都不剩，也不报错）；
 * - canonical 的 14 个 `response.data?.data || []` 全部只能拿到空兜底。
 * 这里锁住"信封只有一层 data"这个事实，防止再写回三层取值。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const post = vi.fn();
const get = vi.fn();

vi.mock('../client', async (importOriginal) => {
  // 保留真实的 unwrapData（被测对象就是它的解包层级），只替掉网络层
  const actual = await importOriginal<typeof import('../client')>();
  return {
    ...actual,
    default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
    aiClient: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
  };
});

/** 后端真实信封：拦截器已 return response.data，故调用方看到的就是这一层 */
function envelope(payload: unknown) {
  return { code: 0, message: 'success', data: payload };
}

describe('API 层解包层级（拦截器已解一层）', () => {
  beforeEach(() => {
    post.mockReset();
    get.mockReset();
  });

  it('diagnoseThesis 能从单层信封里取出诊断结果', async () => {
    post.mockResolvedValue(
      envelope({
        scope: 'title',
        rating: '优秀',
        checks: [{ name: '第一人称', status: 'pass', detail: '榜上 52% 书名带「我/咱」视角' }],
        candidates: ['高武：我靠嫉妒成神'],
        advice: '结构分 3/6，第 55 百分位',
        degraded: false,
        benchmark: { sample_n: 31, percentile: 55 },
      })
    );
    const { diagnoseThesis } = await import('../thesis');
    const res = await diagnoseThesis({ scope: 'title', title: '都市高武：我靠吞噬嫉妒成神' } as never);
    expect(res, '诊断结果不得被静默吞成 null').not.toBeNull();
    expect(res?.rating).toBe('优秀');
    expect(res?.checks).toHaveLength(1);
    expect(res?.candidates).toEqual(['高武：我靠嫉妒成神']);
  });

  it('diagnoseThesis 请求失败时必须抛错，不能静默返回 null', async () => {
    post.mockRejectedValue(new Error('网络不可达'));
    const { diagnoseThesis } = await import('../thesis');
    await expect(diagnoseThesis({ scope: 'title', title: 'x' } as never)).rejects.toThrow();
  });

  it('canonical 角色接口能从单层信封里取出数组', async () => {
    get.mockResolvedValue(envelope([{ id: 'c1', name: '陈默' }]));
    const { getCanonicalCharacters } = await import('../canonical');
    const list = await getCanonicalCharacters('988378');
    expect(list).toHaveLength(1);
  });

  it('canonical 世界接口能取出 {entities, settings}', async () => {
    get.mockResolvedValue(envelope({ entities: [{ id: 'e1' }], settings: [] }));
    const { getCanonicalWorld } = await import('../canonical');
    const w = await getCanonicalWorld('988378');
    expect(w.entities).toHaveLength(1);
  });
});
