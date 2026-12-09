/**
 * 平台可用性总开关（唯一真源）。
 *
 * 暂时下架红果短剧：后端采集适配器、登录弹窗、榜单接口都保留，只把「入口」从
 * 平台选择器 / 跨平台迁移 / 跨平台提示文案里藏起来。恢复时把
 * HONGGUO_PLATFORM_ENABLED 改回 true 即可，不需要回滚代码。
 */
export const HONGGUO_PLATFORM_ENABLED = false;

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
