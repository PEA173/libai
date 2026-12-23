/**
 * tagRecommendBasis - AI 推荐流派与标签的「依据」收集
 *
 * 用户 2026-12-22 问：推荐能否结合 AI 自由发散 / 百书熔炼选择的书籍。
 * 现状核查：推荐走 generateStageStrict('category')，上下文 sources_text
 * 本就带 source_cards（扫榜/拆书卡、灵感/脑洞卡），但有三处缺口：
 * 1. 百书熔炼选的源书只存在 fusion 会话资产里，不进 source_cards，
 *    推荐时模型根本不知道选了哪几本；
 * 2. 没给模型「必须结合已选书、逐项标注依据」的指令，带了也白带；
 * 3. 界面不告诉用户这次到底结合了什么，没选书也装作结合了。
 *
 * 本工具把三类依据收齐：参考书（来源卡 + 熔炼会话源书名/拍板）、
 * 自由发散选题方向（ai_ideation/灵感卡），拼成给模型的依据段与
 * 给用户看的一行明示。熔炼资产正文是源书章节原文，**绝不带入**
 * （正文不自动进模型），只带书名与拍板结论。
 */

export interface RecommendBasisBook {
  title: string;
  category?: string;
  tags: string[];
  /** 拆书基因摘要：题材赛道/主线/手法/金手指/套路标签，有什么带什么 */
  genes: string[];
  origin: 'source_card' | 'fusion';
}

export interface RecommendBasis {
  books: RecommendBasisBook[];
  /** 自由发散已定选题方向（标题 + 摘要） */
  ideations: Array<{ title: string; excerpt: string }>;
  /** 熔炼已拍板结论（采纳/改写的机制描述） */
  fusionDecisions: string[];
  /** 熔炼已挑定候选书名 */
  pickedTitle?: string;
  hasBasis: boolean;
  /** 给用户看的一行明示 */
  summary: string;
  /** 给模型的依据段（含逐项标注指令）；无依据时明示仅按分类推荐 */
  promptText: string;
}

