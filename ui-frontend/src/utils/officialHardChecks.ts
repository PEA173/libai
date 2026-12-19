/**
 * 官方硬检测规则库（纯本地 / 毫秒级 / 零模型调用）
 *
 * 对齐平台编辑过稿与官方写作规范的 16 条硬检测，分三组：
 * 1. official（7 条）：特殊装饰符号、伪精确量化描写、逗号处乱分行、设定科普糊脸、
 *    对话硬贴情绪标签、非系统面板正文清单体、同段他/她混指
 * 2. platform（4 条）：AI 自纠错语病、中文双引号未闭合、连续 3 句裸对话、>110 字偏长段落
 * 3. sensitive（5 条）：敏感数字动作梗、真实海外政要/王室名、现役航天军工代号、
 *    现实政经金融事件影射、绝对化医疗承诺
 *
 * 设计约束：
 * - 每条问题都带 code / 段落号 / 证据片段 / 修改建议，供抽屉展示与导出红绿灯门禁使用；
 * - 仅「装饰符号、逗号乱分行、长段拆分、引号补闭合」四类做确定性修正，
 *   其余模糊语义问题只定位取证、交给作者手改，绝不静默改写正文。
 */

export type OfficialHardCheckSeverity = 'critical' | 'warning' | 'info';

export type OfficialHardCheckCategory = 'official' | 'platform' | 'sensitive';

/** 可确定性修复的修复器类型 */
export type OfficialHardCheckFixKind =
  | 'decorative_symbol'
  | 'comma_line_break'
  | 'long_paragraph'
  | 'unclosed_quote';

export type OfficialHardCheckCode =
  | 'decorative_symbol'
  | 'fake_precision'
  | 'comma_line_break'
  | 'exposition_dump'
  | 'emotion_tag'
  | 'list_body'
  | 'pronoun_mix'
  | 'self_correction'
  | 'unclosed_quote'
  | 'bare_dialogue'
  | 'long_paragraph'
  | 'sensitive_number_action'
  | 'real_politician_name'
  | 'military_space_code'
  | 'real_econ_event'
  | 'medical_absolute_claim';

export interface OfficialHardCheckIssue {
  code: OfficialHardCheckCode;
  title: string;
  category: OfficialHardCheckCategory;
  severity: OfficialHardCheckSeverity;
  /** 1 基段落号（按换行切分，空行也占号） */
  paragraph: number;
  /** 证据上下文，可直接喂给 onJumpToExcerpt 定位 */
  excerpt: string;
  /** 具体命中内容（符号 / 词语 / 数字写法） */
  evidence: string;
  suggestion: string;
  fixable: boolean;
  fix?: OfficialHardCheckFixKind;
}

export interface OfficialHardCheckReport {
  issues: OfficialHardCheckIssue[];
  criticalCount: number;
  warningCount: number;
  infoCount: number;
  totalCount: number;
  fixableCount: number;
  /** 无 critical 即视为可放行导出 */
  pass: boolean;
}

/** 手机端阅读的偏长段落阈值（字） */
export const LONG_PARAGRAPH_CHARS = 110;

/** 单条规则最多展示的证据条数，避免刷屏 */
const MAX_ISSUES_PER_RULE = 8;

const SEVERITY_RANK: Record<OfficialHardCheckSeverity, number> = {
  critical: 0,
  warning: 1,
  info: 2,
};

const CATEGORY_LABEL: Record<OfficialHardCheckCategory, string> = {
  official: '官方硬检测',
  platform: '平台友好度',
  sensitive: '暗审高敏',
};

export function getCategoryLabel(category: OfficialHardCheckCategory): string {
  return CATEGORY_LABEL[category];
}

/* ============================ 通用工具 ============================ */

function charCount(text: string): number {
  return (String(text || '').match(/[\u4e00-\u9fa5A-Za-z0-9]/g) || []).length;
}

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

/** 建立「字符偏移 → 段落号」定位器（1 基，空行同样占号） */
function buildParagraphLocator(text: string): (index: number) => number {
  const lineStarts: number[] = [0];
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === '\n') lineStarts.push(i + 1);
  }
  return (index: number) => {
    let lo = 0;
    let hi = lineStarts.length - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (lineStarts[mid] <= index) lo = mid;
      else hi = mid - 1;
    }
    return lo + 1;
  };
}

