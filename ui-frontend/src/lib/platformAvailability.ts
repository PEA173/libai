/**
 * 平台可用性总开关（唯一真源）。
 *
 * 红果短剧已恢复上架（2026-12-19）：榜单无公开免登录数据，须连接短剧创作者
 * 账号后由后端信号源端点（/ranking/hongguo-signal/*）供数；未连接时前端只
 * 显示诚实空态，不编数据。如需再次下架，把 HONGGUO_PLATFORM_ENABLED 改回
 * false 即可藏起入口，不需要回滚代码。
 */
export const HONGGUO_PLATFORM_ENABLED = true;

const DISABLED_PLATFORM_IDS = new Set<string>(
  HONGGUO_PLATFORM_ENABLED ? [] : ['hongguo'],
);

/** 这个平台当前是否允许出现在用户可见的平台列表里。 */
export function isPlatformAvailable(platformId: string | null | undefined): boolean {
  if (!platformId) return false;
  return !DISABLED_PLATFORM_IDS.has(platformId);
}

/** 把已下架/缺失的平台 ID 回退到可用平台（默认番茄），避免 localStorage 里残留旧值。 */
export function normalizeAvailablePlatform(
  platformId: string | null | undefined,
  fallback = 'fanqie',
): string {
  return isPlatformAvailable(platformId) ? String(platformId) : fallback;
}
