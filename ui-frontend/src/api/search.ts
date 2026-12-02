/**
 * 跨书 AI 智能检索 API（书架主页专用）
 * 调用后端 /api/search/cross-book：Query → Recall → Rerank → Evidence
 * 只返回可定位的检索证据，不含 AI 生成答案
 */
import client from './client';

export interface QUEntity {
  name: string;
  novel_id: string;
  entity_type: string;
  entity_id: number | string;
}

export interface QueryUnderstanding {
  type: string;
  type_label: string;
  intent: string;
  original_query: string;
  expanded_terms: string[];
  entities: QUEntity[];
  keywords: string[];
  semantic_terms: string[];
  relations: string[];
  events: string[];
  time_constraints: { chapter_refs?: number[]; positions?: string[] };
  tokens: string[];
  book_scope: 'ALL' | string[];
}

export interface AdjacentChapter {
  id: string;
  title: string;
  chapter_number: number;
}

export interface CrossBookSearchResult {
  id: string;
  novel_id: string;
  novel_title: string;
  title: string;
  chapter_number: number;
  word_count: number;
  status: string;
  snippet: string;
  /** 置信度 0~1（tier 越靠前越高：精确 > 实体 > 关系事件 > 语义 > 全文） */
  score: number;
  /** 命中路线：exact / entity / relation / event / semantic / lexical */
  source_types: string[];
  /** 中文匹配标签：精确命中 / 实体 / 人物关系 / 事件 / 语义 / 全文 */
  match_labels: string[];
  /** 命中段落在章节中的段落序号（0 起） */
  paragraph_index: number;
  hit_term: string;
  /** Book → Chapter → Evidence 定位 */
  chunk_id: string;
  document_id: string;
  matched_terms: string[];
  prev_chapter: AdjacentChapter | null;
  next_chapter: AdjacentChapter | null;
  fallback: boolean;
}

export interface CrossBookGroup {
  novel_id: string;
  novel_title: string;
  count: number;
  results: CrossBookSearchResult[];
}

export type SearchStatus = 'RESULT' | 'LOW_CONFIDENCE' | 'NO_RESULT';

export interface CrossBookSearchResponse {
  query: string;
  total: number;
  novels_searched: number;
  /** RESULT / LOW_CONFIDENCE / NO_RESULT */
  status: SearchStatus;
  qu: QueryUnderstanding;
  routes: { lexical: number; semantic: number; entity: number; relation: number };
  /** true = 只有弱相关结果，建议换关键词 */
  low_confidence: boolean;
  results: CrossBookSearchResult[];
  groups: CrossBookGroup[];
}

/**
 * 跨书智能检索
 * @param query 自然语言问题或关键词
 * @param novelIds 要搜索的作品 ID 列表（至少1个）
 * @param limit 最大返回结果数（默认30，服务内按 Top12 证据截断）
 * @param scopeAll 未手动选书时为 true（全书架范围）
 */
export async function crossBookSearch(
  query: string,
  novelIds: string[],
  limit = 30,
  scopeAll = true,
): Promise<CrossBookSearchResponse> {
  const response = await client.post<any, { code: number; message: string; data: CrossBookSearchResponse }>(
    '/search/cross-book',
    { query, novel_ids: novelIds, limit, scope_all: scopeAll },
  );
  return response.data;
}
