import React, { useState, useCallback, useRef, useEffect, useMemo } from 'react';
import { Card, Button, Tag, Typography, Collapse, message } from 'antd';
import {
  DEFAULT_REFINE_DIMS, REFINE_DIM_DEFS,
  buildBookDimSections, buildBookHeadline,
  resolveBookDims, type BookDimOverrides, type DimSection, type RefineDim,
} from '@/lib/deconDimensions';
import { clipWithEllipsis } from '@/lib/textClip';
import {
  BulbOutlined,
  RiseOutlined,
  BookOutlined,
  FileTextOutlined,
  ThunderboltOutlined,
  EditOutlined,
} from '@ant-design/icons';
import { CREATION_SOURCE_MAP } from '@/constants/creationSources';
import type { IncubationProject, CreationSourceKey } from '@/types/incubation';
import { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
/* 各来源专属处理器（内嵌到创作来源阶段，替代「处理 / 补充」外链窗口） */
import InspirationIdeationWorkbench from '@/views/incubation/InspirationIdeationWorkbench';
import RankingSourceLink from '@/views/incubation/RankingSourceLink';
import BookAnalysisSourceProcessor from '@/views/incubation/BookAnalysisSourceProcessor';
import InspirationSourceProcessor from '@/views/incubation/InspirationSourceProcessor';
import AIIdeationSourceProcessor from '@/views/incubation/AIIdeationSourceProcessor';
import AutoIncubationPanel from '@/components/incubation/AutoIncubationPanel';
import { readInsightSource } from '@/utils/insightSource';
import { shouldAutoCompleteSource } from '@/utils/incubationAdaptive';
import InsightReportSourcePanel from './InsightReportSourcePanel';

const { Text, Paragraph } = Typography;

interface SourceStagePanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
  onNavigate?: (stage: IncubationProject['current_stage']) => void;
  /** 左侧来源区选中的来源 → 滚动定位到工作区中对应来源卡片并高亮 */
  activeSourceKey?: string | null;
  /**
   * 已选来源数量上抛（合并双层标题后，数量展示在外层阶段标题旁，
   * 例如「创作来源 [3 个来源]」，不再单独渲染一层「本次创作来源 (N)」）
   */
  onSourceCountChange?: (count: number) => void;
}

const SOURCE_TYPE_ICONS: Record<string, React.ReactNode> = {
  inspiration_ideation: <BulbOutlined style={{ color: 'var(--ds-primary)', fontSize: 16 }} />,
  ranking: <RiseOutlined style={{ color: 'var(--ds-warning)', fontSize: 16 }} />,
  book_analysis: <BookOutlined style={{ color: 'var(--ds-info)', fontSize: 16 }} />,
  inspiration: <BulbOutlined style={{ color: 'var(--ds-primary)', fontSize: 16 }} />,
  ai_ideation: <BulbOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />,
  fusion: <ThunderboltOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />,
};

/** 各来源专属处理器注册表：创作来源阶段直接内嵌渲染，用户不必跳离编辑器 */
const SOURCE_PROCESSOR_REGISTRY: Record<
  string,
  React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>
> = {
  inspiration_ideation: InspirationIdeationWorkbench as React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>,
  ranking: RankingSourceLink as React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>,
  book_analysis: BookAnalysisSourceProcessor as React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>,
  // 旧键兼容（已合并至「灵感构思」，仅历史项目可能残留）
  inspiration: InspirationSourceProcessor as React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>,
  ai_ideation: AIIdeationSourceProcessor as React.FC<{ sourceKey: CreationSourceKey; onComplete?: () => void; project: IncubationProject }>,
};

function getSourceContent(project: IncubationProject, sourceKey: CreationSourceKey): { draft?: string; fields?: Record<string, unknown> } {
  const sourceContent = project.stage_contents?.source;
  if (!sourceContent) return {};
  
  const fields = sourceContent.fields || {};
  const sourceData = fields[sourceKey];
  
  if (typeof sourceData === 'string') {
    try {
      return JSON.parse(sourceData);
    } catch {
      return { draft: sourceData };
    }
  }
  return sourceData as { draft?: string; fields?: Record<string, unknown> } || {};
}

