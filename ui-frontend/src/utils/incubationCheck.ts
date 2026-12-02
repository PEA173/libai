/**
 * 孵化完成质量门检查（完成判定规则 v1.0 —— 正式契约）
 *
 * 三层判定门：
 * ① 核心完整性检查（本文件实现，纯机械判定）
 * ② P0 致命问题检查（仅实现信息类 P0：书名>15 / 简介>500 / 确定性数据冲突；
 *    世界观类/人物类/剧情类 P0 需语义判断，属 AI 能力，冻结等待实施）
 * ③ 核心质量状态检查（模块间互相支撑，属跨模块一致性检查，AI 能力，冻结）
 *
 * 判定原则（规则 10/15/17 节）：
 * - 完整 ≠ 填满：扩展层留白、配角不完整、流派标签为空均为合法留白，不阻断；
 * - 不允许存在核心创作资产缺失或核心逻辑冲突；
 * - 完成 = 核心信息完整 + 无 P0 + 核心模块一致性通过 + 硬性约束通过。
 */
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { countTitleChars } from '@/utils/textCount';

/** 单条检查问题（可定位到模块） */
export interface CompletenessIssue {
  stage: IncubationStageKey;
  module: string;
  message: string;
  hint: string;
}

export interface IncubationCheckReport {
  /** 是否可通过（无阻断问题） */
  passed: boolean;
  /** 阻断问题（核心缺失 / 信息类 P0 / 硬限制违规） */
  blocking: CompletenessIssue[];
  /** 建议（不阻断，仅提示优化） */
  suggestions: CompletenessIssue[];
  /** 七大模块检查摘要（✓ / ✕） */
  summary: Array<{ module: string; ok: boolean }>;
}

const MODULE_ORDER: Array<{ stage: IncubationStageKey; module: string }> = [
  { stage: 'category', module: '分类与标签' },
  { stage: 'title', module: '书名与简介' },
  { stage: 'world', module: '世界观' },
  { stage: 'gold_finger', module: '金手指' },
  { stage: 'characters', module: '核心人设' },
  { stage: 'outline', module: '主线大纲' },
];

/** 「以暂无/无等占位绕过」检测（铁则不允许以占位绕过） */
const PLACEHOLDER_RE = /^(暂无|无|没有|未定|待定|不适用|无传统金手指|暂不采用|无)$/;

function nonEmpty(v: unknown): boolean {
  return typeof v === 'string' && v.trim().length > 0 && !PLACEHOLDER_RE.test(v.trim());
}

/** 铁则条数近似计数（按换行 / 中文分号切分；「3–5 条」为建议强度，不硬阻断） */
function countRules(text: string): number {
  return text
    .split(/\n|；|;/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0).length;
}

function fieldsOf(project: IncubationProject, stage: IncubationStageKey): Record<string, string> {
  return project.stage_contents[stage]?.fields ?? {};
}

/**
 * 运行完成质量门检查（第一门核心完整性 + 信息类 P0）。
 * 世界观类/人物类/剧情类 P0 与第三门模块一致性属 AI 能力，不在本函数范围。
 */
