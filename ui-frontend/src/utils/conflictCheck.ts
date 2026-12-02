/**
 * conflictCheck - 世界观铁则冲突检测接口（Phase 5，接口化设计）
 *
 * 契约状态（规则 167/168）：《世界观铁则冲突判定规则 v1.0》（L0-L3、规则卡、
 * 例外四要素、「L3/P0 必须为 0」）为冻结契约，无实施授权。本文件只提供：
 * - 接口签名：checkIronRuleConflicts（后续授权后在此实现 L0-L3 判定）；
 * - 机械可判部分：铁则缺失/过少（与完成质量门的占位检测同一标准）；
 * - 铁则关联接口：ironRuleLinkages —— 铁则需要过检的关联模块（联动重检表派生）。
 * 语义冲突（L1-L3：铁则 vs 金手指/人设/大纲/新设定）一律返回 pending，
 * 由 AI 判定，禁止在本文件中硬编码判定规则。
 */
import { LINKAGE_CHECK_MAP } from '@/constants/incubationRelations';
import { stageLabel } from '@/constants/incubationStages';
import type { IncubationStageKey } from '@/types/incubation';

export type IronRuleConflictLevel = 'L0' | 'L1' | 'L2' | 'L3';

export interface IronRuleConflictItem {
  level: IronRuleConflictLevel;
  /** 相关铁则 */
  rule: string;
  /** 冲突描述（机械检测为缺失/过少；语义检测为待 AI 判定） */
  message: string;
  /** L1-L3 语义判定：pending = 需 AI 判定（规则冻结，接口保留） */
  status: 'violated' | 'missing' | 'pending';
}

/** 铁则文本切分（按行/分号，与完成质量门同标准） */
export function splitIronRules(ironRules: string): string[] {
  return ironRules
    .split(/\n|；|;/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/**
 * 铁则冲突检测接口（基础实现 = 仅机械可判部分）：
 * - L0：铁则缺失 / 少于 3 条（机械，立即判定）；
 * - L1-L3：铁则 vs 金手指/人设/大纲/简介 的语义冲突 → pending（AI 能力冻结）。
 */
export function checkIronRuleConflicts(options: {
  ironRules: string;
  modules?: Partial<Record<IncubationStageKey, string>>;
}): IronRuleConflictItem[] {
  const rules = splitIronRules(options.ironRules);
  const items: IronRuleConflictItem[] = [];
  if (rules.length === 0) {
    items.push({
      level: 'L0',
      rule: '—',
      message: '世界观铁则未填写：所有新设定、新能力、新剧情都无法执行「是否违反铁则」检查',
      status: 'missing',
    });
  } else if (rules.length < 3) {
    items.push({
      level: 'L0',
      rule: rules.join('、'),
      message: `铁则仅 ${rules.length} 条（建议至少 3 条），覆盖不足时冲突检查存在盲区`,
      status: 'missing',
    });
  }
  // L1-L3 语义冲突判定规则冻结（等授权），此处仅登记待检模块
  for (const [stage, text] of Object.entries(options.modules ?? {}) as Array<[IncubationStageKey, string]>) {
    if (!text?.trim()) continue;
    for (const rule of rules.slice(0, 3)) {
      items.push({
        level: 'L1',
        rule,
        message: `「${stageLabel(stage)}」与铁则的语义冲突需 AI 判定（判定规则 v1.0 冻结，待实施授权）`,
        status: 'pending',
      });
    }
  }
  return items;
}

/** 铁则关联接口：世界观铁则 → 需要过检的模块（由联动重检表派生，不改写模块） */
export function ironRuleLinkages(): Array<{ stage: IncubationStageKey; label: string; note: string }> {
  const map = LINKAGE_CHECK_MAP['world'];
  if (!map) return [];
  return map.affected.map((s) => ({
    stage: s,
    label: stageLabel(s),
    note: map.notes.join(' · '),
  }));
}
