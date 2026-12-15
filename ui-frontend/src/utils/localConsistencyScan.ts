/**
 * 纯本地 0 成本高频词透镜 + 防吃书初筛
 *
 * 覆盖：
 * 1. 本章重复 >= 4 次高频口癖词透镜
 * 2. 全书/本章 5 类防吃书初筛：
 *    - 章节编号断层 (chapter_gap)
 *    - 章节重名 (duplicate_title)
 *    - 疑似错名/形近名 (name_typo)
 *    - 性别代词错位 (gender_mismatch)
 *    - 已故角色复现 (deceased_reappear)
 */

export interface HighFreqWordHit {
  word: string;
  count: number;
  /** 首次出现时的简短上下文片段 */
  snippet: string;
}

export type ConsistencyIssueKind =
  | 'chapter_gap'
  | 'duplicate_title'
  | 'name_typo'
  | 'gender_mismatch'
  | 'deceased_reappear';

export interface LocalConsistencyIssue {
  id: string;
  kind: ConsistencyIssueKind;
  severity: 'error' | 'warning';
  title: string;
  detail: string;
  chapterId?: string;
  chapterNo?: number;
  snippet?: string;
}

export interface LocalChapterBrief {
  id: string;
  title: string;
  chapterNum?: number;
  content?: string;
}

export interface LocalCharacterBrief {
  name: string;
  gender?: string;
  status?: string;
  description?: string;
}

export interface LocalConsistencyReport {
  highFreqWords: HighFreqWordHit[];
  issues: LocalConsistencyIssue[];
}

/** 语法虚词黑名单（避免把正常连接词报成口癖） */
const STOP_WORDS = new Set<string>([
  '一个', '一些', '一样', '一直', '一起', '一边', '一点', '一般', '已经', '以后', '以前', '以为',
  '什么', '怎么', '怎样', '这里', '那里', '这个', '那个', '这些', '那些', '这样', '那样', '这么', '那么',
  '没有', '不是', '不能', '不会', '不要', '不用', '不知', '不过', '不仅', '并且', '而且', '或者',
  '但是', '可是', '虽然', '因为', '所以', '如果', '只要', '只有', '还是', '就是', '也是', '都是',
  '可以', '可能', '应该', '必须', '需要', '想要', '准备', '开始', '继续', '出来', '进去', '过去', '回来',
  '起来', '下来', '上去', '下去', '过来', '自己', '我们', '你们', '他们', '她们', '大家', '别人',
  '时候', '地方', '东西', '事情', '问题', '声音', '知道', '觉得', '看着', '看到', '听到', '说着', '说道',
  '问道', '笑道', '一下', '一声', '一眼', '一步', '双手', '手中', '身上', '脸上', '眼中', '面前', '身后',
]);

/** 常见网文高频口癖词优先词典（重复 >=4 次必报） */
const CRUTCH_WORDS: readonly string[] = [
  '微微', '缓缓', '淡淡', '轻轻', '默默', '悄悄', '猛地', '骤然', '顿时', '瞬间', '刹那',
  '突然', '忽然', '竟然', '居然', '不由', '不禁', '似乎', '仿佛', '隐约', '缓缓道', '沉声道',
  '冷笑', '轻笑', '淡笑', '微笑', '挑眉', '皱眉', '眯眼', '眼神', '目光', '嘴角', '瞳孔',
  '沉默', '片刻', '随即', '旋即', '下一秒', '下一刻', '深吸', '叹气', '点头', '摇头',
];

function extractSnippet(text: string, index: number, len: number): string {
  const start = Math.max(0, index - 10);
  const end = Math.min(text.length, index + len + 14);
  const prefix = start > 0 ? '…' : '';
  const suffix = end < text.length ? '…' : '';
  return `${prefix}${text.slice(start, end).replace(/\s+/g, ' ')}${suffix}`;
}

/**
 * 扫描本章重复 >= minCount 次的高频词/口癖词
 */
