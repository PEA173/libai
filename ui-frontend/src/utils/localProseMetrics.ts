/**
 * 纯本地 0 成本正文实时体检引擎
 *
 * 零网络请求、零模型调用，毫秒级完成：
 * 1. 4 维「通顺度」评估（句长突发性 / 对话占比 / 段落呼吸感 / AI 套话密度）
 *    ——只测机械通顺信号，不是质量分/上榜分；没检出毛病不等于写得好，
 *    各维封顶 78–85，总分封顶 88，普通文本应落在 50–70 区间。
 * 2. 常见平台审核红线词本地初筛
 * 3. 2 万字签约 / 15 万字首秀进度计算
 */

export interface ClicheHit {
  phrase: string;
  count: number;
}

export interface RedlineHit {
  word: string;
  count: number;
}

export interface SigningProgress {
  stageLabel: string;
  targetWords: number;
  currentWords: number;
  remainingWords: number;
  percent: number;
  completedAll: boolean;
}

export interface LocalProseMetrics {
  effectiveChars: number;
  /** 通顺度分（0–88 封顶，非质量分）；正文不足 80 字时为 null。字段名保留兼容旧消费方 */
  humanScore: number | null;
  /** 分数口径明示（界面直接展示，防把通顺度当质量分） */
  scoreLabel: string;
  /** 红线命中实际扣掉的分（0 = 未命中） */
  redlinePenalty: number;
  /** 句长突发性（0–100） */
  burstinessScore: number;
  /** 对话占比（0–100%） */
  dialoguePercent: number;
  /** 段落呼吸感（0–100） */
  paragraphRhythmScore: number;
  /** 超长段数（单段 > 180 字） */
  denseParagraphCount: number;
  /** 命中的 AI 高频套话明细 */
  clicheHits: ClicheHit[];
  clicheTotalCount: number;
  /** 命中的平台红线词初筛明细 */
  redlineHits: RedlineHit[];
  redlineTotalCount: number;
  /** 评级文案 */
  gradeLabel: '待充实' | '自然' | '偏工整' | 'AI味偏重';
}

export const AI_CLICHE_PHRASES: readonly string[] = [
  '空气仿佛凝固',
  '一丝不易察觉',
  '嘴角勾起一抹',
  '眼中闪过一丝',
  '深吸一口气',
  '不由自主地',
  '仿佛时间静止',
  '一股无形的',
  '暗自下定决心',
  '命运的齿轮',
  '如同一道闪电',
  '难以言喻的',
  '心中涌起一股',
  '空气中弥漫着',
  '眼神中透露出',
  '瞳孔猛地一缩',
  '泛起一丝涟漪',
  '波澜不惊',
  '悄然发生',
  '恍若隔世',
  '心头一震',
  '目光如炬',
  '缓缓开口',
  '微微一愣',
  '冷哼一声',
  '沉声道',
  '不禁感叹',
  '意味深长地',
];

export const LOCAL_REDLINE_WORDS: readonly string[] = [
  '自杀指南',
  '制毒方法',
  '制造炸药',
  '枪支制作',
  '法轮功',
  '全能神',
  '代孕中介',
  '器官买卖',
  '洗钱渠道',
  '裸聊敲诈',
  '网络赌博平台',
  '色情直播',
  '暴力恐怖',
  '邪教组织',
  '贩卖人口',
  '虐杀动物',
];

function countOccurrences(text: string, needle: string): number {
  if (!needle) return 0;
  let count = 0;
  let idx = 0;
  while ((idx = text.indexOf(needle, idx)) !== -1) {
    count += 1;
    idx += needle.length;
  }
  return count;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, v));
}

/**
 * 纯本地正文体检（< 5ms）
 */
