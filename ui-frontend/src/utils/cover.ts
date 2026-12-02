/**
 * 封面地址归一化（V26.8+）：
 * - 本地缓存路径（/api/ranking/cover/{id} 或 /api/v1/ranking/cover/{id}）→ 直接使用
 * - 协议相对 URL（//cdn.qimao.com/...）→ 自动补全 https:
 * - 外部平台封面 URL（番茄/起点/七猫/飞卢/晋江/知乎盐言）→ 走 /api/ranking/proxy-image（带本地磁盘持久化缓存）
 */
export function bookCoverSrc(coverUrl?: string | null): string {
  let url = (coverUrl || '').trim();
  if (!url) return '';
  if (url.startsWith('//')) url = `https:${url}`;
  if (url.startsWith('/')) return url;
  return `/api/ranking/proxy-image?url=${encodeURIComponent(url)}`;
}
