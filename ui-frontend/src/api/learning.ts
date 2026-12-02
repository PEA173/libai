/**
 * 学习来源库 API — 「创作思想与方法学习引擎」原文层。
 *
 * 后端路由前缀 /api/learning/sources（信封 {code, message, data}）。
 * 通用设计：任何思想/文学/理论来源均可导入（经典著作、文学、叙事学、创作技法…），
 * 学习内容与作品数据分离（来源不挂 novel_id）。
 */

import client from './client';
import { unwrapData } from './unwrap';

/**
 * 信封解包。client 的响应拦截器返回的是「响应体」而非 AxiosResponse，
 * 所以运行时 r.data 已经是业务负载本身，r.data.data 恒为 undefined——
 * 按类型注解去读会拿到 undefined，六个方法全体静默失效。
 * 学习域（来源库 + 方法卡）共用这一份解包口径，别再各写一遍。
 *
 * 口径来自 api/unwrap.ts（唯一真源）：unwrapData 认信封的 data 那一层，
 * 兼容「还没过拦截器」的原始 AxiosResponse，裸对象/裸数组原样返回；
 * 尾部 ?? {} 只是保住调用方 d.items 不炸，不参与「该解几层」的判断。
 */
export const unwrapEnvelope = <T>(r: any): T => (unwrapData<T>(r) ?? {}) as T;

const unwrap = unwrapEnvelope;

export interface LearningSourceItem {
  id: number;
  title: string;
  author: string;
  category: string;
  source_type: string;
  char_count: number;
  tags: string[];
  notes: string;
  content_preview: string;
  created_at: string;
  updated_at: string;
}

export interface LearningSourceDetail extends LearningSourceItem {
  content: string;
}

export const CATEGORY_OPTIONS = [
  { value: 'classic', label: '经典著作' },
  { value: 'literature', label: '文学作品' },
  { value: 'theory', label: '文艺/叙事理论' },
  { value: 'craft', label: '创作技法' },
  { value: 'other', label: '其他' },
];

export const categoryLabel = (v: string) =>
  CATEGORY_OPTIONS.find((o) => o.value === v)?.label || v;

export const learningSourcesApi = {
  async list(params?: { category?: string; keyword?: string; limit?: number }) {
    const r = await client.get('/learning/sources', { params });
    const d = unwrap<{ items?: unknown; total?: number }>(r);
    const items = Array.isArray(d.items) ? d.items as LearningSourceItem[] : [];
    return { items, total: Number(d.total) || items.length };
  },

  async get(id: number) {
    const r = await client.get(`/learning/sources/${id}`);
    return unwrap<LearningSourceDetail>(r);
  },

  async create(payload: {
    title: string;
    author?: string;
    category?: string;
    content: string;
    tags?: string[];
    notes?: string;
  }) {
    const r = await client.post('/learning/sources', payload);
    return unwrap<{ id: number; char_count: number }>(r);
  },

  /** 上传 .txt/.md 文件导入（multipart，标题取文件名） */
  async upload(file: File, category = 'classic') {
    const form = new FormData();
    form.append('file', file);
    const r = await client.post('/learning/sources/upload', form, {
      params: { category },
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return unwrap<{ id: number; title: string; char_count: number }>(r);
  },

  async update(id: number, payload: {
    title?: string;
    author?: string;
    category?: string;
    content?: string;
    tags?: string[];
    notes?: string;
  }) {
    const r = await client.put(`/learning/sources/${id}`, payload);
    return unwrap<{ id: number }>(r);
  },

  async remove(id: number) {
    const r = await client.delete(`/learning/sources/${id}`);
    return unwrap<{ id: number }>(r);
  },
};

export default learningSourcesApi;
