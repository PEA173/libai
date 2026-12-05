/* ========================================
 * EntriesView — 子入口列表
 *
 * 只从 navigationRegistry 取标题/图标/路径，活动栏不复制一份。
 * 引用不到时把「缺失」显示出来：静默少一个入口 = 功能不可发现。
 *
 * T-378：行改成共用渲染器 SideNavRow，并补上**选中态**。
 * 原先这里是手写 button，没有 aria-current 也没有 active class——同一根侧栏里
 * 设置/素材有高亮、子入口没有（审计 S-02）。行是「页面」，所以用
 * aria-current="page"（本体 SidebarRoot.tsx:73-76 同值）。
 * ======================================== */
import { startTransition, useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import client, { unwrapData } from '@/api/client';
import { prefetchRoute } from '@/router/routePrefetch';
import { navigationItems } from '@/navigation/navigationRegistry';
import { Icon } from '@/design-system/icons';
import { navIconName } from '@/design-system/navigation/navIcons';
import { SideNavRow } from './SideNavRow';

interface InstalledNavPlugin {
  slug: string;
  name: string;
  description?: string;
  version?: string;
}

export default function EntriesView({ itemIds }: { itemIds: string[] }) {
  const navigate = useNavigate();
  const location = useLocation();
  const showNavPlugins = itemIds.includes('plugins');
  const [navPlugins, setNavPlugins] = useState<InstalledNavPlugin[]>([]);

  const loadNavPlugins = useCallback(async () => {
    if (!showNavPlugins) return;
    try {
      const resp: any = await client.get('/plugins/workbench/installed', { params: { slot: 'nav_page' } });
      const raw = unwrapData(resp);
      const arr = Array.isArray(raw) ? raw : [];
      setNavPlugins(arr);
    } catch {
      // 静默兜底：不影响内置导航项渲染
    }
  }, [showNavPlugins]);

  useEffect(() => {
    void loadNavPlugins();
    if (!showNavPlugins) return;
    const onChanged = () => void loadNavPlugins();
    window.addEventListener('libai:micro-plugins-changed', onChanged);
    return () => window.removeEventListener('libai:micro-plugins-changed', onChanged);
  }, [loadNavPlugins, showNavPlugins]);

  const missing: string[] = [];

  const rows = itemIds.map((id) => {
    const item = navigationItems.find((n) => n.id === id);
    if (!item) {
      missing.push(id);
      return null;
    }
    return item;
  }).filter((x): x is NonNullable<typeof x> => x !== null);

  return (
    <div style={{ padding: 'var(--ds-space-2)' }}>
      {/* 与设置/素材左栏同构：一行一节导航，读屏与测试都按 aria-label 找它 */}
      <nav aria-label="子入口">
      {rows.map((item) => (
        <SideNavRow
          key={item.id}
          navId={item.id}
          title={item.title}
          icon={<Icon name={navIconName(item.id)} size={14} />}
          active={!!item.path && item.path === location.pathname}
          // 注册表里 path 是可选字段：无 path 的项若渲染成可点按钮，点了没反应 = 假绿，
          // 所以禁用并把原因写在明面上
          disabled={!item.path}
          onClick={() => item.path && startTransition(() => navigate(item.path!))}
          onPrefetch={() => item.path && prefetchRoute(item.path)}
          meta={
            !item.path ? (
              <span className="ds-side-row-meta">注册表未给该项配置 path，暂不可导航</span>
            ) : item.description ? (
              <span className="ds-side-row-meta">{item.description}</span>
            ) : undefined
          }
        />
      ))}
      {showNavPlugins && navPlugins.map((p) => {
        const targetPath = `/plugins/run/${encodeURIComponent(p.slug)}`;
        return (
          <SideNavRow
            key={`micro:${p.slug}`}
            navId={`micro-plugin-${p.slug}`}
            title={p.name}
            icon={<Icon name={navIconName('plugins')} size={14} />}
            active={location.pathname === targetPath}
            onClick={() => startTransition(() => navigate(targetPath))}
            meta={
              <span className="ds-side-row-meta">
                {p.description || `扩展插件 v${p.version || '1.0.0'}`}
              </span>
            }
          />
        );
      })}
      </nav>

      {missing.length > 0 && (
        <div className="ds-side-empty">
          导航注册表缺失：{missing.join('、')}
        </div>
      )}
    </div>
  );
}
