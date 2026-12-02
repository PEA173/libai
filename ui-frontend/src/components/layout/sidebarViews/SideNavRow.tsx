/* ========================================
 * SideNavRow — 左栏导航行的**唯一**渲染器（T-378）
 *
 * 本体（deepseek-harness ui-sidebar/SidebarRoot.tsx:67-93）的面板行只有一种：
 * min-height 36 / glyph + **完整 label** / 选中 aria-current="page" + hover 底
 * （SidebarRoot.module.css:492-517）。我们原先有三种各写一套：设置与素材用
 * sideNavRows.tsx 的侧行，子入口（EntriesView）自己写了个没有选中态的 button——
 * 同一根侧栏两种标准（审计 S-02）。这里收成一份。
 *
 * 父节点三条硬纪律（原来写在 sideNavRows.tsx，随文件一起搬过来）：
 * ① **收起时不渲染子项容器**（不是 display:none）——留一个高度为 0 的壳，
 *    布局上是空的、可访问树上却还挂着十几个节点；
 * ② aria-expanded + aria-controls 成对出现，aria-controls 只在展开时给
 *    （指向一个不存在的 id 是假承诺）；
 * ③ 点击区域是整个行（含 ▸/▾），不是只有那个小三角——小三角是图形，不是按钮。
 * ======================================== */
import { useId, type ReactNode } from 'react';
import { Icon } from '@/design-system/icons';

export interface SideNavRowProps {
  title: string;
  icon?: ReactNode;
  active: boolean;
  onClick: () => void;
  /** 鼠标悬停或键盘聚焦时预加载目标路由 chunk */
  onPrefetch?: () => void;
  /** 稳定的机器可读标识（测试与高亮都靠它，不靠中文标题） */
  navId?: string;
  tabKey?: string;
  source?: string;
  disabled?: boolean;
  /** 行尾的次要信息（如素材分类的数量） */
  meta?: ReactNode;
  /** 子项缩进一级 */
  nested?: boolean;
  /** 给出 expanded 即按「可展开父行」渲染（aria-expanded / aria-controls） */
  treeParent?: boolean;
  expanded?: boolean;
  /** 父行的子项容器 id（展开时给 aria-controls，收起时不给） */
  controlsId?: string;
}

export function SideNavRow({
  title,
  icon,
  active,
  onClick,
  onPrefetch,
  navId,
  tabKey,
  source,
  disabled,
  meta,
  nested,
  treeParent,
  expanded,
  controlsId,
}: SideNavRowProps) {
  const isParent = treeParent === true;
  return (
    <button
      type="button"
      data-nav-id={navId}
      data-tab-key={tabKey}
      data-source={source}
      data-tree-parent={isParent ? 'true' : undefined}
      className={`ds-side-row ds-side-nav-row${active ? ' ds-side-row-active' : ''}${nested ? ' ds-side-nav-row-nested' : ''}`}
      aria-current={active ? 'page' : undefined}
      aria-expanded={isParent ? expanded : undefined}
      aria-controls={isParent && expanded ? controlsId : undefined}
      disabled={disabled}
      onClick={onClick}
      onMouseEnter={onPrefetch}
      onFocus={onPrefetch}
    >
      {isParent && (
        <span className="ds-side-nav-row-chevron" aria-hidden="true">
          <Icon name={expanded ? 'chevron-down' : 'chevron-right'} size={12} />
        </span>
      )}
      {icon != null && (
        <span className="ds-side-nav-row-glyph" aria-hidden="true">
          {icon}
        </span>
      )}
      <span className="ds-side-row-title">{title}</span>
      {meta}
    </button>
  );
}

export interface SideNavParentProps {
  title: string;
  icon?: ReactNode;
  /** 当前是否就在这个父节点自己的页面上（父项高亮口径） */
  active: boolean;
  expanded: boolean;
  onToggle: () => void;
  /** 子项一节的无障碍名（「设置分区」「灵感来源分类」），测试与读屏都认它 */
  childrenLabel: string;
  navId?: string;
  children: ReactNode;
}

/** 可展开父行 = SideNavRow(treeParent) + 子项容器；两处（设置 / 素材）共用这一份 */
export function SideNavParent({
  title,
  icon,
  active,
  expanded,
  onToggle,
  childrenLabel,
  navId,
  children,
}: SideNavParentProps) {
  const controlsId = useId();
  return (
    <>
      <SideNavRow
        title={title}
        icon={icon}
        active={active}
        onClick={onToggle}
        navId={navId}
        treeParent
        expanded={expanded}
        controlsId={controlsId}
      />
      {expanded && (
        <div id={controlsId} className="ds-side-nav-children">
          <nav aria-label={childrenLabel}>{children}</nav>
        </div>
      )}
    </>
  );
}
