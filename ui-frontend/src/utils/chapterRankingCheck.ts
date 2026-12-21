/**
 * 章节上榜维度体检（本地启发式，0 消耗）
 *
 * 依据《梨白网文认知合同》v2.5：4.4 开篇/页末钩、4.5 爽点四拍与钩子成链、
 * 4.9 开篇硬指标（前300字危机/1000字内爽点或强期待）、4.14 八股+悬念线、
 * 4.15 新人开篇清单与失忆禁区。只数显性信号（危机/异常/兑现/围观/章末未决），
 * 不判断语义质量：信号齐全不等于写得好，信号缺失则大概率留不住人。
 *
 * 分数校准与后端 prose-check（incubate_prose_quality）同一口径：
 * 总分封顶 92（本地启发式未经榜单/读者数据校准，不配满分）、
 * 有未检项封顶 84、黄牌封顶 74、红牌封顶 55。
 * 无数据/样本不足一律「未评分」，绝不默认给分；平庸流水账不得高分。
 */

export type RankingDimensionStatus =
  | 'pass' | 'warning' | 'fail' | 'unscored' | 'not_applicable';

export interface RankingCheckItem {
  label: string;
  ok: boolean | null; // null = 本项无数据未检
  detail: string;
}

export interface RankingDimension {
  key: 'opening_hook' | 'payoff' | 'ending_hook' | 'golden_three';
  name: string;
  status: RankingDimensionStatus;
  /** 未评分/不适用时为 null，不造假分 */
  score: number | null;
  headline: string;
  evidence: string[];
  fix: string;
  checks: RankingCheckItem[];
}

export interface ChapterRankingReport {
  effectiveChars: number;
  /** 上榜参考分（封顶校准后）；无任何可评分维度时 null */
  score: number | null;
  scoreCap: number | null;
  capReasons: string[];
  scoreBasis: string;
  dimensions: RankingDimension[];
}

export const RANKING_SCORE_BASIS =
  '本地信号启发式：数危机/异常悬念/兑现/围观/章末未决等显性信号（合同 4.4/4.5/4.9/4.14/4.15），' +
  '未经榜单或读者数据校准，不是上榜/留存预测；封顶 92，有未检项封顶 84，黄牌封顶 74，红牌封顶 55';

const SCORE_CEILING = 92;
const CAP_SKIPPED = 84;
const CAP_WARNING = 74;
const CAP_FAIL = 55;
/** 单维可评分的最小有效字数：再短密度与位置信号都是噪声 */
export const RANKING_MIN_CHARS = 300;