/** 取命中点附近的证据上下文（定位时用前 25 字，包含命中词本身） */
function excerptAround(text: string, index: number, length: number): string {
  const start = Math.max(0, index - 8);
  const end = Math.min(text.length, index + length + 32);
  return text.slice(start, end).replace(/\s+/g, ' ').trim();
}

function excerptOfParagraph(paragraph: string): string {
  const clean = paragraph.replace(/\s+/g, ' ').trim();
  return clean.length > 48 ? `${clean.slice(0, 48)}…` : clean;
}

/** 把引号内对白替换为等长占位符，保证字符偏移完全不变，只用于「旁白区」检测 */
function maskDialogueKeepLength(text: string): string {
  return text.replace(/“[^”\n]{0,400}”/g, (segment) => `“${'　'.repeat(Math.max(0, segment.length - 2))}”`);
}

function sortedIssues(issues: OfficialHardCheckIssue[]): OfficialHardCheckIssue[] {
  return [...issues].sort((a, b) => {
    const bySeverity = SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity];
    if (bySeverity !== 0) return bySeverity;
    return a.paragraph - b.paragraph;
  });
}

function emptyReport(): OfficialHardCheckReport {
  return {
    issues: [],
    criticalCount: 0,
    warningCount: 0,
    infoCount: 0,
    totalCount: 0,
    fixableCount: 0,
    pass: true,
  };
}

/* ============================ 规则数据 ============================ */

/** 特殊装饰符号 + 零宽字符（正文里出现即破坏排版观感） */
const DECORATIVE_CHAR_RE =
  /[★☆✦✧✪✩❀❁✿❃❋※◆◇■□▲△▼▽●○◎♦♠♣♥♡→←↑↓↔⇄⇒⇐⟶⟵﹌﹏〜\u200B-\u200F\uFEFF]/g;

/** 伪精确量化：毫米/厘米级表情动作、小数级时间情绪 */
const FAKE_PRECISION_RE =
  /\d+(?:\.\d+)?\s?(?:mm|cm|毫米|厘米|公分|毫升|ml|°C|℃|摄氏度)|\d+\.\d+\s?(?:秒|分钟|度|倍|公斤|斤|米)|\d+(?:\.\d+)?\s?(?:秒|度|厘米|毫米)(?=[^，。！？\n]{0,6}(?:微笑|笑|表情|颤抖|僵|顿|疼|痛))/gi;

/** 设定科普糊脸句式 */
const EXPOSITION_WORDS: readonly string[] = [
  '简单来说',
  '简单地说',
  '也就是说',
  '换句话说',
  '众所周知',
  '值得一提的是',
  '值得注意的是',
  '需要说明的是',
  '科普一下',
  '严格来说',
  '从某种意义上说',
  '从某种意义上讲',
  '其实质是',
  '这要从',
];

const EXPOSITION_PATTERN_RE = /所谓[^。！？\n]{0,14}?就是/g;

/** 对话硬贴情绪标签 */
const EMOTION_TAG_RE =
  /(?:愤怒|大怒|暴怒|狂怒|恼怒|怒吼|咆哮|尖叫|哭喊|悲愤|歇斯底里|冷笑|狞笑|厉声|尖声|阴阳怪气)(?:地|着)?(?:说|说道|道|问|问道|喊|喊道|吼|吼道|叫|叫道|骂|骂道|开口|出声)/g;

/** 正文清单体（非系统面板却用列表符号排版） */
const LIST_ITEM_RE =
  /^\s*(?:[-•·*]\s+|\d+[.、)]\s*|[①-⑳]|[（(]\d+[)）]|[一二三四五六七八九十]+、|第[一二三四五六七八九十]+[、，:：])/;

/** AI 自纠错语病（只在旁白区检测，避免误伤角色正常台词） */
const SELF_CORRECTION_RES: readonly RegExp[] = [
  /—{1,2}\s*不对/g,
  /不对[，,]\s*是/g,
  /等等[，,]\s*(?:不对|应该)/g,
  /应该是[^。！？\n]{0,10}才对/g,
];

