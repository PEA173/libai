/**
 * 作品数据的取数层（主面板与侧栏岛屿共用）。
 *
 * 数据来源是梨最好食后端 `GET /api/novel/list`（与 Web 前端同一份查询），
 * 不造假数据：拿不到就抛出，由界面显示"暂时读不到作品"。
 *
 * 后端地址默认 http://127.0.0.1:8000；可在页面上用 `window.__LZH_API_BASE__`
 * 覆盖（换端口/换机器时无需重新打包）。
 */

/** 后端默认地址（本机开发与桌面壳都是这个端口）。 */
export const DEFAULT_API_BASE = "http://127.0.0.1:8000";

/** 单次取数的超时（毫秒）：后端没起时不要让界面一直转圈。 */
const FETCH_TIMEOUT_MS = 8000;

/** 状态码 → 人话。认不出来的状态不猜，直接不显示。 */
const STATUS_TEXT = {
  draft: "草稿",
  ongoing: "连载中",
  completed: "已完结",
  paused: "暂停",
  archived: "已归档",
};

/**
 * 当前生效的后端地址。
 * @returns base url，末尾不带斜杠。
 */
export function apiBase() {
  const override = typeof window !== "undefined" ? window.__LZH_API_BASE__ : undefined;
  const raw = typeof override === "string" && override.length > 0 ? override : DEFAULT_API_BASE;
  return raw.replace(/\/+$/, "");
}

/** 数字防御：取不到就当 0。 */
function toCount(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? Math.round(number) : 0;
}

/**
 * 字数的人话表示：2941441 → "294.1 万字"。
 * @param value - 原始字数。
 * @returns 展示文本；没有字数时返回空串。
 */
export function formatWords(value) {
  const words = toCount(value);
  if (words === 0) return "";
  if (words >= 100000000) return (words / 100000000).toFixed(1) + " 亿字";
  if (words >= 10000) return (words / 10000).toFixed(1) + " 万字";
  return words + " 字";
}

/**
 * 更新时间的人话表示：ISO 字符串 → "2026-10-24"。
 * @param value - 原始时间字符串。
 * @returns 展示文本；解析不了时返回空串。
 */
export function formatDate(value) {
  if (typeof value !== "string" || value.length < 10) return "";
  const stamp = value.slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(stamp) ? stamp : "";
}

/** 列表行只需要这几项，别把整条 description 带进界面。 */
function normalize(raw) {
  if (raw === null || typeof raw !== "object") return null;
  const id = raw.id === undefined || raw.id === null ? "" : String(raw.id);
  const title = typeof raw.title === "string" && raw.title.trim().length > 0 ? raw.title.trim() : "未命名作品";
  if (id.length === 0) return null;
  return {
    id,
    title,
    status: STATUS_TEXT[String(raw.status || "")] || "",
    genre: typeof raw.genre === "string" ? raw.genre.trim() : "",
    words: toCount(raw.word_count !== undefined ? raw.word_count : raw.wordCount),
    chapters: toCount(raw.chapter_count !== undefined ? raw.chapter_count : raw.chapterCount),
    updatedAt: formatDate(raw.updated_at !== undefined ? raw.updated_at : raw.updatedAt),
  };
}

/** 一行的副标：状态 · 字数 · 章节数 · 更新时间（缺什么省什么）。 */
function metaOf(work) {
  const parts = [work.status, work.genre, formatWords(work.words), work.chapters > 0 ? work.chapters + " 章" : "", work.updatedAt ? work.updatedAt + " 更新" : ""];
  return parts.filter((part) => part.length > 0).join(" · ");
}

/**
 * 取作品列表。
 * @param options - apiBase 可覆盖后端地址。
 * @returns { works, total, fetchedAt }；失败时抛出（调用方展示中性提示）。
 */
export async function fetchWorks(options = {}) {
  const base = (options.apiBase || apiBase()).replace(/\/+$/, "");
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const timer = controller === null ? null : setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetch(base + "/api/novel/list", {
      method: "GET",
      headers: { accept: "application/json" },
      credentials: "omit",
      signal: controller === null ? undefined : controller.signal,
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const body = await response.json();
    const rows = body && body.data && Array.isArray(body.data.novels) ? body.data.novels : null;
    if (rows === null) throw new Error("响应里没有作品列表");
    const works = rows.map(normalize).filter((work) => work !== null);
    return { works, total: works.length, fetchedAt: new Date() };
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

export { metaOf };
