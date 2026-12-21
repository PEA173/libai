import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Popover,
  Segmented,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
  message,
} from 'antd';
import {
  ArrowLeftOutlined,
  BulbOutlined,
  CheckCircleFilled,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  DownOutlined,
  FileTextOutlined,
  LoadingOutlined,
  PlusOutlined,
  ReloadOutlined,
  RightOutlined,
  RocketOutlined,
  StopOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { saveMarkdownFile } from '../ai/ConversationExport';
import { useNavigate } from 'react-router-dom';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { client } from '@/api/client';
import { inspirationApi } from '@/api/inspiration';
import { useRankingStore } from '@/stores/useRankingStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { categoriesOfChannel, type ChannelKey } from '@/constants/creationLexicon';
import type { StoryLength } from '@/types/incubation';
import { bookCoverSrc } from '@/utils/cover';
import { panelModalProps } from '@/design-system/layout/panelBounds';
import { DS_Z } from '@/design-system/tokens/layers';

const { Text } = Typography;

export interface SelectedBoardItem {
  key: string;
  platform: string;
  platformName: string;
  rankType: string;
  gender: string;
  category: string;
  label: string;
  isCurrent?: boolean;
  checked: boolean;
  bookCount?: number;
  updatedAt?: string;
}

interface GenreDistItem {
  name: string;
  count: number;
  percent: number;
}

interface BoardCardStat {
  code: string;
  platform: string;
  platform_name: string;
  rank_type: string;
  gender: string;
  category: string;
  label: string;
  book_count: number;
  serial_count: number;
  completed_count: number;
  genre_distribution: GenreDistItem[];
  distribution_metric?: 'count' | 'heat';
  top_elements: string[];
}

interface CoverItem {
  book_id: string;
  name: string;
  cover_url: string;
  board_code: string;
}

interface InsightRecordSummary {
  id: string;
  title: string;
  created_at: string;
  total_books: number;
  board_count: number;
  model: string;
  focus: string;
  status: string;
}

interface InsightRecordDetail extends InsightRecordSummary {
  think_elapsed_sec?: number;
  covers: CoverItem[];
  board_cards: BoardCardStat[];
  thinking: string;
  report_markdown: string;
}

type InsightStage = 'idle' | 'fetching' | 'reading' | 'thinking' | 'writing' | 'done' | 'error';

export interface MultiBoardInsightModalProps {
  open: boolean;
  onClose: () => void;
  initialPlatform: string;
  initialRankType: string;
  initialGender: string;
  initialCategory?: string;
  modelId?: string;
  /** 可选预填关注点（供跨平台迁移机会一键带入） */
  initialFocus?: string;
  /** 以独立工作区标签页（Tab）形态渲染，不再套外层 Drawer */
  asPage?: boolean;
}

const TOC_SECTIONS = [
  '核心结论',
  '题材风向',
  '高频卖点与设定',
  '书名与简介',
  '短剧改编分析',
  '提醒',
  '可切入的选题',
];

const BAR_TOKENS = [
  'var(--ds-accent)',
  'var(--ds-info)',
  'var(--ds-success)',
  'var(--ds-warning)',
];

function formatShortTime(iso: string): string {
  if (!iso) return '';
  const m = iso.match(/(\d{2}-\d{2})\s+(\d{2}:\d{2})/);
  return m ? `${m[1]} ${m[2]}` : iso.slice(5, 16);
}

function normalizeRankTypeLabel(rankType: string, channelName?: string): string {
  const raw = (rankType || '').trim();
  if (raw === 'read') return '阅读榜';
  if (raw === 'new') return '新书榜';
  if (raw) return raw;
  return channelName || '阅读榜';
}

function makeBoardKey(platform: string, rankType: string, gender: string, category: string): string {
  return `${platform}|${normalizeRankTypeLabel(rankType)}|${gender}|${category || '全部分类'}`;
}

function buildBoardLabel(
  platformName: string,
  rankType: string,
  gender: string,
  category: string,
): string {
  const shortPlat = platformName.replace(/(小说|中文网|文学城|故事)$/g, '') || platformName;
  const cat = category && category !== '全部分类' ? category : '全部';
  const gText = gender === 'male' ? '男频' : gender === 'female' ? '女频' : '';
  const parts = [`${shortPlat} · ${rankType}`, cat];
  if (gText && !rankType.includes(gText)) parts.push(gText);
  return parts.join(' · ');
}

/**
 * 报告「可切入的选题」里的一个脑洞（结构化解析结果）。
 * prompt 约定每个脑洞用 `### 脑洞一｜类型：…` 起头，后面逐行给字段；
 * 解析失败不抛错，返回空数组，调用方回退旧的第一条选题逻辑。
 */
export interface InsightIdea {
  index: number;
  type: string;
  title: string;
  oneLiner: string;
  coreConflict: string;
  openingHook: string;
  worldDirection: string;
  goldenFinger: string;
  characterDirection: string;
  plotDirection: string;
  targetReader: string;
  keyTags: string[];
  differentiation: string;
}

function cleanInsightLine(line: string): string {
  return String(line || '')
    .replace(/^\s*[-*+>]\s*/, '')
    .replace(/\*\*/g, '')
    .replace(/`/g, '')
    .trim();
}

function pickInsightField(block: string, labels: string[]): string {
  const pattern = new RegExp(`^(?:${labels.join('|')})\\s*[：:]\\s*(.+)$`);
  for (const line of block.split('\n')) {
    const clean = cleanInsightLine(line);
    const matched = clean.match(pattern);
    if (matched?.[1]?.trim()) return matched[1].trim();
  }
  return '';
}

/** 从解读报告中解析 3~5 个结构化脑洞；老报告/格式不符时返回空数组。 */
export function extractInsightIdeas(reportMd: string): InsightIdea[] {
  const md = String(reportMd || '');
  if (!md) return [];
  const secMatch = md.match(/^##\s*可切入的选题[^\n]*\n([\s\S]*?)(?=^##\s|(?![\s\S]))/m);
  if (!secMatch?.[1]) return [];
  const blocks = secMatch[1].split(/^#{3,4}\s+/m).slice(1);
  const ideas: InsightIdea[] = [];
  for (const rawBlock of blocks) {
    const rawFirstLine = rawBlock.split('\n', 1)[0]?.trim() || '';
    const firstLine = cleanInsightLine(rawFirstLine);
    if (!/^(脑洞|选题)/.test(firstLine)) continue;
    const body = rawBlock.slice(rawFirstLine.length);
    const headingType = firstLine.match(/[｜|]\s*(?:类型|赛道)\s*[：:]\s*(.+)$/)?.[1]?.trim() || '';
    const type = headingType || pickInsightField(body, ['类型', '赛道']);
    const titleRaw =
      pickInsightField(body, ['暂定书名', '书名', '作品名'])
      || body.match(/《([^》\n]{2,40})》/)?.[1]
      || '';
    const title = titleRaw.replace(/[《》]/g, '').trim();
    if (!title) continue;
    const keyTagsRaw = pickInsightField(body, ['关键标签', '核心标签', '标签']);
    const keyTags = keyTagsRaw
      .split(/[、，,/\s]+/)
      .map((t) => t.trim())
      .filter(Boolean)
      .slice(0, 5);
    ideas.push({
      index: ideas.length + 1,
      type,
      title,
      oneLiner: pickInsightField(body, ['一句话梗概', '一句话简介', '一句话概念', '梗概']),
      coreConflict: pickInsightField(body, ['核心冲突', '核心矛盾']),
      openingHook: pickInsightField(body, ['开篇钩子', '开篇', '前三章钩子', '前3集钩子']),
      worldDirection: pickInsightField(body, ['世界观方向', '世界观']),
      goldenFinger: pickInsightField(body, ['金手指/核心爽点', '金手指', '核心爽点', '核心卖点']),
      characterDirection: pickInsightField(body, ['核心人设方向', '人设方向', '核心人设']),
      plotDirection: pickInsightField(body, ['主线走向', '主线方向', '主线大纲']),
      targetReader: pickInsightField(body, ['目标读者/平台适配', '目标读者', '平台适配', '受众']),
      keyTags,
      differentiation: pickInsightField(body, ['差异化理由', '差异化', '差异点']),
    });
    if (ideas.length >= 5) break;
  }
  return ideas;
}

/**
 * 从解读报告的「可切入的选题」段里取第一条选题的书名与简介（规则解析，0 token）。
 *
 * 优先用新版结构化脑洞（3~5 个）；老报告没有 `### 脑洞` 小标题时回退到旧解析。
 * 解析失败一律返回空串——创建流程绝不因为解析而失败。
 */
export function extractFirstTopicFromReport(reportMd: string): { title: string; intro: string } {
  const md = String(reportMd || '');
  if (!md) return { title: '', intro: '' };
  const firstIdea = extractInsightIdeas(md)[0];
  if (firstIdea) {
    return {
      title: firstIdea.title,
      intro: firstIdea.oneLiner || firstIdea.coreConflict || firstIdea.openingHook || '',
    };
  }
  const secMatch = md.match(/^##\s*可切入的选题[^\n]*\n([\s\S]*?)(?=^##\s|(?![\s\S]))/m);
  const source = (secMatch?.[1] || md).trim();
  const titleMatch = source.match(/[《「]([^》」\n]{2,40})[》」]/);
  const title = titleMatch?.[1]?.trim() ?? '';
  if (!title) return { title: '', intro: '' };
  const tail = source.slice(source.indexOf(titleMatch![0]) + titleMatch![0].length);
  const para = tail
    .split(/\n{2,}/)
    .map((p) => p.replace(/[*_`>#]/g, '').replace(/\s+/g, ' ').trim())
    .find((p) => p.length >= 20);
  return { title, intro: para ? para.slice(0, 220) : '' };
}

export const MultiBoardInsightModal: React.FC<MultiBoardInsightModalProps> = ({
  open,
  onClose,
  initialPlatform,
  initialRankType,
  initialGender,
  initialCategory = '',
  modelId,
  initialFocus = '',
  asPage = false,
}) => {
  const navigate = useNavigate();
  const platforms = useRankingStore((s) => s.platforms);
  const { models, currentModelId } = useSettingsStore();

  const formatModelDisplayName = useCallback(
    (rawModel?: string) => {
      const raw = String(rawModel || '').trim();
      if (!raw) return '默认模型';
      const formatOne = (single: string) => {
        const s = single.trim();
        if (!s) return '';
        const matched = models.find((m) => m.id === s || m.model === s);
        if (matched) return matched.name || matched.model || s;
        let cleaned = s.replace(/-\d{10,15}-[a-z0-9]{3,10}$/i, '');
        cleaned = cleaned.replace(/^custom-/i, '');
        const dupPrefix = cleaned.match(/^([a-z0-9_]+)-\1-/i);
        if (dupPrefix) {
          cleaned = cleaned.slice(dupPrefix[1].length + 1);
        }
        return cleaned || s;
      };
      if (raw.includes(' + ')) {
        return raw
          .split(' + ')
          .map(formatOne)
          .filter(Boolean)
          .join(' + ');
      }
      return formatOne(raw);
    },
    [models],
  );
  const [savingInspiration, setSavingInspiration] = useState(false);
  const [creatingIncubation, setCreatingIncubation] = useState(false);
  // 新版报告有 3~5 个脑洞：先选一个，再按它完整填写孵化项目
  const [ideaPickerOpen, setIdeaPickerOpen] = useState(false);
  const [ideaOptions, setIdeaOptions] = useState<InsightIdea[]>([]);
  const [selectedIdeaIndex, setSelectedIdeaIndex] = useState(1);
  const [rerunPopoverOpen, setRerunPopoverOpen] = useState(false);

  // 左侧历史解读记录
  const [records, setRecords] = useState<InsightRecordSummary[]>([]);
  const [recordsLoading, setRecordsLoading] = useState(false);

  // 当前视图模式：'new'（选榜配置）| 'view'（实时解读或回看历史）
  const [viewMode, setViewMode] = useState<'new' | 'view'>('new');
  const [activeRecordId, setActiveRecordId] = useState<string | null>(null);

  // 选榜配置状态
  const [boardList, setBoardList] = useState<SelectedBoardItem[]>([]);
  const [addingBoard, setAddingBoard] = useState(false);
  const [addPlatformId, setAddPlatformId] = useState<string>('fanqie');
  const [addChannelId, setAddChannelId] = useState<string>('');
  const [addCategory, setAddCategory] = useState<string>('全部分类');
  const [focusText, setFocusText] = useState(initialFocus);
  useEffect(() => {
    if (initialFocus) setFocusText(initialFocus);
  }, [initialFocus]);
  const [insightDepth, setInsightDepth] = useState<'standard' | 'deep'>('standard');
  const [selectedModels, setSelectedModels] = useState<string[]>(() => {
    const init = modelId || currentModelId || '';
    return init ? [init] : [];
  });
  const selectedModel = selectedModels[0] || '';
  const setSelectedModel = useCallback((v: string) => {
    setSelectedModels(v ? [v] : []);
  }, []);

  // 解读过程 / 展示详情状态
  const [running, setRunning] = useState(false);
  useEffect(() => {
    if (currentModelId && !running) {
      setSelectedModels((prev) => (prev.length <= 1 ? [currentModelId] : prev));
    }
  }, [currentModelId, running]);
  const [stage, setStage] = useState<InsightStage>('idle');
  const [percent, setPercent] = useState(0);
  const [stageMsg, setStageMsg] = useState('');
  const [thinkElapsed, setThinkElapsed] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [currentTitle, setCurrentTitle] = useState('');
  const [currentModelLabel, setCurrentModelLabel] = useState('');
  const [totalBooks, setTotalBooks] = useState(0);
  const [covers, setCovers] = useState<CoverItem[]>([]);
  const [boardCards, setBoardCards] = useState<BoardCardStat[]>([]);
  const [thinkingText, setThinkingText] = useState('');
  const [thinkingOpen, setThinkingOpen] = useState(true);
  const [reportMd, setReportMd] = useState('');
  const [errorMsg, setErrorMsg] = useState('');
  const [activeToc, setActiveToc] = useState<string>(TOC_SECTIONS[0]);
  const wasOpenRef = useRef(false);

  const abortRef = useRef<AbortController | null>(null);
  const bodyScrollRef = useRef<HTMLDivElement | null>(null);

  // 拉取解读记录列表
  const loadRecords = useCallback(async () => {
    setRecordsLoading(true);
    try {
      const res: any = await client.get('/ranking/multi-insight/records');
      const list = Array.isArray(res?.records) ? res.records : Array.isArray(res?.data?.records) ? res.data.records : [];
      setRecords(list);
    } catch (err) {
      console.warn('[MultiBoardInsight] 加载解读记录失败:', err);
    } finally {
      setRecordsLoading(false);
    }
  }, []);

  // 打开抽屉时初始化候选榜单与加载记录
  useEffect(() => {
    if (!open) return;
    void loadRecords();
    setSelectedModel(modelId || currentModelId || '');

    const curPlatObj = platforms.find((p) => p.id === initialPlatform) || platforms[0];
    const curPlatId = curPlatObj?.id || initialPlatform || 'fanqie';
    const curPlatName = curPlatObj?.name || curPlatId;
    const normCat = initialCategory && initialCategory !== '全部分类' ? initialCategory : '全部分类';
    const normInitRank = normalizeRankTypeLabel(initialRankType || '阅读榜');
    const curKey = makeBoardKey(curPlatId, normInitRank, initialGender || 'male', normCat);

    const initialItems: SelectedBoardItem[] = [
      {
        key: curKey,
        platform: curPlatId,
        platformName: curPlatName,
        rankType: normInitRank,
        gender: initialGender || 'male',
        category: normCat,
        label: buildBoardLabel(curPlatName, normInitRank, initialGender || 'male', normCat),
        isCurrent: true,
        checked: true,
      },
    ];

    // 同平台其他频道顺带作为快捷候选项（默认未勾选）
    if (curPlatObj) {
      for (const ch of curPlatObj.channels.slice(0, 6)) {
        const chRankType = normalizeRankTypeLabel(ch.rankType, ch.name);
        const k = makeBoardKey(curPlatId, chRankType, ch.gender, '全部分类');
        if (initialItems.some((it) => it.key === k)) continue;
        initialItems.push({
          key: k,
          platform: curPlatId,
          platformName: curPlatName,
          rankType: chRankType,
          gender: ch.gender,
          category: '全部分类',
          label: buildBoardLabel(curPlatName, chRankType, ch.gender, '全部分类'),
          checked: false,
        });
      }
    }

    setBoardList(initialItems);
    setAddPlatformId(curPlatId);
    setAddChannelId(curPlatObj?.channels?.[0]?.id || '');
    setAddCategory('全部分类');
    if (!wasOpenRef.current && !running) {
      setViewMode('new');
      setActiveRecordId(null);
    }
    wasOpenRef.current = true;
  }, [open, initialPlatform, initialRankType, initialGender, initialCategory, platforms, modelId, currentModelId, loadRecords]);

  useEffect(() => {
    if (!open) {
      wasOpenRef.current = false;
    }
  }, [open]);

  const boardKeysSig = useMemo(() => boardList.map((b) => b.key).join('|'), [boardList]);
  useEffect(() => {
    if (!open || viewMode !== 'new' || boardList.length === 0) return;
    let cancelled = false;
    const payload = boardList.map((b) => ({
      platform: b.platform,
      rank_type: b.rankType,
      gender: b.gender,
      category: b.category === '全部分类' ? '' : b.category,
      label: b.label,
    }));
    client
      .post('/ranking/multi-insight/board-stats', { boards: payload })
      .then((res: any) => {
        if (cancelled) return;
        const stats: Array<{ book_count?: number; updated_at?: string }> = res?.stats ?? res?.data?.stats ?? [];
        if (!Array.isArray(stats) || stats.length === 0) return;
        setBoardList((prev) =>
          prev.map((item, i) => {
            const st = stats[i];
            if (!st) return item;
            return {
              ...item,
              bookCount: Number(st.book_count || 0),
              updatedAt: st.updated_at || '',
            };
          }),
        );
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [open, viewMode, boardKeysSig]);

  // 联动添加器：平台切换时重置榜单与分类
  const addPlatformObj = useMemo(
    () => platforms.find((p) => p.id === addPlatformId) || platforms[0],
    [platforms, addPlatformId],
  );
  const addChannelObj = useMemo(
    () => addPlatformObj?.channels.find((c) => c.id === addChannelId) || addPlatformObj?.channels[0],
    [addPlatformObj, addChannelId],
  );

  useEffect(() => {
    if (addPlatformObj && (!addChannelId || !addPlatformObj.channels.some((c) => c.id === addChannelId))) {
      setAddChannelId(addPlatformObj.channels[0]?.id || '');
      setAddCategory('全部分类');
    }
  }, [addPlatformObj, addChannelId]);

  const handleConfirmAddBoard = () => {
    if (!addPlatformObj || !addChannelObj) return;
    const rawCat = addCategory || '全部分类';
    // 番茄短故事没有“全部”频道；未选分类时与后端默认口径对齐为「婚姻家庭」
    const cat = addChannelObj.gender === 'short' && rawCat === '全部分类' ? '婚姻家庭' : rawCat;
    const normRank = normalizeRankTypeLabel(addChannelObj.rankType, addChannelObj.name);
    const key = makeBoardKey(addPlatformObj.id, normRank, addChannelObj.gender, cat);
    setBoardList((prev) => {
      if (prev.some((it) => it.key === key)) {
        return prev.map((it) => (it.key === key ? { ...it, checked: true } : it));
      }
      return [
        ...prev,
        {
          key,
          platform: addPlatformObj.id,
          platformName: addPlatformObj.name,
          rankType: normRank,
          gender: addChannelObj.gender,
          category: cat,
          label: buildBoardLabel(addPlatformObj.name, normRank, addChannelObj.gender, cat),
          checked: true,
        },
      ];
    });
    setAddingBoard(false);
  };

  const checkedBoards = useMemo(() => boardList.filter((b) => b.checked), [boardList]);

  const handleStop = () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    setRunning(false);
    setStage('idle');
    message.info('已停止当前解读');
  };

  // 开始多榜流式解读（支持单模型或多选 2~4 个模型联合共创融合解读）
  const handleStartInsight = async (overrideBoards?: SelectedBoardItem[], overrideModelId?: string) => {
    const targetBoards = overrideBoards || checkedBoards;
    if (targetBoards.length === 0) {
      message.warning('请至少勾选一个要解读的榜单');
      return;
    }
    const modelsToRun: string[] =
      overrideModelId !== undefined
        ? (overrideModelId ? [overrideModelId] : [])
        : selectedModels.slice(0, 4);
    const effModelId = modelsToRun[0] || '';
    const initModelLabel = modelsToRun.length >= 2 ? modelsToRun.join(' + ') : (effModelId || '默认模型');

    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
    }
    const controller = new AbortController();
    abortRef.current = controller;

    setViewMode('view');
    setActiveRecordId('__running__');
    setRunning(true);
    setStage('fetching');
    setPercent(10);
    setStageMsg(`正在取榜（${targetBoards.length} 个榜）...`);
    setThinkElapsed(0);
    setCurrentTitle(targetBoards.map((b) => b.label).join(' + '));
    setCurrentModelLabel(initModelLabel);
    setTotalBooks(0);
    setCovers([]);
    setBoardCards([]);
    setThinkingText('');
    setThinkingOpen(true);
    setReportMd('');
    setErrorMsg('');

    try {
      const resp = await fetch('/api/ranking/multi-insight/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          boards: targetBoards.map((b) => ({
            platform: b.platform,
            rank_type: b.rankType,
            gender: b.gender,
            category: b.category === '全部分类' ? '' : b.category,
            label: b.label,
          })),
          focus: focusText.trim(),
          model: effModelId,
          models: modelsToRun,
          depth: insightDepth,
        }),
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`服务响应异常 (${resp.status})`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      const processBlock = (block: string) => {
        const lines = block.split('\n');
        let evName = 'message';
        const dataLines: string[] = [];
        for (const ln of lines) {
          if (ln.startsWith('event:')) evName = ln.slice(6).trim();
          else if (ln.startsWith('data:')) dataLines.push(ln.slice(5).trim());
        }
        if (!dataLines.length) return;
        let payload: any;
        try {
          payload = JSON.parse(dataLines.join('\n'));
        } catch {
          return;
        }

        if (evName === 'stage') {
          setStage(payload.stage || 'thinking');
          if (typeof payload.percent === 'number') setPercent(payload.percent);
          if (payload.message) setStageMsg(payload.message);
          if (typeof payload.elapsed_sec === 'number') setThinkElapsed(payload.elapsed_sec);
          if (payload.model) setCurrentModelLabel(payload.model);
        } else if (evName === 'boards_ready') {
          setStage('reading');
          setPercent(payload.percent ?? 32);
          setStageMsg(`正在读榜 ${payload.board_cards?.length || targetBoards.length} 个榜 · ${payload.total_books || 0} 本${payload.notice ? ` · ${payload.notice}` : ''}`);
          if (payload.title) setCurrentTitle(payload.title);
          setTotalBooks(Number(payload.total_books || 0));
          setCovers(Array.isArray(payload.covers) ? payload.covers : []);
          setBoardCards(Array.isArray(payload.board_cards) ? payload.board_cards : []);
        } else if (evName === 'thinking') {
          setStage(payload.stage || 'thinking');
          if (typeof payload.percent === 'number') setPercent(payload.percent);
          if (typeof payload.elapsed_sec === 'number') setThinkElapsed(payload.elapsed_sec);
          if (payload.text) setThinkingText(payload.text);
          else if (payload.delta) setThinkingText((prev) => prev + payload.delta);
        } else if (evName === 'content') {
          setStage('writing');
          if (typeof payload.percent === 'number') setPercent(payload.percent);
          if (payload.delta) {
            setReportMd((prev) => {
              if (!prev) setThinkingOpen(false);
              return prev + payload.delta;
            });
          }
        } else if (evName === 'done') {
          setStage('done');
          setPercent(100);
          setStageMsg('解读完成');
          setRunning(false);
          if (payload.record_id) setActiveRecordId(payload.record_id);
          if (payload.record?.report_markdown) setReportMd(payload.record.report_markdown);
          if (payload.record?.thinking) setThinkingText(payload.record.thinking);
          void loadRecords();
        } else if (evName === 'error') {
          setStage('error');
          setRunning(false);
          setErrorMsg(payload.message || '解读生成失败，请稍后重试');
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split('\n\n');
        buffer = parts.pop() || '';
        for (const p of parts) {
          if (p.trim()) processBlock(p);
        }
      }
      if (buffer.trim()) processBlock(buffer);
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.warn('[MultiBoardInsight] 流式解读异常:', err);
        setStage('error');
        setErrorMsg('AI 解读请求失败，请检查网络连接或模型配置后重试');
      }
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  };

  // 点击左侧历史记录回看详情
  const handleSelectRecord = async (recId: string) => {
    if (running) {
      message.info('当前正在解读中，请先等待完成或点击停止');
      return;
    }
    setViewMode('view');
    setActiveRecordId(recId);
    setDetailLoading(true);
    setErrorMsg('');
    try {
      const res: any = await client.get(`/ranking/multi-insight/records/${encodeURIComponent(recId)}`);
      const rec: InsightRecordDetail | undefined = res?.record ?? res?.data?.record;
      if (!rec) {
        setErrorMsg('未找到该条解读记录');
        return;
      }
      setCurrentTitle(rec.title || 'AI 解读');
      setCurrentModelLabel(rec.model || '');
      setTotalBooks(Number(rec.total_books || 0));
      setThinkElapsed(Number(rec.think_elapsed_sec || 0));
      setCovers(Array.isArray(rec.covers) ? rec.covers : []);
      setBoardCards(Array.isArray(rec.board_cards) ? rec.board_cards : []);
      setThinkingText(rec.thinking || '');
      setThinkingOpen(false);
      setReportMd(rec.report_markdown || '');
      setStage('done');
      setPercent(100);
    } catch (err) {
      console.warn('[MultiBoardInsight] 读取解读记录详情失败:', err);
      setErrorMsg('加载历史解读记录失败，请稍后重试');
    } finally {
      setDetailLoading(false);
    }
  };

  const handleDeleteRecord = async (recId: string) => {
    try {
      await client.delete(`/ranking/multi-insight/records/${encodeURIComponent(recId)}`);
      setRecords((prev) => prev.filter((r) => r.id !== recId));
      if (activeRecordId === recId) {
        setViewMode('new');
        setActiveRecordId(null);
      }
      message.success('已删除该条解读记录');
    } catch (err) {
      console.warn('[MultiBoardInsight] 删除记录失败:', err);
      message.error('删除失败，请稍后重试');
    }
  };

  const handleCopyReport = () => {
    if (!reportMd) return;
    navigator.clipboard
      .writeText(`# ${currentTitle}\n\n${reportMd}`)
      .then(() => message.success('已复制完整解读报告'))
      .catch(() => message.warning('复制失败，请手动选择文本复制'));
  };

  const handleDownloadReport = async () => {
    if (!reportMd) return;
    const safeTitle = (currentTitle || '多榜AI解读报告')
      .replace(/[\\/:*?"<>|]/g, '_')
      .slice(0, 48)
      .trim() || '多榜AI解读报告';
    const stamp = new Date().toISOString().slice(0, 10);
    const filename = `${safeTitle}_${stamp}.md`;
    const content = `# ${currentTitle}\n\n${reportMd}\n`;
    const res = await saveMarkdownFile(filename, content);
    if (res.canceled) return;
    if (res.ok) {
      message.success(res.savedPath ? `已保存报告到 ${res.savedPath}` : '已下载解读报告');
    } else {
      message.warning('下载报告失败，请稍后重试');
    }
  };

  /** 将当前解读报告存入全局灵感箱 */
  const handleSaveToInspiration = async () => {
    if (!reportMd || savingInspiration) return;
    setSavingInspiration(true);
    try {
      const summaryLines = boardCards
        .map((c) => `${c.label}（${c.book_count}本，连载${c.serial_count}本）`)
        .join('；');
      await inspirationApi.create({
        title: `榜单解读 · ${(currentTitle || '多榜趋势分析').slice(0, 48)}`,
        source_type: 'ai_insight',
        user_note: reportMd,
        evidence: summaryLines ? `样本范围：${summaryLines}` : `样本总数：${totalBooks} 本`,
        usage: 'reference',
        source_work: currentTitle || '多榜 AI 解读',
      });
      message.success('已存入全局灵感箱，可在「素材与灵感」或孵化工作台随时引用');
    } catch (err) {
      console.error('[MultiBoardInsight] 存入灵感箱失败:', err);
      message.error('存入灵感箱失败，请稍后再试');
    } finally {
      setSavingInspiration(false);
    }
  };

  /** 以当前解读报告作为创作来源新建孵化项目并跳转进入工作区 */
  /** 点「以此新建孵化项目」：新版报告先让作者选一个脑洞，老报告直接走原逻辑。 */
  const handleCreateIncubationProject = async () => {
    if (!reportMd || creatingIncubation) return;
    const ideas = extractInsightIdeas(reportMd);
    if (ideas.length > 0) {
      setIdeaOptions(ideas);
      setSelectedIdeaIndex(ideas[0].index);
      setIdeaPickerOpen(true);
      return;
    }
    await createIncubationFromIdea(null);
  };

  /**
   * 用选中的脑洞（或老报告的第一条选题）新建孵化项目。
   * 选中脑洞时把报告里的方向性字段写满蓝图与各阶段草稿，避免项目建完仍是空壳。
   */
  const createIncubationFromIdea = async (idea: InsightIdea | null) => {
    if (!reportMd || creatingIncubation) return;
    setCreatingIncubation(true);
    try {
      const store = useIncubationStore.getState();
      const proj = await store.createProject();
      const lead = boardCards[0];
      const topic = idea
        ? { title: idea.title, intro: idea.oneLiner || idea.coreConflict || idea.openingHook || '' }
        : extractFirstTopicFromReport(reportMd);
      const shortTitle = (topic.title || currentTitle || '榜单解读孵化').slice(0, 28);
      const isShortBoard =
        boardCards.some(
          (c) =>
            c.platform === 'zhihu_yanyan'
            || c.gender === 'short'
            || c.rank_type?.includes('短篇')
            || c.rank_type?.includes('短故事')
        );
      // 短故事频道不区分男女频；按主分类名推断孵化频道（男生生活/男生情感 → 男频）
      const leadCategory = String(lead?.category || '');
      const channel: ChannelKey =
        lead?.gender === 'male' || (isShortBoard && /男生/.test(leadCategory)) ? 'male' : 'female';
      const storyLength: StoryLength = isShortBoard ? 'short' : 'long';
      const validCats = categoriesOfChannel(channel, storyLength);

      const pickMatchingCategory = (): string => {
        const candidates: string[] = [];
        if (lead?.category && lead.category !== '全部' && lead.category !== '全部分类') {
          candidates.push(lead.category);
        }
        // 选中的脑洞类型/标签优先参与分类匹配（选哪个脑洞就尽量落哪个题材）
        if (idea?.type) candidates.push(idea.type);
        if (idea?.keyTags?.length) candidates.push(...idea.keyTags);
        for (const card of boardCards) {
          for (const gd of card.genre_distribution || []) {
            if (gd?.name) candidates.push(gd.name);
          }
          for (const el of card.top_elements || []) {
            if (el) candidates.push(el);
          }
        }
        // 1) 精确命中或子串命中当前合法分类池
        for (const raw of candidates) {
          const exact = validCats.find((c) => c === raw);
          if (exact) return exact;
          const partial = validCats.find((c) => c.includes(raw) || raw.includes(c));
          if (partial) return partial;
        }
        // 2) 常见榜单大类关键词语义映射
        const joined = candidates.join(' ');
        const keywordMap: Array<[RegExp, string[]]> = storyLength === 'short'
          ? [
              [/悬疑|推理|惊悚|灵异/, ['悬疑反转']],
              [/脑洞|系统|弹幕|规则/, ['脑洞规则']],
              [/现实|世情|家庭/, ['现实情感']],
              [/古言|古风|宫斗|宅斗|权谋/, ['古言宅斗', '古风权谋']],
              [/爽文|大女主|打脸|逆袭/, ['爽文打脸', '都市逆袭']],
              [/年代|重生/, ['年代重生']],
              [/言情|虐恋|白月光|追妻/, ['现言虐恋']],
            ]
          : [
              [/悬疑|推理|灵异/, ['女频悬疑', '悬疑脑洞', '悬疑灵异']],
              [/宫斗|宅斗|权谋/, ['宫斗宅斗', '历史古代']],
              [/古言|古风/, ['古风世情', '古言脑洞']],
              [/玄幻|仙侠/, ['玄幻言情', '东方仙侠', '传统玄幻']],
              [/脑洞|系统|快穿/, ['现言脑洞', '都市脑洞', '快穿']],
              [/科幻|末世/, ['科幻末世']],
              [/年代|种田/, ['年代', '种田', '都市种田']],
              [/言情|霸总|豪门|甜宠/, ['豪门总裁', '青春甜宠', '职场婚恋']],
            ];
        for (const [re, targets] of keywordMap) {
          if (re.test(joined)) {
            const hit = targets.find((t) => validCats.includes(t));
            if (hit) return hit;
          }
        }
        return validCats[0] || '';
      };

      const category = pickMatchingCategory();
      // 短故事的题材前缀是「短篇-」（与孵化工作区一致），不能写男女频
      const genrePrefix = storyLength === 'short' ? '短篇' : (channel === 'female' ? '女频' : '男频');
      const genre = channel && category ? `${genrePrefix}-${category}` : '';
      const maxIntro = storyLength === 'short' ? 300 : 500;
      const composedIntro = idea
        ? [idea.oneLiner, idea.openingHook ? `开篇钩子：${idea.openingHook}` : '', idea.coreConflict ? `核心冲突：${idea.coreConflict}` : '']
          .filter(Boolean)
          .join('\n')
        : '';
      const introText = (composedIntro || topic.intro || '').slice(0, maxIntro);
      const reportFullText = `【榜单 AI 解读报告：${currentTitle || '多榜趋势'}（样本 ${totalBooks} 本）】\n\n${reportMd}`;
      const sourceCard = {
        type: 'ai_ideation',
        id: `mbi_card_${Date.now().toString(36)}`,
        title: `榜单解读 · ${shortTitle}`,
        content: reportMd.slice(0, 1800),
        metadata: {
          source_type: 'multi_board_insight',
          total_books: totalBooks,
          boards: boardCards.map((c) => c.label),
          ...(idea ? { idea_type: idea.type, idea_title: idea.title } : {}),
        },
        added_at: new Date().toISOString(),
      };
      await store.updateProject(proj.project_id, {
        project_name: `选题 · ${shortTitle}`,
        blueprint: {
          ...proj.blueprint,
          // 来源标记：孵化工作区据此把第一步做成「按报告自动填」，与手动新建区分
          thesis_source: idea?.type
            ? `多榜 AI 解读 · ${idea.type} · ${shortTitle}`
            : `多榜 AI 解读 · ${shortTitle}`,
          story_length: storyLength,
          ...(storyLength === 'short' ? { word_count_tier: '1w_3w' as const } : {}),
          channel,
          ...(category ? { category } : {}),
          ...(genre ? { genre } : {}),
          // 报告里的推荐选题 → 书名与简介（第二步不再空白）；解析不到就不写
          ...(topic.title ? { title: topic.title } : {}),
          ...(introText ? { intro: introText } : {}),
          // 选中的脑洞：把完整方向写进蓝图，孵化各阶段不再从零开始
          ...(idea ? {
            ...(idea.oneLiner ? { one_liner: idea.oneLiner } : {}),
            ...(idea.goldenFinger ? { selling_point: idea.goldenFinger } : {}),
            ...(idea.coreConflict ? { story_core: idea.coreConflict } : {}),
            ...(idea.targetReader ? { target_reader: idea.targetReader } : {}),
            ...(idea.worldDirection ? { world_direction: idea.worldDirection } : {}),
            ...(idea.characterDirection ? { character_direction: idea.characterDirection } : {}),
            ...(idea.plotDirection ? { plot_direction: idea.plotDirection } : {}),
            ...(idea.keyTags.length > 0 ? { key_tags: idea.keyTags } : {}),
            ...(idea.type ? { core_genres: [idea.type] } : {}),
          } : {}),
        },
        stage_contents: {
          ...proj.stage_contents,
          ...(topic.title ? { title: { ...proj.stage_contents.title, draft: topic.title } } : {}),
          ...(introText ? { intro: { ...proj.stage_contents.intro, draft: introText } } : {}),
          ...(idea ? {
            ...(idea.worldDirection ? {
              world: {
                ...proj.stage_contents.world,
                draft: idea.worldDirection,
                fields: {
                  ...(proj.stage_contents.world?.fields ?? {}),
                  cognition: idea.worldDirection,
                  ...(idea.differentiation ? { core_variable: idea.differentiation } : {}),
                },
              },
            } : {}),
            ...(idea.goldenFinger ? {
              gold_finger: {
                ...proj.stage_contents.gold_finger,
                draft: idea.goldenFinger,
                fields: {
                  ...(proj.stage_contents.gold_finger?.fields ?? {}),
                  mechanism: idea.goldenFinger,
                },
              },
            } : {}),
            ...(idea.characterDirection ? {
              characters: {
                ...proj.stage_contents.characters,
                draft: idea.characterDirection,
                fields: {
                  ...(proj.stage_contents.characters?.fields ?? {}),
                  protagonist: idea.characterDirection,
                },
              },
            } : {}),
            ...((idea.plotDirection || idea.openingHook || idea.coreConflict) ? {
              outline: {
                ...proj.stage_contents.outline,
                draft: idea.plotDirection,
                fields: {
                  ...(proj.stage_contents.outline?.fields ?? {}),
                  ...(idea.openingHook ? { starting_point: idea.openingHook } : {}),
                  ...(idea.coreConflict ? { core_conflict: idea.coreConflict } : {}),
                  ...(idea.oneLiner ? { main_goal: idea.oneLiner } : {}),
                  ...(idea.plotDirection ? { final_direction: idea.plotDirection } : {}),
                },
              },
            } : {}),
          } : {}),
        },
        ai_content: {
          ...proj.ai_content,
          sources_text: reportFullText,
        },
      });
      await store.appendSourceCards(proj.project_id, [sourceCard]);
      message.success(
        idea
          ? `已用「${idea.title}」新建孵化项目，书名/简介/世界观/人设/大纲已按脑洞填入`
          : '已带着这份解读报告新建孵化项目，正在进入工作区',
      );
      setIdeaPickerOpen(false);
      onClose();
      navigate(`/incubate/${encodeURIComponent(proj.project_id)}/workspace`, {
        state: {
          returnTo: window.location.pathname + window.location.search,
          returnLabel: '返回 AI 解读',
        },
      });
    } catch (err) {
      console.error('[MultiBoardInsight] 新建孵化项目失败:', err);
      message.error('新建孵化项目失败，请稍后再试');
    } finally {
      setCreatingIncubation(false);
    }
  };

  const scrollToHeading = (heading: string) => {
    setActiveToc(heading);
    const el = document.getElementById(`mbi-sec-${heading}`);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  const handleReportScroll = useCallback(() => {
    const container = bodyScrollRef.current;
    if (!container || viewMode !== 'view') return;
    if (container.scrollTop + container.clientHeight >= container.scrollHeight - 16) {
      for (let i = TOC_SECTIONS.length - 1; i >= 0; i -= 1) {
        if (document.getElementById(`mbi-sec-${TOC_SECTIONS[i]}`)) {
          setActiveToc(TOC_SECTIONS[i]);
          return;
        }
      }
    }
    const containerTop = container.getBoundingClientRect().top;
    let current = TOC_SECTIONS[0];
    for (const sec of TOC_SECTIONS) {
      const el = document.getElementById(`mbi-sec-${sec}`);
      if (!el) continue;
      if (el.getBoundingClientRect().top - containerTop <= 120) {
        current = sec;
      }
    }
    setActiveToc(current);
  }, [viewMode]);

  const stageStepState = (step: 'fetching' | 'reading' | 'thinking' | 'writing') => {
    const order = ['fetching', 'reading', 'thinking', 'writing', 'done'];
    const curIdx = order.indexOf(stage);
    const stepIdx = order.indexOf(step);
    if (curIdx > stepIdx || stage === 'done') return 'done';
    if (curIdx === stepIdx) return 'active';
    return 'pending';
  };

  const headerNode = (
    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
      {asPage && (
        <Button
          size="small"
          type="text"
          icon={<ArrowLeftOutlined />}
          onClick={onClose}
          style={{ padding: '0 6px', color: 'var(--ds-text-secondary)' }}
        >
          返回
        </Button>
      )}
      <ThunderboltOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
      <span style={{ fontWeight: 700, fontSize: 15 }}>AI 解读</span>
      <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
        跨平台多榜联合对比 · 实时深度分析 · 自动留存解读记录
      </Text>
    </div>
  );

  const mainContent = (
    <>
      {/* 左侧栏：+ 新的解读 + 解读记录 */}
      <div
        style={{
          width: 252,
          flexShrink: 0,
          borderRight: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          display: 'flex',
          flexDirection: 'column',
          height: '100%',
        }}
      >
        <div style={{ padding: 12, borderBottom: '1px solid var(--ds-border)' }}>
          <Button
            block
            icon={<PlusOutlined />}
            type={viewMode === 'new' ? 'primary' : 'default'}
            disabled={running}
            onClick={() => {
              setViewMode('new');
              setActiveRecordId(null);
            }}
            style={{ borderRadius: 8, fontWeight: 600 }}
          >
            新的解读
          </Button>
        </div>
        <div style={{ padding: '10px 14px 6px', fontSize: 12, color: 'var(--ds-text-tertiary)', fontWeight: 600 }}>
          解读记录（{records.length}）
        </div>
        <div style={{ flex: 1, overflowY: 'auto', padding: '0 8px 12px' }}>
          {running && (
            <div
              onClick={() => setViewMode('view')}
              style={{
                padding: '10px 10px',
                borderRadius: 8,
                marginBottom: 6,
                cursor: 'pointer',
                background: 'var(--ds-interactive-bg-soft)',
                border: '1px solid var(--ds-accent)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'flex-start', gap: 6, fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                <LoadingOutlined style={{ color: 'var(--ds-accent)', marginTop: 3 }} />
                <span style={{ lineHeight: 1.4 }}>{currentTitle || '正在解读...'}</span>
              </div>
              <div style={{ fontSize: 11, color: 'var(--ds-accent)', marginTop: 4, paddingLeft: 18 }}>
                正在解读 · {percent}%
              </div>
            </div>
          )}

          {recordsLoading && records.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 24 }}>
              <Spin size="small" />
            </div>
          ) : records.length === 0 && !running ? (
            <div style={{ padding: '28px 12px', textAlign: 'center', color: 'var(--ds-text-tertiary)', fontSize: 12, minHeight: 260, display: 'flex', alignItems: 'center', justifyContent: 'center', lineHeight: 1.7 }}>
              暂无历史解读记录，开始第一次跨榜解读后会自动保存在这里。
            </div>
          ) : (
            records.map((rec) => {
              const isActive = viewMode === 'view' && activeRecordId === rec.id;
              return (
                <div
                  key={rec.id}
                  onClick={() => void handleSelectRecord(rec.id)}
                  style={{
                    padding: '9px 10px',
                    borderRadius: 8,
                    marginBottom: 4,
                    cursor: 'pointer',
                    background: isActive ? 'var(--ds-interactive-bg-soft)' : 'transparent',
                    border: `1px solid ${isActive ? 'var(--ds-border-hover)' : 'transparent'}`,
                    transition: 'background 0.15s',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 6 }}>
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 6,
                        fontSize: 12.5,
                        fontWeight: isActive ? 600 : 500,
                        color: 'var(--ds-text-primary)',
                        lineHeight: 1.4,
                        minWidth: 0,
                      }}
                    >
                      <FileTextOutlined style={{ color: 'var(--ds-text-tertiary)', marginTop: 3, flexShrink: 0 }} />
                      <span
                        style={{
                          display: '-webkit-box',
                          WebkitLineClamp: 2,
                          WebkitBoxOrient: 'vertical',
                          overflow: 'hidden',
                        }}
                      >
                        {rec.title}
                      </span>
                    </div>
                    <Popconfirm
                      title="删除这条解读记录？"
                      onConfirm={(e) => {
                        e?.stopPropagation();
                        void handleDeleteRecord(rec.id);
                      }}
                      onCancel={(e) => e?.stopPropagation()}
                    >
                      <Button
                        type="text"
                        size="small"
                        icon={<DeleteOutlined />}
                        onClick={(e) => e.stopPropagation()}
                        style={{ padding: 2, height: 20, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}
                      />
                    </Popconfirm>
                  </div>
                  <div
                    style={{
                      fontSize: 11,
                      color: 'var(--ds-text-tertiary)',
                      marginTop: 4,
                      paddingLeft: 18,
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                    title={rec.model ? `模型：${formatModelDisplayName(rec.model)}` : undefined}
                  >
                    {formatShortTime(rec.created_at)} · {rec.total_books} 本
                    {rec.model ? ` · ${formatModelDisplayName(rec.model)}` : ''}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 右侧主区 */}
      <div
        ref={bodyScrollRef}
        onScroll={handleReportScroll}
        style={{
          flex: 1,
          minWidth: 0,
          height: '100%',
          overflowY: 'auto',
          padding: '20px 24px 36px',
        }}
      >
        {viewMode === 'new' ? (
          /* ===== 模式 1：新的解读（跨平台多榜选榜配置） ===== */
          <div
            style={{
              /* 边角批1 第11项：配置卡放宽吃掉右侧空白（820→980），下半屏不再整片空 */
              maxWidth: 980,
              margin: '0 auto',
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
              borderRadius: 12,
              padding: 20,
              boxShadow: 'var(--ds-shadow-subtle)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <ThunderboltOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
                <span style={{ fontSize: 15, fontWeight: 700, color: 'var(--ds-text-primary)' }}>新的解读</span>
              </div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {(() => {
                  const selBooks = checkedBoards.reduce((acc, b) => acc + (b.bookCount || 0), 0);
                  return `已选 ${checkedBoards.length} 个${selBooks > 0 ? ` · ${selBooks} 本` : '榜'}（最多支持 6 个榜联合对比）`;
                })()}
              </Text>
            </div>

            <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', marginBottom: 8, fontWeight: 500 }}>
              要读的榜（可同时勾选不同平台与不同分类）
            </div>

            <div
              style={{
                border: '1px solid var(--ds-border)',
                borderRadius: 10,
                overflow: 'hidden',
                marginBottom: 16,
              }}
            >
              {boardList.map((item, idx) => {
                const formatRightStat = () => {
                  const cnt = item.bookCount;
                  if (typeof cnt !== 'number') return null;
                  if (cnt === 0) return '待抓取';
                  const tsRaw = (item.updatedAt || '').trim();
                  let timeTag = '';
                  if (tsRaw) {
                    const parsed = Date.parse(tsRaw.replace(' ', 'T'));
                    if (!Number.isNaN(parsed)) {
                      const diffMin = Math.floor((Date.now() - parsed) / 60000);
                      if (diffMin >= 0 && diffMin < 5) {
                        timeTag = '刚取';
                      } else {
                        const d = new Date(parsed);
                        const mm = String(d.getMonth() + 1).padStart(2, '0');
                        const dd = String(d.getDate()).padStart(2, '0');
                        const hh = String(d.getHours()).padStart(2, '0');
                        const mi = String(d.getMinutes()).padStart(2, '0');
                        timeTag = `${mm}-${dd} ${hh}:${mi}`;
                      }
                    }
                  }
                  return timeTag ? `${cnt} 本 · ${timeTag}` : `${cnt} 本`;
                };
                const rightStat = formatRightStat();
                return (
                <div
                  key={item.key}
                  onClick={() => {
                    setBoardList((prev) =>
                      // 批1B：最多 6 个榜，超限明示拦截，不再勾上却被后端静默截断
                      (!item.checked && prev.filter((b) => b.checked).length >= 6)
                        ? (message.warning('最多联合解读 6 个榜，请先取消一个再勾选'), prev)
                        : prev.map((b) => (b.key === item.key ? { ...b, checked: !b.checked } : b)),
                    );
                  }}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '10px 14px',
                    cursor: 'pointer',
                    background: item.checked ? 'var(--ds-interactive-bg-soft)' : 'transparent',
                    borderBottom: idx < boardList.length - 1 || addingBoard ? '1px solid var(--ds-border)' : 'none',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <Checkbox checked={item.checked} />
                    <Tag color="blue" style={{ margin: 0, borderRadius: 4, fontSize: 11 }}>
                      {item.platformName.replace(/(小说|中文网|文学城|故事)$/g, '') || item.platformName}
                    </Tag>
                    <span style={{ fontSize: 13, color: 'var(--ds-text-primary)', fontWeight: item.checked ? 600 : 400 }}>
                      {item.rankType} · {item.category}
                      {item.gender === 'male' && !item.rankType.includes('男频') ? ' · 男频' : ''}
                      {item.gender === 'female' && !item.rankType.includes('女频') ? ' · 女频' : ''}
                    </span>
                    {item.isCurrent && (
                      <Tag style={{ margin: 0, fontSize: 11, borderRadius: 4 }}>刚看的</Tag>
                    )}
                  </div>
                  {rightStat && (
                    <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                      {rightStat}
                    </span>
                  )}
                </div>
                );
              })}

              {/* + 添加别的榜（对齐 AI 扫榜交互：平台切换 + 榜单胶囊横排 + 分类下划线横排） */}
              {addingBoard ? (
                <div
                  style={{
                    padding: '12px 14px',
                    background: 'var(--ds-canvas)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 10,
                  }}
                >
                  {/* 顶行：平台选择 + 确认/取消 */}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                    <Select
                      size="small"
                      style={{ width: 140 }}
                      value={addPlatformId}
                      onChange={(v) => setAddPlatformId(v)}
                      options={platforms.map((p) => ({ label: p.name, value: p.id }))}
                    />
                    <Space size={6}>
                      <Button size="small" type="primary" onClick={handleConfirmAddBoard}>
                        确认添加
                      </Button>
                      <Button size="small" onClick={() => setAddingBoard(false)}>
                        取消
                      </Button>
                    </Space>
                  </div>

                  {/* 第一排：榜单/频道横向胶囊（与 AI 扫榜同款） */}
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      flexWrap: 'wrap',
                      gap: 4,
                      padding: 4,
                      borderRadius: 8,
                      background: 'var(--ds-surface-subtle)',
                    }}
                  >
                    {(addPlatformObj?.channels || []).map((c) => {
                      const active = c.id === addChannelObj?.id;
                      return (
                        <button
                          key={c.id}
                          type="button"
                          onClick={() => {
                            setAddChannelId(c.id);
                            setAddCategory('全部分类');
                          }}
                          style={{
                            border: 'none',
                            borderRadius: 6,
                            padding: '5px 11px',
                            fontSize: 12.5,
                            lineHeight: '18px',
                            cursor: 'pointer',
                            background: active ? 'var(--ds-surface)' : 'transparent',
                            color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
                            fontWeight: active ? 600 : 400,
                            boxShadow: active ? 'var(--ds-shadow-xs)' : 'none',
                            transition: 'all 0.15s ease',
                          }}
                        >
                          {c.name}
                        </button>
                      );
                    })}
                  </div>

                  {/* 第二排：分类横向标签行（与 AI 扫榜同款绿色下划线高亮） */}
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      flexWrap: 'wrap',
                      gap: '4px 14px',
                      borderBottom: '1px solid var(--ds-border)',
                      paddingBottom: 2,
                    }}
                  >
                    {(addChannelObj?.subCategories?.length
                      ? addChannelObj.subCategories
                      : [{ name: '全部分类' }]
                    ).map((sc) => {
                      const active = sc.name === addCategory;
                      return (
                        <button
                          key={sc.name}
                          type="button"
                          onClick={() => setAddCategory(sc.name)}
                          style={{
                            border: 'none',
                            borderBottom: active ? '2px solid var(--ds-accent)' : '2px solid transparent',
                            background: 'transparent',
                            padding: '4px 2px 6px',
                            marginBottom: -3,
                            fontSize: 12.5,
                            lineHeight: '18px',
                            cursor: 'pointer',
                            color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                            fontWeight: active ? 600 : 400,
                            transition: 'color 0.15s ease, border-color 0.15s ease',
                          }}
                        >
                          {sc.name}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div
                  onClick={() => setAddingBoard(true)}
                  style={{
                    padding: '10px 14px',
                    cursor: 'pointer',
                    color: 'var(--ds-accent)',
                    fontSize: 13,
                    fontWeight: 500,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    borderTop: '1px solid var(--ds-border)',
                  }}
                >
                  <PlusOutlined />
                  <span>添加别的榜（支持跨平台、多分类自由组合）</span>
                </div>
              )}
            </div>

            <div style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', marginBottom: 6, fontWeight: 500 }}>
              关注点（可选）
            </div>
            <Input
              value={focusText}
              onChange={(e) => setFocusText(e.target.value)}
              placeholder="可空，如：想写都市脑洞 / 重点对比两榜开篇钩子与读者付费偏好"
              style={{ marginBottom: 14, borderRadius: 8 }}
              allowClear
            />

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10, marginBottom: 16 }}>
              <Space size={8} wrap>
                <Text type="secondary" style={{ fontSize: 12 }}>解读深度：</Text>
                <Segmented
                  size="small"
                  value={insightDepth}
                  onChange={(v) => setInsightDepth(v as 'standard' | 'deep')}
                  options={[
                    { label: '标准（全量书单 + 均衡简介）', value: 'standard' },
                    { label: '深度（逐本全量简介精读）', value: 'deep' },
                  ]}
                />
              </Space>
              <Text type="secondary" style={{ fontSize: 11.5 }}>
                {insightDepth === 'deep'
                  ? '超过 100 本自动分批精读全部简介后再汇总'
                  : '单次读取全量书名与分类，按分类均衡带简介'}
              </Text>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12 }}>
              <Space size={8} wrap>
                <Text type="secondary" style={{ fontSize: 12 }}>解读模型：</Text>
                <Select
                  mode="multiple"
                  maxCount={4}
                  maxTagCount="responsive"
                  size="small"
                  style={{ width: selectedModels.length <= 1 ? 212 : selectedModels.length === 2 ? 330 : 460, maxWidth: '100%' }}
                  value={selectedModels}
                  placeholder="默认使用当前模型（可多选最多 4 个联合解读）"
                  allowClear
                  onChange={(vals) => {
                        const list = Array.isArray(vals) ? vals : [];
                        if (list.length > 4) message.warning('最多 4 个模型联合研判，已只保留前 4 个');
                        setSelectedModels(list.slice(0, 4));
                      }}
                  options={(Array.isArray(models) ? models : []).map((m) => ({
                    label: m.name,
                    value: m.id,
                  }))}
                />
                {selectedModels.length > 1 && (
                  <Text type="secondary" style={{ fontSize: 11.5 }}>
                    已选 {selectedModels.length} 个模型联合共创（融合共识生成一份报告）
                  </Text>
                )}
              </Space>
              <Button
                type="primary"
                size="middle"
                icon={<ThunderboltOutlined />}
                disabled={checkedBoards.length === 0}
                onClick={() => void handleStartInsight()}
                style={{ borderRadius: 8, padding: '0 22px', fontWeight: 600 }}
              >
                {selectedModels.length > 1 ? `多模型联合解读（${selectedModels.length} 个）` : '开始解读'}
              </Button>
            </div>
          </div>
        ) : detailLoading ? (
          <div style={{ textAlign: 'center', padding: 80 }}>
            <Spin size="large" tip="正在加载解读记录..." />
          </div>
        ) : (
          /* ===== 模式 2：实时四阶段流式解读 & 历史完整报告视图 ===== */
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 顶部进度与封面墙卡片 */}
            <div
              style={{
                background: 'var(--ds-surface)',
                border: '1px solid var(--ds-border)',
                borderRadius: 12,
                padding: '16px 20px',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, marginBottom: 12 }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 15, fontWeight: 700, color: 'var(--ds-text-primary)', lineHeight: 1.4 }}>
                    {currentTitle || '多榜 AI 解读'}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginTop: 4, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <Tag style={{ margin: 0, fontSize: 11, lineHeight: '18px' }}>
                      模型：{formatModelDisplayName(currentModelLabel)}
                    </Tag>
                    {totalBooks > 0 ? <span>共读取 {totalBooks} 本上榜作品</span> : null}
                  </div>
                </div>
                <Space size={8} wrap>
                  {running ? (
                    <Button size="small" icon={<StopOutlined />} onClick={handleStop}>
                      停止
                    </Button>
                  ) : (
                    <>
                      <Button
                        size="small"
                        type="primary"
                        icon={<RocketOutlined />}
                        disabled={!reportMd}
                        loading={creatingIncubation}
                        onClick={() => void handleCreateIncubationProject()}
                      >
                        以此新建孵化项目
                      </Button>
                      <Button
                        size="small"
                        icon={<BulbOutlined />}
                        disabled={!reportMd}
                        loading={savingInspiration}
                        onClick={() => void handleSaveToInspiration()}
                      >
                        存入灵感箱
                      </Button>
                      <Button size="small" icon={<CopyOutlined />} disabled={!reportMd} onClick={handleCopyReport}>
                        复制报告
                      </Button>
                      <Button size="small" icon={<DownloadOutlined />} disabled={!reportMd} onClick={() => void handleDownloadReport()}>
                        下载报告
                      </Button>
                      <Popover
                        open={rerunPopoverOpen}
                        onOpenChange={setRerunPopoverOpen}
                        trigger="click"
                        placement="bottomRight"
                        content={(
                          <div style={{ width: 340, display: 'flex', flexDirection: 'column', gap: 10 }}>
                            <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                              选择解读模型（支持 2~4 个模型联合共创）
                            </div>
                            <Select
                              mode="multiple"
                              maxCount={4}
                              maxTagCount="responsive"
                              size="small"
                              style={{ width: '100%' }}
                              value={selectedModels}
                              placeholder="默认使用当前模型（可多选最多 4 个联合共创）"
                              allowClear
                              onChange={(vals) => {
                        const list = Array.isArray(vals) ? vals : [];
                        if (list.length > 4) message.warning('最多 4 个模型联合研判，已只保留前 4 个');
                        setSelectedModels(list.slice(0, 4));
                      }}
                              options={(Array.isArray(models) ? models : []).map((m) => ({
                                label: m.name,
                                value: m.id,
                              }))}
                            />
                            {selectedModels.length > 1 && (
                              <Text type="secondary" style={{ fontSize: 11.5 }}>
                                已选 {selectedModels.length} 个模型联合共创（融合共识生成一份报告）
                              </Text>
                            )}
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                              <Text type="secondary" style={{ fontSize: 12 }}>深度：</Text>
                              <Segmented
                                size="small"
                                value={insightDepth}
                                onChange={(v) => setInsightDepth(v as 'standard' | 'deep')}
                                options={[
                                  { label: '标准', value: 'standard' },
                                  { label: '深度精读', value: 'deep' },
                                ]}
                              />
                            </div>
                            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
                              <Button size="small" onClick={() => setRerunPopoverOpen(false)}>
                                取消
                              </Button>
                              <Button
                                type="primary"
                                size="small"
                                icon={<ThunderboltOutlined />}
                                onClick={() => {
                                  if (boardCards.length > 0) {
                                    const replay: SelectedBoardItem[] = boardCards.map((c) => ({
                                      key: makeBoardKey(c.platform, c.rank_type, c.gender, c.category),
                                      platform: c.platform,
                                      platformName: c.platform_name,
                                      rankType: c.rank_type,
                                      gender: c.gender,
                                      category: c.category === '全部' ? '全部分类' : c.category,
                                      label: c.label,
                                      checked: true,
                                    }));
                                    setRerunPopoverOpen(false);
                                    void handleStartInsight(replay);
                                  }
                                }}
                              >
                                {selectedModels.length > 1
                                  ? `多模型联合重新解读（${selectedModels.length} 个）`
                                  : '立即重新解读'}
                              </Button>
                            </div>
                          </div>
                        )}
                      >
                        <Button size="small" icon={<ReloadOutlined />}>
                          重新解读
                        </Button>
                      </Popover>
                    </>
                  )}
                </Space>
              </div>

              {/* 进度条 + 百分比 */}
              {(running || stage !== 'done') && (
                <>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
                    <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-accent)' }}>
                      {stageMsg || (stage === 'thinking' ? `正在思考 ${thinkElapsed} 秒` : '准备中...')}
                    </span>
                    <span style={{ fontSize: 16, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                      {percent}%
                    </span>
                  </div>
                  <div
                    style={{
                      height: 6,
                      borderRadius: 99,
                      background: 'var(--ds-border)',
                      overflow: 'hidden',
                      marginBottom: 10,
                    }}
                  >
                    <div
                      style={{
                        width: `${Math.max(4, Math.min(100, percent))}%`,
                        height: '100%',
                        background: 'var(--ds-accent)',
                        transition: 'width 0.35s ease',
                      }}
                    />
                  </div>
                </>
              )}

              {/* 四阶段指示器 */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 20, flexWrap: 'wrap', fontSize: 12, marginBottom: covers.length > 0 ? 12 : 0 }}>
                {[
                  { key: 'fetching' as const, label: `取榜 ${boardCards.length || checkedBoards.length} 个榜` },
                  { key: 'reading' as const, label: `读榜 ${totalBooks} 本` },
                  { key: 'thinking' as const, label: thinkElapsed > 0 ? `思考 ${thinkElapsed} 秒` : '思考' },
                  { key: 'writing' as const, label: '写报告' },
                ].map((s) => {
                  const st = stageStepState(s.key);
                  return (
                    <div
                      key={s.key}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 5,
                        color:
                          st === 'done'
                            ? 'var(--ds-text-primary)'
                            : st === 'active'
                              ? 'var(--ds-accent)'
                              : 'var(--ds-text-tertiary)',
                        fontWeight: st === 'active' ? 600 : 400,
                      }}
                    >
                      {st === 'done' ? (
                        <CheckCircleFilled style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
                      ) : st === 'active' ? (
                        <LoadingOutlined style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
                      ) : (
                        <span
                          style={{
                            width: 11,
                            height: 11,
                            borderRadius: '50%',
                            border: '1.5px solid var(--ds-border-hover)',
                            display: 'inline-block',
                          }}
                        />
                      )}
                      <span>{s.label}</span>
                    </div>
                  );
                })}
              </div>

              {/* 横向封面缩略图墙（自动无缝循环，铺满宽屏容器，悬停暂停） */}
              {covers.length > 0 && (() => {
                const displayCovers = covers.slice(0, 32);
                const repeatTimes = Math.max(1, Math.ceil(40 / displayCovers.length));
                const halfCovers: CoverItem[] = [];
                for (let r = 0; r < repeatTimes; r += 1) {
                  halfCovers.push(...displayCovers);
                }
                const durationSec = Math.max(24, Math.round((halfCovers.length * 40) / 38));
                return (
                  <div className="ds-cover-marquee" style={{ width: '100%', overflow: 'hidden' }}>
                    <div
                      className="ds-cover-marquee-track"
                      style={{ ['--ds-marquee-duration' as string]: `${durationSec}s` }}
                    >
                      {[0, 1].map((copyIdx) => (
                        <div
                          key={copyIdx}
                          className="ds-cover-marquee-group"
                          aria-hidden={copyIdx === 1 || undefined}
                        >
                          {halfCovers.map((c, idx) => (
                            <img
                              key={`${copyIdx}-${c.book_id}-${idx}`}
                              src={bookCoverSrc(c.cover_url)}
                              alt={c.name}
                              title={`[${c.board_code}] ${c.name}`}
                              loading="lazy"
                              decoding="async"
                              referrerPolicy="no-referrer"
                              style={{
                                width: 34,
                                height: 46,
                                objectFit: 'cover',
                                borderRadius: 4,
                                flexShrink: 0,
                                background: 'var(--ds-canvas)',
                              }}
                              onLoad={(e) => {
                                (e.target as HTMLImageElement).style.display = '';
                              }}
                              onError={(e) => {
                                (e.target as HTMLImageElement).style.display = 'none';
                              }}
                            />
                          ))}
                        </div>
                      ))}
                    </div>
                  </div>
                );
              })()}
            </div>

            {errorMsg && (
              <div
                style={{
                  padding: '12px 16px',
                  borderRadius: 10,
                  background: 'var(--ds-error-soft)',
                  color: 'var(--ds-error)',
                  fontSize: 13,
                }}
              >
                {errorMsg}
              </div>
            )}

            {/* 多榜对比统计卡片网格（紧凑 3 列并排，节省纵向空间） */}
            {boardCards.length > 0 && (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns:
                    boardCards.length === 1 ? '1fr' : 'repeat(auto-fit, minmax(215px, 1fr))',
                  gap: 8,
                }}
              >
                {boardCards.map((card) => (
                  <div
                    key={card.code}
                    style={{
                      background: 'var(--ds-surface)',
                      border: '1px solid var(--ds-border)',
                      borderRadius: 9,
                      padding: '9px 11px',
                      minWidth: 0,
                    }}
                  >
                    {/* 标题行：序号 + 榜名 + 书目数 */}
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 6,
                        marginBottom: 6,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                        <span
                          style={{
                            width: 18,
                            height: 18,
                            borderRadius: 5,
                            background: 'var(--ds-interactive-bg-soft)',
                            color: 'var(--ds-accent)',
                            fontWeight: 700,
                            fontSize: 11,
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            flexShrink: 0,
                          }}
                        >
                          {card.code}
                        </span>
                        <span
                          title={card.label}
                          style={{
                            fontWeight: 600,
                            fontSize: 12,
                            color: 'var(--ds-text-primary)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                        >
                          {card.label}
                        </span>
                      </div>
                      <Text type="secondary" style={{ fontSize: 11, flexShrink: 0 }}>
                        {card.book_count}本
                      </Text>
                    </div>

                    {/* 题材彩色分段占比条 */}
                    {card.genre_distribution.length > 0 && (
                      <div style={{ marginBottom: 6 }}>
                        <div
                          style={{
                            display: 'flex',
                            height: 5,
                            borderRadius: 99,
                            overflow: 'hidden',
                            background: 'var(--ds-border)',
                            gap: 1.5,
                            marginBottom: 4,
                          }}
                        >
                          {card.genre_distribution.map((g, i) => (
                            <div
                              key={g.name}
                              title={`${g.name} ${card.distribution_metric === 'heat' ? '热度占比' : '占比'} ${g.percent}%`}
                              style={{
                                width: `${g.percent}%`,
                                background: BAR_TOKENS[i % BAR_TOKENS.length],
                              }}
                            />
                          ))}
                        </div>
                        <div
                          style={{
                            display: 'flex',
                            gap: '2px 7px',
                            flexWrap: 'wrap',
                            fontSize: 10.5,
                            lineHeight: 1.35,
                            color: 'var(--ds-text-secondary)',
                          }}
                        >
                          {card.distribution_metric === 'heat' && (
                            <span style={{ color: 'var(--ds-text-tertiary)' }}>热度占比</span>
                          )}
                          {card.genre_distribution.map((g) => (
                            <span key={g.name}>
                              {g.name} <strong>{g.percent}%</strong>
                            </span>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* 连载 / 完结 单行紧凑展示 */}
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 10,
                        fontSize: 11,
                        color: 'var(--ds-text-tertiary)',
                        marginBottom: card.top_elements.length > 0 ? 5 : 0,
                      }}
                    >
                      <span>
                        连载{' '}
                        <strong style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>
                          {card.serial_count}
                        </strong>
                        /{card.book_count}
                      </span>
                      <span>
                        完结{' '}
                        <strong style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>
                          {card.completed_count}
                        </strong>
                        本
                      </span>
                    </div>

                    {/* 高频元素紧凑胶囊 */}
                    {card.top_elements.length > 0 && (
                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                        {card.top_elements.slice(0, 5).map((el) => (
                          <Tag
                            key={el}
                            style={{
                              margin: 0,
                              padding: '0 6px',
                              borderRadius: 10,
                              fontSize: 10.5,
                              lineHeight: '18px',
                            }}
                          >
                            {el}
                          </Tag>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {/* 下方正文报告 + 右侧悬浮目录 */}
            <div style={{ display: 'flex', alignItems: 'flex-start', gap: 16 }}>
              <div
                style={{
                  flex: 1,
                  minWidth: 0,
                  background: 'var(--ds-surface)',
                  border: '1px solid var(--ds-border)',
                  borderRadius: 12,
                  padding: '18px 22px',
                }}
              >
                {/* 报告元信息条（确保滚动阅读报告正文时也能一眼确认所用单模型/联合模型） */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    flexWrap: 'wrap',
                    marginBottom: 12,
                    paddingBottom: 10,
                    borderBottom: '1px solid var(--ds-border)',
                    fontSize: 12,
                    color: 'var(--ds-text-tertiary)',
                  }}
                >
                  <span style={{ fontWeight: 600, color: 'var(--ds-text-secondary)' }}>
                    {currentModelLabel.includes(' + ') ? 'AI 多模型联合解读报告' : 'AI 解读报告'}
                  </span>
                  <Tag style={{ margin: 0, fontSize: 11.5, lineHeight: '20px' }}>
                    {currentModelLabel.includes(' + ') ? '联合模型：' : '解读模型：'}
                    {formatModelDisplayName(currentModelLabel)}
                  </Tag>
                </div>

                {/* 可折叠构思过程 */}
                {thinkingText && (
                  <div
                    style={{
                      marginBottom: 16,
                      borderRadius: 8,
                      background: 'var(--ds-canvas)',
                      border: '1px solid var(--ds-border)',
                      padding: '10px 14px',
                    }}
                  >
                    <div
                      onClick={() => setThinkingOpen((v) => !v)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        cursor: 'pointer',
                        fontSize: 12.5,
                        fontWeight: 600,
                        color: 'var(--ds-text-secondary)',
                      }}
                    >
                      <span>
                        {stage === 'reading' ? '实时精读过程' : '精读与构思过程'}
                        {thinkElapsed > 0 ? `（${thinkElapsed} 秒）` : ''}
                      </span>
                      {thinkingOpen ? <DownOutlined /> : <RightOutlined />}
                    </div>
                    {thinkingOpen && (
                      <div
                        style={{
                          marginTop: 8,
                          maxHeight: 340,
                          overflowY: 'auto',
                          fontSize: 12.5,
                          lineHeight: 1.7,
                          color: 'var(--ds-text-secondary)',
                          whiteSpace: 'pre-wrap',
                        }}
                      >
                        {thinkingText}
                      </div>
                    )}
                  </div>
                )}

                {/* 正式报告 Markdown */}
                {reportMd ? (
                  <>
                    <div style={{ fontSize: 14, lineHeight: 1.85, color: 'var(--ds-text-primary)' }}>
                      <ReactMarkdown
                        remarkPlugins={[remarkGfm]}
                        components={{
                          h2: ({ children, ...props }) => {
                            const txt = String(children || '').trim();
                            const matched = TOC_SECTIONS.find((s) => txt.includes(s));
                            return (
                              <h2
                                id={matched ? `mbi-sec-${matched}` : undefined}
                                style={{
                                  fontSize: 16,
                                  fontWeight: 700,
                                  marginTop: 22,
                                  marginBottom: 10,
                                  paddingBottom: 6,
                                  borderBottom: '1px solid var(--ds-border)',
                                  color: 'var(--ds-text-primary)',
                                }}
                                {...props}
                              >
                                {children}
                              </h2>
                            );
                          },
                        }}
                      >
                        {reportMd}
                      </ReactMarkdown>
                    </div>
                    {!running && reportMd.trim().length < 180 && !reportMd.includes('## ') && (
                      <div
                        style={{
                          marginTop: 14,
                          padding: '10px 14px',
                          borderRadius: 8,
                          border: '1px solid var(--ds-border)',
                          background: 'var(--ds-canvas)',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          flexWrap: 'wrap',
                          gap: 10,
                        }}
                      >
                        <Text type="secondary" style={{ fontSize: 12.5 }}>
                          本次报告未完整生成（可能是当前模型维护或限流），可切换模型后重试：
                        </Text>
                        <Space size={8} wrap>
                          <Select
                            size="small"
                            style={{ width: 200 }}
                            value={selectedModel || undefined}
                            placeholder="选择重试模型"
                            onChange={(v) => setSelectedModel(v || '')}
                            options={(Array.isArray(models) ? models : []).map((m) => ({
                              label: m.name,
                              value: m.id,
                            }))}
                          />
                          <Button
                            size="small"
                            type="primary"
                            icon={<ReloadOutlined />}
                            onClick={() => {
                              if (boardCards.length > 0) {
                                const replay: SelectedBoardItem[] = boardCards.map((c) => ({
                                  key: makeBoardKey(c.platform, c.rank_type, c.gender, c.category),
                                  platform: c.platform,
                                  platformName: c.platform_name,
                                  rankType: c.rank_type,
                                  gender: c.gender,
                                  category: c.category === '全部' ? '全部分类' : c.category,
                                  label: c.label,
                                  checked: true,
                                }));
                                void handleStartInsight(replay, selectedModel);
                              }
                            }}
                          >
                            重试解读
                          </Button>
                        </Space>
                      </div>
                    )}
                  </>
                ) : running ? (
                  <div style={{ padding: '24px 0', color: 'var(--ds-text-tertiary)', fontSize: 13 }}>
                    <Spin size="small" style={{ marginRight: 8 }} />
                    正在结合所选榜单真实样本撰写结构化解读报告...
                  </div>
                ) : (
                  <div style={{ padding: '24px 0', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12 }}>
                    <Empty description={errorMsg || '暂无报告内容'} />
                    {boardCards.length > 0 && (
                      <Space size={8} wrap>
                        <Select
                          size="small"
                          style={{ width: 200 }}
                          value={selectedModel || undefined}
                          placeholder="选择重试模型"
                          onChange={(v) => setSelectedModel(v || '')}
                          options={(Array.isArray(models) ? models : []).map((m) => ({
                            label: m.name,
                            value: m.id,
                          }))}
                        />
                        <Button
                          size="small"
                          type="primary"
                          icon={<ReloadOutlined />}
                          onClick={() => {
                            const replay: SelectedBoardItem[] = boardCards.map((c) => ({
                              key: makeBoardKey(c.platform, c.rank_type, c.gender, c.category),
                              platform: c.platform,
                              platformName: c.platform_name,
                              rankType: c.rank_type,
                              gender: c.gender,
                              category: c.category === '全部' ? '全部分类' : c.category,
                              label: c.label,
                              checked: true,
                            }));
                            void handleStartInsight(replay, selectedModel);
                          }}
                        >
                          重试解读
                        </Button>
                      </Space>
                    )}
                  </div>
                )}
              </div>

              {/* 右侧锚点目录（TOC） */}
              <div
                style={{
                  width: 148,
                  flexShrink: 0,
                  position: 'sticky',
                  top: 0,
                  background: 'var(--ds-surface)',
                  border: '1px solid var(--ds-border)',
                  borderRadius: 10,
                  padding: '12px 12px',
                }}
              >
                <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-tertiary)', marginBottom: 8 }}>
                  目录
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {TOC_SECTIONS.map((sec) => {
                    const hasSec = reportMd.includes(sec);
                    const isCur = activeToc === sec;
                    return (
                      <div
                        key={sec}
                        onClick={() => scrollToHeading(sec)}
                        style={{
                          fontSize: 12.5,
                          cursor: 'pointer',
                          color: isCur
                            ? 'var(--ds-accent)'
                            : hasSec
                              ? 'var(--ds-text-primary)'
                              : 'var(--ds-text-tertiary)',
                          fontWeight: isCur ? 600 : 400,
                          paddingLeft: 8,
                          borderLeft: `2px solid ${isCur ? 'var(--ds-accent)' : 'transparent'}`,
                          lineHeight: 1.5,
                        }}
                      >
                        {sec}
                      </div>
                    );
                  })}
                </div>
                <div
                  style={{
                    marginTop: 12,
                    paddingTop: 10,
                    borderTop: '1px solid var(--ds-border)',
                  }}
                >
                  <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>
                    解读模型
                  </div>
                  <div
                    style={{
                      fontSize: 11.5,
                      fontWeight: 600,
                      color: 'var(--ds-text-primary)',
                      wordBreak: 'break-all',
                      lineHeight: 1.4,
                    }}
                    title={currentModelLabel || undefined}
                  >
                    {formatModelDisplayName(currentModelLabel)}
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}
      </div>

      <Modal
        {...panelModalProps(720, 560)}
        zIndex={DS_Z.modal}
        open={ideaPickerOpen}
        onCancel={() => setIdeaPickerOpen(false)}
        title="选择一个脑洞作为孵化项目"
        okText={creatingIncubation ? '正在创建…' : '用这个脑洞创建项目'}
        cancelText="取消"
        okButtonProps={{ loading: creatingIncubation }}
        onOk={() => {
          const idea = ideaOptions.find((item) => item.index === selectedIdeaIndex) || ideaOptions[0] || null;
          void createIncubationFromIdea(idea);
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
            报告给出 {ideaOptions.length} 个不同类型脑洞。选中的脑洞会写入书名、简介、世界观、金手指、
            核心人设与主线大纲，并作为该孵化项目的创作来源。
          </div>
          {ideaOptions.map((idea) => {
            const active = idea.index === selectedIdeaIndex;
            return (
              <div
                key={`${idea.index}-${idea.title}`}
                role="button"
                tabIndex={0}
                data-testid={`insight-idea-option-${idea.index}`}
                onClick={() => setSelectedIdeaIndex(idea.index)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') setSelectedIdeaIndex(idea.index);
                }}
                style={{
                  border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                  background: active ? 'var(--ds-accent-soft)' : 'var(--ds-surface)',
                  borderRadius: 10,
                  padding: '12px 14px',
                  cursor: 'pointer',
                  outline: 'none',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span
                    style={{
                      width: 20,
                      height: 20,
                      borderRadius: 10,
                      flexShrink: 0,
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      fontSize: 11,
                      fontWeight: 700,
                      color: active ? 'var(--ds-text-inverse)' : 'var(--ds-text-secondary)',
                      background: active ? 'var(--ds-accent)' : 'var(--ds-surface-hover)',
                    }}
                  >
                    {active ? '✓' : idea.index}
                  </span>
                  {idea.type ? <Tag color="blue" style={{ margin: 0 }}>{idea.type}</Tag> : null}
                  <span style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--ds-text-primary)' }}>
                    《{idea.title}》
                  </span>
                </div>
                {idea.oneLiner ? (
                  <div style={{ fontSize: 12.5, color: 'var(--ds-text-primary)', marginTop: 8, lineHeight: 1.55 }}>
                    {idea.oneLiner}
                  </div>
                ) : null}
                {idea.coreConflict ? (
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4, lineHeight: 1.55 }}>
                    核心冲突：{idea.coreConflict}
                  </div>
                ) : null}
                {idea.targetReader ? (
                  <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 4, lineHeight: 1.5 }}>
                    目标读者 / 平台：{idea.targetReader}
                  </div>
                ) : null}
                {idea.differentiation ? (
                  <div style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginTop: 4, lineHeight: 1.5 }}>
                    差异化：{idea.differentiation}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      </Modal>
    </>
  );

  if (asPage) {
    return (
      <div
        style={{
          height: '100%',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          background: 'var(--ds-canvas)',
        }}
      >
        <div
          style={{
            padding: '12px 20px',
            borderBottom: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            flexShrink: 0,
          }}
        >
          {headerNode}
        </div>
        <div style={{ flex: 1, minHeight: 0, display: 'flex', overflow: 'hidden' }}>
          {mainContent}
        </div>
      </div>
    );
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width={panelWidth(1140)}
      styles={{
        header: { padding: '12px 20px', borderBottom: '1px solid var(--ds-border)' },
        body: { padding: 0, display: 'flex', maxHeight: '78vh', overflow: 'hidden', background: 'var(--ds-canvas)' },
      }}
      title={headerNode}
    >
      {mainContent}
    </Modal>
  );
};

export default MultiBoardInsightModal;
