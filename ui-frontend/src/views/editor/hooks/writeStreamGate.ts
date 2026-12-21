/**
 * writeStreamGate — AI 续写落稿门禁（编辑器 P0-2）
 *
 * 时序事实：后端 /ai/write/stream 边生成边发 content 帧，narrative_engine
 * 的 hook/state 等门禁报告只随最后的 done 帧到达（defects 数组）。
 * 因此流式文本在门禁结论出来之前**一律隔离预览**，本模块在 done 时裁决：
 * - 后端 defects 非空 / 无门禁报告（fail-closed）/ 重复拼接 / 半截句 /
 * 字数偏差超 ±50% → blocked，文本进待采纳区，作者确认才写入正文；
 * - 全部通过 → 放行，调用方一次性插入（插入才会触发自动保存）。
*/

export interface WriteGateResult {
  blocked: boolean;
  /** 给作者看的中文原因（明示待确认） */
  reasons: string[];
  /** 生成文本字数（非空白字符） */
  actualWords: number;
  targetWords: number;
}

const DEFECT_LABELS: Record<string, string> = {
  hook: '章末钩子未过关（hook）',
  state: '人物状态无变化（state）',
  para: '段落节奏未过关（para）',
  gain: '叙事增量不足（gain）',
  pad: '重复注水（pad）',
  conflict: '冲突未推进（conflict）',
  task: '章节任务未完成（task）',
  target: '有效字数未达目标（target）',
  locked_content_violated: '破坏了作者锁定内容（locked_content_violated）',
  pressure_dissolved_free: '爽点消解：核心压力被免费赠送化解（pressure_dissolved_free）',
  no_payoff: '无兑现：有羞辱压迫却无打脸/收益/升级（no_payoff）',
  fabricated_prior: '编造前文：追述了前文不存在的经历（fabricated_prior）',
};

/** 字数偏差阈值：实际偏离目标超过 ±50% 即拦截待确认 */
export const WORD_DEVIATION_LIMIT = 0.5;

const countWords = (s: string) => s.replace(/\s/g, '').length;

