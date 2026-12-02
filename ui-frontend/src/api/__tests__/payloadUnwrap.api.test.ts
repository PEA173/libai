// @vitest-environment jsdom
/**
 * T-318：api/ 目录「data ?? res」兜底家族统一到 unwrapPayload 之后的逐文件桩测试。
 *
 * 背景：`res?.data ?? res` 与 `unwrapPayload(res)` 只在一种情况下不同 ——
 * 后端信封里 `data` 为 null 时旧写法退化成整个信封、新写法如实返回 null。
 * 本单只替换了「后端 data 恒为非空对象/数组，或根本没有 data 键」的那 66 处，
 * 因此每个改动文件都必须证明：喂一份信封响应，函数取到的是**内层 payload**，
 * 而不是整只信封（也不是信封的第三层 .data.data）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const get = vi.fn();
const post = vi.fn();
const del = vi.fn();
const put = vi.fn();

vi.mock('../client', async (importOriginal) => {
  // 只替掉网络层，保留 client 自身其余导出（zhErr / unwrapData 等）
  const actual = await importOriginal<typeof import('../client')>();
  const stub = { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a), delete: (...a: unknown[]) => del(...a), put: (...a: unknown[]) => put(...a) };
  return { ...actual, default: stub, aiClient: stub, clientV1: stub };
});

/** 后端真实信封：responseInterceptor 末尾 return response.data，调用方看到的就是这一层 */
function envelope<T>(payload: T) {
  return { code: 0, message: 'success', data: payload };
}

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  del.mockReset();
  put.mockReset();
});