/** 敏感数字动作梗 */
const SENSITIVE_NUMBER_ACTION_RES: readonly RegExp[] = [
  /(?:三|3|五|5|七|7|十|10)\s*(?:秒|秒钟)(?:内|之内|以内)/g,
  /(?:默数|数到|倒数)\s*(?:三|3|十|10)/g,
  /(?:三步|五步|七步)(?:之内|以内)/g,
];

/** 真实海外王室 / 政要名 */
const REAL_POLITICIAN_WORDS: readonly string[] = [
  '特朗普',
  '拜登',
  '普京',
  '泽连斯基',
  '马克龙',
  '苏纳克',
  '默克尔',
  '奥巴马',
  '希拉里',
  '安倍晋三',
  '岸田文雄',
  '石破茂',
  '伊丽莎白女王',
  '查尔斯国王',
  '威廉王子',
  '哈里王子',
  '凯特王妃',
  '金正恩',
  '莫迪',
  '内塔尼亚胡',
  '哈里斯',
];

/** 现役国家航天 / 军工代号 */
const MILITARY_SPACE_WORDS: readonly string[] = [
  '歼-20',
  '歼20',
  '歼-35',
  '运-20',
  '轰-20',
  '东风-41',
  '东风41',
  '东风-17',
  '长征五号',
  '长征九号',
  '嫦娥五号',
  '嫦娥六号',
  '天问一号',
  '神舟十七号',
  'F-35',
  'F-22',
  'B-21',
  '福特级',
  '俄亥俄级',
  '三叉戟导弹',
  '萨德系统',
  '宙斯盾',
  '民兵-3',
];

/** 现实政经 / 金融事件影射 */
const REAL_ECON_EVENT_WORDS: readonly string[] = [
  '次贷危机',
  '2008年金融危机',
  '恒大暴雷',
  '美联储加息',
  '股灾',
  '房地产泡沫破裂',
  '俄乌冲突',
  '巴以冲突',
  '中美贸易战',
  '中美脱钩',
  '硅谷银行倒闭',
  '雷曼兄弟破产',
];

/** 绝对化医疗承诺 */
const MEDICAL_ABSOLUTE_RE =
  /包治百病|药到病除|百分百治愈|100%治愈|彻底治愈|根治百病|永不复发|无任何副作用|一针见效|立刻痊愈/g;

/* ============================ 单项检测 ============================ */

function pushWordIssues(
  issues: OfficialHardCheckIssue[],
  text: string,
  words: readonly string[],
  meta: {
    code: OfficialHardCheckCode;
    title: string;
    category: OfficialHardCheckCategory;
    severity: OfficialHardCheckSeverity;
    suggestion: string;
  },
): void {
  const locate = buildParagraphLocator(text);
  let added = 0;
  for (const word of words) {
    if (added >= MAX_ISSUES_PER_RULE) break;
    let index = text.indexOf(word);
    while (index !== -1 && added < MAX_ISSUES_PER_RULE) {
      issues.push({
        ...meta,
        paragraph: locate(index),
        excerpt: excerptAround(text, index, word.length),
        evidence: word,
        fixable: false,
      });
      added += 1;
      index = text.indexOf(word, index + word.length);
    }
  }
}

function pushRegexIssues(
  issues: OfficialHardCheckIssue[],
  matchText: string,
  pattern: RegExp,
  meta: {
    code: OfficialHardCheckCode;
    title: string;
    category: OfficialHardCheckCategory;
    severity: OfficialHardCheckSeverity;
    suggestion: string;
  },
  excerptSource: string = matchText,
): void {
  const locate = buildParagraphLocator(matchText);
  pattern.lastIndex = 0;
  let match: RegExpExecArray | null;
  let added = 0;
  while ((match = pattern.exec(matchText)) !== null && added < MAX_ISSUES_PER_RULE) {
    issues.push({
      ...meta,
      paragraph: locate(match.index),
      excerpt: excerptAround(excerptSource, match.index, match[0].length),
      evidence: match[0].trim(),
      fixable: false,
    });
    added += 1;
    if (match.index === pattern.lastIndex) pattern.lastIndex += 1;
  }
}

