/**
 * ProjectFilter - 作品孵化区筛选器
 *
 * spec 4.1：全部 | 未开始 | 进行中 | 已完成 为筛选器，不是不同页面。
 * 额外提供「已归档」视图，避免归档项目丢失。
 */
import React from 'react';
import { Segmented } from 'antd';

export type IncubationFilter = 'all' | 'not_started' | 'in_progress' | 'completed' | 'archived';

interface ProjectFilterProps {
  value: IncubationFilter;
  onChange: (v: IncubationFilter) => void;
  counts: Record<IncubationFilter, number>;
}

const FILTER_OPTIONS: { label: string; value: IncubationFilter }[] = [
  { label: '全部', value: 'all' },
  { label: '未开始', value: 'not_started' },
  { label: '进行中', value: 'in_progress' },
  { label: '已完成', value: 'completed' },
  { label: '已归档', value: 'archived' },
];

export const ProjectFilter: React.FC<ProjectFilterProps> = ({ value, onChange, counts }) => (
  <Segmented
    value={value}
    onChange={(v) => onChange(v as IncubationFilter)}
    options={FILTER_OPTIONS.map((f) => ({
      value: f.value,
      label: `${f.label} ${counts[f.value]}`,
      disabled: f.value !== 'all' && counts[f.value] === 0 && value !== f.value,
    }))}
  />
);

export default ProjectFilter;