/**
 * NovelBackToIncubation - 「作品 → 孵化项目」的回流入口（T-220）
 *
 * 用户原话：「点『一键转正式书架』…建好后不能一键撤回 — 若是想修改怎么办？」
 * 结论口径：不能一键撤回 ≠ 不能改。转成作品之后有三条真实出口：
 *   1) 设定与正文都在作品里改（作品设置 / 创作中心本身就够）；
 *   2) 回孵化项目接着改（本组件的「回到孵化项目」）；
 *   3) 想从头再孵一版 → 「另存为新的孵化项目」（复制当前设定，原作品不受影响）。
 *
 * 纪律：找不到对应的孵化项目就**整块不渲染**——不显示一个点了没反应/点了落空的按钮。
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Button } from 'antd';
import { ArrowLeftOutlined, CopyOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { projectDisplayName } from './projectDelete';
import {
  BACK_TO_INCUBATION,
  SAVE_AS_NEW_INCUBATION,
} from '@/design-system/copy/plainCopy';

export interface NovelBackToIncubationProps {
  /** 当前作品 id（路由 :id） */
  novelId?: string | null;
  isDark?: boolean;
}

export const NovelBackToIncubation: React.FC<NovelBackToIncubationProps> = ({ novelId }) => {
  const navigate = useNavigate();
  const projects = useIncubationStore((s) => s.projects);
  const isLoaded = useIncubationStore((s) => s.isLoaded);
  const loadProjects = useIncubationStore((s) => s.loadProjects);
  const copyProjectAsNew = useIncubationStore((s) => s.copyProjectAsNew);
  const [copying, setCopying] = useState(false);

  useEffect(() => {
    if (!isLoaded) void loadProjects();
  }, [isLoaded, loadProjects]);

  const project = useMemo(
    () => projects.find((p) => p.linked_novel_id && String(p.linked_novel_id) === String(novelId)),
    [projects, novelId],
  );

  if (!project) return null;

  const openIncubation = () => navigate(`/incubate/${encodeURIComponent(project.project_id)}/workspace`);

  const saveAsNew = async () => {
    setCopying(true);
    try {
      const created = await copyProjectAsNew(project.project_id);
      // 复制没成功就停在原地——不许跳到一个不存在的项目
      if (created?.project_id) navigate(`/incubate/${encodeURIComponent(created.project_id)}/workspace`);
    } finally {
      setCopying(false);
    }
  };

  return (
    <div
      data-testid="novel-back-to-incubation"
      style={{
        marginBottom: 16,
        padding: '10px 14px',
        borderRadius: 8,
        border: '1px solid var(--ds-interactive-bg)',
        background: 'var(--ds-interactive-bg-soft)',
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        flexWrap: 'wrap',
      }}
    >
      <span style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
        这本作品是在孵化项目「{projectDisplayName(project)}」里生成的，设定可以随时回去改。
      </span>
      <Button size="small" icon={<ArrowLeftOutlined />} onClick={openIncubation} data-testid="back-to-incubation">
        {BACK_TO_INCUBATION}
      </Button>
      <Button
        size="small"
        icon={<CopyOutlined />}
        loading={copying}
        onClick={() => void saveAsNew()}
        data-testid="save-as-new-incubation"
      >
        {SAVE_AS_NEW_INCUBATION}
      </Button>
      <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
        另存只复制一份设定去重做，这本作品不会被改动。
      </span>
    </div>
  );
};

export default NovelBackToIncubation;