function checkDecorativeSymbols(issues: OfficialHardCheckIssue[], text: string): void {
  const locate = buildParagraphLocator(text);
  DECORATIVE_CHAR_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  let added = 0;
  while ((match = DECORATIVE_CHAR_RE.exec(text)) !== null && added < MAX_ISSUES_PER_RULE) {
    issues.push({
      code: 'decorative_symbol',
      title: '特殊装饰符号',
      category: 'official',
      severity: 'warning',
      paragraph: locate(match.index),
      excerpt: excerptAround(text, match.index, 1),
      evidence: match[0].charCodeAt(0) < 32 || match[0] === '\uFEFF' ? '零宽字符' : match[0],
      suggestion: '正文请只保留中文标点，装饰符/零宽字符会污染排版与平台查重，可一键清除。',
      fixable: true,
      fix: 'decorative_symbol',
    });
    added += 1;
  }
}

function checkFakePrecision(issues: OfficialHardCheckIssue[], text: string): void {
  pushRegexIssues(issues, text, FAKE_PRECISION_RE, {
    code: 'fake_precision',
    title: '伪精确量化描写',
    category: 'official',
    severity: 'warning',
    suggestion: '「2mm 的微笑」这类毫米级/小数级精确描写是典型 AI 腔，改成可感知的动作或程度词。',
  });
}

function checkCommaLineBreaks(issues: OfficialHardCheckIssue[], text: string): void {
  const lines = text.split('\n');
  let added = 0;
  for (let i = 0; i < lines.length && added < MAX_ISSUES_PER_RULE; i += 1) {
    const line = lines[i];
    const trimmed = line.trim();
    if (trimmed.length < 2) continue;
    if (!/[，,、；;]$/.test(trimmed)) continue;
    issues.push({
      code: 'comma_line_break',
      title: '逗号处乱分行',
      category: 'official',
      severity: 'warning',
      paragraph: i + 1,
      excerpt: excerptOfParagraph(trimmed),
      evidence: `行尾「${trimmed.slice(-1)}」`,
      suggestion: '一句话被逗号硬切成两行会打断阅读节奏，可一键把断行接回。',
      fixable: true,
      fix: 'comma_line_break',
    });
    added += 1;
  }
}

function checkExpositionDump(issues: OfficialHardCheckIssue[], text: string): void {
  pushWordIssues(issues, text, EXPOSITION_WORDS, {
    code: 'exposition_dump',
    title: '设定科普糊脸句式',
    category: 'official',
    severity: 'warning',
    suggestion: '把设定拆进人物行动、对白冲突或场景细节里，别用解说腔一次性倒给读者。',
  });
  pushRegexIssues(issues, text, EXPOSITION_PATTERN_RE, {
    code: 'exposition_dump',
    title: '设定科普糊脸句式',
    category: 'official',
    severity: 'warning',
    suggestion: '删掉「所谓……就是」的教科书式解释，让设定在事件里自然显形。',
  });
}

function checkEmotionTags(issues: OfficialHardCheckIssue[], text: string): void {
  pushRegexIssues(issues, text, EMOTION_TAG_RE, {
    code: 'emotion_tag',
    title: '对话硬贴情绪标签',
    category: 'official',
    severity: 'warning',
    suggestion: '「愤怒地说 / 大怒道」属于硬贴标签，改成动作、语气词或直接让台词本身带情绪。',
  });
}

function checkListBody(issues: OfficialHardCheckIssue[], text: string): void {
  const lines = text.split('\n');
  const hits: Array<{ lineNo: number; content: string }> = [];
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (trimmed.length < 2) continue;
    if (LIST_ITEM_RE.test(trimmed)) {
      hits.push({ lineNo: i + 1, content: trimmed });
    }
  }
  // 单条列表符号可能是巧合，>= 2 条才判为清单体排版
  if (hits.length < 2) return;
  hits.slice(0, 5).forEach((hit) => {
    issues.push({
      code: 'list_body',
      title: '非系统面板正文清单体',
      category: 'official',
      severity: 'warning',
      paragraph: hit.lineNo,
      excerpt: excerptOfParagraph(hit.content),
      evidence: hit.content.slice(0, 16),
      suggestion: '正文不是系统面板，清单符号会把叙事写成说明书，请还原成自然段落。',
      fixable: false,
    });
  });
}

