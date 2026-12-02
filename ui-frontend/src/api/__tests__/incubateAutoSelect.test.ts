/**
 * T-273 · 高危回归：素材卡「自动选材」永远返回空
 *
 * 拦截器（client.ts 响应拦截器末尾 return response.data）已经把信封剥了一层，
 * 调用方拿到的 res 就是后端 JSON `{code, message, data}`。旧写法
 * `const d = res?.data ?? res; const ids = d?.data?.ids;` 在已剥壳的负载上又取一层
 * ⇒ ids 恒 undefined ⇒ autoSelectMaterials 永远返回 []，孵化里点「AI 帮我选」静默回退默认值。
 *
 * 后端真形（backend/app/api/v1/inspiration.py:133）：
 *   {"code":0,"data":{"ids":[{"id":"m1","reason":"…"}]}}
 * 本文件既锁定修复后的结果，也用同一份响应把旧写法钉成 []（回退修复即红）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

const post = vi.fn();

vi.mock('../client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../client')>();
  return {
    ...actual,
    default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
    aiClient: { get: vi.fn(), post: (...a: unknown[]) => post(...a) },
  };
});

import { autoSelectMaterials } from '../incubate';

/** 修复前的写法，原样保留在这里作为反证：同一份响应它只能拿到 [] */
function legacyIds(res: any) {
  const d = res?.data ?? res;
  const ids = d?.data?.ids;
  return Array.isArray(ids) ? ids : [];
}

const ANCHORS = { channel: '都市', category: '高武', genres: ['热血'], tags: ['系统流'] };
const CANDIDATES = [
  { id: 'm1', self_desc: '《吞噬星空》｜宇宙修炼' },
  { id: 'm2', self_desc: '《诡秘之主》｜克苏鲁' },
];

beforeEach(() => {
  post.mockReset();
});

describe('autoSelectMaterials 解包层级（拦截器已解一层）', () => {
  it('a. 后端真实信封 {code:0,data:{ids:[{id,reason}]}} ⇒ 拿回同样的选择', async () => {
    const envelope = { code: 0, data: { ids: [{ id: 'm1', reason: '同题材高武' }, { id: 'm2', reason: '结构可借鉴' }] } };
    post.mockResolvedValue(envelope);
    const picked = await autoSelectMaterials(ANCHORS, CANDIDATES, 12);
    expect(picked).toEqual([{ id: 'm1', reason: '同题材高武' }, { id: 'm2', reason: '结构可借鉴' }]);
    expect(picked.map((p) => p.id)).toEqual(['m1', 'm2']);
    expect(post.mock.calls[0][0]).toBe('/v1/inspiration/pool-source/auto-select');
  });

  it('a. 任务书给的形状 {code:0,data:{ids:["a","b"]}} ⇒ ["a","b"]（不是 []）', async () => {
    post.mockResolvedValue({ code: 0, data: { ids: ['a', 'b'] } });
    await expect(autoSelectMaterials(ANCHORS, CANDIDATES)).resolves.toEqual(['a', 'b']);
  });

  it('a. 反证：同一份响应喂旧写法 ⇒ []（这就是修复前的现网行为）', async () => {
    const envelope = { code: 0, data: { ids: [{ id: 'm1', reason: '同题材高武' }] } };
    post.mockResolvedValue(envelope);
    const fixed = await autoSelectMaterials(ANCHORS, CANDIDATES);
    expect(fixed).toHaveLength(1);
    expect(legacyIds(envelope), '旧写法在同一份响应上必须是空——据此可判「改回去就红」').toEqual([]);
  });

  it('b. ids 为空数组 ⇒ 返回 []，不抛错（AI 说没相关是正常结论）', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    post.mockResolvedValue({ code: 0, data: { ids: [] } });
    await expect(autoSelectMaterials(ANCHORS, CANDIDATES)).resolves.toEqual([]);
    expect(warn, '空 ids 是正常结论，不该当成响应异常刷告警').not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('b. 后端 data:null ⇒ 返回 []，且必须留痕（不许静默塌成默认选材）', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    post.mockResolvedValue({ code: 0, message: 'success', data: null });
    await expect(autoSelectMaterials(ANCHORS, CANDIDATES)).resolves.toEqual([]);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0][0])).toContain('响应不合形');
    warn.mockRestore();
  });

  it('b. 网络失败仍回退 []（调用方按优先级取前 N 张，不中断生成）', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    post.mockRejectedValue(new Error('500 /api/v1/inspiration/pool-source/auto-select'));
    await expect(autoSelectMaterials(ANCHORS, CANDIDATES)).resolves.toEqual([]);
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});
