/**
 * 短篇成稿质检（前端镜像后端 prose_quality_gate 的口径）。
 *
 * 病根：奇数节整节思考稿进成稿、界面按节数报 8/8 假完成、复制/导出
 * 原样带出思考稿。前端职责：存量成稿展示有效节数、复制/导出前剥离
 * 或拦截思考稿、字数目标偏差明示。后端生成时已拦截，这里防存量与
 * 绕过后端的旧数据。
 */

export interface ShortQualityIssue {
  code: string;
  message: string;
  severity: 'blocking' | 'degrading';
}

export interface SectionQuality {
  index: number;
  ok: boolean;
  blocking: boolean;
  cleaned: string;
  words: number;
  issues: ShortQualityIssue[];
}

const META_LINE_RES: RegExp[] = [
  /^用户(要求|让我|希望我|的意思是)/,
  /^让我(仔细|先|重新)?(分析|构思|梳理|规划|想想|理解|开始写)/,
  /^让我(写|改)[：:，,。]?\s*$/,
  /^(我需要先|我来分析|我先分析|先分析|分析要求|思考过程|构思如下|规划如下|以下是我的(分析|构思|规划))/,
  /^\*\*[^*]{1,40}\*\*\s*[：:]/,
  /^#{1,6}\s+\S/,
  /^(节拍目标|核心场景|排版要求|文风铁律|场景\s*\d+|段落\s*\d+|结构规划|大纲规划|写作要求|注意事项|注意)[：:（(]/,
  /^(开篇|场景\d+|收束|结尾钩子|高潮|反转点)[（(][^）)]*字[）)]/,
  /^(等等|不对|哦不)[，,].*(让我|改|违反|重写)/,
  /^(JSON\s*合法|直接输出结果)/,
  /目标(净)?字数(约|是|为)?\s*\d+/,
  /(约|大概)\s*\d+\s*[-~～]\s*\d+\s*字/,
  /段落\s*\d+\s*[：:].*=\s*约?\s*\d+\s*字/,
  /(节拍目标|从大纲|看大纲|按照大纲|development_stages)/,
  /^(所以)?第\s*\d+\s*节(是|开头|节拍|对应|共|，|。)/,
  /^(上一节结尾|上一节|核心内容|核心冲突|本节|这一节|接下来我|现在开始写|让我加入|让我重新看|让我再)/,
  /^\d+[.、]\s*(这是第|第\s*\d+\s*节|看大纲)/,
  /^好的[，,].*(以下|开始|让我)/,
  /^以下是(本节|正文|第)/,
  // 线C复核补强，与后端 prose_quality_gate 同口径
  /^\s*[+\-]?\d+\s*(?:[+\-=]\s*\d+\s*)+$/,
  /^\s*[+\-]\d+\s*$/,
  /^(let me|i need to|i should|the user (wants|asked)|first,? i|now i (will|need)|okay,? (let|so))\b/i,
  /^(【|\[|\(|（)\s*(思考|推理|规划|构思|分析)/,
  /^(思考|推理|规划|构思)\s*[：:]/,
  /(这一节|本节|这一章|本章)[^。\n]{0,20}?(要让读者|让读者|付费卡点|钩子留|反转点)/,
  /^(为了|为)(制造|营造|留住|埋)[^。\n]{0,16}?(钩子|卡点|悬念|伏笔|反转)[，,]?我(安排|让|写)/,
  /^我(安排|设计)(他|她|主角|这一节|本节|这里)/,
  /（[^）]{0,30}?(埋伏笔|后面回收|后文回收|这里.*钩子|付费卡点)[^）]{0,20}?）/,
  /(max_tokens|reasoning_effort|temperature\s*=|system\s*prompt|系统提示词)/,
  /^```/,
  /^\s*[{\[]\s*"(content|section|beat|word_count|issues|title|text)"\s*:/,
  /"(content|word_count|valid_sections|quality_status)"\s*:/,
  /让我(数|算|检查|核对).{0,8}字数|字数(大约|约|大概)\s*\d+|需要再(扩充|扩写|补写)/,
  /\b(let me think|i need to write|the user wants)\b/i,
];

const DISCIPLINE_ECHO = ['不写排比', '升华总结', '对话带潜台词', '竖屏短段', '白描动作', '不堆形容词', '结尾留钩子', '完整句收尾', '第一人称我写', '纯小说正文', '禁止思考', '净字数'];
const JSON_POLLUTION_RES: RegExp[] = [
  /```\s*(json|JSON)?/,
  /^\s*[{\[]\s*"(content|section|beat|word_count|issues|title|text)"\s*:/m,
  /"(content|word_count|valid_sections|quality_status|thinking_markers)"\s*:\s*["\d\[{]/,
];
const EXPLICIT_THINK_RE = /(【|\[|\(|（)\s*(思考|推理|规划|构思)\s*(】|\]|\)|）|[：:])|\b(let me think|the user wants|i need to write)\b/i;

const BULLET_RE = /^\s*[-*•]\s+/;
const BULLET_PLAN_KEYWORDS = ['字', '排版', '第一人称', '章节头', '纯小说', '严禁', '单段', '钩子', '场景', '节拍', '对白', '对话', '不要', '不能', '必须', '注意'];
const SEPARATOR_RE = /^\s*(---+|\*\*\*+|___+)\s*$/;
const TERMINAL_CHARS = new Set('。！？…”’」』）】…—~.!?"\')]'.split(''));

export function countNetWords(text: string): number {
  return (text || '').replace(/\s+/g, '').length;
}

function isMetaLine(line: string): boolean {
  const s = line.trim();
  if (!s) return false;
  if (SEPARATOR_RE.test(s)) return true;
  if (DISCIPLINE_ECHO.filter((k) => s.includes(k)).length >= 2) return true;
  if (META_LINE_RES.some((rx) => rx.test(s))) return true;
  if (BULLET_RE.test(s) && BULLET_PLAN_KEYWORDS.some((k) => s.includes(k))) return true;
  return false;
}

export function stripThinking(text: string): { content: string; markers: number; bodyMarkers: number; removedRatio: number; thinkingOnly: boolean } {
  const raw = (text || '').replace(/<(think|thinking|reasoning)>[\s\S]*?<\/\1>/gi, '').replace(/<(think|thinking|reasoning)>[\s\S]*/gi, '').trim();
  if (!raw) return { content: '', markers: 0, bodyMarkers: 0, removedRatio: 1, thinkingOnly: true };
  const rawWords = Math.max(1, countNetWords(raw));
  const lines = raw.split('\n');
  const nonempty = lines.map((ln, i) => ({ i, ln })).filter(({ ln }) => ln.trim());
  const markers = nonempty.filter(({ ln }) => isMetaLine(ln)).length;
  let start = 0;
  if (nonempty.length && isMetaLine(nonempty[0].ln)) {
    let found: number | null = null;
    for (let pos = 0; pos < nonempty.length; pos++) {
      const { i, ln } = nonempty[pos];
      if (SEPARATOR_RE.test(ln.trim())) {
        if (pos + 1 < nonempty.length) { found = nonempty[pos + 1].i; break; }
        continue;
      }
      if (isMetaLine(ln) || BULLET_RE.test(ln.trim()) || /^\d+[.、]\s/.test(ln.trim())) continue;
      if (ln.trim().length < 8) continue;
      const following = nonempty.slice(pos, pos + 10);
      const metaRatio = following.filter(({ ln: l }) => isMetaLine(l)).length / Math.max(1, following.length);
      if (metaRatio < 0.3) { found = i; break; }
    }
    if (found === null) return { content: '', markers, bodyMarkers: markers, removedRatio: 1, thinkingOnly: true };
    start = found;
  }
  const body = lines.slice(start).join('\n').trim();
  const bodyMarkers = lines.slice(start).filter((ln) => ln.trim() && !SEPARATOR_RE.test(ln.trim())
    && (isMetaLine(ln) || (BULLET_RE.test(ln.trim()) && BULLET_PLAN_KEYWORDS.some((k) => ln.includes(k))))).length;
  const kept: string[] = [];
  for (const para of body.split(/\n\s*\n/)) {
    const p = para.trim();
    if (!p) continue;
    const plines = p.split('\n').filter((ln) => ln.trim());
    if (plines.some((ln) => /^(等等|不对|哦不)[，,].*(让我|改|违反|重写)/.test(ln.trim()))) {
      kept.pop();
      continue;
    }
    const metaLines = plines.filter((ln) => isMetaLine(ln) || BULLET_RE.test(ln.trim())).length;
    if (plines.length && metaLines === plines.length) continue;
    if (plines.length && metaLines >= 2 && metaLines / plines.length >= 0.5) {
      const rest = plines.filter((ln) => !isMetaLine(ln));
      if (rest.length && countNetWords(rest.join('\n')) >= 20) kept.push(rest.join('\n'));
      continue;
    }
    kept.push(p);
  }
  const content = kept.join('\n\n').trim();
  return {
    content,
    markers,
    bodyMarkers,
    removedRatio: Math.max(0, 1 - countNetWords(content) / rawWords),
    thinkingOnly: !content,
  };
}

export function validateShortSection(
  index: number,
  text: string,
  targetWordsPerSection: number,
): SectionQuality {
  const stripped = stripThinking(text);
  const issues: ShortQualityIssue[] = [];
  const words = countNetWords(stripped.content);
  if (!(text || '').trim()) {
    issues.push({ code: 'empty', message: '本节为空', severity: 'blocking' });
  } else if (EXPLICIT_THINK_RE.test(text || '')) {
    issues.push({ code: 'thinking_leak', message: '输出含显式思考标记，整节拦截重写', severity: 'blocking' });
  } else if (JSON_POLLUTION_RES.some((rx) => rx.test(text || ''))) {
    issues.push({ code: 'json_pollution', message: '输出含 JSON/代码围栏污染，不是纯小说正文，整节拦截重写', severity: 'blocking' });
  } else if (stripped.thinkingOnly || !stripped.content) {
    issues.push({ code: 'thinking_only', message: '整节是模型思考/规划稿，没有可用正文', severity: 'blocking' });
  } else {
    const residual = stripped.content.split('\n').filter((ln) => ln.trim() && isMetaLine(ln));
    if (stripped.bodyMarkers > 0) {
      issues.push({ code: 'thinking_leak', message: `正文区混入 ${stripped.bodyMarkers} 处思考/元叙述标记，整节拦截重写`, severity: 'blocking' });
    } else if (residual.length >= 1) {
      issues.push({ code: 'thinking_leak', message: `正文仍残留 ${residual.length} 行思考/规划稿`, severity: 'blocking' });
    } else if (stripped.markers >= 4) {
      issues.push({ code: 'thinking_leak', message: `含 ${stripped.markers} 处思考/规划标记且与正文交织，须重写本节`, severity: 'blocking' });
    }
    if (words < 200) {
      issues.push({ code: 'too_short_body', message: `正文仅 ${words} 字，不构成完整一节`, severity: 'blocking' });
    }
    const tail = stripped.content.trimEnd();
    const ratio0 = targetWordsPerSection > 0 ? words / targetWordsPerSection : 0;
    if (tail && !TERMINAL_CHARS.has(tail[tail.length - 1])) {
      // 与后端同口径：截断+严重超标是失控长输出，阻断不保留
      issues.push({ code: ratio0 > 1.7 ? 'truncated_extreme' : 'truncated', message: '正文疑似半句截断（结尾无终止标点）', severity: ratio0 > 1.7 ? 'blocking' : 'degrading' });
    }
    if (targetWordsPerSection > 0) {
      const ratio = words / targetWordsPerSection;
      if (ratio < 0.45) {
        issues.push({ code: 'word_count_low', message: `字数严重不足：目标约 ${targetWordsPerSection} 字，实际 ${words} 字`, severity: 'degrading' });
      } else if (ratio > 1.7) {
        issues.push({ code: ratio > 2 ? 'word_count_extreme' : 'word_count_high', message: `字数严重超标：目标约 ${targetWordsPerSection} 字，实际 ${words} 字（${ratio.toFixed(1)} 倍）`, severity: ratio > 2 ? 'blocking' : 'degrading' });
       }
    }
  }
  return {
    index,
    ok: issues.length === 0,
    blocking: issues.some((i) => i.severity === 'blocking'),
    cleaned: stripped.content,
    words,
    issues,
  };
}

export interface DraftQualitySummary {
  validCount: number;
  totalWords: number;
  blockingSections: SectionQuality[];
  degradedSections: SectionQuality[];
  deviationIssue: string | null;
  isComplete: boolean;
}

export function summarizeShortDraft(
  sections: { index: number; content: string }[],
  expectedTotal: number,
  targetWords: number,
  leadWords: number,
): DraftQualitySummary {
  const perSection = expectedTotal > 0 ? Math.round(targetWords / expectedTotal) : 0;
  const checks = sections.map((s) => validateShortSection(s.index, s.content, perSection));
  const valid = checks.filter((c) => !c.blocking);
  const totalWords = leadWords + valid.reduce((sum, c) => sum + c.words, 0);
  let deviationIssue: string | null = null;
  if (valid.length >= expectedTotal && targetWords > 0) {
    const ratio = totalWords / targetWords;
    if (Math.abs(ratio - 1) > 0.35) {
      deviationIssue = `全篇字数与目标偏差过大：目标 ${targetWords} 字，实际 ${totalWords} 字（${ratio.toFixed(1)} 倍）`;
    }
  }
  return {
    validCount: valid.length,
    totalWords,
    blockingSections: checks.filter((c) => c.blocking),
    degradedSections: checks.filter((c) => !c.blocking && c.issues.length > 0),
    deviationIssue,
    isComplete: valid.length >= expectedTotal && !deviationIssue
      && checks.every((c) => c.issues.length === 0),
  };
}
