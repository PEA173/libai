import React from 'react';
import { Outlet, useLocation, useNavigate } from 'react-router-dom';
import { Segmented } from 'antd';
import { PageHeader } from '../../design-system';
import './meme-v3.css';
import { ZONES } from './zoneLabels';

/* 一级区域：发现 → 分析 → 复用 → 应用 → 追踪（表在 zoneLabels.ts，与壳的页面名同源） */

type ZoneKey = (typeof ZONES)[number]['key'];

/** /meme3 唯一外壳：粘性区域切换 + 区域出口。取消旧「Tabs 上传容器」形态。 */
const MemeAppShell: React.FC = () => {
  const { pathname } = useLocation();
  const navigate = useNavigate();

  const active: ZoneKey =
    pathname === '/meme3/workshop' ? 'workshop'
      : pathname === '/meme3/space' ? 'space'
      : pathname === '/meme3/apply' ? 'apply'
      : pathname === '/meme3/incubation' ? 'incubation'
      : 'radar';

  return (
    <div style={{ maxWidth: 1200, margin: '0 auto', padding: '20px 24px 48px' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="梗库"
        description="聚合全网热门题材梗与桥段，支持从发现、分析到作品应用与孵化追踪"
        actions={
          <Segmented
            value={active}
            onChange={(v) => navigate(ZONES.find((z) => z.key === v)!.path)}
            options={ZONES.map((z) => ({ value: z.key, label: z.label }))}
            style={{ background: 'var(--ds-surface-elevated)' }}
          />
        }
      />
      <div style={{ marginTop: 16 }}>
        <Outlet />
      </div>
    </div>
  );
};

export default MemeAppShell;