// ---- 信号词表（显性信号，不做语义判断） ----
const CRISIS_RE = /退婚|赶出|逐出|滚出|悬赏|追杀|刺客|杀意|刀锋|剑气|吐血|重伤|倒计时|只剩|三天后|威胁|逼迫|跪下|嘲讽|哄笑|废物|废柴|失踪|中毒|陷害|抢夺|夺走|欠债|催债|查封|开除|辞退|离婚|背叛|绑架|勒索|生死|死期|别回来|不见了|危机|破窗|袭击|围攻|绝境|无解/g;
const ANOMALY_RE = /为什么|怎么会|究竟|难道|不可能|竟是|居然|面板|词条|系统绑定|觉醒|异象|渗血|秘密|真相|金手指|残卷|玉佩|传音|遗言|身世|身份牌|命.*剩余|剩余.*天/g;
const CHEAT_RE = /面板|词条|系统|觉醒|金手指|拆解|合成|残卷|玉佩|天赋|血脉|传承|异能|超能力/g;
const EXPOSITION_RE = /这个世界|众所周知|境界由低到高|修炼等级分为|自古以来|相传|大陆分为|风俗习惯|修炼方法|不得不提|简单来说|历史悠久/g;
const AMNESIA_RE = /失忆|我是谁|这是哪里|想不起来|记忆全无|脑海一片空白/g;
const DAILY_RE = /起床|洗漱|早饭|买菜|浇花|散步|睡着|一夜无梦|天气真不错|心情舒畅|晚霞|包子|面条/g;
const PAYOFF_RE = /倒飞|碎裂|跪下|认输|撕成|撕碎|当众|戛然而止|全场死寂|惊呼|哗然|脸色惨白|脸色铁青|没敢|不敢再|突破|获得|入体|合成|救下|反击|揭穿|真相大白|到账|核心弟子|彻查|打脸|反杀|碾压|翻身|扬眉吐气|刮目相看|眼神全变|态度.*转变|跪着接/g;
const ONLOOKER_RE = /围观|众人|全场|满院|失声|惊呼|哗然|死寂|哄笑|眼神|议论|窃窃私语/g;
const PRESSURE_RE = /嘲讽|废物|废柴|退婚|威胁|悬赏|逼|跪|哄笑|看不起|冷笑|轻视|羞辱/g;
const EXPECTATION_RE = /三天后|倒计时|只剩|必须|查清|大比|禁地|等着|约定|期限|明天|今晚|下一|目标|发誓/g;
const ENDING_HOOK_RE = /怎么会|究竟|竟是|门外|传来|倒计时|只剩|别来|死去的|推开.*门|忽然|就在这时|下一刻|秘密|真相|失踪|悬赏|叩门|脚步声|黑影|杀意|难道|不可能|为什么|？|\?|……/g;
const CLOSED_ENDING_RE = /睡着了|一夜无梦|一切恢复平静|明天也是|什么烦恼都没有|安安稳稳|圆满结束|就这样结束了|心情舒畅/g;
const VAGUE_RE = /很厉害|太厉害|很强|最强|强大|惊讶|震惊|佩服|不敢相信|所有人|大家都很/g;
const ADVANCE_RE = /地图|线索|失踪|真相|身份|禁地|倒计时|新.*消息|传音|玉佩|悬赏令|幕后/g;
const STATUS_CHANGE_RE = /核心弟子|认输|撕成|跪|宗主|亲自|升职|到账|翻身|扬眉|刮目|彻查|表态/g;

