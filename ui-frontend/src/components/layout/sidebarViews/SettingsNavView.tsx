/* ========================================
 * SettingsNavView — 设置页的左栏正文（panelKind: 'settings-nav'）
 *
 * 设置页原先靠顶部一排横向 tab 切分区，左栏给的是「作品列表」——与设置毫无关系。
 * T-368 把导航搬到左栏；T-408 把左栏从两节 16 行压成**五个一级分组**（P2-1）：
 * 本体一级只有 5 行（SettingsRoot.tsx:54-90 + 五个 settings.section 的 order），
 * 技术项一律下沉一层。功能一个都没删，只是次要项进了组内折叠：
 *
 *   通用          → 系统设置（/settings，通用分区）+ 字体
 *   模型与 Agent  → 模型配置 / 本地推理引擎 / 技能管理 / 助手模式 / 智能体安全与权限
 *   插件与连接    → 插件（/plugins）+ 外部服务连接
 *   手机访问      → 手机访问（/settings/mobile）
 *   历史与诊断    → 历史对话 + 健康诊断 + Obsidian
 *
 * 结构与素材左栏**同一套折叠规则**：收起时子项容器**不在 DOM 里**（不是 display:none）；
 * aria-expanded / aria-controls 成对；点分组＝展开/收起（分组自己不是页面，
 * 所以它不做「点一下顺带导航」那种双语义——旧版父节点既展开又导航，两件事挤在一个点击上）。
 *
 * 状态只认 URL：分区读 ?tab=，页面高亮读 pathname；展开状态记在 localStorage
 * （usePanelNodeOpen：在当前所在分组默认展开，用户手动收过就照他说的来）。
 * ======================================== */
import { startTransition, useCallback } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { prefetchRoute } from '@/router/routePrefetch';
import { SETTINGS_SECTIONS, normalizeSettingsTab, type SettingsSection } from '@/views/settings/settingsNav';
import {
  SETTINGS_NAV_GROUPS,
  SETTINGS_SECTION_REPRESENTED_BY,
  settingsGroupStorageKey,
  type SettingsNavGroup,
} from '@/views/settings/settingsNavGroups';
import type { ActivityItem } from '@/workspace/activityRegistry';
import { pageEntriesFor } from '@/workspace/panelSections';
import type { NavItem } from '@/navigation/navigationRegistry';
import { Icon } from '@/design-system/icons';
import { navIconName } from '@/design-system/navigation/navIcons';
import { SideNavParent, SideNavRow } from './SideNavRow';
import { usePanelNodeOpen } from './usePanelNodeOpen';

/** 「系统设置」这一页的地址：分区的深链都挂在它下面 */
const SETTINGS_PREFIX = '/settings';

interface GroupNodeProps {
  group: SettingsNavGroup;
  /** 当前页是否落在这组里（用来决定「进来就展开」） */
  onOwnGroup: boolean;
  pages: NavItem[];
  sections: SettingsSection[];
  pathname: string;
  activeTab: string | null;
  onNavigate: (to: string) => void;
}