/** 归一化：去空白与标点，只留文字本体做重复比对 */
const normalize = (s: string) => s.replace(/[\s，。！？、；：·…—「」『』“”‘’"'（）()《》,.!?;:]/g, '');

const paragraphsOf = (s: string) =>
  s.split(/\n+/).map(p => p.trim()).filter(Boolean);

/** 字符二元组集合（近重复段落相似度） */
function bigrams(s: string): Set<string> {
  const out = new Set<string>();
  for (let i = 0; i + 1 < s.length; i++) out.add(s.slice(i, i + 2));
  return out;
}

function jaccard(a: Set<string>, b: Set<string>): number {
  if (!a.size ||!b.size) return 0;
  let inter = 0;
  for (const x of a) if (b.has(x)) inter++;
  return inter / (a.size + b.size - inter);
}

/**
 * 重复拼接检测：
 * - 生成段落与生成段落 / 已有正文段落归一化后完全相同（≥12 字）；
 * - 近重复：段落二元组 Jaccard ≥0.65（同一场景换写法重演，≥30 字）；
 * - 句级完全重复（≥15 字）在生成文本内出现两次。
 */
function duplicateReason(text: string, existingText: string): string | null {
  const genParas = paragraphsOf(text)
  .map(p => ({ raw: p, norm: normalize(p)}))
  .filter(p => p.norm.length >= 12);
  const baseNorms = new Set(
    paragraphsOf(existingText).map(normalize).filter(n => n.length >= 12),
  );
  const seen = new Map<string, number>();
  for (const p of genParas) {
    if (baseNorms.has(p.norm)) return '重复拼接：有段落与已有正文重复';
    seen.set(p.norm, (seen.get(p.norm)?? 0) + 1);
    if ((seen.get(p.norm)?? 0) >= 2) return '重复拼接：同一段落在续写内重复出现';
  }
  // 近重复（同场景三种写法类）
  const longParas = genParas.filter(p => p.norm.length >= 30);
  const grams = longParas.map(p => bigrams(p.norm));
  for (let i = 0; i < longParas.length; i++) {
    for (let j = i + 1; j < longParas.length; j++) {
      if (jaccard(grams[i], grams[j]) >= 0.65) {
        return '重复拼接：有段落高度相似，疑似同一场景重复演绎';
      }
    }
  }
  // 句级重复
  const sents = text.split(/(?<=[。！？!?])/).map(normalize).filter(s => s.length >= 15);
  const sentSeen = new Set<string>();
  for (const s of sents) {
    if (sentSeen.has(s)) return '重复拼接：同一句子在续写内重复出现';
    sentSeen.add(s);
  }
  return null;
}

/**
 * 半截句检测：
 * - 成对引号/括号未闭合（“” ‘’ 「」 『』 （） 与英文直引号奇数）；
 * - 结尾停在逗号/顿号/冒号/破折号等未完标点，或无终止标点收尾；
 * - 碎片段落：≥2 个 ≤6 字、无终止标点的孤段（如「"你」「林澈」「远处」）。
 */
function fragmentReason(text: string): string | null {
  const pairs: Array<[string, string, string]> = [
    ['“', '”', '中文双引号'],
    ['‘', '’', '中文单引号'],
    ['「', '」', '直角引号'],
    ['『', '』', '双直角引号'],
    ['（', '）', '中文括号'],
    ['\u3010', '\u3011', '方头括号'],
  ];
  for (const [open, close, label] of pairs) {
    const opens = text.split(open).length - 1;
    const closes = text.split(close).length - 1;
    if (opens > closes) return `半截句：${label}未闭合`;
  }
  const straightQuotes = (text.match(/"/g)?? []).length;
  if (straightQuotes % 2 === 1) return '半截句：英文直引号未闭合';

  const trimmed = text.trim();
  if (trimmed && /[，、：；·—,\-:;]$/.test(trimmed)) {
    return '半截句：结尾停在未完标点，句子没有写完';
  }
  const fragments = paragraphsOf(text).filter(
    p => countWords(p) <= 6 &&!/[。！？!?…」』”’]$/.test(p),
  );
  if (fragments.length >= 2) {
    return `半截句：有 ${fragments.length} 个碎片段落（如「${fragments[0]}」）`;
  }
  if (trimmed &&!/[。！？!?…」』”’）】》]$/.test(trimmed)) {
    return '半截句：结尾没有终止标点，疑似没写完';
  }
  return null;
}

export function evaluateWriteGate(params: {
  text: string;
  existingText: string;
  targetWords: number;
  report?: Record<string, any> | null;
}): WriteGateResult {
  const { text, existingText, targetWords, report} = params;
  const actualWords = countWords(text);
  const reasons: string[] = [];

  if (!text.trim()) {
    return { blocked: true, reasons: ['未生成有效内容'], actualWords, targetWords};
  }

  // ① 后端门禁报告（narrative_engine defects 随 done 帧到达）
  if (!report || typeof report!== 'object' || Object.keys(report).length === 0) {
    reasons.push('未收到门禁报告（流异常结束），按未过门禁处理');
  } else {
    const defects: string[] = Array.isArray(report.defects)
    ? report.defects.map(String)
    : [];
    for (const d of defects) {
      reasons.push(`未过后端门禁：${DEFECT_LABELS[d]?? d}`);
    }
    // defects 至多 3 项会被截断，硬指标再兜一层（与后端阈值同口径）
    if (report.gate_passed === false && defects.length === 0) {
      reasons.push('未过后端门禁（gate_passed=false）');
    }
    if (report.hook_ok === false &&!defects.includes('hook')) {
      reasons.push(`未过后端门禁：${DEFECT_LABELS.hook}`);
    }
    if (typeof report.dup_ratio === 'number' && report.dup_ratio > 0.15
      &&!defects.includes('pad')) {
      reasons.push(`未过后端门禁：重复率 ${(report.dup_ratio * 100).toFixed(0)}% 超上限（pad）`);
    }
    if (typeof report.note === 'string' && report.note.includes('生成轮数已达上限')) {
      reasons.push('生成轮数已达上限，门禁未确认通过');
    }
    // 爽点质检明示：defects 至多 3 项可能截断，quality.issues 原文兜底展示
    const qualityIssues: any[] = Array.isArray(report.continuation_quality?.issues)
      ? report.continuation_quality.issues
      : [];
    for (const issue of qualityIssues) {
      const code = String(issue?.code ?? '');
      if (code && defects.includes(code)) continue;
      const msg = typeof issue?.message === 'string' && issue.message
        ? issue.message
        : (DEFECT_LABELS[code] ?? code);
      if (msg) reasons.push(`未过爽点质检：${msg}`);
    }
  }

  // ② 重复拼接（本地检测，不依赖后端 defects 是否截断）
  const dup = duplicateReason(text, existingText);
  if (dup) reasons.push(dup);

  // ③ 半截句
  const frag = fragmentReason(text);
  if (frag) reasons.push(frag);

  // ④ 字数偏差超 ±50%（目标 0 = 不限定）
  if (targetWords > 0) {
    const deviation = Math.abs(actualWords - targetWords) / targetWords;
    if (deviation > WORD_DEVIATION_LIMIT) {
      reasons.push(
        `字数偏差过大：目标 ${targetWords} 字，实际生成 ${actualWords} 字（偏差 ${Math.round(deviation * 100)}%，阈值 ±50%）`,
      );
    }
  }

  return { blocked: reasons.length > 0, reasons, actualWords, targetWords};
}
