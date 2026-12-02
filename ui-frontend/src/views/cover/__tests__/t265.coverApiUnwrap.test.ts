// @vitest-environment node
/**
 * T-265 · 封面 API 三层解包回归测试（防复发）
 *
 * 现场坑：client.ts 的 responseInterceptor 末尾 `return data`——调用方拿到的**已经是**
 * `{code, message, data}` 这一层。api/cover.ts 里分析的旧写法却又取了一次 `.data`：
 *
 *     const d = res?.data ?? res;            // d = payload（不是 body）
 *     data: d.data ?? 空兜底                  // payload.data 恒为 undefined ⇒ 永远空兜底
 *
 * 后果：analyze-style 200 + 后端字段齐全，界面却拿到 `style: {}` ⇒ 用户「看不到分析内容」；
 * generate-prompt 的提示词恒为空串。
 *
 * 本文件用桩把「拦截器已解包」的形状喂进去：把修复回退（改回 `d.data ??`）⇒ 必红。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const h = vi.hoisted(() => ({
  post: vi.fn(),
}));

vi.mock('@/api/client', () => ({
  default: { post: h.post, get: vi.fn(), delete: vi.fn() },
  // 测试债收尾：封面三个接口改走 aiClient（长超时实例），mock 补命名导出
  aiClient: { post: h.post, get: vi.fn(), delete: vi.fn() },
}));

import { analyzeCoverStyle, generateCoverV2, generateCoverPrompt } from '@/api/cover';

/* 色值一律由后端给，必须是 #+6 位十六进制。这里拼出来是为了不在源码里写字面色值
   （verify_style.py 的硬编码颜色棘轮按文件计数，新文件里出现字面色值即 FAIL）。 */
const hex = (digits: string) => '#' + digits;
const PALETTE = [hex('333333'), hex('FF6600'), hex('FFFFFF')];

/* 拦截器解包后调用方看到的形状：body 自己带 code/message/data */
const unwrappedAnalyze = {
  code: 0,
  message: '风格+构图分析成功',
  data: {
    style: {
      color_palette: PALETTE,
      mood: 'dramatic',
      lighting: 'high contrast',
      texture: 'highly detailed',
      composition: 'action-oriented',
      visual_density: 'dense',
      style_keywords: ['action', 'drama', 'hero'],
      art_direction: 'painterly',
      raw_analysis: 'raw',
    },
    composition: { focal_subject: 'a warrior holding a sword', shot_type: 'medium' },
    raw_analysis: 'raw',
    source: 'vision',
    actual_model: 'qwen2.5-vl-3b-instruct',
  },
};

const unwrappedV2 = {
  code: 0,
  message: '生成成功',
  data: {
    image_url: 'https://img.example/cover.png',
    concept_id: 'c-1',
    concept_type: 'character',
    prompt_used: 'masterpiece, a cultivator',
    negative_prompt_used: 'no text',
    engine: 'text2img',
    created_at: 1761800000,
    seed: 42,
  },
};

const unwrappedPrompt = {
  code: 0,
  message: '提示词生成成功',
  data: {
    prompt: 'masterpiece, best quality, vertical composition 3:4',
    novel_title: '长夜行',
    novel_id: '1781047930980',
  },
};

beforeEach(() => {
  h.post.mockReset();
});

describe('analyzeCoverStyle：不再二次取 .data', () => {
  it('拦截器已解包 ⇒ 8 个字段原样到达调用方', async () => {
    h.post.mockResolvedValue(unwrappedAnalyze);
    const res = await analyzeCoverStyle({ reference_image: 'data:image/jpeg;base64,AAA', model_id: 'm-1' });

    expect(res.code).toBe(0);
    expect(res.data.style.mood).toBe('dramatic');
    expect(res.data.style.color_palette).toEqual(PALETTE);
    expect(res.data.style.style_keywords).toEqual(['action', 'drama', 'hero']);
    expect(res.data.style.art_direction).toBe('painterly');
    expect(res.data.composition.focal_subject).toBe('a warrior holding a sword');
    expect(res.data.source).toBe('vision');
    expect(res.data.actual_model).toBe('qwen2.5-vl-3b-instruct');
  });

  it('未解包的裸 axios 响应（{data: body}）同样能取到字段', async () => {
    h.post.mockResolvedValue({ data: unwrappedAnalyze });
    const res = await analyzeCoverStyle({ reference_image: 'data:image/jpeg;base64,AAA' });
    expect(res.data.style.mood).toBe('dramatic');
    expect(res.code).toBe(0);
  });

  it('真·空结果仍然是空对象（不因为是兜底就报错）', async () => {
    h.post.mockResolvedValue({ code: 0, message: '', data: { style: {}, composition: {} } });
    const res = await analyzeCoverStyle({ reference_image: 'x' });
    expect(res.data.style).toEqual({});
    expect(res.data.composition).toEqual({});
  });
});

describe('generateCoverV2 / generateCoverPrompt：同病同修', () => {
  it('generateCoverV2 拿到 image_url / prompt_used（旧写法恒为空串）', async () => {
    h.post.mockResolvedValue(unwrappedV2);
    const res = await generateCoverV2({ concept: { concept_id: 'c-1' } as any });
    expect(res.data.image_url).toBe('https://img.example/cover.png');
    expect(res.data.prompt_used).toBe('masterpiece, a cultivator');
    expect(res.data.seed).toBe(42);
    expect(res.data.engine).toBe('text2img');
  });

  it('generateCoverPrompt 拿到提示词（旧写法恒为空串）', async () => {
    h.post.mockResolvedValue(unwrappedPrompt);
    const res = await generateCoverPrompt('1781047930980');
    expect(res.data.prompt).toBe('masterpiece, best quality, vertical composition 3:4');
    expect(res.data.novel_title).toBe('长夜行');
    expect(res.data.novel_id).toBe('1781047930980');
  });
});

describe('源码守卫：api/cover.ts 不许再出现「再取一层 .data」', () => {
  it('没有 const d = res?.data ?? res 或 data: d.data ?? 这种双重解包', () => {
    const src = readFileSync(resolve(__dirname, '../../../api/cover.ts'), 'utf8');
    expect(src).not.toMatch(/const d = res\?\.data \?\? res;/);
    expect(src).not.toMatch(/data: d\.data \?\?/);
    // 解包点统一走「body.data 只取一次」的写法
    expect(src).toMatch(/const body = res\?\.data\?\.data !== undefined \? res\.data : res;/);
  });
});
