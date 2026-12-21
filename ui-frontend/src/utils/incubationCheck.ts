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
  /** 第 1 步五面板锚点 id（点问题直达对应面板）；非第 1 步为空 */
  anchor?: string;
}

/** 短篇导语长篇套话黑名单（10 词，命中即阻断；多词命中全部报出） */
export const SHORT_LEAD_BANNED_TERMS = ['金手指', '系统', '签到', '连载', '百万字', '日更', '世界观', '境界突破', '苟道流', '无毒不慢热'] as const;

/**
 * 强冲突的机械信号词：只证明「文本里出现了冲突/ stakes 的字面信号」，
 * 不证明冲突真的强——强弱是语义判断，机械检查没有这个能力，不假装判定。
 * 无信号时只给建议（不阻断），并明说需人工/AI 判断。
 */
// 单字「打/死/病/欠」会误触打扫/打算等日常词，只收复合信号（与后端同口径）
const LEAD_CONFLICT_SIGNALS = ['逼', '夺', '抢', '赶出', '离婚', '退婚', '背叛', '威胁', '打骂', '殴打', '打我', '骂我', '去死', '死后', '重病', '病危', '欠债', '欠钱', '曝光', '秘密', '弹幕', '净身出户', '断绝', '下跪', '报警', '证据', '录音', '遗物', '火葬场', '反杀', '清算', '滚出', '不许', '必须', '否则', '火灾', '逃命', '反咬', '算计', '陷害', '污蔑'];
const LEAD_HOOK_SIGNALS = ['没想到', '直到', '原来', '竟然', '忽然', '突然', '却', '真相', '秘密', '证据', '录音', '账本', '遗物', '弹幕', '不要', '千万别', '最后', '消失', '尸体', '遗照', '求救', '敲门', '一模一样', '反杀', '清算', '当众', '婚礼', '协议', '藏了', '等了', '那一刻', '才明白', '才知道', '上辈子', '重生', '再睁眼', '惊醒', '浓烟'];
export function leadConflictSignals(text: string): string[] {
  return LEAD_CONFLICT_SIGNALS.filter((w) => text.includes(w));
}
export function leadHookSignals(text: string): string[] {
  return LEAD_HOOK_SIGNALS.filter((w) => text.includes(w));
}
/** 流水账判定：冲突与钩子信号双零。只查字面信号，不给假分、不判强弱。 */
export function isLeadFlat(text: string): boolean {
  return Boolean(text.trim()) && leadConflictSignals(text).length === 0 && leadHookSignals(text).length === 0;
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
    hint: string,
    anchor?: string
  ): CompletenessIssue => ({ stage, module, message, hint, anchor });

  // ── 3.1 分类与标签：长篇要求频道+分类；短篇不分男女频，仅要求选定短篇题材 ──
  const bp = project.blueprint;
  const isShort = bp.story_length === 'short';
  const positioningOk = isShort ? Boolean(bp.category) : Boolean(bp.channel && bp.category);
  if (!positioningOk) {
    blocking.push(
      issue(
        'category',
        isShort ? '短篇定位与题材' : '分类与标签',
        isShort ? '未选择短篇题材' : (bp.channel ? '未选择分类' : '未选择频道'),
        isShort
          ? '在顶部「分类与标签」卡片中选择短篇题材；核心流派与关键标签可以为空。'
          : '在顶部「分类与标签」卡片中选择频道与分类；核心流派与关键标签可以为空。',
        'inc-anchor-classification'
      )
    );
    okMap.set('分类与标签', false);
  } else {
    okMap.set('分类与标签', true);
  }

  // ── 3.2 标题与导语（短篇）/ 书名与简介（长篇） ──
  const maxTitleLen = isShort ? 25 : 15;
  const maxIntroLen = isShort ? 300 : 500;
  const titleModLabel = isShort ? '标题与导语' : '书名与简介';
  const introText = (isShort ? (bp.lead || bp.intro || '') : bp.intro).trim();
  let titleIntroOk = true;
  if (!bp.title.trim()) {
    blocking.push(
      issue('title', titleModLabel, isShort ? '短篇标题未填写' : '书名未填写', `前往「${titleModLabel}」拟定标题（最大 ${maxTitleLen} 字）。`, 'inc-anchor-title')
    );
    titleIntroOk = false;
  } else if (countTitleChars(bp.title) > maxTitleLen) {
    blocking.push(
      issue('title', titleModLabel, `标题超长：${countTitleChars(bp.title)}/${maxTitleLen} 字`, `前往「${titleModLabel}」缩短到 ${maxTitleLen} 字以内。`, 'inc-anchor-title')
    );
    titleIntroOk = false;
  }
  // 导语/简介各子项独立判定、互不遮蔽：偏短时黑名单与第一人称照样查，
  // 否则作者补到 100 字才发现还有两项不过（分支互斥漏检）。
  if (!introText) {
    blocking.push(
      issue('title', titleModLabel, isShort ? '开篇导语未填写' : '作品简介未填写', `前往「${titleModLabel}」撰写${isShort ? '开篇导语（100~300 字）' : '简介（最大 500 字）'}。`, 'inc-anchor-intro')
    );
    titleIntroOk = false;
  } else {
    if (introText.length > maxIntroLen) {
      blocking.push(
        issue('title', titleModLabel, `${isShort ? '导语' : '简介'}超长：${introText.length}/${maxIntroLen} 字`, `前往「${titleModLabel}」压缩到 ${maxIntroLen} 字以内。`, 'inc-anchor-intro')
      );
      titleIntroOk = false;
    }
    if (isShort && introText.length < 100) {
      blocking.push(
        issue('title', titleModLabel, `开篇导语偏短：${introText.length}/100 字起`, '短篇开篇导语须 100~300 字，请补足第一人称现场冲突与悬念钩子。', 'inc-anchor-intro')
      );
      titleIntroOk = false;
    }
    if (isShort) {
      const hitTerms = SHORT_LEAD_BANNED_TERMS.filter((t) => introText.includes(t));
      if (hitTerms.length > 0) {
        blocking.push(
          issue('title', titleModLabel, `导语包含长篇套话「${hitTerms.join('」「')}」`, '短篇导语直接用第一人称抛出现场冲突与反转钩子，不要写长篇网文套话；把设定词换成「我」当下遭遇的具体困境与选择。', 'inc-anchor-intro')
        );
        titleIntroOk = false;
      }
      const woCount = (introText.match(/我/g) ?? []).length;
      if (woCount < 2 || !introText.slice(0, 30).includes('我')) {
        blocking.push(
          issue('title', titleModLabel, '导语须使用第一人称「我」', '「我」须出现至少 2 次，且前 30 字内出现一次；知乎盐选/番茄短篇开篇用第一人称切入代入感更强。', 'inc-anchor-intro')
        );
        titleIntroOk = false;
      }
      if (isLeadFlat(introText)) {
        // 合同 4.10：第一人称强冲突、现场困境、反转钩子前置。双零信号判疑似
        // 流水账阻断（实测平庸导语曾直接放行）；有信号不等于过关，不造假分。
        blocking.push(
          issue('title', titleModLabel, '导语未检出强冲突与反转钩子信号（疑似流水账）', '前三句直给贴身压迫/退无可退的现场困境，末句卡在证据底牌或悬念反转上。机械检查只看字面信号（逼/背叛/证据/录音/没想到等），有信号也不等于冲突够强，强弱仍需人工/AI 判断。', 'inc-anchor-intro')
        );
        titleIntroOk = false;
      } else if (leadConflictSignals(introText).length === 0 || leadHookSignals(introText).length === 0) {
        suggestions.push(
          issue('title', titleModLabel, '导语冲突/钩子信号只检出一类（强冲突无法机械判定）', '机械检查只能看字面信号，不能判定冲突强不强；请人工确认导语是否真有贴身压迫、退无可退与末句悬念，或跑 AI 诊断。', 'inc-anchor-intro')
        );
      }
    }
  }
  okMap.set(titleModLabel, titleIntroOk);

  // ── 3.4 世界观 & 3.5 金手指：仅长篇校验，短篇直接跳过 ──
  if (!isShort) {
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
  } // end if (!isShort)

  // ── 3.6 核心人设 / 核心人设与冲突 ──
  const ch = fieldsOf(project, 'characters');
  const chModLabel = isShort ? '核心人设与冲突' : '核心人设';
  const chMissing: string[] = [];
  if (!nonEmpty(ch.protagonist ?? '')) {
    chMissing.push(isShort ? '主角人设（第一人称困境与底牌）' : '主角人设（身份/起点/价值观/核心性格/核心欲望）');
  }
  if (isShort && !nonEmpty(ch.antagonist ?? '')) {
    chMissing.push('核心对手与压迫源');
  }
  if (!nonEmpty(ch.growth_path ?? '')) {
    chMissing.push(isShort ? '隐藏秘密与信息差' : '成长路线');
  }
  if (chMissing.length > 0) {
    blocking.push(
      issue(
        'characters',
        chModLabel,
        `${chModLabel}未完成：${chMissing.join('、')}`,
        isShort
          ? '前往「核心人设与冲突」补全主角人设、核心对手与隐藏信息差（2~4 人聚焦即可）。'
          : '前往「核心人设」完成主角人设与成长路线。',
      )
    );
    okMap.set('核心人设', false);
  } else {
    okMap.set('核心人设', true);
  }

  // ── 3.7 主线大纲 / 节拍与反转大纲 ──
  const ol = fieldsOf(project, 'outline');
  const olModLabel = isShort ? '节拍与反转大纲' : '主线大纲';
  const outlineRequired: Array<[string, string]> = isShort
    ? [
        ['starting_point', '开篇切入与导语承接'],
        ['core_conflict', '核心矛盾与情绪拉扯'],
        ['main_goal', '中段付费卡点与核心反转'],
        ['development_stages', '纯数字分节节拍表'],
        ['final_direction', '高潮清算与情绪闭环结局'],
      ]
    : [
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
        olModLabel,
        `${olModLabel}未完成：${outlineMissing.map(([, label]) => label).join('、')}`,
        isShort
          ? '前往「节拍与反转大纲」补全开篇承接、核心矛盾、付费卡点反转、纯数字分节节拍与情绪闭环结局。'
          : '前往「主线大纲」完成故事起点 / 核心冲突 / 主线目标 / 主要发展方向 / 结局方向；卷、章与具体事件可在正式创作阶段展开。',
      )
    );
    okMap.set('主线大纲', false);
  } else {
    okMap.set('主线大纲', true);
  }

  // ── 番茄课堂接入（合同 v2 §4.10 检查项 1/2/4）：机械层建议，不阻断 ──
  if (!isShort) {
    const sixPrep: Array<[string, boolean]> = [
      ['主线', nonEmpty(fieldsOf(project, 'outline').core_conflict ?? '')],
      ['世界观', nonEmpty(fieldsOf(project, 'world').cognition ?? '')],
      ['体系', nonEmpty(fieldsOf(project, 'world').iron_rules ?? '')],
      ['金手指', ['external_form', 'mechanism'].some((k) => nonEmpty(fieldsOf(project, 'gold_finger')[k] ?? ''))],
      ['人设', nonEmpty(fieldsOf(project, 'characters').protagonist ?? '')],
      ['卷纲', nonEmpty(fieldsOf(project, 'outline').development_stages ?? '')],
    ];
    const missingPrep = sixPrep.filter(([, ok]) => !ok).map(([n]) => n);
    if (missingPrep.length > 0 && missingPrep.length < 6) {
      suggestions.push(issue('outline', '开书六筹备', `六筹备未齐：缺${missingPrep.join('、')}`,
        '番茄课堂开书六筹备（主线/世界观/体系/金手指/人设/卷纲）缺项先补再开，避免中期崩盘。'));
    }
    if ((bp.key_tags ?? []).length === 0) {
      suggestions.push(issue('category', '分类与标签', '未选关键标签',
        '标签决定推荐人群（番茄课堂）：选与正文强相关的主/副标签，蹭热标签反噬读完。', 'inc-anchor-classification'));
    }
    if ((bp.core_genres ?? []).length >= 4) {
      suggestions.push(issue('category', '分类与标签', `核心流派选了 ${(bp.core_genres ?? []).length} 个，疑似强行混搭`,
        '选题三雷自查：题材内容脱节、无辨识度、强行混搭；流派收敛到主卖点。', 'inc-anchor-classification'));
    }
  }

  const activeModules = isShort
    ? ['分类与标签', '标题与导语', '核心人设', '主线大纲']
    : MODULE_ORDER.map(({ module }) => module);
  const summary = activeModules.map((module) => ({
    module: isShort && module === '主线大纲' ? '节拍与反转大纲' : isShort && module === '核心人设' ? '核心人设与冲突' : isShort && module === '分类与标签' ? '短篇定位与题材' : module,
    ok: okMap.get(module) ?? true,
  }));
  return {
    passed: blocking.length === 0,
    blocking,
    suggestions,
    summary,
  };
}
