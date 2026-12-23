/**
 * ClassificationPanel - 分类与标签（作品孵化中心选题入口）
 *
 * 六项核心信息类之①：频道单选（男频/女频）→ 分类单选（男频 19 / 女频 18）→
 * 核心流派多选（100+ 词库）→ 关键标签多选（80+ 词库，推荐 3-5 个）。
 *
 * 所有变更实时写入作品蓝图（channel/category/core_genres/key_tags/genre），
 * genre 自动生成「频道-分类」组合串，兼容书架等下游模块展示。
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { App, Radio, Select, Tag, Tooltip, Alert, Button, Modal, Spin, Input, InputNumber, Space, Segmented, Checkbox } from 'antd';
import { TagsOutlined, LockOutlined, RobotOutlined, ReloadOutlined, CheckOutlined, ThunderboltOutlined } from '@ant-design/icons';
import type { IncubationProject, ProjectBlueprint } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';
import { generateStageStrict } from '@/api/incubate';
import { buildIncubateContext } from '@/utils/incubationContext';
import {
  generateCombinations,
  countDynamicMarketNodes,
  evaluateSelectionMetrics,
  type ThesisCombination,
  type ThesisMode,
} from '@/utils/thesisEngine';
import { fetchMarketHeat } from '@/api/thesis';
import {
  CREATION_CHANNELS,
  channelName,
  categoriesOfChannel,
  genresOfChannel,
  tagsOfChannel,
  type ChannelKey,
} from '@/constants/creationLexicon';
import { readInsightSource } from '@/utils/insightSource';
import { collectRecommendBasis, parseSchemeBasis } from '@/utils/tagRecommendBasis';
import { getFusionSession } from '@/api/fusion';
import InsightReportDrawer from './InsightReportDrawer';

interface ClassificationPanelProps {
  project: IncubationProject;
  isDark: boolean;
  autoSave: ReturnType<typeof useAutoSaveIncubation>;
}

const inputStyle = {
  width: '100%',
  borderRadius: 8,
  background: 'var(--ds-surface)',
  borderColor: 'var(--ds-border)',
};

function parseTagList(raw: unknown): string[] {
  if (Array.isArray(raw)) {
    return raw.map((x) => String(x || '').trim()).filter(Boolean);
  }
  if (typeof raw !== 'string') return [];
  return Array.from(
    new Set(
      raw
        .split(/[、，,;/|\n]+/)
        .map((s) => s.replace(/^[-•·\d.\s]+/, '').trim())
        .filter((s) => s.length > 0 && s.length <= 20),
    ),
  );
}

/**
 * 词库名与报告正文的确定性匹配分值（0 token、毫秒级）。
 *
 * 全名命中权重最高；再退一步认「去掉常见后缀后的核心词」（如
 * 「女性互助觉醒」→「女性互助」、「第一人称虐恋」→「第一人称」），
 * 让报告里的自然表述也能对上词库条目，而不是非得逐字一致。
 */
export function scoreLexiconName(text: string, name: string): number {
  if (!text || !name) return 0;
  let score = 0;
  if (text.includes(name)) score += name.length * 2;
  const suffixes = ['觉醒', '反杀', '破局', '甜宠', '反转', '爽文', '虐恋', '共情', '叙事', '主角', '文', '流'];
  const cores = new Set<string>();
  for (const suf of suffixes) {
    if (name.endsWith(suf) && name.length - suf.length >= 3) {
      cores.add(name.slice(0, -suf.length));
    }
  }
  for (const seg of name.split(/[·/、（）()]/)) {
    if (seg.length >= 3) cores.add(seg);
  }
  for (const core of cores) {
    if (text.includes(core)) score += core.length;
  }
  return score;
}

/**
 * 报告正文 → 当前频道/篇幅词库内的流派与标签（确定性、即时）。
 * 只返回真实存在于词库里的名字，避免像模型那样产出「词库里没有的选项」。
 */
export function matchReportToLexicon(
  text: string,
  channel: ChannelKey | '',
  storyLength: 'long' | 'short',
  limits: { genres?: number; tags?: number } = {},
): { genres: string[]; tags: string[] } {
  const genreLimit = limits.genres ?? 3;
  const tagLimit = limits.tags ?? 5;
  const pick = (
    pool: Array<{ name: string; weight: number }>,
    limit: number,
  ): string[] =>
    pool
      .map((item) => ({ name: item.name, score: scoreLexiconName(text, item.name), weight: item.weight }))
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score || b.weight - a.weight)
      .slice(0, limit)
      .map((x) => x.name);
  return {
    genres: pick(genresOfChannel(channel, storyLength), genreLimit),
    tags: pick(tagsOfChannel(channel, storyLength), tagLimit),
  };
}

