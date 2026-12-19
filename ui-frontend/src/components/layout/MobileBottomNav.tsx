import React from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Icon, type IconName } from '@/design-system/icons';
import { Tooltip } from '@/design-system/overlays';
import { DS_Z } from '@/design-system/tokens/layers';

interface NavItem {
  key: string;
  label: string;
  icon: IconName;
  path: string;
}

const NAV_ITEMS: NavItem[] = [
  { key: 'novels', label: '作品', icon: 'book', path: '/' },
  /* C-2：孵化进列表页，不直达承载页/不新建 */
  { key: 'incubate', label: '孵化', icon: 'sparkles', path: '/?tab=incubation' },
  { key: 'ranking', label: '扫榜', icon: 'trophy', path: '/ranking' },
  { key: 'material', label: '素材', icon: 'lightbulb', path: '/inspirations' },
  { key: 'settings', label: '设置', icon: 'settings', path: '/settings' },
];

export const MobileBottomNav: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();

  // 手机端专属同屏界面下不显示完整 Web 底部栏
  if (location.pathname === '/mobile') {
    return null;
  }

  const currentPath = location.pathname;

  const isActive = (item: NavItem) => {
    const onIncubationList = currentPath === '/' && new URLSearchParams(location.search).get('tab') === 'incubation';
    if (item.key === 'incubate') return onIncubationList || currentPath.startsWith('/incubate');
    if (item.path === '/') {
      return (currentPath === '/' && !onIncubationList) || currentPath.startsWith('/novels');
    }
    return currentPath.startsWith(item.path);
  };

  return (
    <nav
      className="ds-mobile-bottom-nav"
      aria-label="移动端底部导航"
      style={{
        position: 'fixed',
        bottom: 0,
        left: 0,
        right: 0,
        height: 'calc(52px + var(--ds-safe-bottom))',
        paddingBottom: 'var(--ds-safe-bottom)',
        background: 'var(--ds-glass-bg)',
        backdropFilter: 'blur(16px)',
        WebkitBackdropFilter: 'blur(16px)',
        borderTop: '1px solid var(--ds-separator)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-around',
        zIndex: DS_Z.fab,
        boxShadow: 'var(--ds-shadow-sm, 0 -2px 10px var(--ds-overlay-modal))',
      }}
    >
      {NAV_ITEMS.map((item) => {
        const active = isActive(item);
        return (
          <button
            key={item.key}
            type="button"
            onClick={() => navigate(item.path)}
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              background: 'transparent',
              border: 'none',
              padding: '4px 0',
              cursor: 'pointer',
              color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
              transition: 'color 0.15s ease',
              touchAction: 'manipulation',
            }}
          >
            <Icon
              name={item.icon}
              size={18}
              tone={active ? 'accent' : 'default'}
            />
            <span
              style={{
                fontSize: 10.5,
                fontWeight: active ? 600 : 400,
                marginTop: 2,
                lineHeight: 1,
              }}
            >
              {item.label}
            </span>
          </button>
        );
      })}

      {/* 快捷切换至专属同屏端按钮 */}
      <Tooltip title="切换至专属移动同屏端">
        <button
          type="button"
          onClick={() => navigate('/mobile')}
          style={{
            flex: 1,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            background: 'transparent',
            border: 'none',
            padding: '4px 0',
            cursor: 'pointer',
            color: 'var(--ds-accent)',
            touchAction: 'manipulation',
          }}
        >
          <span style={{ fontSize: 16, lineHeight: 1 }}>📱</span>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 600,
              marginTop: 2,
              lineHeight: 1,
              color: 'var(--ds-accent)',
            }}
          >
            同屏
          </span>
        </button>
      </Tooltip>
    </nav>
  );
};

export default MobileBottomNav;