export function scanHighFreqWords(
  rawText: string,
  minCount: number = 4,
  limit: number = 15,
): HighFreqWordHit[] {
  const text = String(rawText || '');
  if (text.length < 40) return [];

  const counts = new Map<string, { count: number; firstIdx: number }>();

  // 1. 先扫网文高频口癖词词典
  for (const w of CRUTCH_WORDS) {
    let idx = 0;
    let c = 0;
    let firstIdx = -1;
    while ((idx = text.indexOf(w, idx)) !== -1) {
      if (firstIdx === -1) firstIdx = idx;
      c += 1;
      idx += w.length;
    }
    if (c >= minCount) {
      counts.set(w, { count: c, firstIdx });
    }
  }

  // 2. 再扫正文 2 字中文高频重叠词（排除虚词与标点跨段）
  const segs = text.split(/[^\u4e00-\u9fa5]+/).filter((s) => s.length >= 2);
  const bigramCounts = new Map<string, number>();
  for (const seg of segs) {
    for (let i = 0; i <= seg.length - 2; i++) {
      const bi = seg.slice(i, i + 2);
      if (STOP_WORDS.has(bi) || bi[0] === bi[1]) continue;
      bigramCounts.set(bi, (bigramCounts.get(bi) || 0) + 1);
    }
  }

  for (const [word, count] of bigramCounts.entries()) {
    if (count < minCount + 2) continue; // 普通二字词阈值略高（>=6），减少误报
    if (counts.has(word)) continue;
    // 若已被更长的口癖词包含则跳过
    let covered = false;
    for (const existing of counts.keys()) {
      if (existing.length > word.length && existing.includes(word)) {
        covered = true;
        break;
      }
    }
    if (covered) continue;
    const firstIdx = text.indexOf(word);
    counts.set(word, { count, firstIdx: firstIdx >= 0 ? firstIdx : 0 });
  }

  return Array.from(counts.entries())
    .map(([word, info]) => ({
      word,
      count: info.count,
      snippet: extractSnippet(text, info.firstIdx, word.length),
    }))
    .sort((a, b) => b.count - a.count || a.word.localeCompare(b.word))
    .slice(0, limit);
}

function parseChapterNo(ch: LocalChapterBrief): number | null {
  if (typeof ch.chapterNum === 'number' && Number.isFinite(ch.chapterNum) && ch.chapterNum > 0) {
    return Math.floor(ch.chapterNum);
  }
  const m = String(ch.title || '').match(/第\s*(\d+)\s*[章节回]/);
  if (m) return Number(m[1]);
  return null;
}

function normalizeGender(raw?: string): 'male' | 'female' | null {
  const g = String(raw || '').trim().toLowerCase();
  if (!g) return null;
  if (g === '男' || g === 'male' || g === 'm' || g.includes('男性')) return 'male';
  if (g === '女' || g === 'female' || g === 'f' || g.includes('女性')) return 'female';
  return null;
}

function isDeceasedCharacter(ch: LocalCharacterBrief): boolean {
  const combined = `${ch.status || ''} ${ch.description || ''}`;
  return /(?:已故|已死|身亡|阵亡|殒命|去世|毙命|死去|死亡)/.test(combined);
}

/**
 * 纯本地 0 成本防吃书初筛（5 类缺陷）
 */
