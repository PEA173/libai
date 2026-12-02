/* ========================================
 * Design System V1 — AppSidebar（macOS 风格侧边栏）
 *
 * 规范（§15）：
 * - 半透明 + blur + 轻边框 + 圆角选中项
 * - 菜单选中不是传统粗重蓝色矩形（浅色胶囊选中）
 * - 支持 hover / active / focus / collapse / tooltip / keyboard navigation
 * - 数据源唯一 = navigationRegistry（全软件禁止散落导航项）
 * ======================================== */
import React, { useCallback, useEffect, useMemo, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { NAV_GROUPS, navigationItems, findNavItemByPath } from '../../navigation/navigationRegistry';
import { Icon } from '../icons';
import { Tooltip } from '../overlays';
import { IconButton } from '../primitives';
import { useReducedMotion } from '../motion';
import { navIconName } from './navIcons';

export interface AppSidebarProps {
  collapsed?: boolean;
  onToggleCollapse?: () => void;
}

export const AppSidebar = React.memo(function AppSidebar({
  collapsed = false,
  onToggleCollapse,
}: AppSidebarProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const reduced = useReducedMotion();
  const currentNav = findNavItemByPath(location.pathname);
  const focusIdxRef = useRef(-1);
  const itemRefs = useRef<(HTMLButtonElement | null)[]>([]);

  // 全部可见项（分组打平，用于键盘导航）
  const flat = useMemo(
    () => NAV_GROUPS.flatMap((g) => navigationItems.filter((i) => i.group === g.key)),
    [],
  );

  // 路由变化重置焦点
  useEffect(() => { focusIdxRef.current = -1; }, [location.pathname]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        const next = e.key === 'ArrowDown'
          ? Math.min(focusIdxRef.current + 1, flat.length - 1)
          : Math.max(focusIdxRef.current - 1, 0);
        focusIdxRef.current = next;
        itemRefs.current[next]?.focus();
      }
    },
    [flat.length],
  );

  return (
    <nav
      className={`ds-sidebar${collapsed ? ' ds-sidebar-collapsed' : ''}`}
      aria-label="主导航"
      onKeyDown={handleKeyDown}
    >
      {/* 品牌区 */}
      <div className="ds-sidebar-brand">
        <div className="ds-sidebar-logo" aria-hidden="true">
          <img src="/logo.png" alt="梨白 · 笔最好使" style={{ width: 20, height: 20, borderRadius: 5, display: 'block' }} />
        </div>
        {!collapsed && <span className="ds-sidebar-brand-name">梨白 · 笔最好使</span>}
        {onToggleCollapse && (
          <IconButton
            icon={collapsed ? 'chevron-right' : 'panel-left'}
            ariaLabel={collapsed ? '展开侧边栏' : '收起侧边栏'}
            tooltip={collapsed ? '展开侧边栏' : '收起侧边栏'}
            size="small"
            onClick={onToggleCollapse}
            className="ds-sidebar-toggle"
          />
        )}
      </div>

      <div className="ds-sidebar-groups">
        {NAV_GROUPS.map((group) => {
          const items = navigationItems.filter((i) => i.group === group.key);
          if (items.length === 0) return null;
          const base = flat.indexOf(items[0]);
          return (
            <div key={group.key} className="ds-sidebar-group">
              {!collapsed && <div className="ds-sidebar-group-label">{group.label}</div>}
              {items.map((item, idx) => {
                const flatIdx = base + idx;
                const active = currentNav?.id === item.id;
                const iconName = navIconName(item.id);
                const label = (
                  <button
                    ref={(el) => { itemRefs.current[flatIdx] = el; }}
                    type="button"
                    className={`ds-sidebar-item${active ? ' ds-sidebar-item-active' : ''}`}
                    onClick={() => item.path && navigate(item.path)}
                    aria-current={active ? 'page' : undefined}
                  >
                    <span className="ds-sidebar-item-icon">
                      <Icon name={iconName} size={17} tone={active ? 'accent' : 'default'} />
                    </span>
                    {!collapsed && <span className="ds-sidebar-item-title">{item.title}</span>}
                  </button>
                );
                return collapsed ? (
                  <Tooltip key={item.id} title={item.title} placement="right">
                    {label}
                  </Tooltip>
                ) : (
                  <React.Fragment key={item.id}>{label}</React.Fragment>
                );
              })}
            </div>
          );
        })}
      </div>

      {/* collapsed 时的展开按钮 */}
      {collapsed && onToggleCollapse && (
        <div className="ds-sidebar-footer">
          <IconButton icon="panel-right" ariaLabel="展开侧边栏" tooltip="展开侧边栏" onClick={onToggleCollapse} />
        </div>
      )}
      {/* reduced-motion 时关掉 width 过渡 */}
      {reduced && <style>{`.ds-sidebar{transition:none!important}.ds-sidebar *{transition:none!important}`}</style>}
    </nav>
  );
});