describe('T-318 改动文件逐个桩测试：信封 ⇒ 取到内层 payload', () => {
  it('1. downloader.ts getNovelChapterNumbers 取到 numbers（后端 downloader.py:769 裸对象）', async () => {
    get.mockResolvedValue(envelope({ novel_id: 'n1', total: 2, numbers: [1, 2] }));
    const { getNovelChapterNumbers } = await import('../downloader');
    const res = await getNovelChapterNumbers('n1');
    expect(res).toEqual({ novel_id: 'n1', total: 2, numbers: [1, 2] });
    expect(res.numbers).toEqual([1, 2]);
    expect(res.code).toBeUndefined();
    expect(get).toHaveBeenCalledWith('/downloader/library/novel/n1/chapter-numbers');
  });

  it('2. downloader.ts getQualityReport 的 as 转换后仍是内层负载', async () => {
    get.mockResolvedValue(envelope({ quality_score: 88, missing_chapters: [] }));
    const { getQualityReport } = await import('../downloader');
    const res = await getQualityReport('n1');
    expect(res.quality_score).toBe(88);
    expect((res as any).message).toBeUndefined();
  });

  it('3. ai.ts listMemories 取到 memories/count（后端 ai 路由无 data 键，信封形态同样正确）', async () => {
    get.mockResolvedValue(envelope({ success: true, memories: [{ topic_group: 't1' }], count: 1 }));
    const { listMemories } = await import('../ai');
    const res = await listMemories();
    expect(res).toEqual({ success: true, memories: [{ topic_group: 't1' }], count: 1 });
  });

  it('4. ai.ts fetchPreferenceStatus 取到四个数组（后端 ai.py:8523 无 data 键）', async () => {
    get.mockResolvedValue(envelope({ success: true, active: [{ key: 'k', value: 'v' }], candidates: [], asks: [], understanding: [] }));
    const { fetchPreferenceStatus } = await import('../ai');
    const res = await fetchPreferenceStatus();
    expect(res.active).toHaveLength(1);
    expect(res.candidates).toEqual([]);
  });

  it('5. mobileSync.ts savePreferredIp 取到 data.preferred_ip（后端 mobile_sync.py:604）', async () => {
    post.mockResolvedValue(envelope({ preferred_ip: '192.168.1.7' }));
    const { savePreferredIp } = await import('../mobileSync');
    await expect(savePreferredIp('192.168.1.7')).resolves.toBe('192.168.1.7');
  });

  it('6. mobileSync.ts getTunnelStatus 取到 data 内的 pin（后端 mobile_sync.py:628）', async () => {
    get.mockResolvedValue(envelope({ installed: true, binary_path: 'x', running: false, url: '', pin: 'A1B2C3' }));
    const { getTunnelStatus } = await import('../mobileSync');
    const res = await getTunnelStatus();
    expect(res.pin).toBe('A1B2C3');
    expect((res as any).code).toBeUndefined();
  });

  it('7. inspiration.ts fetchLatestDecon 取到 data 内的按书映射（后端 inspiration.py:563）', async () => {
    get.mockResolvedValue(envelope({ b1: { genes: { core: 'x' }, coverage: null, created_at: '2026-01-01' } }));
    const { fetchLatestDecon } = await import('../inspiration');
    const res = await fetchLatestDecon(['b1']);
    expect(res.b1.genes).toEqual({ core: 'x' });
    expect((res as any).code).toBeUndefined();
  });

  it('8. inspiration.ts exportDeconDetail 取到 data.filepath（后端 inspiration.py:618）', async () => {
    post.mockResolvedValue(envelope({ filepath: 'D:/导出/拆书详情/a.md', filename: 'a.md', size_bytes: 1024 }));
    const { exportDeconDetail } = await import('../inspiration');
    const res = await exportDeconDetail({ filename: 'a.md', content: '# 正文', format: 'md' });
    expect(res.filepath).toBe('D:/导出/拆书详情/a.md');
    expect(res.size_bytes).toBe(1024);
  });

  it('9. localEngine.ts fetchLocalEngineSnapshot 取到 data 内的 vram/models_scan（后端 ollama.py:2079）', async () => {
    get.mockResolvedValue(envelope({
      generated_at: '2026-01-01T00:00:00',
      engines: [{ name: 'ollama', label: 'Ollama', installed: true }],
      vram: { gpu_name: 'RTX 4090', total_vram_gb: 24 },
      models_scan: { gguf_count: 3 },
      warnings: [],
    }));
    const { fetchLocalEngineSnapshot } = await import('../localEngine');
    const snap = await fetchLocalEngineSnapshot();
    expect(snap.generatedAt).toBe('2026-01-01T00:00:00');
    expect(snap.vram.gpuName).toBe('RTX 4090');
    expect(snap.modelsScan.ggufCount).toBe(3);
    expect(snap.engines).toHaveLength(1);
  });

  it('10. providers.ts fetchProviderCatalog 取到 data.providers（后端 ai.py:1135 data 信封）', async () => {
    get.mockResolvedValue(envelope({
      region: 'intl',
      providers: [{ id: 'openai', name: 'OpenAI', base_urls: ['https://api.openai.com/v1'] }],
      categories: ['commercial'],
    }));
    const { fetchProviderCatalog } = await import('../providers');
    const snap = await fetchProviderCatalog('intl');
    expect(snap.providers).toHaveLength(1);
    expect(snap.providers[0].id).toBe('openai');
    expect(snap.region).toBe('intl');
    expect(snap.categories).toEqual(['commercial']);
  });

  it('11. creative.ts runPersonaReview 取到 data.report（后端 creative.py:849 data 信封）', async () => {
    post.mockResolvedValue(envelope({ persona: 'logic', report: '第一节时间线断裂', fallback: false }));
    const { runPersonaReview } = await import('../creative');
    const res = await runPersonaReview({ content: '正文', persona: 'logic' });
    expect(res).toEqual({ persona: 'logic', report: '第一节时间线断裂' });
  });

  it('12. agentTierEntry.ts creativeTierEntryEnabled 取到 data.enabled（后端 agent.py:1067 data 信封）', async () => {
    const { creativeTierEntryEnabled, resetCreativeTierEntryCache } = await import('../agentTierEntry');
    resetCreativeTierEntryCache();
    get.mockResolvedValue(envelope({ enabled: true }));
    await expect(creativeTierEntryEnabled()).resolves.toBe(true);
    resetCreativeTierEntryCache();
  });

  it('13. fusion.ts materializeFusionBlueprint 取到 data.novel_id（后端 fusion.py:508 展开信封）', async () => {
    post.mockResolvedValue(envelope({ id: 'novel-9', title: '融合作品', idempotent: true }));
    const { materializeFusionBlueprint } = await import('../fusion');
    const res = await materializeFusionBlueprint('bp1', '融合作品');
    expect(res).toEqual({ novel_id: 'novel-9', title: '融合作品', idempotent: true });
  });
});
