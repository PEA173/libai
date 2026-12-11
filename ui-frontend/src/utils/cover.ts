/**
 * 封面地址归一化（V26.8+）：
 * - 本地缓存路径（/api/ranking/cover/{id} 或 /api/v1/ranking/cover/{id}）→ 直接使用
 * - 协议相对 URL（//cdn.qimao.com/...）→ 自动补全 https:
 * - 外部平台封面 URL（番茄/起点/七猫/飞卢/晋江/知乎盐言）→ 走 /api/ranking/proxy-image（带本地磁盘持久化缓存）
 */
export function normalizeBookCoverUrl(coverUrl?: string | null): string {
  let url = (coverUrl || '').trim();
  if (!url) return '';
  if (url.startsWith('//')) url = `https:${url}`;
  // 番茄 bytecdn 封面实测 403；与后端 normalize_cover_url 同口径换成可直连 byteimg。
  if (/bytecdn\.cn/i.test(url)) {
    url = url.replace(/^https?:\/\/[^/]*bytecdn\.cn/i, 'https://p6-novel.byteimg.com');
    const marker = '~tplv-';
    const idx = url.indexOf(marker);
    if (idx >= 0) url = `${url.slice(0, idx)}~tplv-noop.image`;
  }
  return url;
}

export function bookCoverSrc(coverUrl?: string | null): string {
  const url = normalizeBookCoverUrl(coverUrl);
  if (!url) return '';
  if (url.startsWith('/')) return url;
  return `/api/ranking/proxy-image?url=${encodeURIComponent(url)}`;
}
