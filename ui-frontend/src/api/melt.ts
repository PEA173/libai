/**
 * 熔书库独立 API（2026-10-22 用户要求：与梗库同级、彻底隔离）
 * 后端前缀 /api/melt，独立数据库 data/melt.db，不与其他域共用任何表/接口。
 *
 * 注意：client.ts 的响应拦截器只解一层信封（返回 {code,message?,data}），
 * **不做 snake_case → camelCase 转换**（AGENTS 里的旧描述已过时），
 * 因此这里一律使用后端原始 snake_case 字段名。
 */
import client, { aiClient } from './client';

export interface MeltTask {
  id: string;
  title: string;
  source_name: string;
  source_chars: number;
  status: 'pending' | 'running' | 'done' | 'failed' | 'cancelled';
  total_chunks: number;
  done_chunks: number;
  card_count: number;
  error?: string | null;
  created_at: string;
  updated_at?: string;
}

export interface MeltCard {
  id: string;
  task_id?: string | null;
  type: string;
  title: string;
  content: string;
  category: string;
  tags: string[];
  rarity: 'legendary' | 'epic' | 'fine' | 'common';
  append_to?: string | null;
  description: string;
  favorite: boolean;
  source_title: string;
  created_at: string;
  updated_at: string;
}

export interface MeltMeta {
  types: Array<{ value: string; label: string }>;
  rarities: Array<{ value: string; label: string }>;
  stats: { cards: number; tasks: number };
}

type Envelope<T> = { code: number; message?: string; data: T };

export const meltApi = {
  meta: () => client.get('/melt/meta') as Promise<Envelope<MeltMeta>>,

  createTask: (body: { title: string; source_name?: string; text: string; max_chunks?: number }) =>
    client.post('/melt/tasks', body) as Promise<Envelope<{ id: string; total_chunks: number; truncated: boolean }>>,

  runTask: (taskId: string) =>
    aiClient.post(`/melt/tasks/${taskId}/run`) as Promise<Envelope<unknown>>,

  cancelTask: (taskId: string) =>
    client.post(`/melt/tasks/${taskId}/cancel`) as Promise<Envelope<unknown>>,

  listTasks: (limit = 50) =>
    client.get('/melt/tasks', { params: { limit } }) as Promise<Envelope<{ items: MeltTask[] }>>,

  getTask: (taskId: string) =>
    client.get(`/melt/tasks/${taskId}`) as Promise<Envelope<MeltTask>>,

  deleteTask: (taskId: string, withCards = true) =>
    client.delete(`/melt/tasks/${taskId}`, { params: { with_cards: withCards } }) as Promise<Envelope<unknown>>,

  listCards: (params: {
    task_id?: string;
    type?: string;
    rarity?: string;
    favorite?: boolean;
    q?: string;
    limit?: number;
    offset?: number;
  }) => client.get('/melt/cards', { params }) as Promise<Envelope<{ items: MeltCard[]; total: number }>>,

  createCard: (body: Partial<MeltCard> & { type: string; title: string }) =>
    client.post('/melt/cards', body) as Promise<Envelope<{ id: string }>>,

  updateCard: (cardId: string, patch: Partial<MeltCard>) =>
    client.put(`/melt/cards/${cardId}`, patch) as Promise<Envelope<unknown>>,

  deleteCard: (cardId: string) =>
    client.delete(`/melt/cards/${cardId}`) as Promise<Envelope<unknown>>,

  batchDelete: (ids: string[]) =>
    client.post('/melt/cards/batch-delete', { ids }) as Promise<Envelope<{ deleted: number }>>,

  favorite: (cardId: string, favorite: boolean) =>
    client.post(`/melt/cards/${cardId}/favorite`, { favorite }) as Promise<Envelope<unknown>>,

  toFusion: (cardId: string) =>
    client.post(`/melt/cards/${cardId}/to-fusion`) as Promise<Envelope<{ session_id: string; asset_ids: string[] }>>,

  fuse: (ids: string[], prompt: string) =>
    aiClient.post('/melt/fuse', { ids, prompt }) as Promise<Envelope<{ id: string }>>,
};
