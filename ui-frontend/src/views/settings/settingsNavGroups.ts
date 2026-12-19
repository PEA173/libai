/* ========================================
 * settingsNavGroups — 设置左栏的**五个一级分组**（T-408 · P2-1）
 *
 * 本体（deepseek-harness SettingsRoot.tsx:54-90 + 五个 ui-settings-* 的 order）
 * 的一级导航只有 5 行：账户 / 通用 / 模型 / 插件 / Agent 预设；
 * 沙箱、subagent、web 搜索这类技术项一律下沉成「插件」分区里的一个配置页
 * （plugins.item），不占一级行。我们原先两节 16 行（9 分区 + 7 页面），
 * 用户要滚动找，且「手机访问/插件」两节各出现一次（审计 S-06）。
 *
 * 所以这里把同一批入口按本体那套语义收成 5 组：**功能一个都不删**，
 * 只是次要项下沉成组内一行（折叠态默认不渲染子项，见 SettingsNavView）。
 *
 * 纪律：
 * - 页面用 navigationRegistry 的 id 声明，分区用 SETTINGS_SECTIONS 的 key 声明；
 *   渲染时仍由 pageEntriesFor 从 registry 派生（防漏），本文件只回答「归哪一组」。
 * - 每组声明的 pages/sections 必须覆盖全部入口：漏一个就等于把那个功能藏死，
 *   断言见 views/settings/__tests__/settingsNavFiveRows.test.tsx（集合覆盖）。
 * - representedByPage：分区与页面是同一个东西时，一级只留页面那一行（真实路由），
 *   分区不重复出现——与 T-368「同名只出现一次」同一条规则，只是把规则写进数据。
 * ======================================== */
import type { IconName } from '@/design-system/icons';

export interface SettingsNavGroup {
  id: string;
  label: string;
  icon: IconName;
  /** 组内页面（navigationRegistry 的 id），真实路由，点它换页 */
  pages: string[];
  /** 组内设置分区（SETTINGS_SECTIONS.key），点它写 ?tab= */
  sections: string[];
}

export const SETTINGS_NAV_GROUPS: SettingsNavGroup[] = [
  {
    id: 'general',
    label: '通用',
    icon: 'settings',
    /* 「系统设置」页本身就是通用分区：?tab=general 是它的深链，
       所以这一组的一级只有页面那一行 + 字体分区，不再单列一条「通用」。 */
    pages: ['settings'],
    sections: ['general', 'download_export', 'about'],
  },
  {
    id: 'model-agent',
    label: '模型与 Agent',
    icon: 'sparkles',
    pages: ['models', 'local-engine', 'skills'],
    sections: ['agent_security', 'aris'],
  },
  {
    id: 'plugins',
    label: '插件与连接',
    icon: 'package',
    pages: ['plugins'],
    sections: ['mcp', 'plugins'],
  },
  {
    id: 'mobile',
    label: '远程访问',
    icon: 'smartphone',
    pages: ['mobile-sync'],
    sections: ['mobile'],
  },
  {
    id: 'diagnostics',
    label: '历史与诊断',
    icon: 'stethoscope',
    pages: ['history'],
    sections: ['health'],
  },
];

/**
 * 「这个分区由哪一页代表」——被代表的分区不再单独出行。
 *
 * 三条都是「同一功能两个入口」的老问题（审计 S-06 的后半段）：
 * - 通用：系统设置页就是它（?tab=general 是深链），不需要两条；
 * - 手机访问：/settings/mobile 是真路由（页面项优先）；
 * - 插件：/plugins 是真路由（页面项优先）。
 * 规则写进数据而不是靠标题字符串比较：标题一改，去重就会静默失效。
 * 覆盖断言见 settingsNavFiveRows.test.tsx（每个分区要么在某组 sections，要么在这里）。
 */
export const SETTINGS_SECTION_REPRESENTED_BY: Record<string, string> = {
  general: 'settings',
  mobile: 'mobile-sync',
  plugins: 'plugins',
};

/** 每一组的展开状态记忆键（用户手动收起/展开过就照他说的来，见 usePanelNodeOpen） */
export function settingsGroupStorageKey(groupId: string): string {
  return `ds-left-nav:settings-group:${groupId}`;
}

/** 某个设置分区属于哪一组（找不到 = 数据漏声明，由断言兜住） */
export function groupForSection(key: string | null | undefined): SettingsNavGroup | undefined {
  if (!key) return undefined;
  return SETTINGS_NAV_GROUPS.find((g) => g.sections.includes(key));
}

/** 某个页面属于哪一组 */
export function groupForPage(pageId: string): SettingsNavGroup | undefined {
  return SETTINGS_NAV_GROUPS.find((g) => g.pages.includes(pageId));
}