/** 一个一级分组：分组行（可折叠）+ 组内页面行 + 组内分区行 */
function SettingsGroupNode({
  group,
  onOwnGroup,
  pages,
  sections,
  pathname,
  activeTab,
  onNavigate,
}: GroupNodeProps) {
  // hooks 不许在循环里调：每个分组自己是一个组件，展开状态各记各的
  // 2026-12-22 用户报「插件管理在系统设置中找不到」：分组默认折叠时子项不在 DOM，
  // 入口等于藏死。改默认全展开（手动收起仍记住），找得到优先于省一行高度。
  const tree = usePanelNodeOpen(settingsGroupStorageKey(group.id), onOwnGroup || true);
  if (pages.length + sections.length === 0) return null;

  // 只有 1 个页面且无子分区的独立功能（如「远程访问」）：
  // 用户明确要求单按钮直达，不产生多余的折叠箭头与嵌套同名子按钮
  if (pages.length === 1 && sections.length === 0) {
    const page = pages[0];
    return (
      <SideNavRow
        key={page.id}
        navId={`group-${group.id}`}
        title={group.label}
        icon={<Icon name={group.icon} size={15} />}
        active={page.path === pathname}
        disabled={!page.path}
        onClick={() => page.path && onNavigate(page.path)}
        onPrefetch={() => page.path && prefetchRoute(page.path)}
      />
    );
  }

  return (
    <SideNavParent
      navId={`group-${group.id}`}
      title={group.label}
      icon={<Icon name={group.icon} size={15} />}
      /* 分组行是折叠器，不是页面：不给它 aria-current（高亮只落在真正的那一条）
         旧版把「系统设置」父节点也标成 active，于是同屏两处高亮 */
      active={false}
      expanded={tree.open}
      childrenLabel={`${group.label}设置项`}
      onToggle={tree.toggle}
    >
      {pages.map((page) => (
        <SideNavRow
          key={page.id}
          nested
          navId={page.id}
          title={page.title}
          icon={<Icon name={navIconName(page.id)} size={13} />}
          /* 「系统设置」页是所有分区的宿主：显式选了别的分区时不再抢高亮，
             否则 ?tab=fonts 会同屏亮两条（页面 + 字体） */
          active={page.path === pathname && !(page.path === SETTINGS_PREFIX && activeTab !== 'general')}
          disabled={!page.path}
          onClick={() => page.path && onNavigate(page.path)}
          onPrefetch={() => page.path && prefetchRoute(page.path)}
        />
      ))}
      {sections.map((section) => (
        <SideNavRow
          key={section.key}
          nested
          tabKey={section.key}
          title={section.label}
          icon={<Icon name={section.icon} size={13} />}
          active={section.key === activeTab}
          onClick={() => onNavigate(`${SETTINGS_PREFIX}?tab=${section.key}`)}
          onPrefetch={() => prefetchRoute(SETTINGS_PREFIX)}
        />
      ))}
    </SideNavParent>
  );
}

export default function SettingsNavView({ item }: { item: ActivityItem }) {
  const location = useLocation();
  const navigate = useNavigate();
  const handleNavigate = useCallback((to: string) => {
    startTransition(() => {
      navigate(to);
    });
  }, [navigate]);
  const onSettingsPage = location.pathname.startsWith(SETTINGS_PREFIX);
  const activeTab = onSettingsPage
    ? normalizeSettingsTab(new URLSearchParams(location.search).get('tab'))
    : null;

  // 页面仍从 registry 派生（防漏），分组只回答「归哪一组」
  const pages = pageEntriesFor(item);
  const pageById = new Map(pages.map((page) => [page.id, page]));

  const groups = SETTINGS_NAV_GROUPS.map((group) => {
    const groupPages = group.pages
      .map((id) => pageById.get(id))
      .filter((page): page is NavItem => !!page);
    const groupSections = SETTINGS_SECTIONS.filter(
      (section) =>
        group.sections.includes(section.key) &&
        // 由页面代表的分区不重复出行（通用 / 手机访问 / 插件）
        !SETTINGS_SECTION_REPRESENTED_BY[section.key],
    );
    const onOwnGroup =
      (!!activeTab && groupSections.some((section) => section.key === activeTab)) ||
      groupPages.some((page) => page.path === location.pathname);
    return { group, groupPages, groupSections, onOwnGroup };
  });

  return (
    <div style={{ padding: 'var(--ds-space-2)' }}>
      <nav aria-label="设置导航" data-nav="settings">
        {groups.map(({ group, groupPages, groupSections, onOwnGroup }) => (
          <SettingsGroupNode
            key={group.id}
            group={group}
            onOwnGroup={onOwnGroup}
            pages={groupPages}
            sections={groupSections}
            pathname={location.pathname}
            activeTab={activeTab}
            onNavigate={handleNavigate}
          />
        ))}
      </nav>
    </div>
  );
}
