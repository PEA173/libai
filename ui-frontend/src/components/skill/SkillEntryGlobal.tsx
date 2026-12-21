/**
 * SkillEntryGlobal — 技能设置的全局唯一入口（2026-10-25 T-014b）
 *
 * 设计（见 docs/改造执行方案.md §26.3 与 D-17）：
 * - **不逐页插按钮**：挂在 MainLayout 顶栏右端，登记页面天然都有
 *   （例外：扫榜面 /market、/ranking* 2026-12-19 起入口在页内工具栏，
 *   MainLayout 对扫榜面不挂本组件，见 isRankingSurface）；
 * - 按当前路由反查 /skills/usage 里每条登记的 path，最长前缀匹配得到本页的 key 组
 *   （同一路径可能有多个 key，如 /agent = agent+swarm、/chapters = review+prose_polish）；
 * - 本页没有登记技能时**不渲染**（设置/插件/MCP 等纯表单页走左侧导航进技能管理，避免第二个全局入口）。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { skillApi, type SkillUsageEntry } from '@/api/skill';
import SkillSettingButton from './SkillSettingButton';

let cachedUsage: SkillUsageEntry[] | null = null;

const SkillEntryGlobal: React.FC = () => {
  const { pathname } = useLocation();
  const [usage, setUsage] = useState<SkillUsageEntry[] | null>(cachedUsage);

  useEffect(() => {
    if (cachedUsage) return;
    let alive = true;
    (async () => {
      try {
        const r: any = await skillApi.usage();
        const list = r?.code === 0 ? (r.data.usage ?? []) : [];
        cachedUsage = list;
        if (alive) setUsage(list);
      } catch {
        cachedUsage = [];
        if (alive) setUsage([]);
      }
    })();
    return () => { alive = false; };
  }, []);

  /** 本页涉及的 key 组：最长 path 前缀匹配 */
  const keys = useMemo(() => {
    if (!usage || usage.length === 0) return [] as string[];
    const hit = usage.filter(
      (e) => e.path && (pathname === e.path || pathname.startsWith(e.path + '/')),
    );
    if (hit.length === 0) return [] as string[];
    const longest = Math.max(...hit.map((e) => e.path.length));
    return hit.filter((e) => e.path.length === longest).map((e) => e.key);
  }, [usage, pathname]);

  if (keys.length === 0) return null;
  return (
    <div style={{ marginLeft: 4, display: 'inline-flex', alignItems: 'center', flexShrink: 0 }}>
      <SkillSettingButton featureKey={keys} variant="header" />
    </div>
  );
};

export default SkillEntryGlobal;
