/**
 * 孵化进度导航阶段注册表（确认版基线）
 *
 * 八阶段：创作来源 → 六大核心信息类（分类与标签 / 书名与简介 / 世界观 /
 * 金手指 / 核心人设 / 主线大纲）→ 孵化完成。
 * 注：书名与简介已合并为一个阶段（同为商业包装层，一起填写更顺）；
 * 数据层 stage key 仍保留 'title' 与 'intro'（stage_contents / 蓝图字段不变）。
 * 每阶段具备未开始/进行中/已完成三态，当前阶段高亮，已完成可返回修改。
 * AI 不是独立阶段：分析/检查/生成/优化能力贯穿整个孵化中心（方案三十三）。
 */
import type { IncubationStageKey, StageProgressState } from '@/types/incubation';
import {
  TeamOutlined,
  FontSizeOutlined,
  GlobalOutlined,
  GiftOutlined,
  UserOutlined,
  DeploymentUnitOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons';

export interface StageMeta {
  key: IncubationStageKey;
  label: string;
  /** 简短说明（工作区标题下方展示） */
  hint: string;
  icon: React.ReactNode;
  /** 完成时可生成蓝图字段（字段为空的阶段不影响蓝图） */
  blueprintKey?: keyof import('@/types/incubation').ProjectBlueprint;
}

export const INCUBATION_STAGES: StageMeta[] = [
  {
    key: 'source',
    label: '创作来源',
    hint: '汇总灵感与百书熔炉源书，并一站式设定频道、分类、核心流派与关键标签。',
    icon: <TeamOutlined />,
    blueprintKey: 'genre',
  },
  {
    key: 'title',
    label: '书名与简介',
    hint: '拟定作品书名（≤15 字）与作品简介（≤500 字），两者是面向读者的商业承诺，可互相校验并商业化诊断。',
    icon: <FontSizeOutlined />,
    blueprintKey: 'title',
  },
  {
    key: 'world',
    label: '世界观',
    hint: '确定故事发生的世界：在哪里、什么样、如何运行、有什么规则。模块入口已就位，详细子内容后续确认。',
    icon: <GlobalOutlined />,
    blueprintKey: 'world_direction',
  },
  {
    key: 'gold_finger',
    label: '金手指',
    hint: '设计核心爽点引擎：外在构型、内在内核、机制差异、势能与商业化评估。',
    icon: <GiftOutlined />,
  },
  {
    key: 'characters',
    label: '核心人设',
    hint: '建立推动故事的核心人物系统：主角、配角、对手与人物关系生态。',
    icon: <UserOutlined />,
    blueprintKey: 'character_direction',
  },
  {
    key: 'outline',
    label: '主线大纲',
    hint: '搭出正文创作前的故事主骨架：起点、冲突、目标、发展与最终方向。',
    icon: <DeploymentUnitOutlined />,
    blueprintKey: 'plot_direction',
  },
  {
    key: 'complete',
    label: '孵化完成',
    hint: '确认完整创作蓝图，完成孵化并准备创建正式作品。',
    icon: <CheckCircleOutlined />,
  },
];

export const SHORT_STORY_STAGES: StageMeta[] = [
  {
    key: 'source',
    label: '创作来源',
    hint: '确定短篇字数档位、题材标签，并可结合盐言/番茄短篇榜或自由脑洞启动。',
    icon: <TeamOutlined />,
    blueprintKey: 'genre',
  },
  {
    key: 'title',
    label: '标题与导语',
    hint: '打造短篇核心吸睛标题（≤25 字）与 100~300 字强冲突开篇导语（决定点击与完读）。',
    icon: <FontSizeOutlined />,
    blueprintKey: 'title',
  },
  {
    key: 'characters',
    label: '核心人设与冲突',
    hint: '精简聚焦 2~4 个核心人物的利益/情感对立、隐藏秘密与信息差。',
    icon: <UserOutlined />,
    blueprintKey: 'character_direction',
  },
  {
    key: 'outline',
    label: '节拍与反转大纲',
    hint: '按纯数字分节（1/2/3…）与多反转节拍规划短篇骨架，确保每 2~3 节有反转与情绪收束。',
    icon: <DeploymentUnitOutlined />,
    blueprintKey: 'plot_direction',
  },
  {
    key: 'complete',
    label: '完整短篇成稿',
    hint: '直接在孵化工作区内生成、阅读、修改与导出完整短篇成稿，无需转入长篇正式作品。',
    icon: <CheckCircleOutlined />,
  },
];

/** 根据项目篇幅定位返回对应的阶段注册表（短篇=精简5步；长篇/历史项目=原7步） */
export function stagesForProject(
  project?: { blueprint?: { story_length?: string } } | null,
): StageMeta[] {
  return project?.blueprint?.story_length === 'short' ? SHORT_STORY_STAGES : INCUBATION_STAGES;
}

export const SHORT_STORY_STAGE_MAP: Partial<Record<IncubationStageKey, StageMeta>> = SHORT_STORY_STAGES.reduce(
  (acc, meta) => {
    acc[meta.key] = meta;
    return acc;
  },
  {} as Partial<Record<IncubationStageKey, StageMeta>>
);

/** 按项目篇幅取当前阶段元信息（短篇优先走 SHORT_STORY_STAGE_MAP，彻底消除标题区长短篇自相矛盾） */
export function stageMetaForProject(
  stage: IncubationStageKey,
  project?: { blueprint?: { story_length?: string } } | null,
): StageMeta {
  const normalized: IncubationStageKey =
    stage === 'category' ? 'source' : stage === 'intro' ? 'title' : stage;
  if (project?.blueprint?.story_length === 'short') {
    const shortMeta = SHORT_STORY_STAGE_MAP[normalized];
    if (shortMeta) return shortMeta;
  }
  return INCUBATION_STAGE_MAP[normalized] || INCUBATION_STAGES[0];
}

export const INCUBATION_STAGE_MAP: Record<IncubationStageKey, StageMeta> = INCUBATION_STAGES.reduce(
  (acc, meta) => {
    acc[meta.key] = meta;
    return acc;
  },
  {} as Record<IncubationStageKey, StageMeta>
);

/** 已合并/退役阶段 key 的显示名兜底（数据层 key 仍存在，但不再是导航阶段） */
export const LEGACY_STAGE_LABELS: Partial<Record<IncubationStageKey, string>> = {
  category: '创作来源',
  intro: '书名与简介',
};

/** 统一阶段显示名：注册表 → 退役兜底 → 原 key（任何渲染处都应走这里，避免裸读 map 崩溃） */
export function stageLabel(key: IncubationStageKey): string {
  return INCUBATION_STAGE_MAP[key]?.label ?? LEGACY_STAGE_LABELS[key] ?? key;
}

/** 阶段紧前/紧后索引工具（上一步 / 下一步） */
export const STAGE_ORDER: IncubationStageKey[] = INCUBATION_STAGES.map((s) => s.key);

export function prevStageKey(
  stage: IncubationStageKey,
  project?: { blueprint?: { story_length?: string } } | null,
): IncubationStageKey | null {
  const order = stagesForProject(project).map((s) => s.key);
  const i = order.indexOf(stage);
  return i > 0 ? order[i - 1] : null;
}

export function nextStageKey(
  stage: IncubationStageKey,
  project?: { blueprint?: { story_length?: string } } | null,
): IncubationStageKey | null {
  const order = stagesForProject(project).map((s) => s.key);
  const i = order.indexOf(stage);
  return i >= 0 && i < order.length - 1 ? order[i + 1] : null;
}

/** 阶段展示态（含未启动阶段） */
export function stageState(
  progress: Partial<Record<IncubationStageKey, StageProgressState>> | undefined,
  stage: IncubationStageKey
): StageProgressState {
  return progress?.[stage] ?? 'not_started';
}

/** 旧版本阶段 key → 新阶段 key 迁移映射（确认版基线前的项目数据） */
export const LEGACY_STAGE_MIGRATION: Record<string, IncubationStageKey> = {
  positioning: 'category', // 作品定位 → 分类与标签
  selling_point: 'title', // 核心卖点 → 书名（卖点并入书名诊断）
  story_core: 'intro', // 故事核心 → 作品简介
  direction: 'world', // 创作方向 → 世界观
  ai_check: 'complete', // AI检查（已取消独立阶段）→ 孵化完成
};
