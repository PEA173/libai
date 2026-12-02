/**
 * 学习来源 API 的信封解包守卫。
 *
 * client 的响应拦截器 return 的是「响应体」而不是 AxiosResponse，所以运行时
 * 业务负载在 `r.data`；WIP 版按类型注解读 `r.data.data`，六个方法全体拿到
 * undefined——界面表现为「永远加载失败 / 导入失败」，而后端日志里全是 200。
 * 这类错误只有拿真实信封形状喂给解包函数才测得出来，所以这里 mock 的是
 * 「拦截器已经跑完」之后的形状。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

// vi.mock 会被提到文件最顶部，替身函数必须一起 hoist，否则工厂里拿到的是未初始化的 const
const { get, post, put, del } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  del: vi.fn(),
}));

vi.mock('../client', () => ({ default: { get, post, put, delete: del } }));

import { learningSourcesApi } from '../learning';

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  put.mockReset();
  del.mockReset();
});

describe('learningSourcesApi 信封解包', () => {
  it('拦截器返回响应体时，list 能读到 items（这条就是当年炸掉的那形状）', async () => {
    get.mockResolvedValue({
      code: 0,
      message: 'success',
      data: {
        items: [{ id: 1, title: '实践论', char_count: 4200, content_preview: '通过实践而发现真理' }],
        total: 1,
      },
    });
    const r = await learningSourcesApi.list({ category: 'classic' });
    expect(r.items).toHaveLength(1);
    expect(r.items[0].title).toBe('实践论');
    expect(r.total).toBe(1);
    expect(get.mock.calls[0][1]).toEqual({ params: { category: 'classic' } });
  });

  it('万一某处没走拦截器（拿到真 AxiosResponse 形状），也照样解得出来', async () => {
    // 真 AxiosResponse 一定带 status/headers/config，unwrapData 靠这三个键认它；
    // 旧桩只有 {data: 信封}，那形状在运行时不存在（拦截器要么跑了、要么没有），已改成真形状。
    get.mockResolvedValue({
      status: 200,
      statusText: 'OK',
      headers: {},
      config: { url: '/learning/sources' },
      data: { code: 0, data: { items: [{ id: 2, title: '矛盾论' }], total: 1 } },
    });
    const r = await learningSourcesApi.list();
    expect(r.items[0].title).toBe('矛盾论');
  });

  it('T-273 c1. 信封 {code,message,data} ⇒ 取到 data 那一层的负载', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { items: [{ id: 3, title: '论持久战' }], total: 1 } });
    const r = await learningSourcesApi.list();
    expect(r.items[0].title).toBe('论持久战');
    expect(r.total).toBe(1);
  });

  it('T-273 c2. 裸对象（没有信封壳的负载）⇒ 原样当负载用，不再塌成 {}', async () => {
    // 旧写法 r.data.data 恒 undefined → 回落 r.data → undefined → ?? {} ⇒ items 恒空，
    // 接口明明回了数据、界面却是空列表。这一条就是那次「静默失效」的定点复现。
    get.mockResolvedValue({ items: [{ id: 4, title: '星星之火' }], total: 1 });
    const r = await learningSourcesApi.list();
    expect(r.items).toHaveLength(1);
    expect(r.items[0].title).toBe('星星之火');
  });

  it('items 不是数组时退回空表，而不是把 .map 崩在渲染里', async () => {
    get.mockResolvedValue({ code: 0, message: 'success', data: { items: null, total: 0 } });
    const r = await learningSourcesApi.list();
    expect(r.items).toEqual([]);
  });

  it('整个信封缺失时报空表而不是抛 undefined', async () => {
    get.mockResolvedValue(undefined);
    const r = await learningSourcesApi.list();
    expect(r.items).toEqual([]);
    expect(r.total).toBe(0);
  });

  it('create 读到的 id/字数来自负载本身', async () => {
    post.mockResolvedValue({ code: 0, data: { id: 7, char_count: 42 } });
    const r = await learningSourcesApi.create({ title: '反对党八股', content: '空话连篇' });
    expect(r).toEqual({ id: 7, char_count: 42 });
  });

  it('get 拿得到全文正文', async () => {
    get.mockResolvedValue({ code: 0, data: { id: 7, title: '实践论', content: '第一段\n第二段' } });
    const r = await learningSourcesApi.get(7);
    expect(r.content).toBe('第一段\n第二段');
  });

  it('upload 用 multipart 且 category 走 query', async () => {
    post.mockResolvedValue({ code: 0, data: { id: 8, title: '在延安文艺座谈会上的讲话', char_count: 3 } });
    const file = new File(['文艺为工农兵'], '在延安文艺座谈会上的讲话.txt', { type: 'text/plain' });
    const r = await learningSourcesApi.upload(file, 'theory');
    expect(r.title).toBe('在延安文艺座谈会上的讲话');
    const [url, form, cfg] = post.mock.calls[0];
    expect(url).toBe('/learning/sources/upload');
    expect(form).toBeInstanceOf(FormData);
    expect(cfg.params).toEqual({ category: 'theory' });
  });

  it('update / remove 同样只认负载', async () => {
    put.mockResolvedValue({ code: 0, data: { id: 9 } });
    del.mockResolvedValue({ code: 0, data: { id: 9 } });
    await expect(learningSourcesApi.update(9, { notes: '改过' })).resolves.toEqual({ id: 9 });
    await expect(learningSourcesApi.remove(9)).resolves.toEqual({ id: 9 });
  });
});
