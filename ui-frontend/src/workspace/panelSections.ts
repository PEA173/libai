/* ========================================
 * panelSections — 左栏「功能」一节**唯一**的派生处（T-368）
 *
 * 用户报过一次漏项：「素材这个侧栏中学习引擎、熔书库、梗库呢，设置的这个侧栏中
 * 模型配置、技能管理呢？」——原因是那份清单是手写的短表。手写清单的失败方式很固定：
 * registry 加了入口，左栏没跟上，用户以为功能不见了。
 * 所以这里的规则是**从 navigationRegistry 派生**：
 *   ① 先按活动项声明的 pathPrefixes 圈出「这一组管辖的全部静态入口」——
 *      圈法是路径前缀，不是 nav group：group 'ai' 里还有扫榜/封面/漫剧，它们不属于设置；
 *   ② 顺序先按活动项的 itemIds（那是活动项声明的意图顺序），
 *      再把 registry 里有、itemIds 没提的补在后面 —— **补这一段才是防漏的关键**。
 * 断言见 components/layout/__tests__/panelNavSections.test.tsx（集合相等）。
 * ======================================== */
import { navigationItems, type NavItem } from '@/navigation/navigationRegistry';
import type { ActivityItem } from './activityRegistry';

function underPrefix(path: string, prefix: string): boolean {
  if (prefix === '/') return path === '/';
  return path === prefix || path.startsWith(`${prefix}/`);
}

/** 本活动项管辖前缀下的全部静态入口（registry 派生；不含 /chapters/:id 这类对象页） */
export function pageEntriesFor(item: ActivityItem | undefined): NavItem[] {
  if (!item) return [];
  const under = navigationItems.filter(
    (n) => !!n.path && item.pathPrefixes.some((p) => underPrefix(n.path as string, p)),
  );
  const ordered: NavItem[] = [];
  for (const id of item.itemIds ?? []) {
    const found = under.find((n) => n.id === id);
    if (found && !ordered.includes(found)) ordered.push(found);
  }
  for (const navItem of under) {
    if (!ordered.includes(navItem)) ordered.push(navItem);
  }
  return ordered;
}
