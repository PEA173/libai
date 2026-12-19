/**
 * stageFlow — 「做到哪一步」的唯一真源（T-212）
 *
 * 左侧 8 步流程条与右侧蓝图胶囊条以前各自算各的：左边按 stage_progress（几乎永远
 * 只有一个 in_progress），右边按 stageHasContent 且**过滤掉了「孵化完成」**，
 * 于是同一屏上并存「8 步 / 7 个胶囊」「已完成 vs 已录入」两套口径——
 * 用户不知道该信哪个。这里把「有哪些项、什么顺序、什么状态」收成一份，
 * 两处都只许从这里读；项数由 INCUBATION_STAGES 决定，谁都不许再自己 filter。
 */
import type { ReactNode } from 'react';
import { stagesForProject } from '@/constants/incubationStages';
import { stageHasContent } from '@/utils/incubationContext';
import type { IncubationProject, IncubationStageKey, StageProgressState } from '@/types/incubation';

/**
 * 勾的展示态（T-220）。**这是一个字段，不是两种语义各算一遍**：
 *   confirmed    = 你手动确认完成（stage_progress === 'completed'，记录态）
 *   content_only = 已录入内容但没确认过（stageHasContent 自动推断）
 * 这两件事以前共用一个绿勾（stageFlowState 直接 return 'completed'），
 * 用户看到 7 个勾却分不清哪些是自己确认过的。state 保持旧语义不变（外部还在读），
 * 差异只体现在 checkStatus 上，界面按 checkStatus 用不同图标/颜色。
 */
export type StageCheckStatus = 'confirmed' | 'content_only' | 'in_progress' | 'not_started';

export interface StageFlowItem {
  key: IncubationStageKey;
  label: string;
  /** 阶段图标与标签同源（INCUBATION_STAGES），两处渲染都不许自己找图标 */
  icon: ReactNode;
  /** 与 stage_progress 同名字面量，避免两处各译一套 */
  state: StageProgressState;
  /** 当前所在阶段（流程条与蓝图胶囊的高亮用同一个值） */
  isCurrent: boolean;
  /** 事实：这一阶段是否已录入内容（自动推断，唯一判据 stageHasContent） */
  hasContent: boolean;
  /** 记录：用户是否手动确认过完成（stage_progress === 'completed'） */
  confirmed: boolean;
  /** 展示态：两种勾在这里分开，界面不许自己再判一次 */
  checkStatus: StageCheckStatus;
}

/**
 * 单阶段的展示态。
 * 「有内容」优先判已完成：stage_progress 只在用户手动点「标记本阶段完成」时才变
 * completed，而流程条上的绿点说的是"这步已经录入了东西"——两者不一致时
 * 以**事实**（有没有内容）为准，否则用户明明写满了 4 个阶段，流程条还全是未开始。
 */
export function stageFlowState(project: IncubationProject, stage: IncubationStageKey): StageProgressState {
  const recorded = project.stage_progress?.[stage];
  if (recorded === 'completed') return 'completed';
  if (stageHasContent(project, stage)) return 'completed';
  return recorded === 'in_progress' ? 'in_progress' : 'not_started';
}

/**
 * 单阶段的「勾」按什么判定（T-220）。**唯一判据**，两处渲染都只能读它：
 * 1) stage_progress[stage] === 'completed' → confirmed（你确认完成）
 * 2) 否则 stageHasContent(project, stage)  → content_only（已录入内容，自动）
 * 3) 否则 stage_progress[stage] === 'in_progress' → in_progress
 * 4) 否则 not_started
 * 「有没有内容」永远只是**自动推断**，不等于质量通过——质量看「质量检查」。
 */
export function stageCheckStatus(project: IncubationProject, stage: IncubationStageKey): StageCheckStatus {
  const recorded = project.stage_progress?.[stage];
  if (recorded === 'completed') return 'confirmed';
  if (stageHasContent(project, stage)) return 'content_only';
  return recorded === 'in_progress' ? 'in_progress' : 'not_started';
}

/**
 * 断言：流程条目必须与注册表逐项相等（长度 + 顺序）。
 * 这条断言存在的意义就是拦住"顺手再 filter 一下"——T-212 的「8 步 vs 7 胶囊」
 * 就是这么来的（蓝图卡把「孵化完成」过滤掉了）。过滤在这里当场失败，不等到截图。
 */
function assertFlowMatchesRegistry(items: StageFlowItem[], expectedKeys: IncubationStageKey[]): void {
  const expected = expectedKeys.join(">");
  const actual = items.map((i) => i.key).join(">");
  if (expected !== actual) {
    throw new Error("阶段流程与注册表不一致：期望 " + expected + "，实得 " + actual);
  }
}

/** 全流程条目（长篇=7步，短篇=精简5步；不私自 filter） */
export function projectStageFlow(project: IncubationProject): StageFlowItem[] {
  const stages = stagesForProject(project);
  const items = stages.map((s) => {
    const checkStatus = stageCheckStatus(project, s.key);
    return {
      key: s.key,
      label: s.label,
      icon: s.icon,
      state: stageFlowState(project, s.key),
      isCurrent: project.current_stage === s.key,
      hasContent: checkStatus === 'confirmed' || checkStatus === 'content_only',
      confirmed: checkStatus === 'confirmed',
      checkStatus,
    };
  });
  assertFlowMatchesRegistry(items, stages.map((s) => s.key));
  return items;
}

/** 进度摘要：百分比只由这份条目算，不另立口径 */
export function projectStageFlowSummary(project: IncubationProject): {
  items: StageFlowItem[];
  /** 已填内容的步数（自动判断，不等于确认/就绪） */
  completed: number;
  /** 你已确认完成的步数 */
  confirmed: number;
  total: number;
  /** 已填占比；展示时必须标「已填」，不得称已就绪/已完成 */
  percent: number;
} {
  const items = projectStageFlow(project);
  const completed = items.filter((i) => i.state === 'completed').length;
  const confirmed = items.filter((i) => i.checkStatus === 'confirmed').length;
  return {
    items,
    completed,
    confirmed,
    total: items.length,
    percent: items.length === 0 ? 0 : Math.round((completed / items.length) * 100),
  };
}

/**
 * 断言：两处流程展示必须逐项相等（数量 + 顺序 + 状态）。
 * T-220 起把「勾的种类」也比上：只要任一侧给了 checkStatus，
 * 「你确认完成」与「已录入内容」就必须在两侧都是同一种，不许一边绿勾一边灰勾。
 */
export function assertStageFlowParity(
  left: Array<{ key: string; state: string; checkStatus?: string }>,
  right: Array<{ key: string; state: string; checkStatus?: string }>,
): void {
  const fmt = (list: Array<{ key: string; state: string; checkStatus?: string }>) =>
    list.map((i) => (i.checkStatus ? `${i.key}:${i.state}/${i.checkStatus}` : `${i.key}:${i.state}`)).join('>');
  if (left.length !== right.length || fmt(left) !== fmt(right)) {
    throw new Error(`流程两处展示不一致：左侧 [${fmt(left)}] vs 右侧 [${fmt(right)}]`);
  }
}
