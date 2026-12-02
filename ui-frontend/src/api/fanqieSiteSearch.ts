/**
 * T-421 番茄全站搜索 API（融合源选书用）
 *
 * 与「榜单」不是一回事：榜单接口只能给已拉取的榜单书，榜单外的书永远搜不到。
 * 这里问的是番茄自己的全站搜索，输入什么就搜什么，支持翻页。
 *
 * 返回契约（视图据此区分两种空态，别混）：
 *   ok=true  + 空 items → 真没搜到
 *   ok=false + error    → 搜索暂时不可用（可以重试）
 */
import { clientV1 } from './client';

export interface FanqieSearchBook {
  bookId: string;
  title: string;
  author: string;
  description: string;
  coverUrl: string;
  /** 章节数；番茄没给就是 null（不编数字） */
  chapterCount: number | null;
  /** 完本 / 连载中；未知就是空串 */
  status: string;
  category: string;
  wordCount: number | null;
  sourceUrl: string;
}

export interface FanqieSearchPage {
  ok: boolean;
  keyword: string;
  effectiveKeyword: string;
  page: number;
  pageSize: number;
  total: number | null;
  hasMore: boolean;
  items: FanqieSearchBook[];
  /** 失败原因码；ok=true 时为 null */
  error: string | null;
  message: string;
}

export interface FanqieSearchParams {
  keyword: string;
  page?: number;
  pageSize?: number;
  signal?: AbortSignal;
}

function toBook(raw: any): FanqieSearchBook {
  return {
    bookId: String(raw?.book_id ?? ''),
    title: String(raw?.title ?? ''),
    author: String(raw?.author ?? ''),
    description: String(raw?.description ?? ''),
    coverUrl: String(raw?.cover_url ?? ''),
    chapterCount: typeof raw?.chapter_count === 'number' ? raw.chapter_count : null,
    status: String(raw?.status ?? ''),
    category: String(raw?.category ?? ''),
    wordCount: typeof raw?.word_count === 'number' ? raw.word_count : null,
    sourceUrl: String(raw?.source_url ?? ''),
  };
}

export async function searchFanqieBooks(params: FanqieSearchParams): Promise<FanqieSearchPage> {
  const res: any = await clientV1.get('/ranking/fanqie/search', {
    params: {
      keyword: params.keyword,
      page: params.page ?? 0,
      page_size: params.pageSize ?? 10,
    },
    signal: params.signal,
    // 后端首次搜索要现起一个无头浏览器（冷启动实测 ~1 分钟），默认 60s 会先超时
    timeout: 120000,
  });
  const items = Array.isArray(res?.items) ? res.items.map(toBook) : [];
  return {
    ok: res?.ok === true,
    keyword: String(res?.keyword ?? params.keyword),
    effectiveKeyword: String(res?.effective_keyword ?? params.keyword),
    page: Number(res?.page ?? params.page ?? 0),
    pageSize: Number(res?.page_size ?? params.pageSize ?? 10),
    total: typeof res?.total === 'number' ? res.total : null,
    hasMore: res?.has_more === true,
    items,
    error: res?.error ?? null,
    message: String(res?.message ?? ''),
  };
}