function stripHtml(text: string): string {
  return String(text || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/p>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&');
}

export function effectiveLength(text: string): number {
  return (stripHtml(text).match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length;
}

/** 按有效字数截取前 n 字（信号定位用原文位置近似即可，这里用字符切片） */
function head(text: string, n: number): string {
  return text.slice(0, n);
}
function tail(text: string, n: number): string {
  return text.slice(Math.max(0, text.length - n));
}
function count(re: RegExp, text: string): number {
  return (text.match(re) || []).length;
}
function positions(re: RegExp, text: string): number[] {
  const out: number[] = [];
  const r = new RegExp(re.source, 'g');
  let m: RegExpExecArray | null;
  while ((m = r.exec(text)) !== null) {
    out.push(m.index);
    if (m.index === r.lastIndex) r.lastIndex += 1;
  }
  return out;
}
function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}
function statusOf(score: number): RankingDimensionStatus {
  return score >= 70 ? 'pass' : score >= 45 ? 'warning' : 'fail';
}
function unscored(
  key: RankingDimension['key'], name: string, headline: string, fix: string,
): RankingDimension {
  return { key, name, status: 'unscored', score: null, headline, evidence: [], fix, checks: [] };
}

/** 开篇钩子：前300字危机/异常（4.9）、1000字内兑现或强期待、设定倾倒与失忆禁区（4.15）、八股四步+悬念源（4.14，仅第1章） */
function openingHook(text: string, eff: number, chapterNo: number): RankingDimension {
  if (eff < RANKING_MIN_CHARS) {
    return unscored('opening_hook', '开篇钩子',
      `本章有效字 ${eff}，不足 ${RANKING_MIN_CHARS} 字——未评分（未评分不等于通过）`,
      '先把本章写到 300 字以上再看开篇信号。');
  }
  const h300 = head(text, 300);
  const h1000 = head(text, 1000);
  const crisis300 = count(CRISIS_RE, h300);
  const anomaly300 = count(ANOMALY_RE, h300);
  const dialogue300 = count(/[“「『]/g, h300);
  const exposition = count(EXPOSITION_RE, h1000);
  const amnesia = chapterNo === 1 ? count(AMNESIA_RE, h1000) : 0;
  const daily300 = count(DAILY_RE, h300);
  const payoff1000 = count(PAYOFF_RE, h1000);
  const expect1000 = count(EXPECTATION_RE, h1000);
  const cheat1000 = count(CHEAT_RE, h1000);

  let score = 0;
  score += clamp(crisis300 * 14, 0, 34);          // 前300字贴身危机
  score += clamp(anomaly300 * 9, 0, 24);          // 异常信息/悬念源
  score += clamp(dialogue300 * 4, 0, 10);         // 有人说话=事件在发生
  score += clamp((payoff1000 + expect1000) * 6, 0, 20); // 1000字内爽点或带期限期待
  score += clamp(cheat1000 * 6, 0, 12);           // 金手指/底牌露头
  score -= clamp(exposition * 12, 0, 36);         // 设定倾倒
  score -= clamp(amnesia * 20, 0, 30);            // 新人失忆开局禁区
  if (crisis300 === 0 && anomaly300 === 0) score -= clamp(daily300 * 6, 0, 24); // 纯日常慢热
  score = clamp(Math.round(score), 0, 95);

  const checks: RankingCheckItem[] = [
    { label: '前300字有贴身危机/冲突', ok: crisis300 > 0, detail: `危机信号 ${crisis300} 处（合同 4.9）` },
    { label: '前300字有异常信息/悬念', ok: anomaly300 > 0, detail: `异常信号 ${anomaly300} 处（合同 4.14 首秀悬念源）` },
    { label: '1000字内有爽点或带期限期待', ok: payoff1000 + expect1000 > 0, detail: `兑现 ${payoff1000} / 期待 ${expect1000} 处（合同 4.9）` },
    { label: '无设定倾倒', ok: exposition === 0, detail: exposition ? `设定说明信号 ${exposition} 处` : '未检出说明书式倾倒' },
  ];
  if (chapterNo === 1) {
    const steps = [
      { label: '八股①觉醒/获得能力', ok: cheat1000 > 0 },
      { label: '八股②研究能力规则', ok: /规则|代价|限制|每次|上限|冷却/.test(h1000) },
      { label: '八股③具体困境', ok: crisis300 > 0 },
      { label: '八股④用金手指破局', ok: payoff1000 > 0 && cheat1000 > 0 },
    ];
    for (const s of steps) checks.push({ ...s, detail: s.ok ? '有信号' : '未检出信号（合同 4.14）' });
    if (steps.every((s) => s.ok) && anomaly300 === 0) {
      checks.push({ label: '纯八股警告', ok: false, detail: '四步齐但金手指首秀无异常悬念源，同质化赛道按 P1 加悬念线（合同 4.14）' });
    }
    if (amnesia > 0) {
      checks.push({ label: '失忆开局禁区', ok: false, detail: '新人失忆开局判 P1：事件被身份谜题堵住，改处境已摸清+无解危机+金手指登场（合同 4.15）' });
    }
  }
  const status = statusOf(score);
  return {
    key: 'opening_hook', name: chapterNo === 1 ? '开篇钩子' : '章首钩子', status, score,
    headline: `前300字危机 ${crisis300} / 异常 ${anomaly300}，1000字内兑现+期待 ${payoff1000 + expect1000}` +
      (exposition ? `，设定倾倒 ${exposition} 处` : '') + (amnesia ? '，命中失忆开局禁区' : ''),
    evidence: checks.filter((c) => c.ok).map((c) => c.label),
    fix: status === 'pass' ? '' :
      '把危机或异常信息前置到前300字（贴身危机/身份错位/倒计时），1000字内给第一个爽点或带期限的承诺；设定说明改成冲突中顺带带出。',
    checks,
  };
}

/** 爽点/期待兑现：兑现密度、最大间隔、四拍（压抑→释放→围观→新期待）、只吊不给 */
function payoff(text: string, eff: number): RankingDimension {
  if (eff < RANKING_MIN_CHARS) {
    return unscored('payoff', '爽点兑现',
      `本章有效字 ${eff}，不足 ${RANKING_MIN_CHARS} 字——未评分（未评分不等于通过）`,
      '先把本章写到 300 字以上再看爽点密度。');
  }
  const pos = positions(PAYOFF_RE, text);
  const perKilo = (pos.length / eff) * 1000;
  // 最大无兑现间隔（含章首到首个、末个到章尾），按有效字近似
  const bounds = [0, ...pos, text.length];
  let maxGap = 0;
  for (let i = 1; i < bounds.length; i += 1) maxGap = Math.max(maxGap, bounds[i] - bounds[i - 1]);
  const pressure = count(PRESSURE_RE, text);
  const onlooker = count(ONLOOKER_RE, text);
  const expectation = count(EXPECTATION_RE, text);
  const vague = count(VAGUE_RE, text);
  const suspenseOnly = count(ANOMALY_RE, text);

  let score = 0;
  score += perKilo >= 8 ? 38 : perKilo >= 5 ? 30 : perKilo >= 3 ? 22 : perKilo >= 1.5 ? 13 : perKilo > 0 ? 6 : 0;
  score += pos.length === 0 ? 0 : maxGap <= 700 ? 18 : maxGap <= 1200 ? 12 : maxGap <= 2000 ? 6 : 0;
  // 四拍：压抑蓄势→反转释放→围观确认→新期待（合同 4.5）
  const beats = [
    { label: '压抑蓄势', ok: pressure > 0 },
    { label: '反转释放（兑现）', ok: pos.length > 0 },
    { label: '围观确认', ok: onlooker > 0 },
    { label: '新期待', ok: expectation > 0 },
  ];
  score += beats.filter((b) => b.ok).length * 9;
  score -= clamp(vague * 4, 0, 16); // 空泛评价代替兑现画面
  if (pos.length === 0 && suspenseOnly >= 3) score -= 10; // 只吊不给
  score = clamp(Math.round(score), 0, 95);

  const status = statusOf(score);
  return {
    key: 'payoff', name: '爽点兑现', status, score,
    headline: `兑现信号 ${pos.length} 处（${perKilo.toFixed(1)}/千字），最大无兑现间隔约 ${maxGap} 字，四拍齐 ${beats.filter((b) => b.ok).length}/4` +
      (pos.length === 0 && suspenseOnly >= 3 ? '，疑似只吊不给' : ''),
    evidence: beats.filter((b) => b.ok).map((b) => b.label),
    fix: status === 'pass' ? '' :
      '每章至少一次落在主角身上的兑现（打脸/获得/地位变化），配围观反应分层，兑现后立刻埋新期待；间隔过长处插入小兑现或危机升级。',
    checks: beats.map((b) => ({ label: `四拍·${b.label}`, ok: b.ok, detail: b.ok ? '有信号' : '未检出信号（合同 4.5）' })),
  };
}

/** 章末悬念：末尾未决信号 vs 平静闭环收尾（合同 4.4 页末钩/逐章章末留钩、4.5 钩子成链） */
function endingHook(text: string, eff: number): RankingDimension {
  if (eff < RANKING_MIN_CHARS) {
    return unscored('ending_hook', '章末悬念',
      `本章有效字 ${eff}，不足 ${RANKING_MIN_CHARS} 字——未评分（未评分不等于通过）`,
      '先把本章写到 300 字以上再看章末断点。');
  }
  const t = tail(text, 300);
  const hook = count(ENDING_HOOK_RE, t);
  const crisis = count(CRISIS_RE, t);
  const closed = count(CLOSED_ENDING_RE, t);
  // 追问收尾只看最后 80 字：章中对话里的问号不是断章钩
  const question = /[？?]/.test(tail(text, 80));
  let score = 0;
  score += clamp(hook * 13, 0, 52);
  score += clamp(crisis * 10, 0, 28);
  score += question ? 12 : 0;
  score -= clamp(closed * 22, 0, 44);
  score = clamp(Math.round(score), 0, 95);
  const status = statusOf(score);
  return {
    key: 'ending_hook', name: '章末悬念', status, score,
    headline: `章末300字未决信号 ${hook} / 危机 ${crisis}` + (closed ? `，平静闭环收尾 ${closed} 处` : '') + (question ? '，以追问收尾' : ''),
    evidence: [
      ...(hook > 0 ? ['章末有未决信号'] : []),
      ...(question ? ['追问收尾'] : []),
      ...(closed > 0 ? ['闭环收尾（扣分）'] : []),
    ],
    fix: status === 'pass' ? '' :
      '断章卡在选择/揭晓/危机爆发前一刻：章末抛新威胁、倒计时或身份追问，揭秘旧钩同时埋新钩，不要以睡觉/平静日常闭环收尾。',
    checks: [
      { label: '章末有未决悬念', ok: hook > 0, detail: `未决信号 ${hook} 处（合同 4.4/4.5）` },
      { label: '非平静闭环收尾', ok: closed === 0, detail: closed ? `闭环收尾信号 ${closed} 处` : '未检出闭环收尾' },
    ],
  };
}

/** 黄金三章：需要前三章正文齐全才评分；缺章/样本不足明示未评分，不拿单章冒充三章诊断 */
function goldenThree(
  openingChapters: string[] | undefined,
  chapterNo: number,
  chapterCount: number | undefined,
): RankingDimension {
  if (chapterNo > 3 && (!openingChapters || openingChapters.length < 3)) {
    // 非前三章且没传前三章正文：不适用，不拖累本章总分，但明示
    return {
      key: 'golden_three', name: '黄金三章', status: 'not_applicable', score: null,
      headline: '当前非前三章，本维不适用（未评分）——切回第1–3章或拉取前三章正文后可检',
      evidence: [], fix: '', checks: [],
    };
  }
  const texts = (openingChapters || []).map(stripHtml);
  if (texts.length < 3) {
    const have = chapterCount !== undefined ? `全书现有 ${chapterCount} 章` : '前三章正文未齐';
    return unscored('golden_three', '黄金三章',
      `${have}，拿不到完整前三章正文——未评分（不拿单章冒充三章诊断）`,
      '写满前三章后自动评分；每章角色：第1章危机+悬念源、第2章推进+小兑现、第3章小高潮+强断章。');
  }
  const effs = texts.slice(0, 3).map(effectiveLength);
  const shortIdx = effs.findIndex((e) => e < RANKING_MIN_CHARS);
  if (shortIdx >= 0) {
    return unscored('golden_three', '黄金三章',
      `第${shortIdx + 1}章有效字 ${effs[shortIdx]}，不足 ${RANKING_MIN_CHARS} 字——未评分`,
      '前三章每章写到 300 字以上再诊断。');
  }
  const [c1, c2, c3] = texts;
  const roleChecks: RankingCheckItem[] = [
    { label: '第1章前300字危机', ok: count(CRISIS_RE, head(c1, 300)) > 0, detail: '合同 4.9/4.15' },
    { label: '第1章金手指/悬念源露头', ok: count(CHEAT_RE, head(c1, 1000)) + count(ANOMALY_RE, head(c1, 1000)) > 0, detail: '合同 4.14 首秀悬念源' },
    { label: '第2章悬念推进（新线索/倒计时）', ok: count(ADVANCE_RE, c2) > 0, detail: '合同 4.14 逐章推进一小步' },
    { label: '第2章有小兑现', ok: count(PAYOFF_RE, c2) > 0, detail: '推进同时兑现小爽点，只吊不给判 P1' },
    { label: '第3章小高潮/地位变化', ok: count(PAYOFF_RE, c3) >= 2 || count(STATUS_CHANGE_RE, c3) > 0, detail: '首个大高潮闭环（合同 4.7）' },
    { label: '三章章末均留钩', ok: [c1, c2, c3].every((c) => count(ENDING_HOOK_RE, tail(c, 300)) > 0), detail: '逐章章末留钩（合同 4.4）' },
  ];
  const perChapter = [c1, c2, c3].map((c, i) => {
    const o = openingHook(c, effs[i], i + 1).score ?? 0;
    const p = payoff(c, effs[i]).score ?? 0;
    const e = endingHook(c, effs[i]).score ?? 0;
    return Math.round((o + p + e) / 3);
  });
  const roleScore = Math.round((roleChecks.filter((c) => c.ok).length / roleChecks.length) * 100);
  const score = clamp(Math.round(perChapter.reduce((a, b) => a + b, 0) / 3 * 0.7 + roleScore * 0.3), 0, 95);
  const status = statusOf(score);
  return {
    key: 'golden_three', name: '黄金三章', status, score,
    headline: `三章均分 ${perChapter.join('/')}，角色清单 ${roleChecks.filter((c) => c.ok).length}/${roleChecks.length}`,
    evidence: roleChecks.filter((c) => c.ok).map((c) => c.label),
    fix: status === 'pass' ? '' :
      '按角色补：1章危机+悬念源、2章推进+小兑现、3章小高潮+强断章；缺哪项补哪项，不要三章都在铺垫。',
    checks: roleChecks,
  };
}

export interface ChapterRankingInput {
  chapterText: string;
  /** 1-based 章号；未知传 0（按非第1章处理，黄金三章需正文才评） */
  chapterNo?: number;
  /** 前三章正文（按序）；缺失则黄金三章未评分/不适用 */
  openingChapters?: string[];
  chapterCount?: number;
}

export function analyzeChapterRanking(input: ChapterRankingInput): ChapterRankingReport {
  const text = stripHtml(input.chapterText || '');
  const eff = effectiveLength(text);
  const chapterNo = input.chapterNo && input.chapterNo > 0 ? input.chapterNo : 0;
  const dimensions = [
    openingHook(text, eff, chapterNo),
    payoff(text, eff),
    endingHook(text, eff),
    goldenThree(input.openingChapters, chapterNo, input.chapterCount),
  ];
  const scored = dimensions.filter((d) => d.score !== null);
  const applicable = dimensions.filter((d) => d.status !== 'not_applicable');
  if (scored.length === 0) {
    return {
      effectiveChars: eff, score: null, scoreCap: null,
      capReasons: ['无可评分维度，未评分'], scoreBasis: RANKING_SCORE_BASIS, dimensions,
    };
  }
  // 封顶校准与 prose-check 一致：平均会被强项稀释，未检/黄牌/红牌必须压住总分
  let cap = SCORE_CEILING;
  const capReasons = [`本地启发式封顶 ${SCORE_CEILING}`];
  if (applicable.some((d) => d.status === 'unscored')) {
    cap = Math.min(cap, CAP_SKIPPED);
    capReasons.push(`有未检项封顶 ${CAP_SKIPPED}`);
  }
  if (dimensions.some((d) => d.status === 'warning')) {
    cap = Math.min(cap, CAP_WARNING);
    capReasons.push(`有黄牌封顶 ${CAP_WARNING}`);
  }
  if (dimensions.some((d) => d.status === 'fail')) {
    cap = Math.min(cap, CAP_FAIL);
    capReasons.push(`有红牌封顶 ${CAP_FAIL}`);
  }
  // 防灌词刷分：同一批句子复读堆信号，总分按红牌封顶（与 prose-check 复读维同向）
  const sentences = text.split(/[。！？!?\n]+/).map((s) => s.trim()).filter((s) => s.length >= 4);
  const dupRatio = sentences.length > 3 ? 1 - new Set(sentences).size / sentences.length : 0;
  if (dupRatio >= 0.3) {
    cap = Math.min(cap, CAP_FAIL);
    capReasons.push(`复读句占比 ${Math.round(dupRatio * 100)}%，疑似灌词堆信号封顶 ${CAP_FAIL}`);
  }
  const mean = Math.round(scored.reduce((a, d) => a + (d.score || 0), 0) / scored.length);
  return {
    effectiveChars: eff,
    score: Math.min(mean, cap),
    scoreCap: cap,
    capReasons,
    scoreBasis: RANKING_SCORE_BASIS,
    dimensions,
  };
}
