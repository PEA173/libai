/**
 * EmptyIncubationState - 孵化区空态
 *
 * spec 八：不能留空白。展示「从一个想法开始你的作品」+ 新建作品入口。
 */
import React from 'react';
import { Typography } from 'antd';
import { BulbOutlined } from '@ant-design/icons';
import CreateProjectButton from './CreateProjectButton';
import type { IncubationProject } from '@/types/incubation';

const { Text } = Typography;

interface EmptyIncubationStateProps {
  isDark: boolean;
  /** 过滤后无项目（区别于从未创建过项目） */
  filtered: boolean;
  onCreate: (project: IncubationProject) => void;
}

export const EmptyIncubationState: React.FC<EmptyIncubationStateProps> = ({ isDark, filtered, onCreate }) => (
  <div
    style={{
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      gap: 12,
      padding: '48px 24px',
      borderRadius: 12,
      background: 'var(--ds-bg-subtle)',
      border: '1px dashed var(--ds-border)',
    }}
  >
    <div
      style={{
        width: 56,
        height: 56,
        borderRadius: '50%',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'linear-gradient(135deg, var(--ds-accent) 0%, var(--ds-primary) 100%)',
        color: 'var(--ds-text-inverse)',
        fontSize: 24,
      }}
    >
      <BulbOutlined />
    </div>
    {filtered ? (
      <Text style={{ color: 'var(--ds-text-secondary)' }}>当前筛选下没有孵化项目</Text>
    ) : (
      <>
        <Text strong style={{ fontSize: 16, color: 'var(--ds-text-primary)' }}>
          从一个想法开始你的作品
        </Text>
        <Text style={{ fontSize: 13, color: 'var(--ds-text-tertiary)' }}>
          灵感、扫榜、拆书都可以从这里开始
        </Text>
        <CreateProjectButton isDark={isDark} onCreated={onCreate} />
      </>
    )}
  </div>
);

export default EmptyIncubationState;