function str(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

function strList(v: unknown, cap = 8): string[] {
  if (!Array.isArray(v)) return [];
  return v.map((x) => String(x ?? '').trim()).filter(Boolean).slice(0, cap);
}

/** 拆书卡 → 基因摘要（只取结构化结论，不取正文） */
function genesOfDeconCard(card: Record<string, any>): string[] {
  const genes: string[] = [];
  const report = card?.coverage?.report ?? {};
  const track = str(report.genre_track || report.genreTrack);
  if (track) genes.push(`题材赛道：${track}`);
  const oneLine = str(report.one_line_story || report.oneLineStory);
  if (oneLine) genes.push(`主线：${oneLine.slice(0, 80)}`);
  const rawTech = report.reusable_techniques || report.reusableTechniques || [];
  const techniques = (Array.isArray(rawTech) ? rawTech : [])
    .map((t: unknown) =>
      typeof t === 'string' ? t : str((t as { label?: string })?.label),
    )
    .filter(Boolean)
    .slice(0, 5);
  if (techniques.length) genes.push(`可复用手法：${techniques.join('、')}`);
  const gf = report.golden_finger || report.goldenFinger;
  if (gf && str(gf.name) && gf.name !== '无') genes.push(`金手指：${str(gf.name)}`);
  const trope = Array.isArray(card?.genes?.trope_tags) ? card.genes.trope_tags : [];
  const tropeLabels = trope
    .map((x: any) => str(x?.label))
    .filter(Boolean)
    .slice(0, 6);
  if (tropeLabels.length) genes.push(`套路标签：${tropeLabels.join('、')}`);
  return genes;
}

export interface FusionSessionLike {
  assets?: Array<Record<string, any>>;
  decisions?: Array<Record<string, any>>;
  source_titles?: string[];
  picked_title?: string;
}

/**
 * 收集推荐依据。fusionSession 由调用方按 ai_content.fusion_session_id
 * 拉取后传入（拉不到传 null，熔炼选书就不计入，summary 如实反映）。
 */
export function collectRecommendBasis(
  project: { ai_content?: Record<string, any> | null },
  fusionSession?: FusionSessionLike | null,
): RecommendBasis {
  const cards: Array<Record<string, any>> = Array.isArray(project.ai_content?.source_cards)
    ? project.ai_content.source_cards
    : [];

  const byTitle = new Map<string, RecommendBasisBook>();
  const ideations: RecommendBasis['ideations'] = [];

  for (const card of cards) {
    if (card?.type === 'ranking' || card?.type === 'book_analysis') {
      const title = str(card.book_title);
      if (!title) continue;
      const slot = byTitle.get(title) ?? {
        title,
        tags: [],
        genes: [],
        origin: 'source_card' as const,
      };
      if (card.type === 'ranking') {
        if (str(card.category)) slot.category = str(card.category);
        slot.tags = Array.from(new Set([...slot.tags, ...strList(card.tags)]));
      } else {
        slot.genes = Array.from(new Set([...slot.genes, ...genesOfDeconCard(card)]));
      }
      byTitle.set(title, slot);
    } else if (card?.type === 'ai_ideation' || card?.type === 'inspiration') {
      const title = str(card.title);
      const excerpt = str(card.content).slice(0, 160);
      if (title || excerpt) ideations.push({ title: title || '选题方向', excerpt });
    }
  }

  // 百书熔炼选的源书：只带书名，资产正文是章节原文绝不带入
  const fusionDecisions: string[] = [];
  let pickedTitle: string | undefined;
  if (fusionSession) {
    const titles = new Set<string>(strList(fusionSession.source_titles, 10));
    for (const asset of fusionSession.assets ?? []) {
      const t = str(asset?.source_work_title);
      if (t) titles.add(t);
    }
    for (const title of titles) {
      if (!byTitle.has(title)) {
        byTitle.set(title, { title, tags: [], genes: [], origin: 'fusion' });
      }
    }
    for (const d of fusionSession.decisions ?? []) {
      if (d?.verdict === 'reject') continue;
      const text = str(d?.chosen) || str(d?.topic);
      if (text) fusionDecisions.push(text.slice(0, 100));
    }
    pickedTitle = str(fusionSession.picked_title) || undefined;
  }

  const books = [...byTitle.values()].slice(0, 8);
  const pickedIdeations = ideations.slice(0, 5);
  const hasBasis = books.length > 0 || pickedIdeations.length > 0 || fusionDecisions.length > 0;

  const summary = hasBasis
    ? [
        books.length ? `已结合参考书 ${books.map((b) => `《${b.title}》`).join('、')}` : '',
        pickedIdeations.length ? `选题方向 ${pickedIdeations.length} 条` : '',
        fusionDecisions.length ? `熔炼拍板 ${fusionDecisions.length} 条` : '',
      ]
        .filter(Boolean)
        .join(' · ')
    : '未选参考书、未定选题方向：本次仅按频道/分类推荐。先在下方百书熔炉选参考书，或 AI 自由发散定选题方向，推荐更准。';

  const lines: string[] = [];
  if (hasBasis) {
    lines.push('【推荐依据：作者已选的参考书与选题方向，必须结合】');
    for (const b of books) {
      const bits = [
        b.category ? `分类：${b.category}` : '',
        b.tags.length ? `标签：${b.tags.join('、')}` : '',
        ...b.genes,
        b.origin === 'fusion' && !b.category && !b.tags.length && !b.genes.length
          ? '（百书熔炼已选源书，仅有书名）'
          : '',
      ].filter(Boolean);
      lines.push(`- 参考书《${b.title}》${bits.length ? `（${bits.join('；')}）` : ''}`);
    }
    for (const idea of pickedIdeations) {
      lines.push(`- 选题方向「${idea.title}」${idea.excerpt ? `：${idea.excerpt}` : ''}`);
    }
    for (const d of fusionDecisions.slice(0, 5)) {
      lines.push(`- 熔炼已拍板：${d}`);
    }
    if (pickedTitle) lines.push(`- 熔炼已挑定候选：《${pickedTitle}》`);
    lines.push(
      '要求：3 套方案的流派与标签必须能追溯到上面的参考书基因或选题方向，不要只按分类泛推。'
        + '每套方案在 JSON 里加 "basis" 数组，逐项写清依据，格式「流派/标签名 ← 《参考书名》或选题方向的什么基因」'
        + '（如「词条合成 ← 《残骸词条合成》的金手指基因」）；实在追溯不到的项 basis 里写「分类通用」，不许编造来源书。',
    );
  } else {
    lines.push(
      '【推荐依据】作者尚未选参考书、未定选题方向，本次仅按频道/分类推荐；'
        + 'basis 数组逐项写「流派/标签名 ← 分类通用」，不许编造参考书来源。',
    );
  }

  return {
    books,
    ideations: pickedIdeations,
    fusionDecisions,
    pickedTitle,
    hasBasis,
    summary,
    promptText: lines.join('\n'),
  };
}

/** 模型返回的 scheme.basis 归一化（数组或字符串都认，截断防刷屏） */
export function parseSchemeBasis(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.map((x) => String(x ?? '').trim()).filter(Boolean).slice(0, 8)
      .map((s) => s.slice(0, 80));
  }
  if (typeof raw === 'string' && raw.trim()) {
    return raw.split(/[；;\n]+/).map((s) => s.trim()).filter(Boolean).slice(0, 8)
      .map((s) => s.slice(0, 80));
  }
  return [];
}