export const ClassificationPanel: React.FC<ClassificationPanelProps> = ({
  project,
  isDark: _isDark,
  autoSave,
}) => {
  const { message } = App.useApp();
  const bp = project.blueprint;
  const channel = bp.channel as ChannelKey | '';

  // ── 来源识别：从「多榜 AI 解读」创建的项目，第一步不是空白表单 ──
  // 判据集中在 utils/insightSource（手动新建的项目命中不了），因此两边第一步天然不同。
  const insight = readInsightSource(project);
  const insightSourced = insight.sourced;
  const insightReport = insight.report;
  const insightBooks = insight.totalBooks;
  const insightBoards = insight.boards;

  const [recOpen, setRecOpen] = useState(false);
  const [recTab, setRecTab] = useState<'ai' | 'explore'>('ai');
  const [recLoading, setRecLoading] = useState(false);
  const [recHint, setRecHint] = useState('');
  const [recGenres, setRecGenres] = useState<string[]>([]);
  const [recTags, setRecTags] = useState<string[]>([]);
  const [aiSchemes, setAiSchemes] = useState<Array<{
    id: string;
    strategy: string;
    pitch: string;
    genres: string[];
    tags: string[];
    /** 逐项依据：哪个流派/标签来自哪本参考书或选题方向 */
    basis: string[];
  }>>([]);
  /** 本次推荐实际结合了什么（一行明示；没选书就明说仅按分类） */
  const [recBasisSummary, setRecBasisSummary] = useState('');
  const [selectedAiSchemeIds, setSelectedAiSchemeIds] = useState<string[]>([]);
  const [pickedGenres, setPickedGenres] = useState<string[]>([]);
  const [pickedTags, setPickedTags] = useState<string[]>([]);
  const [exploreMode, setExploreMode] = useState<ThesisMode>('associated');
  const [exploreCombos, setExploreCombos] = useState<ThesisCombination[]>([]);
  const [selectedComboIds, setSelectedComboIds] = useState<string[]>([]);
  const lockedStorageKey = `libai_locked_thesis_${project.project_id}`;
  const loadSavedLocks = (): { genres: string[]; tags: string[] } => {
    try {
      const raw = localStorage.getItem(lockedStorageKey);
      if (!raw) return { genres: [], tags: [] };
      const parsed = JSON.parse(raw);
      return {
        genres: Array.isArray(parsed?.genres) ? parsed.genres.filter((x: unknown) => typeof x === 'string') : [],
        tags: Array.isArray(parsed?.tags) ? parsed.tags.filter((x: unknown) => typeof x === 'string') : [],
      };
    } catch {
      return { genres: [], tags: [] };
    }
  };
  const initLocks = loadSavedLocks();
  const [lockedExploreGenres, setLockedExploreGenres] = useState<string[]>(initLocks.genres);
  const [lockedExploreTags, setLockedExploreTags] = useState<string[]>(initLocks.tags);
  const lockedGenresRef = useRef<string[]>(initLocks.genres);
  const lockedTagsRef = useRef<string[]>(initLocks.tags);
  const persistLocks = useCallback(
    (g: string[], t: string[]) => {
      try {
        localStorage.setItem(lockedStorageKey, JSON.stringify({ genres: g, tags: t }));
      } catch (err) {
        console.warn('保存锁定流派/标签失败:', err);
      }
    },
    [lockedStorageKey],
  );
  useEffect(() => {
    const saved = loadSavedLocks();
    lockedGenresRef.current = saved.genres;
    lockedTagsRef.current = saved.tags;
    setLockedExploreGenres(saved.genres);
    setLockedExploreTags(saved.tags);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lockedStorageKey]);
  const pickedGenresRef = useRef<string[]>([]);
  const pickedTagsRef = useRef<string[]>([]);
  const selectedComboIdsRef = useRef<string[]>([]);
  const [marketHeat, setMarketHeat] = useState<Record<string, number>>({});
  const [marketSampleCount, setMarketSampleCount] = useState(0);
  const marketLoadedKeyRef = useRef('');
  const [customGenres, setCustomGenres] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(`libai_custom_thesis_genres_${bp.story_length === 'short' ? 'short' : 'long'}`);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((x) => typeof x === 'string') : [];
    } catch {
      return [];
    }
  });
  const [customTags, setCustomTags] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(`libai_custom_thesis_tags_${bp.story_length === 'short' ? 'short' : 'long'}`);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((x) => typeof x === 'string') : [];
    } catch {
      return [];
    }
  });
  const [customKind, setCustomKind] = useState<'genre' | 'tag'>('tag');
  const [customInput, setCustomInput] = useState('');
  const abortRef = useRef<AbortController | null>(null);
  const reqSeqRef = useRef(0);
  // 解读来源项目：首次进入自动按报告填充流派/标签（每个项目只自动跑一次）
  const [insightFilling, setInsightFilling] = useState(false);
  const [insightFilled, setInsightFilled] = useState(false);
  const [insightReportOpen, setInsightReportOpen] = useState(false);
  const insightFillRef = useRef('');

  const ensureMarketHeat = useCallback(async (ch?: string, cat?: string) => {
    const targetCh = ch ?? channel;
    const targetCat = cat ?? bp.category;
    const key = `${targetCh}|${targetCat}`;
    if (marketLoadedKeyRef.current === key) return;
    marketLoadedKeyRef.current = key;
    try {
      const data = await fetchMarketHeat({ channel: targetCh, category: targetCat });
      if (data && Array.isArray(data.hot_tags)) {
        const heatMap: Record<string, number> = {};
        data.hot_tags.forEach((t) => {
          if (t && typeof t.name === 'string') heatMap[t.name] = t.heat;
        });
        setMarketHeat(heatMap);
        setMarketSampleCount(Number(data.sample_count) || 0);
      }
    } catch (err) {
      marketLoadedKeyRef.current = '';
      console.warn('市场特征关联库加载失败（降级静态权重）:', err);
    }
  }, [channel, bp.category]);

  useEffect(() => {
    if (recOpen && recTab === 'explore' && bp.story_length !== 'short') {
      void ensureMarketHeat(channel, bp.category);
    }
  }, [recOpen, recTab, bp.story_length, channel, bp.category, ensureMarketHeat]);

  useEffect(() => {
    pickedGenresRef.current = pickedGenres;
  }, [pickedGenres]);

  useEffect(() => {
    pickedTagsRef.current = pickedTags;
  }, [pickedTags]);

  useEffect(() => {
    selectedComboIdsRef.current = selectedComboIds;
  }, [selectedComboIds]);

  const syncPickedFromCombos = useCallback(
    (ids: string[], combos: ThesisCombination[], lockedG: string[], lockedT: string[]) => {
      const selected = combos.filter((c) => ids.includes(c.id));
      const mergedGenres = Array.from(new Set([...lockedG, ...selected.flatMap((c) => c.genres)]));
      const mergedTags = Array.from(new Set([...lockedT, ...selected.flatMap((c) => c.tags)]));
      pickedGenresRef.current = mergedGenres;
      pickedTagsRef.current = mergedTags;
      setPickedGenres(mergedGenres);
      setPickedTags(mergedTags);
    },
    [],
  );

  const rollExploreCombos = useCallback(
    (nextMode?: ThesisMode, overrideLockedG?: string[], overrideLockedT?: string[]) => {
      const targetMode = nextMode ?? exploreMode;
      const curLockedG = overrideLockedG ?? lockedGenresRef.current;
      const curLockedT = overrideLockedT ?? lockedTagsRef.current;
      const effLockedG =
        curLockedG.length > 0
          ? curLockedG
          : targetMode === 'directed'
            ? bp.core_genres
            : [];
      const effLockedT =
        curLockedT.length > 0
          ? curLockedT
          : targetMode === 'directed'
            ? bp.key_tags
            : [];
      const combos = generateCombinations(
        {
          mode: targetMode,
          storyLength: bp.story_length === 'short' ? 'short' : 'long',
          channel,
          category: bp.category,
          lockedGenres: effLockedG,
          lockedTags: effLockedT,
          genreCount: 4,
          tagCount: 6,
          marketHeat,
          sampleCount: marketSampleCount,
          extraGenres: customGenres,
          extraTags: customTags,
        },
        3,
      );
      setExploreCombos(combos);
      // 绝不自动勾选任何新组合：若此前是手工点选单个标签则完整保留；若此前勾过整组则仅保留已锁定项
      const keepManual = selectedComboIdsRef.current.length === 0;
      const keepG = keepManual
        ? Array.from(new Set([...curLockedG, ...pickedGenresRef.current]))
        : [...curLockedG];
      const keepT = keepManual
        ? Array.from(new Set([...curLockedT, ...pickedTagsRef.current]))
        : [...curLockedT];
      selectedComboIdsRef.current = [];
      setSelectedComboIds([]);
      pickedGenresRef.current = keepG;
      pickedTagsRef.current = keepT;
      setPickedGenres(keepG);
      setPickedTags(keepT);
    },
    [exploreMode, channel, bp.category, bp.core_genres, bp.key_tags, bp.story_length, marketHeat, marketSampleCount, customGenres, customTags],
  );

  const handleAddCustomTerm = () => {
    const term = customInput.trim();
    if (!term) return;
    if (customKind === 'genre') {
      const nextCustom = Array.from(new Set([...customGenres, term]));
      setCustomGenres(nextCustom);
      try { localStorage.setItem(`libai_custom_thesis_genres_${bp.story_length === 'short' ? 'short' : 'long'}`, JSON.stringify(nextCustom)); } catch (err) { console.warn('保存自定义流派失败:', err); }
      const nextLocked = Array.from(new Set([...lockedGenresRef.current, term]));
      lockedGenresRef.current = nextLocked;
      setLockedExploreGenres(nextLocked);
      persistLocks(nextLocked, lockedTagsRef.current);
      const nextPicked = Array.from(new Set([...pickedGenresRef.current, term]));
      pickedGenresRef.current = nextPicked;
      setPickedGenres(nextPicked);
    } else {
      const nextCustom = Array.from(new Set([...customTags, term]));
      setCustomTags(nextCustom);
      try { localStorage.setItem(`libai_custom_thesis_tags_${bp.story_length === 'short' ? 'short' : 'long'}`, JSON.stringify(nextCustom)); } catch (err) { console.warn('保存自定义标签失败:', err); }
      const nextLocked = Array.from(new Set([...lockedTagsRef.current, term]));
      lockedTagsRef.current = nextLocked;
      setLockedExploreTags(nextLocked);
      persistLocks(lockedGenresRef.current, nextLocked);
      const nextPicked = Array.from(new Set([...pickedTagsRef.current, term]));
      pickedTagsRef.current = nextPicked;
      setPickedTags(nextPicked);
    }
    setCustomInput('');
    message.success(`已加入自定义${customKind === 'genre' ? '流派' : '标签'}「${term}」并锁定，换一批时会保留`);
  };

  const toggleComboSelection = (comboId: string) => {
    const nextIds = selectedComboIds.includes(comboId)
      ? selectedComboIds.filter((id) => id !== comboId)
      : [...selectedComboIds, comboId];
    selectedComboIdsRef.current = nextIds;
    setSelectedComboIds(nextIds);
    syncPickedFromCombos(nextIds, exploreCombos, lockedGenresRef.current, lockedTagsRef.current);
  };

  const toggleLockGenre = (g: string) => {
    const cur = lockedGenresRef.current;
    const isLocked = cur.includes(g);
    const nextLocked = isLocked ? cur.filter((x) => x !== g) : [...cur, g];
    lockedGenresRef.current = nextLocked;
    setLockedExploreGenres(nextLocked);
    persistLocks(nextLocked, lockedTagsRef.current);
    if (!isLocked) {
      setPickedGenres((prev) => Array.from(new Set([...prev, g])));
    }
  };

  const toggleLockTag = (t: string) => {
    const cur = lockedTagsRef.current;
    const isLocked = cur.includes(t);
    const nextLocked = isLocked ? cur.filter((x) => x !== t) : [...cur, t];
    lockedTagsRef.current = nextLocked;
    setLockedExploreTags(nextLocked);
    persistLocks(lockedGenresRef.current, nextLocked);
    if (!isLocked) {
      setPickedTags((prev) => Array.from(new Set([...prev, t])));
    }
  };

  const cancelPendingRecommend = () => {
    abortRef.current?.abort();
    abortRef.current = null;
  };

  useEffect(() => () => cancelPendingRecommend(), []);

  /** 保存分类与标签（story_length/word_count_tier/channel/category/core_genres/key_tags/genre 联动落库） */
  const storyLength = bp.story_length === 'short' ? 'short' : 'long';
  const wordTier = bp.word_count_tier || '1w_3w';
  const savePatch = (patch: Partial<ProjectBlueprint>) => {
    const next: Partial<ProjectBlueprint> = { ...patch };
    const len = next.story_length ?? storyLength;
    const ch = (next.channel ?? channel) as ChannelKey | '';
    const cat = next.category !== undefined ? next.category : bp.category;
    // genre 全线同一口径：短篇「短篇-题材」（不依赖频道），长篇「频道-分类」
    next.genre = len === 'short' ? (cat ? `短篇-${cat}` : '') : (ch && cat ? `${channelName(ch)}-${cat}` : '');
    autoSave.schedule({ blueprint: next as ProjectBlueprint });
  };

  /**
   * 从「多榜 AI 解读」报告直接生成并写入核心流派 / 关键标签。
   * 与普通推荐的区别：上下文里带的是**报告正文**（截 8000 字），
   * 而不是通用来源摘要——第一步的结论真正来自用户刚看的那份解读。
   */
  const fillFromInsightReport = async (silent = false) => {
    if (!insightSourced || !insightReport) return;
    setInsightFilling(true);
    try {
      const ctx = buildIncubateContext(project, 'category');
      const payload = {
        ...ctx,
        sources_text: [
          `【多榜 AI 解读报告（本项目创作来源）】\n${insightReport.slice(0, 8000)}`,
          '请只基于这份解读报告里的真实结论，为这个项目挑选最贴合的「核心流派」与「关键标签」；'
            + '不要编造报告里没有的题材，也不要写客套话。',
        ].join('\n\n'),
      };
      const res = await generateStageStrict('category', payload);
      const fields = (res?.fields ?? {}) as Record<string, unknown>;
      const genres = parseTagList(
        fields.genres ?? fields.core_genres ?? fields.coreGenres ?? fields['核心流派'],
      );
      const tags = parseTagList(
        fields.tags ?? fields.key_tags ?? fields.keyTags ?? fields['关键标签'],
      );
      if (genres.length === 0 && tags.length === 0) {
        if (!silent) message.warning('这次没解析出流派/标签，可换个模型或点「AI 推荐流派与标签」再试');
        return;
      }
      savePatch({ core_genres: genres, key_tags: tags });
      setInsightFilled(true);
      if (!silent) message.success('已按解读报告重新填入流派与标签');
    } catch (err) {
      if (!silent) {
        console.error('按解读报告填充失败:', err);
        message.error('按解读报告填充暂时不可用，请稍后再试');
      }
    } finally {
      setInsightFilling(false);
    }
  };

  // 解读来源项目首次进入：流派/标签为空 ⇒ 用报告正文做**确定性匹配**秒填
  // （不调模型、不等待；「按报告重填」才是显式的 AI 深挖）
  useEffect(() => {
    if (!insightSourced || !insightReport) return;
    if (insightFillRef.current === project.project_id) return;
    if ((bp.core_genres?.length ?? 0) > 0 || (bp.key_tags?.length ?? 0) > 0) return;
    insightFillRef.current = project.project_id;
    const matched = matchReportToLexicon(insightReport, channel, storyLength);
    if (matched.genres.length === 0 && matched.tags.length === 0) return;
    savePatch({ core_genres: matched.genres, key_tags: matched.tags });
    setInsightFilled(true);
    // 只在项目切换或首次进入时触发；savePatch 随渲染更新不影响本次语义
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [insightSourced, project.project_id, insightReport.length, bp.core_genres?.length, bp.key_tags?.length]);

  const handleChannelChange = (value: ChannelKey) => {
    // 通用题材两边都有：换频道时留着；只有频道专属题材失效才清空
    const keep = bp.category && categoriesOfChannel(value, storyLength).includes(bp.category);
    savePatch({ channel: value, category: keep ? bp.category : '' });
  };

  const closeRecModal = () => {
    cancelPendingRecommend();
    reqSeqRef.current += 1;
    setRecLoading(false);
    setRecOpen(false);
  };

  const fetchRecommendations = async (extraHint?: string, avoidPrevious = false) => {
    cancelPendingRecommend();
    const controller = new AbortController();
    abortRef.current = controller;
    const seq = ++reqSeqRef.current;

    setRecTab('ai');
    setRecOpen(true);
    setRecLoading(true);
    try {
      const ctx = buildIncubateContext(project, 'category');
      const hintText = (extraHint ?? recHint).trim();
      const extraNotes: string[] = [];
      // 结合已选书籍推荐：来源卡在 ctx 里已有，百书熔炼选的源书只在
      // fusion 会话里，必须单独拉（只取书名/拍板，正文不带入）。
      let fusionSession = null;
      const fusionSessionId = (project.ai_content as Record<string, any> | undefined)
        ?.fusion_session_id as string | undefined;
      let fusionReadFailed = false;
      if (fusionSessionId) {
        try {
          fusionSession = await getFusionSession(fusionSessionId);
        } catch (err) {
          fusionReadFailed = true;
          console.warn('读取熔炼会话选书失败，本次推荐不含熔炼源书:', err);
        }
      }
      if (seq !== reqSeqRef.current) return;
      const basis = collectRecommendBasis(project, fusionSession);
      setRecBasisSummary(
        fusionReadFailed
          ? `${basis.summary}（熔炼选书读取失败，本次未含熔炼源书）`
          : basis.summary,
      );
      extraNotes.push(basis.promptText);
      if (hintText) {
        extraNotes.push(`作者偏好补充：${hintText}`);
      }
      if (avoidPrevious) {
        const prevGenres = Array.from(new Set([...recGenres, ...aiSchemes.flatMap((s) => s.genres)]));
        const prevTags = Array.from(new Set([...recTags, ...aiSchemes.flatMap((s) => s.tags)]));
        if (prevGenres.length > 0 || prevTags.length > 0) {
          extraNotes.push(
            `请换一批完全不同角度的 3 套新方案，尽量避开上一批已推荐项（流派：${prevGenres.slice(0, 12).join('、') || '无'}；标签：${prevTags.slice(0, 16).join('、') || '无'}）`,
          );
        }
      }
      const payload = extraNotes.length > 0
        ? {
            ...ctx,
            sources_text: [ctx.sources_text, ...extraNotes].filter(Boolean).join('\n\n'),
          }
        : ctx;

      const res = await generateStageStrict('category', payload, undefined, controller.signal);
      if (seq !== reqSeqRef.current) return;

      const fields = (res?.fields ?? {}) as Record<string, unknown>;
      const rawSchemes = (res as unknown as { schemes?: Array<Record<string, unknown>> })?.schemes;
      const parsedSchemes: Array<{ id: string; strategy: string; pitch: string; genres: string[]; tags: string[]; basis: string[] }> = [];
      if (Array.isArray(rawSchemes)) {
        rawSchemes.forEach((sc, idx) => {
          const g = parseTagList(sc?.genres ?? sc?.core_genres);
          const t = parseTagList(sc?.tags ?? sc?.key_tags);
          if (g.length === 0 && t.length === 0) return;
          parsedSchemes.push({
            id: String(sc?.id || `ai_sc_${idx + 1}`),
            strategy: String(sc?.strategy || ['爆款稳妥', '反差混搭', '冷门黑马'][idx % 3]),
            pitch: String(sc?.pitch || '').trim(),
            genres: g,
            tags: t,
            basis: parseSchemeBasis(sc?.basis ?? sc?.['依据']),
          });
        });
      }
      const genres = parseTagList(
        fields.genres ?? fields.core_genres ?? fields.coreGenres ?? fields['核心流派'],
      );
      const tags = parseTagList(
        fields.tags ?? fields.key_tags ?? fields.keyTags ?? fields['关键标签'],
      );
      if (parsedSchemes.length === 0 && (genres.length > 0 || tags.length > 0)) {
        parsedSchemes.push({
          id: 'ai_sc_fallback',
          strategy: 'AI 推荐',
          pitch: '',
          genres,
          tags,
          basis: parseSchemeBasis((fields as Record<string, unknown>).basis),
        });
      }

      if (parsedSchemes.length === 0) {
        message.warning('暂时未能解析出推荐标签，请点击「换一批推荐」重试');
      }
      setRecGenres(genres);
      setRecTags(tags);
      setAiSchemes(parsedSchemes);
      // 不自动勾选任何方案：由用户自主多选方案或点选单个标签
      setSelectedAiSchemeIds([]);
      const keepManualG = pickedGenresRef.current;
      const keepManualT = pickedTagsRef.current;
      setPickedGenres(keepManualG);
      setPickedTags(keepManualT);
    } catch (err) {
      if (controller.signal.aborted || seq !== reqSeqRef.current) return;
      console.error('AI 推荐流派与标签失败:', err);
      message.error('推荐暂时不可用，请稍后再试');
    } finally {
      if (seq === reqSeqRef.current) {
        setRecLoading(false);
      }
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
    }
  };

  const applyRecommendations = (mode: 'replace' | 'append') => {
    if (pickedGenres.length === 0 && pickedTags.length === 0) {
      message.warning('请至少勾选 1 个流派或标签');
      return;
    }
    const nextGenres =
      mode === 'append'
        ? Array.from(new Set([...(bp.core_genres ?? []), ...pickedGenres]))
        : pickedGenres;
    const nextTags =
      mode === 'append'
        ? Array.from(new Set([...(bp.key_tags ?? []), ...pickedTags]))
        : pickedTags;
    savePatch({
      core_genres: nextGenres,
      key_tags: nextTags,
    });
    message.success(mode === 'append' ? '已追加选中流派与标签' : '已写入推荐流派与标签');
    setRecOpen(false);
  };

  const selectionEval =
    pickedGenres.length > 0 || pickedTags.length > 0
      ? evaluateSelectionMetrics({
          genres: pickedGenres,
          tags: pickedTags,
          channel,
          category: bp.category,
          marketHeat,
          sampleCount: marketSampleCount,
        })
      : null;

  const selectedGenreOptions = genresOfChannel(channel, storyLength).map((g) => ({
    label: g.name,
    value: g.name,
  }));
  const selectedTagOptions = tagsOfChannel(channel, storyLength).map((t) => ({
    label: t.name,
    value: t.name,
  }));

  return (
    <section
      style={{
        borderRadius: 12,
        border: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
        padding: '14px 16px 16px',
      }}
      aria-label="分类与标签（选题入口）"
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
        <TagsOutlined style={{ color: 'var(--ds-primary)' }} />
        <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
          分类与标签
        </span>
        <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
          选题入口
        </span>
        {bp.thesis_source && (
          <Tooltip title={`本方案来源：${bp.thesis_source}`}>
            <Tag icon={<LockOutlined />} color="purple" style={{ margin: 0 }}>
              {bp.thesis_source}
            </Tag>
          </Tooltip>
        )}
        <span style={{ marginLeft: 'auto', flexShrink: 0 }}>
          <Button
            size="small"
            icon={<RobotOutlined />}
            loading={recLoading}
            onClick={() => void fetchRecommendations()}
          >
            AI 推荐流派与标签
          </Button>
        </span>
      </div>

      {/* 解读来源项目：第一步与手动新建不同 —— 流派/标签由报告自动填入 */}
      {insightSourced && (
        <Alert
          type="success"
          showIcon
          icon={<ThunderboltOutlined />}
          style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12, marginBottom: 10 }}
          description={
            insightFilling
              ? '正在用 AI 按「多榜 AI 解读」报告重新提炼核心流派与关键标签…'
              : `本项目由「多榜 AI 解读」创建${
                  insightBooks > 0
                    ? `（${insightBooks} 本样本${insightBoards.length ? ` · ${insightBoards.length} 个榜` : ''}）`
                    : ''
                }：流派与标签${
                  insightFilled || bp.core_genres.length > 0 || bp.key_tags.length > 0
                    ? '已按报告结论秒填（规则匹配）'
                    : '会按报告结论秒填（规则匹配）'
                }，可直接修改；需要更深提炼可点「按报告重填」。`
          }
          action={
            <Space size={6} wrap>
              <Button size="small" onClick={() => setInsightReportOpen(true)}>
                查看完整报告
              </Button>
              <Button size="small" loading={insightFilling} onClick={() => void fillFromInsightReport()}>
                按报告重填
              </Button>
            </Space>
          }
        />
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {/* 篇幅 + 字数档位 + 频道 + 分类：直接可编辑，自动同步顶栏定位与百书熔炉 */}
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>篇幅（单选）</span>
            <Radio.Group
              value={storyLength}
              onChange={(e) => {
                const nextLen = e.target.value as 'long' | 'short';
                savePatch({
                  story_length: nextLen,
                  word_count_tier: nextLen === 'short' ? wordTier : undefined,
                  category: '',
                  core_genres: [],
                  key_tags: [],
                });
              }}
              options={[
                { label: '长篇', value: 'long' },
                { label: '短篇', value: 'short' },
              ]}
              optionType="button"
              buttonStyle="solid"
              size="small"
            />
          </div>
          {storyLength === 'short' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>字数档位</span>
              <Radio.Group
                value={wordTier}
                onChange={(e) => savePatch({ story_length: 'short', word_count_tier: e.target.value })}
                options={[
                  { label: '1万字内', value: 'under_1w' },
                  { label: '1~3万字', value: '1w_3w' },
                  { label: '3~8万字', value: '3w_8w' },
                ]}
                optionType="button"
                buttonStyle="solid"
                size="small"
              />
            </div>
          )}
          {storyLength === 'short' && (
            <>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>目标总字数（真生效）</span>
                <InputNumber
                  size="small"
                  min={3000}
                  max={50000}
                  step={1000}
                  value={bp.short_target_words || 12000}
                  onChange={(v) => savePatch({ short_target_words: Number(v) || 12000 })}
                  style={{ width: 130 }}
                />
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>分节数（真生效）</span>
                <InputNumber
                  size="small"
                  min={3}
                  max={30}
                  value={bp.short_section_count || 8}
                  onChange={(v) => savePatch({ short_section_count: Number(v) || 8 })}
                  style={{ width: 90 }}
                />
              </div>
            </>
          )}
          {storyLength !== 'short' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>频道（单选）</span>
              <Radio.Group
                value={channel}
                onChange={(e) => handleChannelChange(e.target.value as ChannelKey)}
                options={CREATION_CHANNELS.map((c) => ({ label: c.name, value: c.id }))}
                optionType="button"
                buttonStyle="solid"
                size="small"
              />
            </div>
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 220, flex: 1 }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
              {storyLength === 'short'
                ? `短篇题材（单选 · ${categoriesOfChannel(channel, 'short').length} 类）`
                : `分类（单选${channel ? ` · ${channelName(channel)} ${categoriesOfChannel(channel, 'long').length} 类` : ''}）`}
            </span>
            <Select
              size="small"
              style={inputStyle}
              placeholder={storyLength === 'short' ? '选择短篇题材' : (channel ? '选择分类（影响流派/标签候选池）' : '请先选择频道')}
              value={bp.category || undefined}
              disabled={storyLength !== 'short' && !channel}
              showSearch
              filterOption={pinyinFilterOption}
              onChange={(v) => savePatch({ category: v || '' })}
              options={categoriesOfChannel(channel, storyLength).map((c) => ({ label: c, value: c }))}
              allowClear
            />
          </div>
        </div>

        {/* 核心流派（多选） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            核心流派（多选 · {selectedGenreOptions.length} 可选{storyLength !== 'short' && channel ? ` · 已按${channelName(channel)}过滤` : ''}）
          </span>
          <Select
            mode="multiple"
            size="small"
            style={inputStyle}
            placeholder={
              storyLength === 'short'
                ? '选择短篇流派，如：弹幕剧透文、追妻火葬场、极品亲戚反杀'
                : '选择创作套路流派，如：系统流、苟道流'
            }
            value={bp.core_genres}
            onChange={(v: string[]) => savePatch({ core_genres: v })}
            options={selectedGenreOptions}
            showSearch
            filterOption={pinyinFilterOption}
            maxTagCount={6}
          />
        </div>

        {/* 关键标签（多选） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
            关键标签（多选 · 推荐 3-5 个 · {selectedTagOptions.length} 可选）
          </span>
          <Select
            mode="multiple"
            size="small"
            style={inputStyle}
            placeholder={
              storyLength === 'short'
                ? '选择短篇标签，如：第一人称、没苦硬吃、极限反转、发疯文学'
                : '选择题材/设定元素标签，如：金手指、扮猪吃虎'
            }
            value={bp.key_tags}
            onChange={(v: string[]) => savePatch({ key_tags: v })}
            options={selectedTagOptions}
            showSearch
            filterOption={pinyinFilterOption}
            maxTagCount={8}
          />
        </div>

        {/* 当前方案摘要 */}
        {(bp.category || bp.core_genres.length > 0 || bp.key_tags.length > 0) && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>当前方案：</span>
            {bp.genre && <Tag color="geekblue">{bp.genre}</Tag>}
            {bp.core_genres.map((g) => (
              <Tag key={`g_${g}`} color="blue">
                {g}
              </Tag>
            ))}
            {bp.key_tags.map((t) => (
              <Tag key={`t_${t}`} color="cyan">
                {t}
              </Tag>
            ))}
          </div>
        )}

        {storyLength !== 'short' && !bp.channel && (
          <Alert
            type="info"
            showIcon
            description="先选择频道与分类，AI 推荐与百书熔炉会据此匹配更贴合赛道的组合方案。"
            style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12 }}
          />
        )}
      </div>

      {/* 统一推荐弹窗：AI 智能推荐 + 榜单随机碰撞（0 token 秒出） */}
      <Modal
        title={
          <Space size={8}>
            <RobotOutlined style={{ color: 'var(--ds-primary)' }} />
            <span>AI 推荐流派与标签</span>
            {bp.genre && <Tag color="geekblue" style={{ margin: 0, fontWeight: 400 }}>{bp.genre}</Tag>}
          </Space>
        }
        open={recOpen}
        onCancel={closeRecModal}
        width={620}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {recTab === 'ai' ? (
              <Button
                icon={<ReloadOutlined />}
                loading={recLoading}
                onClick={() => void fetchRecommendations(undefined, true)}
              >
                换一批推荐
              </Button>
            ) : (
              <Button
                icon={<ThunderboltOutlined />}
                onClick={() => rollExploreCombos()}
              >
                换一批组合
              </Button>
            )}
            <Space size={8}>
              <Button onClick={closeRecModal}>取消</Button>
              {(bp.core_genres.length > 0 || bp.key_tags.length > 0) && (
                <Button
                  disabled={(recTab === 'ai' && recLoading) || (pickedGenres.length === 0 && pickedTags.length === 0)}
                  onClick={() => applyRecommendations('append')}
                >
                  追加写入
                </Button>
              )}
              <Button
                type="primary"
                icon={<CheckOutlined />}
                disabled={(recTab === 'ai' && recLoading) || (pickedGenres.length === 0 && pickedTags.length === 0)}
                onClick={() => applyRecommendations('replace')}
              >
                采纳写入
              </Button>
            </Space>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <Segmented
            block
            size="small"
            value={recTab}
            onChange={(val) => {
              const next = val as 'ai' | 'explore';
              setRecTab(next);
              if (next === 'explore') {
                if (storyLength !== 'short') {
                  void ensureMarketHeat();
                }
                if (exploreCombos.length === 0) {
                  rollExploreCombos();
                } else {
                  const validIds = selectedComboIds.filter((id) => exploreCombos.some((c) => c.id === id));
                  selectedComboIdsRef.current = validIds;
                  setSelectedComboIds(validIds);
                  if (validIds.length > 0) {
                    syncPickedFromCombos(validIds, exploreCombos, lockedGenresRef.current, lockedTagsRef.current);
                  }
                }
              } else {
                // 切回 AI 智能推荐时不强行覆盖用户已挑好的标签
              }
            }}
            options={[
              { label: 'AI 智能推荐', value: 'ai' },
              { label: '榜单随机碰撞（免等待）', value: 'explore' },
            ]}
          />

          {recTab === 'explore' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                <Radio.Group
                  size="small"
                  optionType="button"
                  buttonStyle="solid"
                  value={exploreMode}
                  onChange={(e) => {
                    const m = e.target.value as ThesisMode;
                    setExploreMode(m);
                    rollExploreCombos(m);
                  }}
                  options={[
                    { label: '热榜常见搭配', value: 'associated' },
                    { label: '跨界脑洞混搭', value: 'pure_random' },
                    { label: '围绕已选扩展', value: 'directed' },
                  ]}
                />
                {storyLength !== 'short' && marketSampleCount > 0 && (
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    基于本类 {marketSampleCount} 本热榜书
                    {countDynamicMarketNodes(marketHeat, channel, bp.category) > 0
                      ? ` · 已自动吸收 ${countDynamicMarketNodes(marketHeat, channel, bp.category)} 个本类热词`
                      : ''}
                  </span>
                )}
              </div>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                <Space size={8} wrap>
                  <span><Tag color="blue" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}>蓝</Tag> 核心流派</span>
                  <span><Tag color="cyan" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}>绿</Tag> 卖点标签</span>
                  <span><Tag color="gold" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}><LockOutlined style={{ fontSize: 10, marginRight: 2 }} />金</Tag> 已锁定（下方卡片仅展示新推荐）</span>
                </Space>
              </div>

              {(lockedExploreGenres.length > 0 || lockedExploreTags.length > 0) && (
                <div
                  style={{
                    padding: '7px 10px',
                    borderRadius: 8,
                    background: 'var(--ds-surface-subtle)',
                    border: '1px solid var(--ds-border)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 5,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <span style={{ fontSize: 11.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                      <LockOutlined style={{ marginRight: 4 }} />
                      已锁定核心（{lockedExploreGenres.length} 流派 + {lockedExploreTags.length} 标签，换一批自动保留）
                    </span>
                    <Button
                      type="link"
                      size="small"
                      style={{ padding: 0, height: 'auto', fontSize: 11.5 }}
                      onClick={() => {
                        lockedGenresRef.current = [];
                        lockedTagsRef.current = [];
                        setLockedExploreGenres([]);
                        setLockedExploreTags([]);
                        persistLocks([], []);
                      }}
                    >
                      清空锁定
                    </Button>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                    {lockedExploreGenres.map((g) => (
                      <Tag
                        key={`lk_g_${g}`}
                        color="gold"
                        closable
                        onClose={() => toggleLockGenre(g)}
                        style={{ margin: 0, fontWeight: 500 }}
                      >
                        <LockOutlined style={{ fontSize: 10, marginRight: 3 }} />
                        {g}
                      </Tag>
                    ))}
                    {lockedExploreTags.map((t) => (
                      <Tag
                        key={`lk_t_${t}`}
                        color="gold"
                        closable
                        onClose={() => toggleLockTag(t)}
                        style={{ margin: 0, fontWeight: 500 }}
                      >
                        <LockOutlined style={{ fontSize: 10, marginRight: 3 }} />
                        {t}
                      </Tag>
                    ))}
                  </div>
                </div>
              )}

              {exploreCombos.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {exploreCombos.map((combo, idx) => {
                    const active = selectedComboIds.includes(combo.id);
                    const badgeColor =
                      combo.strategyLabel === '爆款稳妥'
                        ? 'blue'
                        : combo.strategyLabel === '反差混搭'
                          ? 'purple'
                          : 'gold';
                    return (
                      <div
                        key={combo.id}
                        role="button"
                        tabIndex={0}
                        onClick={() => toggleComboSelection(combo.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            toggleComboSelection(combo.id);
                          }
                        }}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 8,
                          border: active ? '1.5px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                          background: active ? 'var(--ds-surface-hover)' : 'var(--ds-surface)',
                          cursor: 'pointer',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <Space size={6}>
                            <Checkbox
                              checked={active}
                              onClick={(e) => e.stopPropagation()}
                              onChange={() => toggleComboSelection(combo.id)}
                            />
                            <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                              组合 {idx + 1}
                            </span>
                            {combo.strategyLabel && (
                              <Tag color={badgeColor} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                                {combo.strategyLabel}
                              </Tag>
                            )}
                          </Space>
                          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                            契合 {combo.metrics.marketAffinity}% · 新颖 {combo.metrics.novelty}%
                          </span>
                        </div>
                        {combo.pitchPreview && (
                          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.55 }}>
                            {combo.pitchPreview}
                          </div>
                        )}
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                          {combo.genres
                            .filter((g) => !lockedExploreGenres.includes(g))
                            .map((g) => {
                            const picked = pickedGenres.includes(g);
                            return (
                              <Tag
                                key={`eg_${g}`}
                                color={picked ? 'blue' : undefined}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setPickedGenres((prev) =>
                                    prev.includes(g) ? prev.filter((x) => x !== g) : [...prev, g],
                                  );
                                }}
                                style={{
                                  margin: 0,
                                  cursor: 'pointer',
                                  opacity: picked ? 1 : 0.72,
                                  borderStyle: picked ? 'solid' : 'dashed',
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: 4,
                                  paddingRight: 4,
                                }}
                              >
                                <span>{g}</span>
                                <Tooltip title="锁定此流派，换一批时必保留">
                                  <span
                                    role="button"
                                    tabIndex={0}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleLockGenre(g);
                                    }}
                                    style={{
                                      fontSize: 10.5,
                                      padding: '0 4px',
                                      borderRadius: 3,
                                      border: '1px solid currentColor',
                                      opacity: 0.7,
                                      lineHeight: '15px',
                                    }}
                                  >
                                    锁
                                  </span>
                                </Tooltip>
                              </Tag>
                            );
                          })}
                          {combo.tags
                            .filter((t) => !lockedExploreTags.includes(t))
                            .map((t) => {
                            const picked = pickedTags.includes(t);
                            return (
                              <Tag
                                key={`et_${t}`}
                                color={picked ? 'cyan' : undefined}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setPickedTags((prev) =>
                                    prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t],
                                  );
                                }}
                                style={{
                                  margin: 0,
                                  cursor: 'pointer',
                                  opacity: picked ? 1 : 0.72,
                                  borderStyle: picked ? 'solid' : 'dashed',
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  gap: 4,
                                  paddingRight: 4,
                                }}
                              >
                                <span>{t}</span>
                                <Tooltip title="锁定此标签，换一批时必保留">
                                  <span
                                    role="button"
                                    tabIndex={0}
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      toggleLockTag(t);
                                    }}
                                    style={{
                                      fontSize: 10.5,
                                      padding: '0 4px',
                                      borderRadius: 3,
                                      border: '1px solid currentColor',
                                      opacity: 0.7,
                                      lineHeight: '15px',
                                    }}
                                  >
                                    锁
                                  </span>
                                </Tooltip>
                              </Tag>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div style={{ padding: '20px 0', textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                  请先选择分类，再点击「换一批组合」探索流派与标签搭配
                </div>
              )}

              {(pickedGenres.length > 0 || pickedTags.length > 0) && (
                <div
                  style={{
                    padding: '8px 10px',
                    borderRadius: 8,
                    background: 'var(--ds-surface-subtle)',
                    border: '1px solid var(--ds-border)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                    <Space size={6} wrap>
                      <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                        待写入融合结果（已勾 {selectedComboIds.length} 组 · {pickedGenres.length} 流派 + {pickedTags.length} 标签）
                      </span>
                      {selectionEval && (
                        <>
                          <Tag color={selectionEval.marketAffinity >= 65 ? 'green' : selectionEval.marketAffinity >= 50 ? 'blue' : 'orange'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                            契合 {selectionEval.marketAffinity}%
                          </Tag>
                          <Tag color={selectionEval.novelty >= 55 ? 'purple' : 'default'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                            新颖 {selectionEval.novelty}%
                          </Tag>
                          <Tag color={selectionEval.conflictRisk === '低' ? 'success' : selectionEval.conflictRisk === '中' ? 'warning' : 'error'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                            冲突{selectionEval.conflictRisk}
                          </Tag>
                        </>
                      )}
                    </Space>
                    <Space size={8}>
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0, height: 'auto', fontSize: 11.5 }}
                        onClick={() => {
                          const nextG = Array.from(new Set([...lockedGenresRef.current, ...pickedGenres]));
                          const nextT = Array.from(new Set([...lockedTagsRef.current, ...pickedTags]));
                          lockedGenresRef.current = nextG;
                          lockedTagsRef.current = nextT;
                          setLockedExploreGenres(nextG);
                          setLockedExploreTags(nextT);
                          persistLocks(nextG, nextT);
                        }}
                      >
                        全部锁定
                      </Button>
                      {(lockedExploreGenres.length > 0 || lockedExploreTags.length > 0) && (
                        <Button
                          type="link"
                          size="small"
                          style={{ padding: 0, height: 'auto', fontSize: 11.5 }}
                          onClick={() => {
                            lockedGenresRef.current = [];
                            lockedTagsRef.current = [];
                            setLockedExploreGenres([]);
                            setLockedExploreTags([]);
                            persistLocks([], []);
                          }}
                        >
                          清空锁定（{lockedExploreGenres.length + lockedExploreTags.length}）
                        </Button>
                      )}
                    </Space>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                    {pickedGenres.map((g) => {
                      const isLocked = lockedExploreGenres.includes(g);
                      return (
                        <Tag
                          key={`mg_${g}`}
                          color={isLocked ? 'gold' : 'blue'}
                          closable
                          onClick={() => toggleLockGenre(g)}
                          onClose={() => {
                            setPickedGenres((prev) => prev.filter((x) => x !== g));
                            if (isLocked) {
                              const nextL = lockedGenresRef.current.filter((x) => x !== g);
                              lockedGenresRef.current = nextL;
                              setLockedExploreGenres(nextL);
                              persistLocks(nextL, lockedTagsRef.current);
                            }
                          }}
                          style={{ margin: 0, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 3 }}
                        >
                          {isLocked && <LockOutlined style={{ fontSize: 11 }} />}
                          <span>{g}</span>
                        </Tag>
                      );
                    })}
                    {pickedTags.map((t) => {
                      const isLocked = lockedExploreTags.includes(t);
                      return (
                        <Tag
                          key={`mt_${t}`}
                          color={isLocked ? 'gold' : 'cyan'}
                          closable
                          onClick={() => toggleLockTag(t)}
                          onClose={() => {
                            setPickedTags((prev) => prev.filter((x) => x !== t));
                            if (isLocked) {
                              const nextL = lockedTagsRef.current.filter((x) => x !== t);
                              lockedTagsRef.current = nextL;
                              setLockedExploreTags(nextL);
                              persistLocks(lockedGenresRef.current, nextL);
                            }
                          }}
                          style={{ margin: 0, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 3 }}
                        >
                          {isLocked && <LockOutlined style={{ fontSize: 11 }} />}
                          <span>{t}</span>
                        </Tag>
                      );
                    })}
                  </div>
                  {selectionEval && (selectionEval.conflicts.length > 0 || selectionEval.warnings.length > 0) && (
                    <div style={{ fontSize: 11.5, color: 'var(--ds-warning)', lineHeight: 1.5 }}>
                      {[...selectionEval.conflicts, ...selectionEval.warnings].join('；')}
                    </div>
                  )}
                </div>
              )}

              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <Select
                  size="small"
                  value={customKind}
                  onChange={(v) => setCustomKind(v)}
                  style={{ width: 68 }}
                  options={[
                    { value: 'genre', label: '流派' },
                    { value: 'tag', label: '标签' },
                  ]}
                />
                <Input
                  size="small"
                  value={customInput}
                  onChange={(e) => setCustomInput(e.target.value)}
                  onPressEnter={handleAddCustomTerm}
                  placeholder="输入自定义新流派/标签（如：深海求生、异常收容），回车加入并锁定…"
                />
                <Button size="small" disabled={!customInput.trim()} onClick={handleAddCustomTerm}>
                  加入并锁定
                </Button>
              </div>
            </div>
          ) : (
            <>
              {recBasisSummary && (
                <Alert
                  type={recBasisSummary.startsWith('未选') ? 'warning' : 'info'}
                  showIcon
                  description={recBasisSummary}
                  style={{ borderRadius: 8, padding: '6px 12px', fontSize: 12 }}
                />
              )}
              <div style={{ display: 'flex', gap: 8 }}>
                <Input
                  size="small"
                  value={recHint}
                  onChange={(e) => setRecHint(e.target.value)}
                  onPressEnter={() => void fetchRecommendations()}
                  placeholder="补充偏好（可选，如：偏暗黑、轻松日常、无女主、快节奏）…"
                />
                <Button size="small" loading={recLoading} onClick={() => void fetchRecommendations()}>
                  按偏好推荐
                </Button>
              </div>

              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, alignItems: 'center' }}>
                <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>快捷偏好：</span>
                {(storyLength === 'short'
                  ? ['极致反杀', '追妻火葬场', '弹幕剧透', '悬疑反转', '发疯文学', '规则怪谈', '信息差打脸']
                  : ['偏暗黑', '轻松搞笑', '无女主', '单女主', '快节奏', '智斗烧脑', '种田基建', '苟道发育', '反套路']
                ).map((chip) => {
                  const active = recHint.includes(chip);
                  return (
                    <Tag
                      key={`chip_${chip}`}
                      color={active ? 'blue' : undefined}
                      onClick={() => {
                        setRecHint((prev) => {
                          const parts = prev.split(/[、,，\s]+/).map((s) => s.trim()).filter(Boolean);
                          const next = parts.includes(chip)
                            ? parts.filter((x) => x !== chip)
                            : [...parts, chip];
                          return next.join('、');
                        });
                      }}
                      style={{ margin: 0, cursor: 'pointer', fontSize: 11.5 }}
                    >
                      {chip}
                    </Tag>
                  );
                })}
              </div>

              {recLoading ? (
                <div style={{ padding: '28px 0', textAlign: 'center' }}>
                  <Spin />
                  <div style={{ marginTop: 10, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                    正在结合当前分类与已选参考书/选题方向生成 3 套差异化流派与标签方案…
                  </div>
                </div>
              ) : aiSchemes.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    <span><Tag color="blue" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}>蓝</Tag> 核心流派</span>
                    <span><Tag color="cyan" style={{ margin: 0, fontSize: 11, lineHeight: '16px' }}>绿</Tag> 卖点标签</span>
                    <span>· 支持勾选多套方案融合，也可点击单个标签自由挑选</span>
                  </div>
                  {aiSchemes.map((sc, idx) => {
                    const active = selectedAiSchemeIds.includes(sc.id);
                    const badgeColor =
                      sc.strategy === '爆款稳妥'
                        ? 'blue'
                        : sc.strategy === '反差混搭'
                          ? 'purple'
                          : 'gold';
                    const toggleAiScheme = () => {
                      const nextIds = active
                        ? selectedAiSchemeIds.filter((id) => id !== sc.id)
                        : [...selectedAiSchemeIds, sc.id];
                      setSelectedAiSchemeIds(nextIds);
                      const chosen = aiSchemes.filter((item) => nextIds.includes(item.id));
                      const mergedG = Array.from(new Set(chosen.flatMap((item) => item.genres)));
                      const mergedT = Array.from(new Set(chosen.flatMap((item) => item.tags)));
                      pickedGenresRef.current = mergedG;
                      pickedTagsRef.current = mergedT;
                      setPickedGenres(mergedG);
                      setPickedTags(mergedT);
                    };
                    return (
                      <div
                        key={sc.id}
                        role="button"
                        tabIndex={0}
                        onClick={toggleAiScheme}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            toggleAiScheme();
                          }
                        }}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 8,
                          border: active ? '1.5px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                          background: active ? 'var(--ds-surface-hover)' : 'var(--ds-surface)',
                          cursor: 'pointer',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 6,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <Space size={6}>
                            <Checkbox
                              checked={active}
                              onClick={(e) => e.stopPropagation()}
                              onChange={toggleAiScheme}
                            />
                            <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                              方案 {idx + 1}
                            </span>
                            <Tag color={badgeColor} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                              {sc.strategy}
                            </Tag>
                          </Space>
                          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
                            {sc.genres.length} 流派 · {sc.tags.length} 标签
                          </span>
                        </div>
                        {sc.pitch && (
                          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.55 }}>
                            {sc.pitch}
                          </div>
                        )}
                        {sc.basis.length > 0 && (
                          <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', lineHeight: 1.6 }}>
                            依据：{sc.basis.join('；')}
                          </div>
                        )}
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                          {sc.genres.map((g) => {
                            const picked = pickedGenres.includes(g);
                            return (
                              <Tag
                                key={`ag_${sc.id}_${g}`}
                                color={picked ? 'blue' : undefined}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setPickedGenres((prev) =>
                                    prev.includes(g) ? prev.filter((x) => x !== g) : [...prev, g],
                                  );
                                }}
                                style={{
                                  margin: 0,
                                  cursor: 'pointer',
                                  opacity: picked ? 1 : 0.65,
                                  borderStyle: picked ? 'solid' : 'dashed',
                                }}
                              >
                                {g}
                              </Tag>
                            );
                          })}
                          {sc.tags.map((t) => {
                            const picked = pickedTags.includes(t);
                            return (
                              <Tag
                                key={`at_${sc.id}_${t}`}
                                color={picked ? 'cyan' : undefined}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setPickedTags((prev) =>
                                    prev.includes(t) ? prev.filter((x) => x !== t) : [...prev, t],
                                  );
                                }}
                                style={{
                                  margin: 0,
                                  cursor: 'pointer',
                                  opacity: picked ? 1 : 0.65,
                                  borderStyle: picked ? 'solid' : 'dashed',
                                }}
                              >
                                {t}
                              </Tag>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}

                  {(pickedGenres.length > 0 || pickedTags.length > 0) && (
                    <div
                      style={{
                        padding: '8px 10px',
                        borderRadius: 8,
                        background: 'var(--ds-surface-subtle)',
                        border: '1px solid var(--ds-border)',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 6,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                        <Space size={6} wrap>
                          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                            待写入结果（已勾 {selectedAiSchemeIds.length} 套 · {pickedGenres.length} 流派 + {pickedTags.length} 标签）
                          </span>
                          {selectionEval && (
                            <>
                              <Tag color={selectionEval.marketAffinity >= 65 ? 'green' : selectionEval.marketAffinity >= 50 ? 'blue' : 'orange'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                                契合 {selectionEval.marketAffinity}%
                              </Tag>
                              <Tag color={selectionEval.novelty >= 55 ? 'purple' : 'default'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                                新颖 {selectionEval.novelty}%
                              </Tag>
                              <Tag color={selectionEval.conflictRisk === '低' ? 'success' : selectionEval.conflictRisk === '中' ? 'warning' : 'error'} style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                                冲突{selectionEval.conflictRisk}
                              </Tag>
                            </>
                          )}
                        </Space>
                        <Button
                          type="link"
                          size="small"
                          style={{ padding: 0, height: 'auto', fontSize: 11.5 }}
                          onClick={() => {
                            setSelectedAiSchemeIds([]);
                            pickedGenresRef.current = [];
                            pickedTagsRef.current = [];
                            setPickedGenres([]);
                            setPickedTags([]);
                          }}
                        >
                          清空已选
                        </Button>
                      </div>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                        {pickedGenres.map((g) => (
                          <Tag
                            key={`amg_${g}`}
                            color="blue"
                            closable
                            onClose={() => setPickedGenres((prev) => prev.filter((x) => x !== g))}
                            style={{ margin: 0 }}
                          >
                            {g}
                          </Tag>
                        ))}
                        {pickedTags.map((t) => (
                          <Tag
                            key={`amt_${t}`}
                            color="cyan"
                            closable
                            onClose={() => setPickedTags((prev) => prev.filter((x) => x !== t))}
                            style={{ margin: 0 }}
                          >
                            {t}
                          </Tag>
                        ))}
                      </div>
                      {selectionEval && (selectionEval.conflicts.length > 0 || selectionEval.warnings.length > 0) && (
                        <div style={{ fontSize: 11.5, color: 'var(--ds-warning)', lineHeight: 1.5 }}>
                          {[...selectionEval.conflicts, ...selectionEval.warnings].join('；')}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              ) : (
                <div style={{ padding: '20px 0', textAlign: 'center', fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                  暂无推荐结果，可输入偏好后点击「按偏好推荐」或「换一批推荐」
                </div>
              )}
            </>
          )}
        </div>
      </Modal>

      {/* 报告随时可看：不离开孵化工作区，也不用切回「AI 解读」标签页 */}
      {insightSourced && (
        <InsightReportDrawer
          open={insightReportOpen}
          onClose={() => setInsightReportOpen(false)}
          report={insightReport}
          title={project.project_name || '多榜 AI 解读报告'}
          totalBooks={insightBooks}
          boards={insightBoards}
        />
      )}
    </section>
  );
};

export default ClassificationPanel;