export function analyzeLocalProseMetrics(rawText: string): LocalProseMetrics {
  const text = String(rawText || '');
  const effectiveChars = (text.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length;

  // 1. 套话命中统计
  const clicheHits: ClicheHit[] = [];
  let clicheTotalCount = 0;
  for (const phrase of AI_CLICHE_PHRASES) {
    const count = countOccurrences(text, phrase);
    if (count > 0) {
      clicheHits.push({ phrase, count });
      clicheTotalCount += count;
    }
  }
  clicheHits.sort((a, b) => b.count - a.count);

  // 2. 红线词初筛
  const redlineHits: RedlineHit[] = [];
  let redlineTotalCount = 0;
  for (const word of LOCAL_REDLINE_WORDS) {
    const count = countOccurrences(text, word);
    if (count > 0) {
      redlineHits.push({ word, count });
      redlineTotalCount += count;
    }
  }
  redlineHits.sort((a, b) => b.count - a.count);

  if (effectiveChars < 80) {
    return {
      effectiveChars,
      humanScore: null,
      scoreLabel: '通顺度（非质量分）',
      redlinePenalty: redlineTotalCount > 0 ? Math.min(44, 20 + (redlineTotalCount - 1) * 8) : 0,
      burstinessScore: 0,
      dialoguePercent: 0,
      paragraphRhythmScore: 0,
      denseParagraphCount: 0,
      clicheHits,
      clicheTotalCount,
      redlineHits,
      redlineTotalCount,
      gradeLabel: '待充实',
    };
  }

  // 3. 句长突发性（变异系数 CV）
  const sentences = text
    .split(/[。！？!?…\n]+/)
    .map((s) => (s.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length)
    .filter((len) => len >= 2);

  let burstinessScore = 55;
  if (sentences.length >= 4) {
    const mean = sentences.reduce((a, b) => a + b, 0) / sentences.length;
    const variance =
      sentences.reduce((acc, len) => acc + (len - mean) ** 2, 0) / sentences.length;
    const cv = mean > 0 ? Math.sqrt(variance) / mean : 0;
    // 人类网文句长 CV 通常在 0.48–0.85；AI 均匀句长往往 < 0.30。
    // 封顶 85：句长参差只是通顺信号，不证明写得好。
    if (cv >= 0.48 && cv <= 0.95) {
      burstinessScore = 85;
    } else if (cv > 0.95) {
      burstinessScore = clamp(Math.round(85 - (cv - 0.95) * 40), 55, 85);
    } else {
      burstinessScore = clamp(Math.round(30 + (cv / 0.48) * 45), 30, 75);
    }
    // 平均句长过长（>25 字）读起来拖沓，即使参差也扣
    if (mean > 25) burstinessScore -= Math.min(8, Math.round((mean - 25) * 0.8));
  }

  // 4. 对话占比
  const dialogueMatches = text.match(/[“「『"][^”」』"\n]{1,300}[”」』"]/g) || [];
  const dialogueChars = dialogueMatches.reduce(
    (sum, seg) => sum + (seg.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length,
    0,
  );
  const dialoguePercent = clamp(Math.round((dialogueChars / effectiveChars) * 100), 0, 100);
  // 网文最佳对话占比 20%–60%
  const dialogueScore =
    dialoguePercent >= 20 && dialoguePercent <= 60
      ? 80
      : dialoguePercent < 20
        ? clamp(35 + Math.round((dialoguePercent / 20) * 40), 35, 75)
        : clamp(80 - Math.round(((dialoguePercent - 60) / 40) * 35), 45, 80);

  // 5. 段落呼吸感
  const paragraphs = text
    .split(/\n+/)
    .map((p) => (p.match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length)
    .filter((len) => len > 0);
  const denseParagraphCount = paragraphs.filter((len) => len > 180).length;
  const avgParaLen =
    paragraphs.length > 0
      ? paragraphs.reduce((a, b) => a + b, 0) / paragraphs.length
      : effectiveChars;

  let paragraphRhythmScore = 78;
  if (avgParaLen < 12 && paragraphs.length >= 4) {
    paragraphRhythmScore -= 12; // 全是碎段同样不通顺
  }
  if (avgParaLen > 140) {
    paragraphRhythmScore -= clamp(Math.round((avgParaLen - 140) * 0.25), 0, 35);
  }
  if (paragraphs.length > 0) {
    const denseRatio = denseParagraphCount / paragraphs.length;
    paragraphRhythmScore -= Math.round(denseRatio * 35);
  }
  // 段长整齐划一（流水账典型形态）扣分：段长变异系数越低越单调
  if (paragraphs.length >= 5 && avgParaLen > 0) {
    const paraVar =
      paragraphs.reduce((acc, len) => acc + (len - avgParaLen) ** 2, 0) / paragraphs.length;
    const paraCv = Math.sqrt(paraVar) / avgParaLen;
    if (paraCv < 0.12) paragraphRhythmScore -= 14;
    else if (paraCv < 0.2) paragraphRhythmScore -= 8;
    else if (paraCv < 0.3) paragraphRhythmScore -= 3;
  }
  paragraphRhythmScore = clamp(paragraphRhythmScore, 25, 78);

  // 6. 套话密度分（每千字命中数）
  const clichePerK = (clicheTotalCount / effectiveChars) * 1000;
  // 没套话只给 85：查不到套话不等于文笔好
  const clicheScore = clamp(Math.round(85 - clichePerK * 16), 15, 85);

  // 红线命中必须扣分（旧版只变红不扣分）：首处 -20，其后每处 -8，上限 -44
  const redlinePenalty =
    redlineTotalCount > 0 ? Math.min(44, 20 + (redlineTotalCount - 1) * 8) : 0;

  const humanScore = clamp(
    Math.round(
      burstinessScore * 0.3 +
        paragraphRhythmScore * 0.25 +
        dialogueScore * 0.15 +
        clicheScore * 0.3,
    ) - redlinePenalty,
    0,
    88,
  );

  const gradeLabel: LocalProseMetrics['gradeLabel'] =
    humanScore >= 75 ? '自然' : humanScore >= 58 ? '偏工整' : 'AI味偏重';

  return {
    effectiveChars,
    humanScore,
    scoreLabel: '通顺度（非质量分）',
    redlinePenalty,
    burstinessScore,
    dialoguePercent,
    paragraphRhythmScore,
    denseParagraphCount,
    clicheHits,
    clicheTotalCount,
    redlineHits,
    redlineTotalCount,
    gradeLabel,
  };
}

/**
 * 签约 / 首秀里程碑进度（2 万字签约门槛 → 15 万字首秀门槛）
 */
export function computeSigningProgress(totalWordCount: number): SigningProgress {
  const current = Math.max(0, Math.floor(Number(totalWordCount) || 0));
  const SIGNING_TARGET = 20_000;
  const DEBUT_TARGET = 150_000;

  if (current < SIGNING_TARGET) {
    return {
      stageLabel: '2万签约',
      targetWords: SIGNING_TARGET,
      currentWords: current,
      remainingWords: SIGNING_TARGET - current,
      percent: clamp(Math.round((current / SIGNING_TARGET) * 100), 0, 100),
      completedAll: false,
    };
  }
  if (current < DEBUT_TARGET) {
    return {
      stageLabel: '15万首秀',
      targetWords: DEBUT_TARGET,
      currentWords: current,
      remainingWords: DEBUT_TARGET - current,
      percent: clamp(Math.round((current / DEBUT_TARGET) * 100), 0, 100),
      completedAll: false,
    };
  }
  return {
    stageLabel: '已达首秀',
    targetWords: DEBUT_TARGET,
    currentWords: current,
    remainingWords: 0,
    percent: 100,
    completedAll: true,
  };
}
