/**
 * 番茄搜索历史记录持久化工具（书名/作者搜索共用）
 */
const STORAGE_KEY = 'fanqie_search_history_v1';
const MAX_HISTORY = 15;

export function getFanqieSearchHistory(): string[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((x): x is string => typeof x === 'string' && x.trim().length > 0);
  } catch (e) {
    console.warn('读取搜索历史失败:', e);
    return [];
  }
}

export function addFanqieSearchHistory(keyword: string): string[] {
  const kw = (keyword || '').trim();
  if (!kw) return getFanqieSearchHistory();
  const prev = getFanqieSearchHistory().filter((item) => item !== kw);
  const next = [kw, ...prev].slice(0, MAX_HISTORY);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch (e) {
    console.warn('保存搜索历史失败:', e);
  }
  return next;
}

export function removeFanqieSearchHistory(keyword: string): string[] {
  const next = getFanqieSearchHistory().filter((item) => item !== keyword);
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch (e) {
    console.warn('移除搜索历史失败:', e);
  }
  return next;
}

export function clearFanqieSearchHistory(): string[] {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch (e) {
    console.warn('清空搜索历史失败:', e);
  }
  return [];
}