function checkPronounMix(issues: OfficialHardCheckIssue[], text: string): void {
  const lines = text.split('\n');
  let added = 0;
  for (let i = 0; i < lines.length && added < MAX_ISSUES_PER_RULE; i += 1) {
    const line = lines[i];
    if (charCount(line) < 20) continue;
    const he = countOccurrences(line, '他');
    const she = countOccurrences(line, '她');
    if (he === 0 || she === 0) continue;
    issues.push({
      code: 'pronoun_mix',
      title: '同段他/她混指',
      category: 'official',
      severity: 'warning',
      paragraph: i + 1,
      excerpt: excerptOfParagraph(line),
      evidence: `他×${he} / 她×${she}`,
      suggestion: '同一段里「他」「她」交替出现会导致指代不清，请改用姓名或身份称谓区分。',
      fixable: false,
    });
    added += 1;
  }
}

function checkSelfCorrection(issues: OfficialHardCheckIssue[], text: string): void {
  // 只在旁白区检测：mask 后长度不变，偏移与原文一一对应
  const narration = maskDialogueKeepLength(text);
  for (const pattern of SELF_CORRECTION_RES) {
    pushRegexIssues(
      issues,
      narration,
      pattern,
      {
        code: 'self_correction',
        title: 'AI 自纠错语病',
        category: 'platform',
        severity: 'warning',
        suggestion: '「——不对，是……」是模型边写边改的残留痕迹，请直接改成正确表述。',
      },
      text,
    );
  }
}

interface QuoteScanResult {
  lineNo: number;
  line: string;
  missingClose: number;
  extraClose: number;
  isContinuation: boolean;
}

function scanUnclosedQuotes(text: string): QuoteScanResult[] {
  const lines = text.split('\n');
  const results: QuoteScanResult[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const open = countOccurrences(line, '“');
    const close = countOccurrences(line, '”');
    if (open === close) continue;
    let isContinuation = false;
    if (open > close && line.trim().startsWith('“')) {
      // 中文多段连续对话惯例：下一段仍以「“」起笔，说明这是跨段续说，不算未闭合
      for (let j = i + 1; j < lines.length; j += 1) {
        const next = lines[j].trim();
        if (!next) continue;
        isContinuation = next.startsWith('“');
        break;
      }
    }
    results.push({
      lineNo: i + 1,
      line,
      missingClose: Math.max(0, open - close),
      extraClose: Math.max(0, close - open),
      isContinuation,
    });
  }
  return results;
}

function checkUnclosedQuotes(issues: OfficialHardCheckIssue[], text: string): void {
  for (const scan of scanUnclosedQuotes(text)) {
    if (scan.isContinuation) continue;
    const missing = scan.missingClose > 0;
    issues.push({
      code: 'unclosed_quote',
      title: '中文双引号未闭合',
      category: 'platform',
      severity: 'critical',
      paragraph: scan.lineNo,
      excerpt: excerptOfParagraph(scan.line),
      evidence: missing ? `缺 ${scan.missingClose} 个”` : `多 ${scan.extraClose} 个”`,
      suggestion: missing
        ? '该段对白缺少收尾引号，平台排版会错乱，可一键在本段末尾补上”。'
        : '该段出现无对应开引号的收尾引号，请手工核对删改。',
      fixable: missing,
      fix: missing ? 'unclosed_quote' : undefined,
    });
  }
}