export function scanLocalConsistency(params: {
  currentText: string;
  currentChapterNo?: number;
  chapters?: LocalChapterBrief[];
  characters?: LocalCharacterBrief[];
}): LocalConsistencyReport {
  const text = String(params.currentText || '');
  const chapters = Array.isArray(params.chapters) ? params.chapters : [];
  const characters = Array.isArray(params.characters) ? params.characters : [];

  const highFreqWords = scanHighFreqWords(text, 4, 15);
  const issues: LocalConsistencyIssue[] = [];

  // 1. 章节编号断层
  const numbered = chapters
    .map((ch) => ({ ch, num: parseChapterNo(ch) }))
    .filter((item): item is { ch: LocalChapterBrief; num: number } => item.num !== null)
    .sort((a, b) => a.num - b.num);

  for (let i = 1; i < numbered.length; i++) {
    const prev = numbered[i - 1];
    const curr = numbered[i];
    if (curr.num - prev.num > 1) {
      const missingFrom = prev.num + 1;
      const missingTo = curr.num - 1;
      const missingDesc =
        missingFrom === missingTo ? `第 ${missingFrom} 章` : `第 ${missingFrom}–${missingTo} 章`;
      issues.push({
        id: `gap-${prev.num}-${curr.num}`,
        kind: 'chapter_gap',
        severity: 'warning',
        title: `章节编号断层：缺少${missingDesc}`,
        detail: `目录从「${prev.ch.title}」直接跳到「${curr.ch.title}」`,
        chapterId: curr.ch.id,
        chapterNo: curr.num,
      });
    }
  }

  // 2. 章节重名
  const titleMap = new Map<string, LocalChapterBrief[]>();
  for (const ch of chapters) {
    const cleanTitle = String(ch.title || '').trim();
    if (!cleanTitle) continue;
    const list = titleMap.get(cleanTitle) || [];
    list.push(ch);
    titleMap.set(cleanTitle, list);
  }
  for (const [title, list] of titleMap.entries()) {
    if (list.length > 1) {
      issues.push({
        id: `dup-title-${title}`,
        kind: 'duplicate_title',
        severity: 'warning',
        title: `章节重名：「${title}」出现 ${list.length} 次`,
        detail: '建议区分章节标题，避免目录与投稿分卷混淆',
        chapterId: list[1].id,
      });
    }
  }

  // 角色相关检查（错名 / 性别错位 / 已故复现）
  const knownNames = new Set(
    characters.map((c) => String(c.name || '').trim()).filter((n) => n.length >= 2),
  );
  const validChars = characters.filter((c) => String(c.name || '').trim().length >= 2);

  if (text.length >= 20 && validChars.length > 0) {
    // 3. 疑似错名（同姓且仅末尾 1 字不同的形近名，且变体不在角色库中）
    const seenTypoPairs = new Set<string>();
    for (const ch of validChars) {
      const name = ch.name.trim();
      if (!/^[\u4e00-\u9fa5]{2,3}$/.test(name)) continue;
      if (!text.includes(name)) continue; // 本章未出场该角色不报
      const prefix = name.slice(0, name.length - 1);
      const lastChar = name[name.length - 1];
      const regex = new RegExp(`${prefix}([\u4e00-\u9fa5])`, 'g');
      let m: RegExpExecArray | null;
      while ((m = regex.exec(text)) !== null) {
        const candidate = `${prefix}${m[1]}`;
        if (m[1] === lastChar) continue;
        if (knownNames.has(candidate)) continue;
        // 排除明显动词/助词组合（如「林尘的」「林的」）
        if (/[的了着过在是和与向对把被给让从往说看问道笑走站坐]/.test(m[1])) continue;
        // 仅当该疑似错名在本章出现 >= 1 次且后面紧跟动作/称谓/标点时提示
        const afterChar = text[m.index + candidate.length] || '';
        if (!/[，。！？、：；“”\s说看问道笑走站坐回转身抬微冷沉]/.test(afterChar)) continue;
        const pairKey = `${name}->${candidate}`;
        if (seenTypoPairs.has(pairKey)) continue;
        seenTypoPairs.add(pairKey);
        issues.push({
          id: `typo-${pairKey}`,
          kind: 'name_typo',
          severity: 'warning',
          title: `疑似错名：「${candidate}」（角色库为「${name}」）`,
          detail: `本章同时出现「${name}」与未建档的「${candidate}」，请确认是否笔误`,
          chapterNo: params.currentChapterNo,
          snippet: extractSnippet(text, m.index, candidate.length),
        });
      }
    }

    // 4. 性别代词错位
    for (const ch of validChars) {
      const name = ch.name.trim();
      const gender = normalizeGender(ch.gender);
      if (!gender) continue;
      const wrongPronoun = gender === 'male' ? '她' : '他';
      const rightPronoun = gender === 'male' ? '他' : '她';
      const regex = new RegExp(`${name}[^。！？\n]{0,14}?${wrongPronoun}`, 'g');
      const match = regex.exec(text);
      if (match) {
        // 如果片段里夹杂了另一个已知角色名，跳过避免误报
        const seg = match[0];
        const hasOtherChar = validChars.some(
          (other) => other.name.trim() !== name && seg.includes(other.name.trim()),
        );
        if (!hasOtherChar) {
          issues.push({
            id: `gender-${name}`,
            kind: 'gender_mismatch',
            severity: 'error',
            title: `性别代词疑似错位：「${name}」后出现「${wrongPronoun}」`,
            detail: `角色档案性别为「${gender === 'male' ? '男' : '女'}」，通常应使用「${rightPronoun}」`,
            chapterNo: params.currentChapterNo,
            snippet: extractSnippet(text, match.index, seg.length),
          });
        }
      }
    }

    // 5. 已故角色复现（排除回忆/遗物语境）
    const flashbackPattern = /(?:回忆|想起|当年|生前|遗物|遗言|墓前|坟前|祭拜|忌日|曾经|梦中|梦到)/;
    for (const ch of validChars) {
      if (!isDeceasedCharacter(ch)) continue;
      const name = ch.name.trim();
      let idx = text.indexOf(name);
      while (idx !== -1) {
        const ctx = text.slice(Math.max(0, idx - 24), Math.min(text.length, idx + name.length + 24));
        if (!flashbackPattern.test(ctx)) {
          issues.push({
            id: `deceased-${name}`,
            kind: 'deceased_reappear',
            severity: 'error',
            title: `已故角色复现：「${name}」`,
            detail: '角色库标记该角色已故，且当前上下文未见回忆/生前提示，请核对是否吃书',
            chapterNo: params.currentChapterNo,
            snippet: extractSnippet(text, idx, name.length),
          });
          break;
        }
        idx = text.indexOf(name, idx + name.length);
      }
    }
  }

  return { highFreqWords, issues };
}