export function checkIncubationCompleteness(project: IncubationProject): IncubationCheckReport {
  const blocking: CompletenessIssue[] = [];
  const suggestions: CompletenessIssue[] = [];
  const okMap = new Map<string, boolean>();

  const issue = (
    stage: IncubationStageKey,
    module: string,
    message: string,
    hint: string
  ): CompletenessIssue => ({ stage, module, message, hint });

  // ── 3.1 分类与标签：频道 + 分类必须（在左侧「孵化定位」中修改）；流派/标签可空（合法留白） ──
  const bp = project.blueprint;
  if (!bp.channel || !bp.category) {
    blocking.push(
      issue(
        'category',
        '分类与标签',
        bp.channel ? '未选择分类' : '未选择频道',
        '在顶部「分类与标签」卡片中选择频道与分类；核心流派与关键标签可以为空。'
      )
    );
    okMap.set('分类与标签', false);
  } else {
    okMap.set('分类与标签', true);
  }

  // ── 3.2 书名与简介（合并模块）：书名必须 ≤15 字、简介必须 ≤500 字 ──
  let titleIntroOk = true;
  if (!bp.title.trim()) {
    blocking.push(issue('title', '书名与简介', '书名未填写', '前往「书名与简介」拟定书名（最大 15 字，书名号不计入）。'));
    titleIntroOk = false;
  } else if (countTitleChars(bp.title) > 15) {
    // 信息类 P0：硬限制违规（输入侧已截断，历史数据兜底）
    blocking.push(
      issue('title', '书名与简介', `书名超长：${countTitleChars(bp.title)}/15 字`, '前往「书名与简介」缩短到 15 字以内。')
    );
    titleIntroOk = false;
  }
  if (!bp.intro.trim()) {
    blocking.push(issue('title', '书名与简介', '作品简介未填写', '前往「书名与简介」撰写简介（最大 500 字）。'));
    titleIntroOk = false;
  } else if (bp.intro.trim().length > 500) {
    blocking.push(
      issue('title', '书名与简介', `简介超长：${bp.intro.trim().length}/500 字`, '前往「书名与简介」压缩到 500 字以内。')
    );
    titleIntroOk = false;
  }
  okMap.set('书名与简介', titleIntroOk);

  // ── 3.4 世界观：核心层必须完成（认知核心/差异变量/铁则/核心层） ──
  const wv = fieldsOf(project, 'world');
  const worldRequired: Array<[string, string, string]> = [
    ['cognition', '世界认知核心', '世界认知核心未填写'],
    ['core_variable', '核心差异变量', '核心差异变量未填写（或明确确认「暂不采用独特差异变量」）'],
    ['iron_rules', '世界观铁则', '世界观铁则未填写（3–5 条，不能以「暂无」绕过）'],
    ['three_layers', '三层世界设定（核心层）', '三层世界设定未填写'],
  ];
  const worldMissing = worldRequired.filter(([key]) => !nonEmpty(wv[key] ?? ''));
  if (worldMissing.length > 0) {
    blocking.push(
      issue(
        'world',
        '世界观',
        `世界观核心层未完成：${worldMissing.map(([, label]) => label).join('、')}`,
        '前往「世界观」完成核心层四项：世界认知核心 / 核心差异变量 / 世界观铁则 / 三层世界设定。扩展层与留白层允许不完整。'
      )
    );
    okMap.set('世界观', false);
  } else {
    const ruleCount = countRules(wv.iron_rules ?? '');
    if (ruleCount < 3) {
      suggestions.push(
        issue(
          'world',
          '世界观',
          `铁则仅 ${ruleCount} 条，建议 3–5 条`,
          '铁则是后续世界逻辑检查的基础，建议补充至 3–5 条核心铁则。'
        )
      );
    }
    okMap.set('世界观', true);
  }

  // ── 3.5 金手指：构型/机制/内核/主角绑定至少两项确定；无传统金手指也须说明优势来源 ──
  const gf = fieldsOf(project, 'gold_finger');
  const gfKeys = ['external_form', 'mechanism', 'inner_core', 'protagonist_fit'] as const;
  const gfFilled = gfKeys.filter((k) => nonEmpty(gf[k] ?? ''));
  if (gfFilled.length < 2) {
    blocking.push(
      issue(
        'gold_finger',
        '金手指',
        '金手指核心未确定',
        '前往「金手指」确定 外在构型 / 核心机制 / 内在内核 / 主角绑定 中至少两项；非传统金手指型作品也须说明主角的核心不对称优势来源。'
      )
    );
    okMap.set('金手指', false);
  } else {
    okMap.set('金手指', true);
  }

  // ── 3.6 核心人设：身份起点/核心性格/核心目标/成长方向（protagonist + growth_path） ──
  const ch = fieldsOf(project, 'characters');
  const chMissing: string[] = [];
  if (!nonEmpty(ch.protagonist ?? '')) chMissing.push('主角人设（身份/起点/价值观/核心性格/核心欲望）');
  if (!nonEmpty(ch.growth_path ?? '')) chMissing.push('成长路线');
  if (chMissing.length > 0) {
    blocking.push(
      issue('characters', '核心人设', `核心人设未完成：${chMissing.join('、')}`, '前往「核心人设」完成主角人设与成长路线。')
    );
    okMap.set('核心人设', false);
  } else {
    okMap.set('核心人设', true);
  }

  // ── 3.7 主线大纲：起点/冲突/目标/发展方向/结局方向 ──
  const ol = fieldsOf(project, 'outline');
  const outlineRequired: Array<[string, string]> = [
    ['starting_point', '故事起点'],
    ['core_conflict', '核心冲突'],
    ['main_goal', '主线目标'],
    ['development_stages', '主要发展方向（故事阶段）'],
    ['final_direction', '结局方向'],
  ];
  const outlineMissing = outlineRequired.filter(([key]) => !nonEmpty(ol[key] ?? ''));
  if (outlineMissing.length > 0) {
    blocking.push(
      issue(
        'outline',
        '主线大纲',
        `主线大纲未完成：${outlineMissing.map(([, label]) => label).join('、')}`,
        '前往「主线大纲」完成故事起点 / 核心冲突 / 主线目标 / 主要发展方向 / 结局方向；卷、章与具体事件可在正式创作阶段展开。'
      )
    );
    okMap.set('主线大纲', false);
  } else {
    okMap.set('主线大纲', true);
  }

  const summary = MODULE_ORDER.map(({ module }) => ({ module, ok: okMap.get(module) ?? true }));
  return {
    passed: blocking.length === 0,
    blocking,
    suggestions,
    summary,
  };
}