function isPureDialogueLine(line: string): boolean {
  const trimmed = line.trim();
  if (!/^[“"]/.test(trimmed)) return false;
  const outside = trimmed
    .replace(/[“"][^”"]*[”"]/g, '')
    .replace(/[\s，。！？、；：…—·,.!?;:]/g, '');
  return outside.length === 0;
}

function checkBareDialogue(issues: OfficialHardCheckIssue[], text: string): void {
  const lines = text.split('\n');
  let runStart = -1;
  let runCount = 0;
  let added = 0;
  const flush = () => {
    if (runCount >= 3 && added < MAX_ISSUES_PER_RULE) {
      issues.push({
        code: 'bare_dialogue',
        title: '连续 3 句裸对话',
        category: 'platform',
        severity: 'warning',
        paragraph: runStart + 1,
        excerpt: excerptOfParagraph(lines[runStart].trim()),
        evidence: `连续 ${runCount} 段纯对白`,
        suggestion: '连续裸对话会让画面丢失，请在中间插入动作、神态或环境细节作为呼吸点。',
        fixable: false,
      });
      added += 1;
    }
  };
  for (let i = 0; i < lines.length; i += 1) {
    if (isPureDialogueLine(lines[i])) {
      if (runCount === 0) runStart = i;
      runCount += 1;
    } else {
      flush();
      runCount = 0;
      runStart = -1;
    }
  }
  flush();
}

function checkLongParagraphs(
  issues: OfficialHardCheckIssue[],
  text: string,
  threshold: number,
): void {
  const lines = text.split('\n');
  let added = 0;
  for (let i = 0; i < lines.length && added < MAX_ISSUES_PER_RULE; i += 1) {
    const len = charCount(lines[i]);
    if (len <= threshold) continue;
    issues.push({
      code: 'long_paragraph',
      title: '偏长段落（手机阅读吃力）',
      category: 'platform',
      severity: 'info',
      paragraph: i + 1,
      excerpt: excerptOfParagraph(lines[i]),
      evidence: `${len} 字（建议 ≤ ${threshold} 字）`,
      suggestion: '手机端单段过长会形成文字墙，可在句号处拆成 2–3 个短段，一键拆分保持原文不改字。',
      fixable: true,
      fix: 'long_paragraph',
    });
    added += 1;
  }
}

function checkSensitive(issues: OfficialHardCheckIssue[], text: string): void {
  for (const pattern of SENSITIVE_NUMBER_ACTION_RES) {
    pushRegexIssues(issues, text, pattern, {
      code: 'sensitive_number_action',
      title: '敏感数字动作梗',
      category: 'sensitive',
      severity: 'warning',
      suggestion: '「三秒内 / 数到三」等数字动作梗易被审核判定为危险动作描写，建议改为模糊表述。',
    });
  }
  pushWordIssues(issues, text, REAL_POLITICIAN_WORDS, {
    code: 'real_politician_name',
    title: '真实海外王室/政要名',
    category: 'sensitive',
    severity: 'critical',
    suggestion: '现实政要/王室成员姓名属于高敏内容，请替换为虚构称谓，避免影射风险。',
  });
  pushWordIssues(issues, text, MILITARY_SPACE_WORDS, {
    code: 'military_space_code',
    title: '现役航天/军工代号',
    category: 'sensitive',
    severity: 'critical',
    suggestion: '现役军工与航天型号属敏感信息，请虚构化处理，不要直接写现实代号。',
  });
  pushWordIssues(issues, text, REAL_ECON_EVENT_WORDS, {
    code: 'real_econ_event',
    title: '现实政经/金融事件影射',
    category: 'sensitive',
    severity: 'critical',
    suggestion: '直接影射现实金融危机或国际事件有较高审核风险，建议改为架空背景。',
  });
  pushRegexIssues(issues, text, MEDICAL_ABSOLUTE_RE, {
    code: 'medical_absolute_claim',
    title: '绝对化医疗承诺',
    category: 'sensitive',
    severity: 'critical',
    suggestion: '「包治百病 / 永不复发」等绝对化疗效承诺违反广告法风险，请改为有限定条件的描述。',
  });
}

/* ============================ 对外主入口 ============================ */

export interface RunOfficialHardCheckOptions {
  /** 偏长段落阈值，默认 110 字 */
  longParagraphChars?: number;
}

/**
 * 执行 16 条官方硬检测（纯本地，2 万字正文 < 10ms）
 */
export function runOfficialHardChecks(
  rawText: string,
  options?: RunOfficialHardCheckOptions,
): OfficialHardCheckReport {
  const text = String(rawText || '');
  if (!text.trim()) return emptyReport();
  const threshold = options?.longParagraphChars ?? LONG_PARAGRAPH_CHARS;

  const issues: OfficialHardCheckIssue[] = [];
  checkDecorativeSymbols(issues, text);
  checkFakePrecision(issues, text);
  checkCommaLineBreaks(issues, text);
  checkExpositionDump(issues, text);
  checkEmotionTags(issues, text);
  checkListBody(issues, text);
  checkPronounMix(issues, text);
  checkSelfCorrection(issues, text);
  checkUnclosedQuotes(issues, text);
  checkBareDialogue(issues, text);
  checkLongParagraphs(issues, text, threshold);
  checkSensitive(issues, text);

  const ordered = sortedIssues(issues);
  const criticalCount = ordered.filter((i) => i.severity === 'critical').length;
  const warningCount = ordered.filter((i) => i.severity === 'warning').length;
  const infoCount = ordered.filter((i) => i.severity === 'info').length;

  return {
    issues: ordered,
    criticalCount,
    warningCount,
    infoCount,
    totalCount: ordered.length,
    fixableCount: ordered.filter((i) => i.fixable).length,
    pass: criticalCount === 0,
  };
}

/** 汇总本次报告中所有可确定性修复的修复器类型（去重） */
export function collectSafeFixKinds(
  report: OfficialHardCheckReport,
): OfficialHardCheckFixKind[] {
  const kinds = new Set<OfficialHardCheckFixKind>();
  for (const issue of report.issues) {
    if (issue.fixable && issue.fix) kinds.add(issue.fix);
  }
  return [...kinds];
}

/* ============================ 确定性修复器 ============================ */

/** 清除装饰符号与零宽字符（内容零改写） */
export function fixDecorativeSymbols(text: string): string {
  return String(text || '').replace(DECORATIVE_CHAR_RE, '');
}

/** 把「逗号/顿号/分号结尾 + 换行」接回同一行 */
export function fixCommaLineBreaks(text: string): string {
  return String(text || '').replace(/([，,、；;])[ \t]*\n[ \t]*/g, '$1');
}

/** 在句末标点处切句，保持标点与收尾引号跟随前句 */
function splitParagraphBySentences(paragraph: string): string[] {
  const sentences: string[] = [];
  let start = 0;
  for (let i = 0; i < paragraph.length; i += 1) {
    if ('。！？!?…'.includes(paragraph[i])) {
      let end = i + 1;
      while (end < paragraph.length && '”」』’）)…'.includes(paragraph[end])) {
        end += 1;
      }
      sentences.push(paragraph.slice(start, end));
      start = end;
      i = end - 1;
    }
  }
  if (start < paragraph.length) sentences.push(paragraph.slice(start));
  return sentences.filter((s) => s.length > 0);
}

/** 偏长段落按句号拆分（只加换行，不改动一个字） */
export function fixLongParagraphs(text: string, threshold: number = LONG_PARAGRAPH_CHARS): string {
  const lines = String(text || '').split('\n');
  const output: string[] = [];
  for (const line of lines) {
    if (charCount(line) <= threshold) {
      output.push(line);
      continue;
    }
    const sentences = splitParagraphBySentences(line);
    let buffer = '';
    for (const sentence of sentences) {
      if (buffer && charCount(buffer) + charCount(sentence) > threshold) {
        output.push(buffer);
        buffer = sentence;
      } else {
        buffer += sentence;
      }
    }
    if (buffer) output.push(buffer);
  }
  return output.join('\n');
}

/** 为缺少收尾引号的段落补「”」（跳过跨段续说惯例） */
export function fixUnclosedQuotes(text: string): string {
  const lines = String(text || '').split('\n');
  const scans = scanUnclosedQuotes(text);
  const fixMap = new Map<number, number>();
  for (const scan of scans) {
    if (scan.missingClose > 0 && !scan.isContinuation) {
      fixMap.set(scan.lineNo, scan.missingClose);
    }
  }
  return lines
    .map((line, idx) => {
      const missing = fixMap.get(idx + 1);
      return missing ? `${line}${'”'.repeat(missing)}` : line;
    })
    .join('\n');
}

/**
 * 按修复器类型批量应用确定性修复
 * 顺序：装饰符号 → 引号闭合 → 逗号接行 → 长段拆分
 */
export function applySafeFixes(
  source: string,
  fixes: readonly OfficialHardCheckFixKind[],
): string {
  const kinds = new Set(fixes);
  let next = String(source || '');
  if (kinds.has('decorative_symbol')) next = fixDecorativeSymbols(next);
  if (kinds.has('unclosed_quote')) next = fixUnclosedQuotes(next);
  if (kinds.has('comma_line_break')) next = fixCommaLineBreaks(next);
  if (kinds.has('long_paragraph')) next = fixLongParagraphs(next);
  return next;
}
