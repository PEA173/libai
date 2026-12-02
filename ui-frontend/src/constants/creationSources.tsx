/**
 * 创作来源注册表（V23 三来源重构版）
 *
 * 来源结构：
 *   ① 灵感构思 (inspiration_ideation) — 我的灵感 + AI构思 合并工作台
 *   ② AI扫榜   (ranking)              — 复用现有 /ranking 页面
 *   ③ 拆书分析 (book_analysis)        — 单本/批量全文解构
 *
 * 旧 key (inspiration, ai_ideation) 保留向后兼容，但不再出现在选择界面。
 */
import type { CreationSourceKey } from '@/types/incubation';
import {
  BulbOutlined,
  RiseOutlined,
  BookOutlined,
} from '@ant-design/icons';

export interface CreationSourceMeta {
  key: CreationSourceKey;
  title: string;
  description: string;
  icon: React.ReactNode;
  placeholderTitle: string;
  placeholderDescription: string;
  /** 是否为废弃键（仅用于向后兼容） */
  deprecated?: boolean;
}

export const CREATION_SOURCES: CreationSourceMeta[] = [
  {
    key: 'inspiration_ideation',
    title: '百书熔炉 · 灵感工作台',
    description: '免选直入：百书熔炉（选书拆解 / 熔炼蓝图）+ 用户灵感统一工作台',
    icon: <BulbOutlined style={{ fontSize: 22 }} />,
    placeholderTitle: '百书熔炉 · 灵感工作台',
    placeholderDescription: '选书熔炼、记录灵感、并与右侧 AI 助手实时联动打磨蓝图，素材统一喂给后续阶段。',
  },
  {
    key: 'ranking',
    title: 'AI 扫榜',
    description: '从市场热点出发：榜单、趋势、题材分析（已整合进百书熔炉）',
    icon: <RiseOutlined style={{ fontSize: 22 }} />,
    placeholderTitle: 'AI 扫榜',
    placeholderDescription: '前往独立扫榜页面分析热门作品与趋势，素材加入卡池后返回继续孵化。',
    deprecated: true,
  },
  {
    key: 'book_analysis',
    title: '拆书分析',
    description: '从已有作品出发：叙事结构解构与素材沉淀（已整合进百书熔炉）',
    icon: <BookOutlined style={{ fontSize: 22 }} />,
    placeholderTitle: '拆书分析',
    placeholderDescription: '拆解优秀作品的叙事结构，沉淀可复用的创作框架。',
    deprecated: true,
  },
  // 旧键保留兼容，不在 UI 中展示
  {
    key: 'inspiration',
    title: '我的灵感',
    description: '已合并至「灵感构思」',
    icon: <BulbOutlined style={{ fontSize: 22 }} />,
    placeholderTitle: '我的灵感（已合并）',
    placeholderDescription: '此来源已合并至「灵感构思」工作台，请选择 inspiration_ideation。',
    deprecated: true,
  },
  {
    key: 'ai_ideation',
    title: 'AI构思',
    description: '已合并至「灵感构思」',
    icon: <BulbOutlined style={{ fontSize: 22 }} />,
    placeholderTitle: 'AI构思（已合并）',
    placeholderDescription: '此来源已合并至「灵感构思」工作台，请选择 inspiration_ideation。',
    deprecated: true,
  },
];

/** 过滤掉废弃项，仅展示活跃来源 */
export const ACTIVE_CREATION_SOURCES = CREATION_SOURCES.filter(s => !s.deprecated);

export const CREATION_SOURCE_MAP: Record<CreationSourceKey, CreationSourceMeta> = CREATION_SOURCES.reduce(
  (acc, meta) => {
    acc[meta.key] = meta;
    return acc;
  },
  {} as Record<CreationSourceKey, CreationSourceMeta>,
);
