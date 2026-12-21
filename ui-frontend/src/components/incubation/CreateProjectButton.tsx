/**
 * CreateProjectButton - 「＋ 新建作品」按钮
 *
 * spec 九：点击不直接进入来源页面内部，先创建孵化项目容器（status=未开始），
 * 再进入孵化工作区（创作来源由路径自动判定，无选择器）。创建结果经 onCreated 回调交给父级导航。
 */
import React, { useState } from 'react';
import { Button, message } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import { useIncubationStore } from '@/stores/useIncubationStore';
import type { IncubationProject } from '@/types/incubation';

interface CreateProjectButtonProps {
  isDark?: boolean;
  block?: boolean;
  size?: 'small' | 'middle' | 'large';
  onCreated: (project: IncubationProject) => void;
}

export const CreateProjectButton: React.FC<CreateProjectButtonProps> = ({
  isDark,
  block,
  size,
  onCreated,
}) => {
  const [creating, setCreating] = useState(false);
  const createProject = useIncubationStore((s) => s.createProject);

  const handleClick = async () => {
    if (creating) return;
    setCreating(true);
    try {
      const project = await createProject();
      onCreated(project);
    } catch (err) {
      console.error('创建孵化项目失败:', err);
      message.error('创建新作品失败，请重试');
    } finally {
      setCreating(false);
    }
  };

  return (
    <Button
      type="primary"
      block={block}
      size={size}
      icon={<PlusOutlined />}
      loading={creating}
      onClick={handleClick}
      style={{
        background: 'var(--ds-accent)',
        borderColor: 'var(--ds-accent)',
        fontWeight: 500,
        ...(isDark
          ? { background: 'linear-gradient(135deg, var(--ds-brand-400, var(--ds-accent)) 0%, var(--ds-brand-600) 100%)', borderColor: 'transparent' }
          : {}),
      }}
    >
      {creating ? '创建中...' : '新建作品'}
    </Button>
  );
};

export default CreateProjectButton;