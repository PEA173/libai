/**
 * IncubateEntry — /incubate 承载页（重定向 + 空态）
 *
 * 2026-09-30 C1：IncubationCenter 中转页退役。此前每次路过 /incubate 都要
 * 再点一次「新建作品」才能进工作区；现在侧栏已直接列孵化项目、书架/扫榜
 * 的创建动作也都就地创建，这条路由只剩两个职责：
 *   1. 有项目 → replace 重定向到最近更新的项目工作区（活动栏「孵化项目」
 *      的 defaultPath 与扫榜 incubate_return_url 兜底都落在这里）
 *   2. 无项目 → 空态引导 + 新建按钮（创建后直接进工作区）
 * 保留路由而不直接删除：activeView 由 URL 派生，点击活动栏项必须产生一次导航。
 */
import { useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { Button, Spin } from 'antd';
import { BulbOutlined, FireOutlined, RocketOutlined } from '@ant-design/icons';
import { useIncubationStore } from '@/stores/useIncubationStore';
import CreateProjectButton from '@/components/incubation/CreateProjectButton';

const INCUBATION_WORKFLOW_STEPS = [
  {
    step: '01 · 百书熔炉工作台',
    desc: '选书拆解、记录灵感并与 AI 助手同屏共创，熔炼核心作品蓝图',
  },
  {
    step: '02 · 孵化核心方案',
    desc: '协同打磨世界观、人设卡、金手指与主线卷纲',
  },
  {
    step: '03 · 一键立项开写',
    desc: '方案定稿后直通作品书架与章节编辑器正文创作',
  },
] as const;

export default function IncubateEntry() {
  const navigate = useNavigate();
  const projects = useIncubationStore((s) => s.projects);
  const isLoaded = useIncubationStore((s) => s.isLoaded);
  const loadError = useIncubationStore((s) => s.loadError);
  const loadProjects = useIncubationStore((s) => s.loadProjects);

  useEffect(() => {
    if (!isLoaded && !loadError) void loadProjects();
  }, [isLoaded, loadError, loadProjects]);

  const latest = useMemo(() => {
    const alive = projects.filter((p) => !p.archived);
    if (alive.length === 0) return null;
    return alive.reduce((a, b) => (b.updated_at > a.updated_at ? b : a));
  }, [projects]);

  useEffect(() => {
    if ((isLoaded || loadError) && latest) {
      navigate(`/incubate/${latest.project_id}/workspace`, { replace: true });
    }
  }, [isLoaded, loadError, latest, navigate]);

  const showEmptyGuide = (isLoaded || loadError) && !latest;

  /* 只要手里还有活项目或仍在加载，仅展示居中加载态，避免误报「还没有孵化项目」 */
  if (!showEmptyGuide) {
    return (
      <div style={{ maxWidth: 740, margin: '0 auto', padding: '96px 24px', textAlign: 'center' }}>
        <Spin />
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 740, margin: '0 auto', padding: '48px 24px' }}>
      <div
        style={{
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 16,
          boxShadow: 'var(--ds-shadow-sm)',
          padding: '40px 36px 32px',
          textAlign: 'center',
        }}
      >
        <div
          style={{
            width: 56,
            height: 56,
            borderRadius: 14,
            margin: '0 auto 20px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: 'var(--ds-surface-elevated)',
            border: '1px solid var(--ds-border)',
            color: 'var(--ds-text-primary)',
            fontSize: 26,
            boxShadow: 'var(--ds-shadow-xs, var(--ds-shadow-sm))',
          }}
        >
          <RocketOutlined />
        </div>

        <h2
          style={{
            fontSize: 20,
            fontWeight: 600,
            color: 'var(--ds-text-primary)',
            margin: '0 0 8px',
          }}
        >
          {projects.length > 0 ? `没有可打开的孵化项目（${projects.length} 条都已归档）` : '还没有孵化项目'}
        </h2>

        <p
          style={{
            color: 'var(--ds-text-secondary)',
            fontSize: 14,
            lineHeight: 1.7,
            maxWidth: 460,
            margin: '0 auto 24px',
          }}
        >
          {projects.length > 0
            ? '侧栏切到「已归档」可以找回并恢复历史项目；也可以直接创建一个新的孵化方案。'
            : '从百书熔炉与灵感构思出发，在正式动笔前系统打磨出完整作品蓝图。'}
        </p>

        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <CreateProjectButton
            onCreated={(project) => navigate(`/incubate/${project.project_id}/workspace`)}
          />
          <Button icon={<FireOutlined />} onClick={() => navigate('/market')}>
            AI 扫榜找热点
          </Button>
          <Button icon={<BulbOutlined />} onClick={() => navigate('/inspirations')}>
            素材与灵感
          </Button>
        </div>

        <div
          style={{
            borderTop: '1px solid var(--ds-border)',
            marginTop: 32,
            paddingTop: 24,
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
            gap: 12,
            textAlign: 'left',
          }}
        >
          {INCUBATION_WORKFLOW_STEPS.map((item) => (
            <div
              key={item.step}
              style={{
                padding: '14px 16px',
                borderRadius: 10,
                background: 'var(--ds-canvas)',
                border: '1px solid var(--ds-border)',
              }}
            >
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', marginBottom: 6 }}>
                {item.step}
              </div>
              <div style={{ fontSize: 12, lineHeight: 1.6, color: 'var(--ds-text-secondary)' }}>
                {item.desc}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