function getSourceDisplayContent(project: IncubationProject, sourceKey: CreationSourceKey): string {
  const content = getSourceContent(project, sourceKey);
  
  if (content.draft) return content.draft;
  
  if (content.fields) {
    return Object.entries(content.fields)
      .filter(([, v]) => typeof v === 'string' && v.trim())
      .map(([k, v]) => `${k}: ${v}`)
      .join('\n');
  }
  
  // sources_text is stored in ai_content (either top-level ai_content.sources_text or ai_content.source.sources_text)
  const aiContent = project.ai_content as Record<string, any> | undefined;
  const aiSourcesText = (aiContent?.sources_text || aiContent?.source?.sources_text || '') as string;
  if (aiSourcesText) {
    const lines = aiSourcesText.split('\n\n');
    const sourceLines = lines.filter((line: string) => 
      line.includes(`[${CREATION_SOURCE_MAP[sourceKey]?.title || sourceKey}]`)
    );
    if (sourceLines.length > 0) return sourceLines.join('\n\n');
  }
  
  return '';
}


export const SourceStagePanel: React.FC<SourceStagePanelProps> = ({ project, isDark, autoSave, activeSourceKey, onSourceCountChange }) => {
  // 历史兼容：fusion 已并入灵感构思，旧项目里的独立 fusion 来源不再渲染；
  // 单来源免选：未选来源的旧项目直接默认「百书熔炉 · 灵感工作台」，不再要求用户三选一。
  const rawSelectedSources = (project.selected_sources ?? []).filter((s) => s !== 'fusion');
  const selectedSources = rawSelectedSources.length > 0
    ? rawSelectedSources
    : (['inspiration_ideation'] as CreationSourceKey[]);

  const [refineDims] = useState<RefineDim[]>(() => {
    try {
      const raw = localStorage.getItem('refine_dims_v1');
      const arr = raw ? JSON.parse(raw) : null;
      if (!Array.isArray(arr)) return DEFAULT_REFINE_DIMS;
      return arr.filter((k: string) => REFINE_DIM_DEFS.some((d) => d.key === k)) as RefineDim[];
    } catch (err) {
      console.warn('[来源提炼] 维度偏好读取失败，用默认勾选:', err);
      return DEFAULT_REFINE_DIMS;
    }
  });
  const bookDimOverrides = (project.ai_content?.source_card_dims ?? null) as
    | BookDimOverrides
    | null;

  // ===== 来源提炼：素材选择（书籍情报按书合并 / 灵感卡 / AI脑洞卡 / 用户上传） =====
  interface MaterialItem {
    id: string;
    type: string;
    title: string;
    content: string;
    /** V26.5: 书级合并选项的展示标签（如 ['扫榜书','拆书分析']），非书类素材为空 */
    tagLabels?: string[];
    /** 交接卡产物计数用：该选项是否含扫榜市场情报 / 拆书结构情报 */
    hasRanking?: boolean;
    hasDecon?: boolean;
    /** 送 AI 时的类型前缀（合并书选项用「书籍情报」） */
    label?: string;
    /** V26.6: 稀有度（按拆书资产丰富度自动评定：SSR/SR/R） */
    rarity?: string;
    /** V26.9: 书级选项的维度切片（供预算裁剪与投喂说明用），非书类为 undefined */
    dimSections?: DimSection[];
    /** 总纲行（一本书一行，置顶给模型当索引） */
    headline?: string;
    /** 本书情报来源标注 */
    originNote?: string;
    /** 原始拆书来源标识（'ranking' | 'upload'），供交接卡与工作台统计产物数量 */
    origin?: string;
    /** V26.9: 本书实际生效的维度（本书覆写 > 全局勾选） */
    effectiveDims?: RefineDim[];
  }


/** 结构化素材卡 → 可读文本（按类型展开关键信息） */
  const cardToText = useCallback((c: Record<string, any>): string => {
    if (c.type === 'ranking') {
      const bits = [
        c.book_author ? `作者：${c.book_author}` : '',
        c.category ? `分类：${c.category}` : '',
        c.words ? `${c.words} 字` : '',
        c.heat ? `热度 ${c.heat}` : '',
        Array.isArray(c.tags) && c.tags.length ? `标签：${c.tags.join('、')}` : '',
      ].filter(Boolean);
      return `《${c.book_title ?? '未命名'}》${bits.length ? `（${bits.join('；')}）` : ''}\n简介：${c.description || '无'}`;
    }
    if (c.type === 'book_analysis') {
      // V26.5: 结构化提炼替代 genes JSON 倾倒——可复用手法/金手指/爽点公式
      // 才是来源提炼真正吃得下的情报；genes 原始 JSON 对模型是噪声
      const cov = c.coverage || {};
      const report = cov.report || {};
      const rawTech = report.reusable_techniques || report.reusableTechniques || [];
      const techniques = (Array.isArray(rawTech) ? rawTech : [])
        .map((t: unknown) => (typeof t === 'string' ? t : `${(t as { label?: string })?.label ?? ''}（${(t as { dimension?: string })?.dimension ?? ''}）`))
        .filter(Boolean)
        .slice(0, 10);
      const gf = report.golden_finger || report.goldenFinger;
      const cpf = report.cool_point_formula || report.coolPointFormula;
      const pacing = cov.pacing || {};
      const originLabel = c.origin === 'ranking' ? '来源：AI 扫榜拆书' : '来源：用户上传拆书';
      // V27: 拆书范围随卡展示——同一本书多段范围各自成卡，投喂时可区分（如 第 1-100 章）
      const rangeLabel = c.range_label || c.rangeLabel;
      const parts: string[] = [originLabel + (rangeLabel ? `（${rangeLabel}）` : '')];
      if (report.genre_track || report.genreTrack) parts.push(`题材赛道：${report.genre_track || report.genreTrack}`);
      if (report.one_line_story || report.oneLineStory) parts.push(`主线：${report.one_line_story || report.oneLineStory}`);
      if (techniques.length) parts.push(`可复用手法：${techniques.join(' / ')}`);
      if (gf && gf.name && gf.name !== '无') {
        parts.push(`金手指：${gf.name}（机制: ${gf.mechanism || '未写'}；代价: ${gf.cost_limit || gf.costLimit || '未写'}；升级: ${gf.upgrade_path || gf.upgradePath || '未写'}）`);
      }
      if (cpf && (cpf.trigger_pattern || cpf.triggerPattern)) {
        parts.push(`爽点公式：${cpf.trigger_pattern || cpf.triggerPattern}${cpf.interval ? `（${cpf.interval}）` : ''}`);
      }
      const coolChapters = pacing.cool_point_chapters || [];
      if (Array.isArray(coolChapters) && coolChapters.length) {
        parts.push(`爽点节奏：约每 ${pacing.avg_cool_interval ?? '?'} 章一次（爽点章：${coolChapters.slice(0, 12).join('、')}）`);
      }
      // V26.6: 剧情事件卡——桥段级借鉴的直接载体
      const eventCards = cov.eventCards ?? cov.event_cards ?? [];
      if (Array.isArray(eventCards) && eventCards.length) {
        parts.push(
          '剧情事件：' +
            eventCards.slice(0, 8).map((ev: { stage?: string; title?: string; scale?: string; storyline?: string }) => (
              `${ev.stage || '事件'}「${ev.title}」（${ev.scale || ''}）${ev.storyline ? `：${clipWithEllipsis(ev.storyline, 120)}` : ''}`
            )).join('；'),
        );
      }
      if (parts.length > 1) {
        return `《${c.book_title ?? c.book_id ?? '未命名'}》${parts.join('\n')}`;
      }
      // 旧卡无 coverage：回退 genes 摘要
      let genes = '';
      try { genes = JSON.stringify(c.genes ?? ''); } catch { genes = ''; }
      return `《${c.book_title ?? c.book_id ?? '未命名'}》拆书结果：${genes || '（无结果）'}`;
    }
    return `${c.title ?? '未命名'}：${c.content ?? ''}`;
  }, []);

  /** 全部可选素材（来自项目 source_cards）。
   *  V26.5: **一本书 = 一个选项**——同一本书的「扫榜书 + 拆书分析」合并为一个
   *  书级选项（id=book:书名），勾选语义是「要不要参考这本书」而非碎片类型；
   *  组内拆书卡若有多张（重复拆/上传+扫榜各一张），取带结构化 coverage 的最新一张。
   *  灵感/上传等非书类素材保持独立选项与原顺序。 */
  const materials: MaterialItem[] = useMemo(() => {
    const cards = (project.ai_content?.source_cards ?? []) as Record<string, any>[];
    const bookGroups = new Map<string, Array<{ card: Record<string, any>; idx: number }>>();
    const others: Array<{ card: Record<string, any>; idx: number }> = [];
    cards.forEach((c: Record<string, any>, idx: number) => {
      const bookKey = String(c?.book_title || '').trim();
      if ((c?.type === 'ranking' || c?.type === 'book_analysis') && bookKey) {
        const arr = bookGroups.get(bookKey) ?? [];
        arr.push({ card: c, idx });
        bookGroups.set(bookKey, arr);
      } else {
        others.push({ card: c, idx });
      }
    });
    const out: MaterialItem[] = [];
    bookGroups.forEach((items) => {
      const rankingCard = items.map((x) => x.card).find((c) => c.type === 'ranking');
      // 拆书卡择优：带 coverage.report 的优先（结构化情报），否则取最新一张
      const deconCards = items.map((x) => x.card).filter((c) => c.type === 'book_analysis');
      const deconCard = deconCards.length
        ? [...deconCards].sort((a, b) => {
            const score = (c: Record<string, any>) => ((c?.coverage?.report ? 2 : 0) + (String(c?.added_at || '').length ? 1 : 0));
            return score(b) - score(a);
          })[0]
        : null;
      const parts: string[] = [];
      const tagLabels: string[] = [];
      const title = rankingCard?.book_title || deconCard?.book_title || '未命名书籍';
      if (rankingCard) tagLabels.push('扫榜书');
      if (deconCard) tagLabels.push('拆书分析');
      // V26.9: 按用户勾选的维度分节装配（过去这里是「市场情报 + 拆书结构」两段硬编码，
      // 卡里其余 8 类维度压根没送进提炼）
      const effectiveDims = resolveBookDims(title, refineDims, bookDimOverrides);
      const dimSections = buildBookDimSections(rankingCard, deconCard, effectiveDims);
      if (deconCard) {
        parts.push(deconCard.origin === 'ranking' ? '来源：AI 扫榜拆书' : '来源：用户上传拆书');
      }
      for (const s of dimSections) parts.push(`〔${s.label}〕${s.text}`);
      if (!dimSections.length) parts.push(`《${title}》（所选维度在本书均无数据）`);
      // V26.6: 拆解完整度（不是品质评级）：事件卡+结构报告=拆得全；仅结构报告=拆了结构；只有要点=只有要点
      const evN = deconCard ? ((deconCard.coverage?.eventCards ?? deconCard.coverage?.event_cards ?? []).length) : 0;
      const deconTechN = deconCard
        ? ((deconCard.coverage?.report?.reusable_techniques ?? deconCard.coverage?.report?.reusableTechniques ?? []) as unknown[]).length
        : 0;
      const rarity = !deconCard ? undefined : (evN > 0 && deconTechN > 0 ? '拆得全' : deconTechN > 0 ? '拆了结构' : '只有要点');
      out.push({
        id: `book:${title}`,
        type: rankingCard ? 'ranking' : 'book_analysis',
        title,
        content: parts.join('\n'),
        tagLabels,
        hasRanking: !!rankingCard,
        hasDecon: !!deconCard,
        label: '书籍情报',
        rarity,
        dimSections,
        headline: buildBookHeadline(title, rankingCard, deconCard),
        originNote: deconCard
          ? (deconCard.origin === 'ranking' ? 'AI 扫榜拆书' : '用户上传拆书')
          : '未拆书·仅标题参考',
        origin: deconCard?.origin,
        effectiveDims,
      });
    });
    for (const { card: c, idx } of others) {
      out.push({
        id: c.id ?? `${c.type}_${idx}`,
        type: c.type ?? 'inspiration',
        title: c.title ?? '未命名素材',
        content: cardToText(c),
      });
    }
    return out;
  }, [project.ai_content, cardToText, refineDims, bookDimOverrides]);

  // 批4C 自适应：来源已有产出素材即自动标已处理，不再等作者手动点「确认完成」；
  // 无产出仍走手动「确认跳过」，不冒充已产出。每来源只自动写一次。
  const autoCompletedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const status = project.source_processing_status ?? {};
    const next = { ...status };
    let changed = false;
    for (const key of selectedSources) {
      const produced = materials.filter((m) => {
        if (key === 'inspiration_ideation') return m.type === 'inspiration' || m.type === 'ai_ideation';
        if (key === 'ranking') return m.hasRanking || m.type === 'ranking' || m.origin === 'ranking';
        if (key === 'book_analysis') return Boolean(m.hasDecon && m.origin !== 'ranking') || (m.type === 'book_analysis' && m.origin !== 'ranking');
        return false;
      }).length;
      if (shouldAutoCompleteSource(produced, status[key] === 'completed') && !autoCompletedRef.current.has(key)) {
        autoCompletedRef.current.add(key);
        next[key] = 'completed';
        changed = true;
      }
    }
    if (changed) autoSave.schedule({ source_processing_status: next }, { flush: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [materials, selectedSources, project.source_processing_status]);

  // 来源数量上抛到外层阶段标题（双层标题合并后由外层统一展示）
  useEffect(() => {
    onSourceCountChange?.(selectedSources.length);
  }, [selectedSources.length, onSourceCountChange]);

  const sourceCardRefs = useRef<Record<string, HTMLDivElement | null>>({});
  /** 左侧来源区选中 → 滚动定位到对应来源工作台并短暂高亮 */
  const activeSourceTimer = useRef<number | null>(null);
  const [highlightKey, setHighlightKey] = useState<string | null>(null);
  /** 「来源提炼与自动孵化」折叠区是否展开（交接卡「去生成」会自动展开并定位） */
  const [advOpen, setAdvOpen] = useState(false);
  // 解读来源项目：创作来源就是那份报告 —— 不再默认渲染百书熔炉 / 灵感工作台，
  // 换成「报告来源」面板（可查看完整报告；百书熔炉折叠为「改用」入口）。
  const insightSourced = readInsightSource(project).sourced;
  /**
   * 各来源工作台的展开状态：默认只展开第一个未完成的来源。
   * 三个工作台全铺开会让来源页信息过载（每个都带自己的控件与列表），
   * 这里改为「摘要行 + 按需展开」，首屏只看到来源名/状态/产出数量。
   */
  const [openSources, setOpenSources] = useState<Record<string, boolean>>(() => {
    const firstPending = selectedSources.find(
      (k) => project.source_processing_status?.[k as CreationSourceKey] !== 'completed'
    );
    return firstPending ? { [firstPending]: true } : { [selectedSources[0]]: true };
  });
  const toggleSource = (key: string) =>
    setOpenSources((prev) => ({ ...prev, [key]: !prev[key] }));
  useEffect(() => {
    if (!activeSourceKey) return;
    focusSourceCard(activeSourceKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSourceKey]);

  /** 滚动定位到某个来源工作台并短暂高亮（交接卡「去补充」与左侧来源区共用） */
  function focusSourceCard(key: string) {
    // 跳转即展开：交接卡「去补充」/ 左侧来源区选中 都直接可用
    setOpenSources((prev) => (prev[key] ? prev : { ...prev, [key]: true }));
    // Collapse 展开后才有 DOM，等一帧再定位
    setTimeout(() => {
      const el = sourceCardRefs.current[key];
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }, 60);
    setHighlightKey(key);
    if (activeSourceTimer.current) window.clearTimeout(activeSourceTimer.current);
    activeSourceTimer.current = window.setTimeout(() => setHighlightKey(null), 1800);
  }

  const handleOpenSourceProcessor = (sourceKey: CreationSourceKey) => {
    const paths: Record<string, string> = {
      inspiration_ideation: '/inspirations',
      ranking: '/ranking',
      book_analysis: '/inspirations', // Expand later with dedicated page
    };
    const path = paths[sourceKey] || '/inspirations';
    window.open(path, '_blank');
  };

  /** 来源处理器完成/跳过：手动确认记录。产出计数按素材自动算，
   *  手动确认但无产出时界面标「已确认跳过」，不冒充已产出。 */
  const handleSourceComplete = (sourceKey: CreationSourceKey) => {
    autoSave.schedule(
      {
        source_processing_status: {
          ...(project.source_processing_status ?? {}),
          [sourceKey]: 'completed',
        },
      },
      { flush: true }
    );
    message.success(`「${CREATION_SOURCE_MAP[sourceKey]?.title || sourceKey}」已确认处理完毕`);
  };

  const toggleSourceSelection = (key: CreationSourceKey) => {
    const has = selectedSources.includes(key);
    const next = has
      ? selectedSources.filter((k) => k !== key)
      : [...selectedSources, key];
    if (next.length === 0) {
      message.warning('至少保留一个创作来源');
      return;
    }
    autoSave.schedule({ selected_sources: next }, { flush: true });
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* 添加/移除创作来源（此前扫榜/拆书处理器在但工作区无添加入口，空态事件无人监听） */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>创作来源</span>
        {(['inspiration_ideation', 'ranking', 'book_analysis'] as CreationSourceKey[]).map((key) => {
          const active = selectedSources.includes(key);
          return (
            <Button
              key={key}
              size="small"
              type={active ? 'primary' : 'default'}
              onClick={() => toggleSourceSelection(key)}
              style={{ borderRadius: 999 }}
            >
              {active ? '✓ ' : '+ '}{CREATION_SOURCE_MAP[key]?.title || key}
            </Button>
          );
        })}
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>点选添加/移除来源工作台</span>
      </div>
      {/* 各来源专属工作台（灵感双输入 / 扫榜选书 / 拆书上传+拆解）。
          标题已合并到外层阶段标题「创作来源」——原先内外两层标题+说明重复占约 145px，
          来源数量改由 onSourceCountChange 上抛到外层标题旁展示。 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {selectedSources.map((sourceKey) => {
            const meta = CREATION_SOURCE_MAP[sourceKey];
            const Processor = SOURCE_PROCESSOR_REGISTRY[sourceKey];
            const state = project.source_processing_status?.[sourceKey];
            const hasContent = getSourceDisplayContent(project, sourceKey).trim().length > 0;
            const done = state === 'completed';
            // 分层折叠：默认只展开第一个未完成的来源，其余收起（避免三个工作台全铺开造成信息过载）
            const open = Boolean(openSources[sourceKey]);
            const produced = materials.filter((m) => {
              if (sourceKey === 'inspiration_ideation') return m.type === 'inspiration' || m.type === 'ai_ideation';
              if (sourceKey === 'ranking') {
                // V26.5: 书级合并项同时记录 hasRanking 与 origin，确保扫榜书与扫榜拆书均计入「AI 扫榜」
                return m.hasRanking || m.type === 'ranking' || m.origin === 'ranking';
              }
              if (sourceKey === 'book_analysis') {
                // 拆书分析统计含拆书结构的书（排除纯扫榜拆书，除非也有上传拆书）
                return Boolean(m.hasDecon && m.origin !== 'ranking') || (m.type === 'book_analysis' && m.origin !== 'ranking');
              }
              return false;
            }).length;

            return (
              <div
                key={sourceKey}
                ref={(el) => {
                  sourceCardRefs.current[sourceKey] = el;
                }}
              >
              <Card
                style={{
                  borderRadius: 12,
                  border: highlightKey === sourceKey
                    ? '2px solid var(--ds-primary)'
                    : done
                      ? isDark
                        ? '1px solid var(--ds-success)'
                        : '1px solid var(--ds-success)'
                      : isDark
                        ? '1px solid var(--ds-border)'
                        : '1px solid var(--ds-border)',
                  boxShadow: highlightKey === sourceKey ? '0 0 0 4px var(--ds-focus-ring)' : undefined,
                  background: 'var(--ds-surface)',
                  transition: 'border-color 0.3s, box-shadow 0.3s',
                }}
                styles={{ body: { padding: open ? undefined : '0 16px 12px' } }}
                title={
                  <span
                    onClick={() => toggleSource(sourceKey)}
                    role="button"
                    tabIndex={0}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        toggleSource(sourceKey);
                      }
                    }}
                    style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', cursor: 'pointer' }}
                    aria-label={`${meta?.title || sourceKey} 工作台（点击${open ? '收起' : '展开'}）`}
                  >
                    <span style={{ lineHeight: 1 }}>{SOURCE_TYPE_ICONS[sourceKey] || <FileTextOutlined />}</span>
                    <Text strong style={{ fontSize: 15 }}>{meta?.title || sourceKey}</Text>
                    {produced > 0 ? (
                      <Tag color="success" style={{ margin: 0, fontSize: 10 }}>已产出 {produced} 份素材</Tag>
                    ) : done ? (
                      <Tag color="default" style={{ margin: 0, fontSize: 10 }}>已确认跳过（无产出）</Tag>
                    ) : hasContent ? (
                      <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>已有内容</Tag>
                    ) : (
                      <Tag color="orange" style={{ margin: 0, fontSize: 10 }}>待处理</Tag>
                    )}
                    {!open && meta?.description && (
                      <Text type="secondary" style={{ fontSize: 12 }}>{meta.description}</Text>
                    )}
                    <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                      {open ? '收起 ▲' : '展开 ▼'}
                    </span>
                  </span>
                }
              >
                {open && (insightSourced && sourceKey === 'inspiration_ideation' ? (
                  <InsightReportSourcePanel
                    project={project}
                    onComplete={() => handleSourceComplete(sourceKey)}
                  />
                ) : Processor ? (
                  <Processor
                    sourceKey={sourceKey}
                    onComplete={sourceKey === 'inspiration_ideation' ? undefined : () => handleSourceComplete(sourceKey)}
                    project={project}
                  />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                    <Paragraph style={{ margin: 0, fontSize: 12.5, lineHeight: 1.7, color: 'var(--ds-text-secondary)' }}>
                      {getSourceDisplayContent(project, sourceKey) ||
                        meta?.placeholderDescription ||
                        '暂无内容，请先处理该来源。'}
                    </Paragraph>
                    <div>
                      <Button
                        type="primary"
                        size="small"
                        icon={<EditOutlined />}
                        onClick={() => handleOpenSourceProcessor(sourceKey)}
                      >
                        处理 / 补充
                      </Button>
                      <Button size="small" style={{ marginLeft: 8 }} onClick={() => handleSourceComplete(sourceKey)}>
                        确认跳过此来源
                      </Button>
                    </div>
                  </div>
                ))}
              </Card>
              </div>
            );
          })}
        </div>
        {/* AI 全自动孵化：接通百书熔炉，支持一键生成后续阶段并手动修改 */}
        <Collapse
          ghost
          activeKey={advOpen ? ['advanced'] : []}
          onChange={(keys) => setAdvOpen(Array.isArray(keys) ? keys.includes('advanced') : keys === 'advanced')}
          items={[
            {
              key: 'advanced',
              label: (
                <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-secondary)' }}>
                  {project.blueprint?.story_length === 'short'
                    ? 'AI 全自动孵化（一键生成短篇骨架：定位 → 标题与导语 → 人设 → 节拍大纲）'
                    : 'AI 全自动孵化（一键生成长篇后续骨架 · 支持手动修改）'}
                </span>
              ),
              children: <AutoIncubationPanel project={project} isDark={isDark} autoSave={autoSave} />,
            },
          ]}
        />
    </div>
  );
}

export default SourceStagePanel;