/**
 * 右键菜单渲染器
 *
 * 单一扁平列表（Chrome 语义），危险项自动排到末尾并用分隔线隔开。
 */

import React from 'react';
import type { MenuItem } from './types';

interface MenuRendererProps {
  items: MenuItem[];
  onItemClick: (item: MenuItem) => void;
}

export const MenuRenderer: React.FC<MenuRendererProps> = ({ items, onItemClick }) => {
  if (items.length === 0) return null;

  const normal = items.filter((i) => !i.danger);
  const danger = items.filter((i) => i.danger);

  const renderItem = (item: MenuItem) => (
    <button
      key={item.id}
      type="button"
      role="menuitem"
      className={`ctx-menu-item${item.danger ? ' ctx-menu-item-danger' : ''}`}
      disabled={item.disabled}
      onClick={(e) => {
        e.stopPropagation();
        onItemClick(item);
      }}
    >
      <span className="ctx-menu-label">{item.label}</span>
      {item.shortcut && <span className="ctx-menu-shortcut">{item.shortcut}</span>}
    </button>
  );

  return (
    <>
      {normal.map(renderItem)}
      {danger.length > 0 && normal.length > 0 && <div className="ctx-menu-divider" role="separator" />}
      {danger.map(renderItem)}
    </>
  );
};