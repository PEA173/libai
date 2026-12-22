/**
 * 融合工作台 V2（Fusion Workspace）
 *
 * 作者从多个创作资产中选择、组合、改造、确认，形成原创创作方案的工作台。
 *
 * 布局（作者工作路径）：
 * 顶部：工作名称 / 保存状态 / 来源数量 / 资产数量
 * 主区域 Tab：
 *   Tab 1 素材池：按来源分组的资产（查看来源/原文、编辑我的版本、取消采用）
 *   Tab 2 融合方案：14 个结构化模块（AI草案 / 作者修改 / 已确认），采用后才进入正式 Blueprint
 *   Tab 3 原创检查：创作相似度辅助检查（非法律结论）
 *
 * 会话管理：进入页「继续上次融合」/ 新建；右上版本记录（查看/恢复/复制为新版本）。
 * 孵化写回：方案确认后 [进入孵化] → useIncubationStore 创建孵化项目容器并注入方案。
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Typography,
  Button,
  Space,
  Tabs,
  Spin,
  Card,
  Input,
  Tag,
  Tooltip,
  Popconfirm,
  List,
  Select,
  message,
  Alert,
  Badge,
  Modal,
  Collapse,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  PlusOutlined,
  ReloadOutlined,
  CheckOutlined,
  EditOutlined,
  DeleteOutlined,
  EyeOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
  HistoryOutlined,
  CopyOutlined,
  RobotOutlined,
  DiffOutlined,
  CloseOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import { getRanking, type Book as RankingBook } from '@/services/rankingApi';
import { useFusionStore, type FusionRunStep } from '@/stores/useFusionStore';
import FusionBookPicker from './FusionBookPicker';
import MeltCardPicker from './MeltCardPicker';
import { EmptyState } from '@/design-system/feedback';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { skillApi, type BackendSkill } from '@/api/skill';
import { fetchMarketCognition, type MarketCognitionResponse } from '@/api/incubate';
import { useNavigate, useParams } from 'react-router-dom';
import {
  FUSION_ASSET_TYPE_LABELS,
} from '@/utils/fusionAssetMapper';
import {
  digestFusionSources,
  generateFusionCandidates,
  type FusionBlueprint,
  type FusionVersion,
  type FusionCandidateDirection,
  type FusionDeconstructionItem,
  type FusionSourceDigestItem,
} from '@/api/fusion';
import { FUSION_TEXT_BUDGET, isFusionCreationSkill } from './fusionSourceScope';
import { dispatchFusionPreparing, FUSION_REOPEN_PICKER_EVENT } from './fusionLaunch';
import { createInspirationFromFusion } from '@/api/inspirationBox';
import type { IncubationProject, ProjectBlueprint, IncubationStageKey } from '@/types/incubation';

const { Title, Text } = Typography;

/* 融合方案 14 模块（字段 key + 中文标题 + 说明） */
const BLUEPRINT_MODULES: Array<{ key: string; label: string; hint: string }> = [
  { key: 'positioning', label: '作品定位', hint: '一句话定位 + 市场差异点' },
  { key: 'target_reader', label: '目标读者', hint: '读者画像' },
  { key: 'selling_points', label: '核心卖点', hint: '3-5 条核心卖点' },
  { key: 'story_core', label: '故事核心', hint: '一句话高概念' },
  { key: 'worldview', label: '世界观', hint: '世界设定整合' },
  { key: 'characters', label: '主角/关键人物', hint: '欲望/恐惧/成长弧' },
  { key: 'main_conflict', label: '核心冲突', hint: '主线矛盾' },
  { key: 'plot_framework', label: '剧情骨架', hint: '三幕/卷结构' },
  { key: 'opening_hook', label: '开篇钩子', hint: '前三章抓人设计' },
  { key: 'pleasure_mechanism', label: '爽点机制', hint: '核心爽点与频率' },
  { key: 'rhythm', label: '节奏模型', hint: '张弛/更新节奏' },
  { key: 'commercial_strategy', label: '商业策略', hint: '频道/分类/对标' },
  { key: 'writing_rules', label: '创作规范', hint: '可执行写作守则' },
];

/* 融合方式选项（内部枚举不露英文） */
const OPERATORS: Array<{ value: string; label: string }> = [
  { value: 'skin_swap', label: '骨肉替换（换皮不换骨）' },
  { value: 'collision', label: '冲突对撞（机制互撞出新冲突）' },
  { value: 'inversion', label: '合成反转（反套路反转）' },
  { value: 'cross_grafting', label: '交叉嫁接（异体系嫁接）' },
];

export interface FusionClassificationContext {
  /** 长篇/短篇：决定市场认知读哪些榜单（短篇只读番茄短故事 + 知乎盐言） */
  storyLength?: string;
  channel?: '' | 'male' | 'female';
  category?: string;
  genre?: string;
  coreGenres?: string[];
  keyTags?: string[];
}

const SESSION_SKILL_CONTENT_CACHE: Record<string, string> = {};

type ParsedAssetChapter = { no: number; title: string; text: string };

/** 把已落库的源书正文按「第 N 章」拆成章节，供工作台素材池核对作者选定的章节范围。 */
function parseFusionAssetChapters(content: string): ParsedAssetChapter[] {
  const raw = String(content || '');
  if (!raw.trim()) return [];
  const parts = raw
    .split(/(?=^第\s*\d+\s*章)/m)
    .map((s) => s.trim())
    .filter(Boolean);
  const out: ParsedAssetChapter[] = [];
  parts.forEach((part, idx) => {
    const m = part.match(/^第\s*(\d+)\s*章([^\n]*)/);
    if (m) {
      out.push({ no: Number(m[1]), title: (part.split('\n')[0] || '').trim() || `第 ${m[1]} 章`, text: part });
    } else if (part.length > 80) {
      out.push({ no: idx + 1, title: `片段 ${idx + 1}`, text: part });
    }
  });
  return out;
}

function fusionChapterRange(sourceRef?: string): { start: number; end: number; label: string } | null {
  const m = String(sourceRef || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
  if (!m) return null;
  return { start: Number(m[1]), end: Number(m[2]), label: `第 ${m[1]}–${m[2]} 章` };
}

type SessionSkillPayload = {
  ok: boolean;
  skillId?: string;
  skillTitle?: string;
  skillContent?: string;
};

/** 读取会话在熔炼时挂载的创作 Skill 正文（会话级持久化；工作台复用入口与原创检查同样要带上）。*/
async function resolveSessionSkillFor(
  session: { skill_id?: string; skill_title?: string } | null | undefined,
): Promise<SessionSkillPayload> {
  const sid = session?.skill_id;
  if (!sid) return { ok: true };
  const title = session?.skill_title || sid;
  const cached = SESSION_SKILL_CONTENT_CACHE[sid];
  if (typeof cached === 'string' && cached.trim()) {
    return { ok: true, skillId: sid, skillTitle: title, skillContent: cached };
  }
  try {
    const res = await skillApi.builtinDetail(sid);
    const content = String(res?.data?.content || '');
    if (!content.trim()) {
      message.warning('当前会话挂载的 Skill 正文为空，请点「重新选书」更换或取消挂载后再试');
      return { ok: false, skillId: sid, skillTitle: title };
    }
    SESSION_SKILL_CONTENT_CACHE[sid] = content;
    return { ok: true, skillId: sid, skillTitle: title, skillContent: content };
  } catch (err) {
    console.warn('[FusionWorkspace] load session skill failed:', err);
    message.error('挂载的 Skill 读取失败，请稍后再试');
    return { ok: false, skillId: sid, skillTitle: title };
  }
}

type MarketCognitionParams = Parameters<typeof fetchMarketCognition>[0];

/** 市场认知数据包的请求参数：按所选源书章节范围 + 定位上下文（长篇/短篇/频道/分类/标签）。 */
function buildMarketCognitionParams(
  assets: Array<{ source_ref?: string; title?: string }>,
  cls?: FusionClassificationContext,
): MarketCognitionParams {
  let start = 1;
  let end = 10;
  const ranges = assets
    .map((a) => {
      const m = String(a.source_ref || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
      const tm = String(a.title || '').match(/第\s*(\d+)\s*[-~至]\s*(\d+)\s*章/);
      const s = Number(m?.[1] || tm?.[1] || 0);
      const e = Number(m?.[2] || tm?.[2] || 0);
      return s > 0 && e > 0 ? { s, e } : null;
    })
    .filter(Boolean) as Array<{ s: number; e: number }>;
  if (ranges.length > 0) {
    start = Math.min(...ranges.map((r) => r.s));
    end = Math.max(...ranges.map((r) => r.e));
  }
  return {
    story_length: cls?.storyLength || 'long',
    channel: cls?.channel || '',
    category: cls?.category || cls?.genre || '',
    genres: cls?.coreGenres || [],
    tags: cls?.keyTags || [],
    chapter_start: start,
    chapter_end: end,
    include_chapters: false,
  };
}

/** 会话行身份：源书 + 聊天阶段 + 已挑定，同名方案也能分清是哪次 */
export function fusionSessionMetaText(s: {
  source_titles?: string[]; chat_stage?: string; picked_title?: string;
}): string {
  const stageLabel: Record<string, string> = {
    direction: '定方向中', candidates: '候选待挑', expansion: '扩写中',
    blueprint: '出蓝图中', done: '聊天已完成',
  };
  const parts: string[] = [];
  if (s.source_titles?.length) parts.push(`源书：${s.source_titles.map((t) => `《${t}》`).join('、')}`);
  if (s.chat_stage && stageLabel[s.chat_stage]) parts.push(stageLabel[s.chat_stage]);
  if (s.picked_title) parts.push(`已挑《${s.picked_title}》`);
  return parts.join(' · ');
}

/** 保存时间说人话：「刚刚保存 / 3 小时前保存 / 2 天前保存」，不摆秒级时间戳 */
function relativeSavedText(value?: string | null): string {
  if (!value) return '尚未保存';
  const ts = new Date(value).getTime();
  if (Number.isNaN(ts)) return '尚未保存';
  const diff = Date.now() - ts;
  const minute = 60_000;
  const hour = 60 * minute;
  const day = 24 * hour;
  if (diff < minute) return '刚刚保存';
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前保存`;
  if (diff < day) return `${Math.floor(diff / hour)} 小时前保存`;
  if (diff < 2 * day) return '昨天保存';
  if (diff < 30 * day) return `${Math.floor(diff / day)} 天前保存`;
  const d = new Date(ts);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} 保存`;
}

export default function FusionWorkspace({
  embedded = false,
  initialSessionId,
  classificationContext,
  onGenerated,
  onSessionChange,
  onRequestClose,
  onGoIdeation,
}: {
  embedded?: boolean;
  /** 内嵌在孵化项目时：切回「出选题」分页 */
  onGoIdeation?: () => void;
  initialSessionId?: string;
  classificationContext?: FusionClassificationContext;
  onGenerated?: (bp: FusionBlueprint) => void;
  onSessionChange?: (sessionId: string | null) => void;
  onRequestClose?: () => void;
} = {}) {
  const fusionStore = useFusionStore();
  const {
    sessions,
    sessionsLoaded,
    session,
    versions,
    saveStatus,
    saveErrorMsg,
    chatStage,
  } = fusionStore;

  const [activeTab, setActiveTab] = useState(embedded ? 'blueprint' : 'assets');
  const [newName, setNewName] = useState('');
  const [showNameInput, setShowNameInput] = useState(false);
  const [showAllSessions, setShowAllSessions] = useState(false);
  const [bookPickerOpen, setBookPickerOpen] = useState(false);
  const [meltPickerOpen, setMeltPickerOpen] = useState(false);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [editingAsset, setEditingAsset] = useState<{ id: string; title: string; modified: string } | null>(null);
  const [viewingVersion, setViewingVersion] = useState<FusionVersion | null>(null);
  const [compareLeft, setCompareLeft] = useState<FusionVersion | null>(null);
  const [compareRight, setCompareRight] = useState<FusionVersion | null>(null);
  const [sessionLoadError, setSessionLoadError] = useState(false);
  const [quickPrompt, setQuickPrompt] = useState('');
  const [smeltPreparing, setSmeltPreparing] = useState(false);
  // 防止「开始熔炼」连点重复发消息
  const launchingRef = useRef(false);
  // 准备失败后在 AI 面板点「重新选书」：重开选书弹窗（已选草稿保留，可改范围重试）
  useEffect(() => {
    const onReopen = () => setBookPickerOpen(true);
    window.addEventListener(FUSION_REOPEN_PICKER_EVENT, onReopen);
    return () => window.removeEventListener(FUSION_REOPEN_PICKER_EVENT, onReopen);
  }, []);
  // 后台预热市场认知数据包：点击「开始熔炼」时直接取用，不让榜单检索阻塞 AI 启动
  const marketPrefetchRef = useRef<{
    key: string;
    data: MarketCognitionResponse['data'] | null;
    promise: Promise<MarketCognitionResponse['data'] | null> | null;
  }>({ key: '', data: null, promise: null });
  // 后台预热超长源书提炼
  const digestPrefetchRef = useRef('');
  // 工作台内可随时查看/切换挂载的创作 Skill（持久化到会话 skill_id/skill_title）
  const [fusionSkills, setFusionSkills] = useState<BackendSkill[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillSaving, setSkillSaving] = useState(false);
  const [skillDetailOpen, setSkillDetailOpen] = useState(false);
  const [skillDetailLoading, setSkillDetailLoading] = useState(false);
  const [skillDetailContent, setSkillDetailContent] = useState('');
  const smeltDigestCacheRef = useRef<{
    key: string;
    digests: FusionSourceDigestItem[];
    total: number;
  } | null>(null);
  const navigate = useNavigate();

  /* 进入页面：
     - URL 带 sessionId（/fusion/:sessionId，从编辑器 AI 面板 / 书签直达）→ 自动恢复该 Session
     - 内嵌模式（灵感箱抽屉）用 initialSessionId，不依赖路由参数
     - 无参数 → 会话列表（「继续上次融合」） */
  const routeSessionId = useParams<{ sessionId?: string }>().sessionId;
  const sessionId = initialSessionId ?? routeSessionId;
  useEffect(() => {
    if (sessionId) {
      setSessionLoadError(false);
      void fusionStore.openSession(sessionId).then((s) => {
        if (!s) setSessionLoadError(true);
      });
    } else if (!sessionsLoaded) {
      void fusionStore.loadSessions();
    }
  }, [sessionId, sessionsLoaded]);

  /* ===== 后台预热：市场认知数据包 / 超长源书提炼 =====
     点击「开始熔炼」后 AI 必须立即启动：榜单检索与超长源书提炼放后台预取，
     点击时只取已完成结果（在途预取最多等 300ms 汇合），不让准备步骤阻塞 AI 开聊。 */
  const selectedSourceAssets = useMemo(
    () => (session?.assets ?? []).filter(
      (a) => a.selected !== false && String(a.content || '').trim().length > 0,
    ),
    [session?.assets],
  );
  const sourceCharsTotal = useMemo(
    () => selectedSourceAssets.reduce((sum, a) => sum + String(a.content || '').trim().length, 0),
    [selectedSourceAssets],
  );
  const digestCacheKey = useMemo(
    () => (session?.id
      ? `${session.id}|${selectedSourceAssets.map((a) => `${a.id}:${String(a.content || '').length}`).join(',')}`
      : ''),
    [session?.id, selectedSourceAssets],
  );
  const marketCognitionParams = useMemo(
    () => buildMarketCognitionParams(selectedSourceAssets, classificationContext),
    [selectedSourceAssets, classificationContext],
  );
  const marketCognitionKey = useMemo(
    () => JSON.stringify(marketCognitionParams),
    [marketCognitionParams],
  );

  const ensureMarketPrefetch = (
    key: string,
    params: MarketCognitionParams,
  ): Promise<MarketCognitionResponse['data'] | null> => {
    const cur = marketPrefetchRef.current;
    if (cur.key === key) {
      if (cur.data) return Promise.resolve(cur.data);
      if (cur.promise) return cur.promise;
    }
    const promise = fetchMarketCognition({ ...params, timeoutMs: 25000 })
      .then((data) => {
        if (marketPrefetchRef.current.key === key) marketPrefetchRef.current.data = data;
        return data;
      })
      .catch((err) => {
        console.warn('[FusionWorkspace] market cognition failed:', err);
        return null;
      })
      .finally(() => {
        if (marketPrefetchRef.current.key === key) marketPrefetchRef.current.promise = null;
      });
    marketPrefetchRef.current = { key, data: null, promise };
    return promise;
  };

  const resolveMarketCognitionNow = async (
    params: MarketCognitionParams,
  ): Promise<MarketCognitionResponse['data'] | null> => {
    const key = JSON.stringify(params);
    const cur = marketPrefetchRef.current;
    if (cur.key === key) {
      if (cur.data) return cur.data;
      if (cur.promise) {
        // 预取已在途：只等极短汇合窗口，超时立即启动 AI，不等榜单检索
        return Promise.race([
          cur.promise,
          new Promise<null>((resolve) => setTimeout(() => resolve(null), 300)),
        ]);
      }
    }
    void ensureMarketPrefetch(key, params);
    return null;
  };

  // 进入工作台 / 切换源书后立即后台预取市场认知数据包（点「开始熔炼」时直接命中）
  useEffect(() => {
    if (!session?.id) return;
    const hasContext = Boolean(
      classificationContext?.channel
      || classificationContext?.category
      || classificationContext?.genre
      || (classificationContext?.coreGenres?.length ?? 0) > 0
      || (classificationContext?.keyTags?.length ?? 0) > 0
      || selectedSourceAssets.length > 0,
    );
    if (!hasContext) return;
    void ensureMarketPrefetch(marketCognitionKey, marketCognitionParams);
  }, [session?.id, marketCognitionKey]);

  // 页签↔聊天联动刷新：聊天在面板里推进阶段后，页签进度条同步
  // （挂载/切会话即拉；窗口聚焦 + 10 秒轮询兜底，聊天轮次结束无专属事件）
  useEffect(() => {
    if (!session?.id) return;
    void fusionStore.loadChatStage();
    const t = window.setInterval(() => void fusionStore.loadChatStage(), 10_000);
    const onFocus = () => void fusionStore.loadChatStage();
    window.addEventListener('focus', onFocus);
    return () => {
      window.clearInterval(t);
      window.removeEventListener('focus', onFocus);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.id]);

  // 超长源书（超过直达预算）后台预取提炼骨架：点「开始熔炼」时命中带骨架，不再阻塞
  useEffect(() => {
    if (!session?.id || !digestCacheKey) return;
    if (sourceCharsTotal <= FUSION_TEXT_BUDGET) return;
    const cached = smeltDigestCacheRef.current;
    if (cached && cached.key === digestCacheKey && cached.digests.length > 0) return;
    if (digestPrefetchRef.current === digestCacheKey) return;
    digestPrefetchRef.current = digestCacheKey;
    void digestFusionSources(session.id)
      .then((digestRes) => {
        if (digestRes.digests.length > 0) {
          smeltDigestCacheRef.current = {
            key: digestCacheKey,
            digests: digestRes.digests,
            total: digestRes.total_source_chars || sourceCharsTotal,
          };
        }
      })
      .catch((err) => {
        console.warn('[FusionWorkspace] digest sources prefetch failed:', err);
      })
      .finally(() => {
        if (digestPrefetchRef.current === digestCacheKey) digestPrefetchRef.current = '';
      });
  }, [session?.id, digestCacheKey, sourceCharsTotal]);

  // 工作台顶部 Skill 选择器的候选列表（与选书弹窗同源同筛选，作者自己的/学习的技能也列出）
  useEffect(() => {
    let cancelled = false;
    setSkillsLoading(true);
    void skillApi
      .list()
      .then((res) => {
        if (cancelled) return;
        const list = (Array.isArray(res?.data?.skills) ? res.data.skills : []).filter(isFusionCreationSkill);
        setFusionSkills(list);
      })
      .catch((err) => {
        console.warn('[FusionWorkspace] load skills failed:', err);
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const skillOptions = useMemo(() => {
    const opts = fusionSkills.map((s) => ({
      value: s.id,
      label: `${s.display_name || s.name}${s.category ? ` · ${s.category}` : ''}`,
    }));
    const curId = session?.skill_id;
    if (curId && !fusionSkills.some((s) => s.id === curId)) {
      opts.unshift({ value: curId, label: session?.skill_title || curId });
    }
    return opts;
  }, [fusionSkills, session?.skill_id, session?.skill_title]);

  const handleSkillChange = async (value?: string) => {
    if (!session || skillSaving) return;
    const nextId = String(value || '').trim();
    const picked = fusionSkills.find((s) => s.id === nextId);
    const title = nextId
      ? (picked ? String(picked.display_name || picked.name || nextId) : String(session.skill_title || nextId))
      : '';
    setSkillSaving(true);
    try {
      const ok = await fusionStore.setSessionSkill(nextId, title);
      if (!ok) {
        message.error('Skill 挂载保存失败，请稍后再试');
        return;
      }
      message.success(nextId ? `已挂载 Skill：${title}` : '已取消挂载 Skill');
    } finally {
      setSkillSaving(false);
    }
  };

  const selectedAssetCount = useMemo(
    () => (session?.assets ?? []).filter((a) => a.selected).length,
    [session]
  );

  const sourceBooks = useMemo(() => {
    const map = new Map<string, { title: string; category?: string }>();
    (session?.assets ?? []).forEach((a) => {
      const title = (a.source_work_title || a.title || '').trim();
      if (!title || map.has(title)) return;
      map.set(title, { title });
    });
    return Array.from(map.values());
  }, [session]);

  const sourceCount = sourceBooks.length;

  const triggerOpenAIPanel = async (mode: 'smelt' | 'discuss', extraPrompt?: string) => {
    const sid = session?.id;
    if (!sid || launchingRef.current) return;
    const sourceAssets = selectedSourceAssets;
    const totalChars = sourceCharsTotal;
    if (mode === 'smelt' && sourceAssets.length === 0) {
      message.warning('当前会话没有已读取的源书正文，请先点「重新选书」读取章节');
      return;
    }
    launchingRef.current = true;
    setSmeltPreparing(true);
    // 点击即打开统一 AI 面板显示准备进度，长准备（Skill/市场数据）不再堵在按钮转圈上
    dispatchFusionPreparing({
      phase: 'preparing',
      text: mode === 'discuss' ? '正在准备讨论上下文…' : '正在准备源书与熔炼上下文…',
      books: sourceBooks.map((b) => b.title),
    });
    try {
      const skill = await resolveSessionSkillFor(session);
      if (!skill.ok) {
        dispatchFusionPreparing({
          phase: 'failed',
          text: '挂载的 Skill 读取失败或正文为空，熔炼未开始。请更换或取消挂载 Skill 后重试。',
          books: sourceBooks.map((b) => b.title),
        });
        return;
      }
      let chapterAttachments:
        | Array<{
            bookId: string;
            title: string;
            start: number;
            end: number;
            text: string;
          }>
        | undefined;
      let digestMode: boolean | undefined;
      let sourceDigests: FusionSourceDigestItem[] | undefined;
      let totalSourceChars: number | undefined;

      // 源书正文在选书时已完整落库到 fusion_assets；这里必须把同一份正文（或分批提炼骨架）
      // 一并喂给右侧 AI，否则工作台按钮只会发书名，AI 只能看到“本地无源书数据”。
      if (sourceAssets.length > 0) {
        totalSourceChars = totalChars;
        if (totalChars > FUSION_TEXT_BUDGET) {
          const cached = smeltDigestCacheRef.current;
          if (cached && cached.key === digestCacheKey && cached.digests.length > 0) {
            digestMode = true;
            sourceDigests = cached.digests;
            totalSourceChars = cached.total || totalChars;
          }
          // 后台提炼尚未完成：不等它，本轮先直接带上已落库原文（后端会分段处理并按需翻书），提炼完成后下一轮生效
        }
        if (!digestMode) {
          chapterAttachments = sourceAssets.map((a) => {
            const refMatch = String(a.source_ref || '').match(/chapters?:(\d+)\s*-\s*(\d+)/i);
            const titleMatch = String(a.title || '').match(/第\s*(\d+)\s*[-~至]\s*(\d+)\s*章/);
            const start = Number(refMatch?.[1] || titleMatch?.[1] || 1);
            const end = Number(refMatch?.[2] || titleMatch?.[2] || start);
            return {
              bookId: a.source_work_id || a.id,
              title: a.source_work_title || a.title || '未命名作品',
              start,
              end,
              text: String(a.content || ''),
            };
          });
        }
      }

      // 市场认知数据包：只取后台预取结果（在途最多等 300ms 汇合），绝不把 AI 启动卡在榜单检索上
      let marketCognition: MarketCognitionResponse['data'] | null = null;
      if (sourceAssets.length > 0 || classificationContext) {
        marketCognition = await resolveMarketCognitionNow(
          buildMarketCognitionParams(sourceAssets, classificationContext),
        );
      }

      window.dispatchEvent(
        new CustomEvent('global-ai:start-fusion-smelt', {
          detail: {
            sessionId: sid,
            mode,
            books: sourceBooks,
            classification: classificationContext,
            skillId: skill.skillId,
            skillTitle: skill.skillTitle,
            skillContent: skill.skillContent,
            prompt: extraPrompt?.trim() || '',
            chapterAttachments,
            digestMode,
            sourceDigests,
            totalSourceChars,
            marketCognition,
          },
        }),
      );
    } finally {
      launchingRef.current = false;
      setSmeltPreparing(false);
    }
  };

  const handleBookPickerCreated = (id: string, meta?: {
    books?: Array<{ id: string; title: string; author?: string; category?: string }>;
    skillId?: string;
    skillTitle?: string;
    skillContent?: string;
    prompt?: string;
    chapterAttachments?: Array<{
      bookId: string;
      title: string;
      start: number;
      end: number;
      text: string;
      missing?: number[];
      truncated?: number[];
    }>;
    digestMode?: boolean;
    sourceDigests?: Array<{
      asset_id: string;
      book_title: string;
      source_ref: string;
      total_chars: number;
      chapter_count: number;
      chapters_toc: string[];
      digest: string;
      opening_sample: string;
    }>;
    totalSourceChars?: number;
  }) => {
    setBookPickerOpen(false);
    dispatchFusionPreparing({
      phase: 'preparing',
      text: '源书已落库，正在打开熔炼会话…',
      books: (meta?.books ?? []).map((b) => b.title),
    });
    void (async () => {
      await fusionStore.openSession(id);
      onSessionChange?.(id);
      setActiveTab('blueprint');
      setSmeltPreparing(true);
      try {
        const rangeAssets = [
          ...(meta?.chapterAttachments ?? []).map((a) => ({
            source_ref: `chapters:${a.start}-${a.end}`,
            title: a.title,
          })),
          ...(meta?.sourceDigests ?? []).map((d) => ({
            source_ref: d.source_ref,
            title: d.book_title,
          })),
        ];
        // 市场认知不再阻塞启动：有后台预取结果直接带，没有就先开聊（后台继续预取，下轮可用）
        const marketCognition = await resolveMarketCognitionNow(
          buildMarketCognitionParams(rangeAssets, classificationContext),
        );
        const skillContent = String(meta?.skillContent || '');
        window.dispatchEvent(
          new CustomEvent('global-ai:start-fusion-smelt', {
            detail: {
              sessionId: id,
              mode: 'smelt',
              books: meta?.books ?? [],
              classification: classificationContext,
              skillId: meta?.skillId,
              skillTitle: meta?.skillTitle,
              skillContent,
              chapterAttachments: meta?.chapterAttachments,
              digestMode: meta?.digestMode,
              sourceDigests: meta?.sourceDigests,
              totalSourceChars: meta?.totalSourceChars,
              prompt: meta?.prompt ?? '',
              marketCognition,
            },
          }),
        );
      } finally {
        setSmeltPreparing(false);
      }
    })();
  };

  /* ===== 保存状态渲染 ===== */
  const smeltPreparingText = '正在唤起 AI…';
  const saveBadge = (() => {
    if (saveStatus === 'saving') return <Badge status="processing" text="正在保存" />;
    if (saveStatus === 'error') {
      return (
        <Tooltip title={saveErrorMsg}>
          <Badge status="error" text={<Text type="danger">保存失败，点击重试</Text>} />
        </Tooltip>
      );
    }
    return <Badge status="success" text="已保存" />;
  })();

  /* ===== 创建/恢复会话 ===== */
  const handleCreate = async () => {
    const s = await fusionStore.createSession(newName.trim() || '新建方案');
    if (s) {
      setActiveTab('assets');
      onSessionChange?.(s.id);
    }
  };

  const handleOpenSession = async (id: string) => {
    const s = await fusionStore.openSession(id);
    if (s) {
      setActiveTab('assets');
      onSessionChange?.(s.id);
    }
  };

  /* ===== 渲染：URL 指定 sessionId 但会话不存在 → 明确错误页（不白屏） ===== */
  if (!session && sessionId && sessionLoadError) {
    return (
      <div style={{ padding: 24, maxWidth: 800, margin: '0 auto', textAlign: 'center' }}>
        <EmptyState icon="library" title="融合方案不存在或已被删除" />
        <Button
          type="primary"
          style={{ marginTop: 12 }}
          onClick={() => {
            /* 内嵌时没有独立路由可回——关掉错误态回会话列表即可 */
            if (embedded) {
              setSessionLoadError(false);
              void fusionStore.loadSessions();
            } else {
              navigate('/fusion');
            }
          }}
        >
          返回会话列表
        </Button>
      </div>
    );
  }

  /* ===== 渲染：恢复中（URL 带 sessionId 尚未加载完） ===== */
  if (!session && sessionId) {
    return (
      <div style={{ padding: 48, textAlign: 'center' }}>
        <Spin size="large" />
        <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          正在打开百书熔炉…
        </div>
      </div>
    );
  }

  /* ===== 渲染：无会话（内嵌与独立页面共用清爽入口，不再强制弹遮罩窗） ===== */
  if (!session) {
    return (
      <div style={embedded ? { padding: '4px 0' } : { padding: 24 }}>
        {!embedded && (
          <>
            <Title level={4} style={{ marginBottom: 4 }}>百书熔炉</Title>
            <Text type="secondary">
              选 2~5 本参考书，AI 先拆书、和你讨论方向，再搭出整本书的方案。
            </Text>
          </>
        )}

        {embedded ? (
          <Card size="small" style={{ borderColor: 'var(--ds-border)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
              <div style={{ minWidth: 0 }}>
                <Text strong style={{ fontSize: 14 }}>出完整方案</Text>
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 2 }}>
                  选 2~5 本参考书，AI 会先拆书、和你讨论方向，再搭出整本书的方案。
                </Text>
                {onGoIdeation && (
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0, height: 'auto', fontSize: 12, marginTop: 2 }}
                    onClick={onGoIdeation}
                    data-testid="fusion-go-ideation"
                  >
                    还没想好写什么？先去「出选题」
                  </Button>
                )}
              </div>
              <Space wrap size={8}>
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setBookPickerOpen(true)}>
                  选参考书开始
                </Button>
                <Button onClick={() => setMeltPickerOpen(true)}>
                  从熔书库选卡
                </Button>
                <Button onClick={() => void handleCreate()}>
                  从空白开始
                </Button>
              </Space>
            </div>
            {sessionsLoaded && sessions.length > 0 && (
              <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--ds-border-subtle)' }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>继续上次的方案</Text>
                  {sessions.length > 3 && (
                    <Button type="link" size="small" style={{ padding: 0, height: 'auto' }} onClick={() => setShowAllSessions((v) => !v)}>
                      {showAllSessions ? '收起' : `查看全部 ${sessions.length} 个`}
                    </Button>
                  )}
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {(showAllSessions ? sessions : sessions.slice(0, 3)).map((s) => (
                    <div
                      key={s.id}
                      role="button"
                      tabIndex={0}
                      title="打开这个方案"
                      onClick={() => void handleOpenSession(s.id)}
                      onKeyDown={(e) => { if (e.key === 'Enter') void handleOpenSession(s.id); }}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '4px 8px',
                        borderRadius: 6,
                        cursor: 'pointer',
                        background: 'var(--ds-bg-canvas-secondary)',
                      }}
                    >
                      <Space size={6} style={{ minWidth: 0 }}>
                        <Text ellipsis style={{ fontSize: 12.5, maxWidth: 320 }}>{s.name}</Text>
                        {fusionSessionMetaText(s) && (
                          <Text type="secondary" ellipsis style={{ fontSize: 11.5, maxWidth: 360 }}>
                            {fusionSessionMetaText(s)}
                          </Text>
                        )}
                        {s.current_version && <Tag style={{ margin: 0, fontSize: 11 }}>{s.current_version}</Tag>}
                        {s.status === 'completed' && <Tag color="green" style={{ margin: 0, fontSize: 11 }}>已完成</Tag>}
                      </Space>
                      <Space size={4} style={{ flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
                        <Popconfirm
                          title="删除这条方案记录？"
                          description="删除后不可恢复"
                          okText="删除"
                          okButtonProps={{ danger: true }}
                          cancelText="取消"
                          onConfirm={() => void fusionStore.deleteSession(s.id)}
                        >
                          <Button type="link" size="small" danger>删除</Button>
                        </Popconfirm>
                      </Space>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Card>
        ) : (
          <>
            <Card style={{ marginTop: 16, borderColor: 'var(--ds-border)', boxShadow: 'var(--ds-shadow-card)' }}>
              <Space wrap>
                <Button type="primary" size="large" icon={<PlusOutlined />} onClick={() => setBookPickerOpen(true)}>
                  选参考书开始
                </Button>
                <Button size="large" onClick={() => void handleCreate()}>
                  从空白开始
                </Button>
                <Button size="large" onClick={() => setMeltPickerOpen(true)}>从熔书库选卡</Button>
              </Space>
              <div style={{ marginTop: 10 }}>
                {showNameInput ? (
                  <Input
                    style={{ maxWidth: 360 }}
                    placeholder="方案名（可选，不填自动命名）"
                    value={newName}
                    autoFocus
                    onChange={(e) => setNewName(e.target.value)}
                    onPressEnter={handleCreate}
                  />
                ) : (
                  <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setShowNameInput(true)}>
                    给这次方案起个名字（可选）
                  </Button>
                )}
              </div>
            </Card>

            <Card
              title="继续上次方案"
              size="default"
              extra={sessions.length > 6 ? <Button type="link" size="small" onClick={() => setShowAllSessions((v) => !v)}>{showAllSessions ? '收起' : `查看全部 ${sessions.length} 个`}</Button> : null}
              style={{ marginTop: 12 }}
            >
              {!sessionsLoaded ? (
                <Spin />
              ) : sessions.length === 0 ? (
                <EmptyState size="compact" icon="library" title="还没有方案记录" description="点上方「选参考书开始」「从熔书库选卡」或「从空白开始」即可。" />
              ) : (
                <List
                  size="small"
                  dataSource={showAllSessions ? sessions : sessions.slice(0, 6)}
                  renderItem={(s) => (
                    <List.Item
                      onClick={() => void handleOpenSession(s.id)}
                      style={{ cursor: 'pointer' }}
                      title="打开这个方案"
                      actions={[
                        <span key="delete" onClick={(e) => e.stopPropagation()}>
                          <Popconfirm
                            title="删除这条方案记录？"
                            description="删除后不可恢复"
                            okText="删除"
                            okButtonProps={{ danger: true }}
                            cancelText="取消"
                            onConfirm={() => void fusionStore.deleteSession(s.id)}
                          >
                            <Button type="link" size="small" danger>
                              删除
                            </Button>
                          </Popconfirm>
                        </span>,
                      ]}
                    >
                      <List.Item.Meta
                        title={<Space><Text strong>{s.name}</Text>{s.status === 'completed' && <Tag color="green">已完成</Tag>}</Space>}
                        description={[fusionSessionMetaText(s), relativeSavedText(s.saved_at || s.updated_at), s.current_version ? `当前版本 ${s.current_version}` : ''].filter(Boolean).join(' · ')}
                      />
                    </List.Item>
                  )}
                />
              )}
            </Card>
          </>
        )}

        <FusionBookPicker
          open={bookPickerOpen}
          defaultChannel={classificationContext?.channel}
          onClose={() => {
            setBookPickerOpen(false);
            if (!session) onRequestClose?.();
          }}
          onCreated={handleBookPickerCreated}
        />
        <MeltCardPicker
          open={meltPickerOpen}
          onClose={() => setMeltPickerOpen(false)}
          onCreated={() => setActiveTab('assets')}
        />
      </div>
    );
  }

  const openSkillDetail = async () => {
    const sid = session?.skill_id;
    if (!sid) return;
    setSkillDetailOpen(true);
    setSkillDetailLoading(true);
    setSkillDetailContent('');
    try {
      const res = await skillApi.builtinDetail(sid);
      setSkillDetailContent(String(res?.data?.content || '（该技能没有可展示的正文）'));
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : '请稍后重试';
      setSkillDetailContent(`技能全文读取失败：${msg}`);
    } finally {
      setSkillDetailLoading(false);
    }
  };

  const skillSelectNode = (
    <Space.Compact style={{ flexShrink: 0 }}>
      <Tooltip title="本次挂载的创作技能：AI 会按它的流程来拆书和出方案">
        <Select
          size="small"
          allowClear
          showSearch
          loading={skillsLoading || skillSaving}
          disabled={skillSaving}
          value={session.skill_id || undefined}
          onChange={(v) => void handleSkillChange(v)}
          placeholder="挂载创作 Skill（可选）"
          filterOption={pinyinFilterOption}
          style={{ width: 340, maxWidth: '100%' }}
          popupMatchSelectWidth={false}
          options={skillOptions}
        />
      </Tooltip>
      <Tooltip title="查看 Skill 完整正文">
        <Button
          size="small"
          icon={<EyeOutlined />}
          disabled={!session.skill_id}
          onClick={() => void openSkillDetail()}
        >
          全文
        </Button>
      </Tooltip>
    </Space.Compact>
  );

  /* ===== 渲染：有会话（工作台主体） ===== */
  return (
    <div style={embedded ? { padding: '4px 0 12px' } : { padding: 24 }}>
      {/* 顶部：紧凑状态与操作栏 */}
      <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '6px 8px', marginBottom: 8, minWidth: 0 }}>
        <Tooltip title={session.name}>
          <Text strong ellipsis style={{ fontSize: 14, maxWidth: embedded ? 240 : 440 }}>
            {session.name}
          </Text>
        </Tooltip>
        <Tag color="purple" style={{ margin: 0, flexShrink: 0 }}>
          {sourceCount} 本源书
        </Tag>
        {session.current_version && <Tag style={{ margin: 0, flexShrink: 0 }}>{session.current_version}</Tag>}
        <span style={{ flexShrink: 0, marginLeft: 'auto' }}>{saveBadge}</span>
        {saveStatus === 'error' && (
          <Button size="small" icon={<ReloadOutlined />} onClick={() => void fusionStore.flushSave()}>
            重试
          </Button>
        )}
        {!embedded && skillSelectNode}
        {/* 进度条已带同入口，顶栏只在进度读不到时兜底，避免同屏双入口 */}
        {!embedded && !chatStage && (
          <Button
            size="small"
            type="primary"
            icon={<RobotOutlined />}
            loading={smeltPreparing}
            onClick={() => void triggerOpenAIPanel('smelt', quickPrompt)}
          >
            {smeltPreparing ? smeltPreparingText : '打开 AI 面板熔炼'}
          </Button>
        )}
        {embedded && fusionStore.blueprint && onGenerated && (
          <Button
            size="small"
            onClick={() => onGenerated(fusionStore.blueprint!)}
          >
            注入当前孵化项目
          </Button>
        )}
        <Button size="small" icon={<PlusOutlined />} onClick={() => setBookPickerOpen(true)}>
          选参考书
        </Button>
        <Button size="small" icon={<HistoryOutlined />} onClick={() => setVersionsOpen(true)}>
          版本
        </Button>
        {/* 灵感箱整批：融合产物手动回流灵感箱（source_type=fusion_result，幂等） */}
        <Button
          size="small"
          onClick={() => {
            const draft = (session.current_draft || '').trim();
            const assetLines = (session.assets ?? [])
              .map((a) => `【${a.title}】${String(a.content || '').slice(0, 300)}`)
              .join('\n');
            void createInspirationFromFusion({
              session_id: session.id,
              title: `融合结果：《${session.name}》${session.current_version ? ` ${session.current_version}` : ''}`,
              content: (draft || assetLines).slice(0, 8000),
              user_note: `融合工作台「${session.name}」的融合结果`,
            })
              .then((res) => {
                if (res.exists) message.info('这份融合结果已在灵感箱中');
                else message.success('已存入灵感箱（来源：融合结果）');
              })
              .catch(() => message.error('存入灵感箱失败，请稍后重试'));
          }}
        >
          存入灵感箱
        </Button>
        {embedded ? (
          <Button
            size="small"
            onClick={() => {
              fusionStore.closeSession();
              onSessionChange?.(null);
            }}
          >
            切换
          </Button>
        ) : (
          <Popconfirm
            title="关闭工作台？"
            description="所有改动已自动保存，可随时「继续上次融合」恢复。"
            onConfirm={() => fusionStore.closeSession()}
          >
            <Button size="small">关闭</Button>
          </Popconfirm>
        )}
      </div>

      {/* 聊天熔炼进度同步到页签（状态/跳转互通） */}
      {/* 单一入口：内嵌模式只留下方快捷栏按钮（按状态变文案），进度条不再带同义按钮；
          非内嵌无快捷栏，进度条按钮是唯一入口。 */}
      <FusionChatProgress
        opening={smeltPreparing}
        onOpenChat={embedded ? undefined : () => void triggerOpenAIPanel('smelt', quickPrompt)}
        onReadSources={() => void triggerOpenAIPanel('discuss', '先把还没通读完的源书逐本通读完（用 read_fusion_source_chapter 读满选定章节范围），读完再继续熔炼，不要跳过。')}
      />
      {/* 生成进度：每一步都来自后端 stage 事件（真实事件，不是前端演的） */}
      <GenerationRunPanel />

      {embedded ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {/* 1 行紧凑源书芯片条 + 已绑定目标定位提示 */}
          {(sourceBooks.length > 0 || classificationContext?.genre || (classificationContext?.coreGenres?.length ?? 0) > 0 || (classificationContext?.keyTags?.length ?? 0) > 0) && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              {sourceBooks.map((b, i) => (
                <Tag key={b.title} style={{ margin: 0, fontSize: 12 }}>
                  {i + 1}. 《{b.title}》
                </Tag>
              ))}
              {(classificationContext?.genre || classificationContext?.category || (classificationContext?.coreGenres?.length ?? 0) > 0 || (classificationContext?.keyTags?.length ?? 0) > 0) && (
                <Tag color="blue" style={{ margin: 0, fontSize: 11.5 }}>
                  定位约束：
                  {[
                    classificationContext?.genre || classificationContext?.category,
                    ...(classificationContext?.coreGenres ?? []).slice(0, 2),
                    ...(classificationContext?.keyTags ?? []).slice(0, 2),
                  ].filter(Boolean).join(' · ')}
                </Tag>
              )}
              {skillSelectNode}
            </div>
          )}

          {/* 1 行快捷指令栏：统一作为内嵌模式唯一的 AI 熔炼/讨论入口 */}
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Input
              size="small"
              style={{ flex: 1, minWidth: 0 }}
              value={quickPrompt}
              disabled={smeltPreparing}
              onChange={(e) => setQuickPrompt(e.target.value)}
              onPressEnter={() => {
                void triggerOpenAIPanel(quickPrompt.trim() ? 'discuss' : 'smelt', quickPrompt);
                setQuickPrompt('');
              }}
              placeholder="补充要求（可选，如：节奏更快、保留升级体系不要后宫），回车开始…"
            />
            <Button
              size="small"
              type="primary"
              icon={<RobotOutlined />}
              loading={smeltPreparing}
              style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
              onClick={() => {
                void triggerOpenAIPanel(quickPrompt.trim() ? 'discuss' : 'smelt', quickPrompt);
                setQuickPrompt('');
              }}
            >
              {smeltPreparing
                ? smeltPreparingText
                : quickPrompt.trim()
                  ? '带要求熔炼'
                  : chatStage?.started
                    ? '回 AI 面板继续熔炼'
                    : '开始 AI 熔炼'}
            </Button>
          </div>

          {/* 折叠区：仅保留素材池与原创检查，不再堆砌旧版表单 */}
          <Collapse
            size="small"
            ghost
            items={[
              {
                key: 'details',
                label: (
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    查看源书素材与原创检查（已选源书素材 {selectedAssetCount}/{session.assets.length} 份）
                  </Text>
                ),
                children: (
                  <Tabs
                    size="small"
                    activeKey={activeTab === 'originality' ? 'originality' : 'assets'}
                    onChange={setActiveTab}
                    items={[
                      { key: 'assets', label: '素材池', children: <AssetPoolTab /> },
                      { key: 'originality', label: '原创检查', children: <OriginalityTab /> },
                    ]}
                  />
                ),
              },
            ]}
          />

          <FusionBookPicker
            open={bookPickerOpen}
            defaultChannel={classificationContext?.channel}
            onClose={() => setBookPickerOpen(false)}
            onCreated={handleBookPickerCreated}
          />
        </div>
      ) : (
        <>
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            items={[
              { key: 'assets', label: '素材池', children: <AssetPoolTab /> },
              { key: 'blueprint', label: '融合方案', children: <BlueprintTab /> },
              { key: 'originality', label: '原创检查', children: <OriginalityTab /> },
            ]}
          />
          <FusionBookPicker
            open={bookPickerOpen}
            defaultChannel={classificationContext?.channel}
            onClose={() => setBookPickerOpen(false)}
            onCreated={handleBookPickerCreated}
          />
        </>
      )}

      <MeltCardPicker open={meltPickerOpen} onClose={() => setMeltPickerOpen(false)} />

      <Modal
        title="版本记录"
        open={versionsOpen}
        onCancel={() => setVersionsOpen(false)}
        footer={null}
        centered
        width={panelWidth(540)}
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Alert type="info" showIcon description="确认采用方案时会自动存一个版本，也可以手动保存当前方案为新版本。支持查看、恢复（复制为新草稿，不覆盖旧版本）。" />
          <Button data-testid="fusion-save-version" onClick={() => void fusionStore.saveVersion()}>保存当前方案为新版本</Button>
          {versions.length === 0 ? (
            <EmptyState size="compact" icon="library" title="暂无版本" description="确认采用融合方案后会自动保存第一版，也可以点下方按钮手动保存。" />
          ) : (
            <List
              dataSource={[...versions].reverse()}
              renderItem={(v) => (
                <List.Item
                  actions={[
                    <Tooltip key="view" title="查看版本详情">
                      <Button size="small" type="text" icon={<EyeOutlined />} onClick={() => setViewingVersion(v)} />
                    </Tooltip>,
                    <Tooltip key="compare" title={`与另一版本比较（共 ${versions.length} 个版本）`}>
                      <Button size="small" type="text" icon={<DiffOutlined />} disabled={versions.length < 2}
                        onClick={() => {
                          const others = versions.filter((x) => x.id !== v.id);
                          setCompareLeft(v);
                          setCompareRight(others[0] ?? null);
                        }} />
                    </Tooltip>,
                    <Popconfirm
                      key="restore"
                      title="恢复到新草稿方案？"
                      description="会将此版本复制为新草稿（不覆盖当前版本），可继续编辑。"
                      onConfirm={() => void fusionStore.restoreVersion(v.id)}
                    >
                      <Button size="small" type="text" icon={<CopyOutlined />} />
                    </Popconfirm>,
                  ]}
                >
                  <List.Item.Meta
                    title={<Text strong>{v.version}</Text>}
                    description={`保存于 ${v.created_at || '-'} · 用了 ${Array.isArray(v.assets_snapshot) ? v.assets_snapshot.length : 0} 项素材`}
                  />
                </List.Item>
              )}
            />
          )}
        </Space>
      </Modal>

      {/* 版本详情 / 版本比较 */}
      <VersionDetailDrawer version={viewingVersion} onClose={() => setViewingVersion(null)} />
      {compareLeft && compareRight && (
        <VersionCompareModal
          left={compareLeft}
          right={compareRight}
          onClose={() => { setCompareLeft(null); setCompareRight(null); }}
        />
      )}

      {/* 编辑「我的版本」弹窗 */}
      <Modal
        title="编辑我的版本（当前真值）"
        open={!!editingAsset}
        onCancel={() => setEditingAsset(null)}
        centered
        width={panelWidth(560)}
        footer={
          <Space>
            <Button onClick={() => setEditingAsset(null)}>取消</Button>
            <Button type="primary" onClick={async () => {
              if (editingAsset) {
                await fusionStore.updateAsset(editingAsset.id, { modified_content: editingAsset.modified });
              }
              setEditingAsset(null);
            }}>保存</Button>
          </Space>
        }
      >
        {editingAsset && (
          <Space direction="vertical" style={{ width: '100%' }} size="middle">
            <Text strong>{editingAsset.title}</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              AI 生成的素材内容作为参考，作者在此书写「我的版本」——采用后融合方案以你的版本为准。
            </Text>
            <Input.TextArea
              rows={12}
              value={editingAsset.modified}
              onChange={(e) => setEditingAsset({ ...editingAsset, modified: e.target.value })}
              placeholder="输入你的改造版本..."
            />
          </Space>
        )}
      </Modal>

      {/* 挂载 Skill 完整正文（只读） */}
      <Modal
        title={`Skill 完整内容（只读）${session.skill_title ? ` · ${session.skill_title}` : ''}`}
        open={skillDetailOpen}
        onCancel={() => setSkillDetailOpen(false)}
        footer={<Button onClick={() => setSkillDetailOpen(false)}>关闭</Button>}
        width={panelWidth(760)}
        styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
      >
        {skillDetailLoading ? (
          <div style={{ textAlign: 'center', padding: 36 }}><Spin /></div>
        ) : (
          <pre
            data-testid="fusion-workspace-skill-full-content"
            style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12.5, lineHeight: 1.75, margin: 0, fontFamily: 'inherit' }}
          >
            {skillDetailContent}
          </pre>
        )}
      </Modal>
    </div>
  );
}

/* ================= 生成进度：真实步骤面板 + 最小化悬浮条 ================= */

/**
 * 进度面板的数据全部来自 store 的 run（store 只接受后端 stage 事件与真实墙钟）：
 * 前端不造阶段名、不跑假进度条、不按时间假装推进。没有事件时就是「等待第一步」。
 */
function formatRunElapsed(ms: number): string {
  const safe = Math.max(0, Math.round(ms));
  return safe >= 10_000 ? `${Math.round(safe / 1000)}s` : `${(safe / 1000).toFixed(1)}s`;
}

/** 步骤 detail → 一句人话（只翻译后端给的可核对事实） */
function describeRunStep(step: FusionRunStep): string {
  const d = step.detail;
  const parts: string[] = [];
  if (typeof d.assets === 'number') parts.push(`${d.assets} 项素材`);
  if (typeof d.chars === 'number') parts.push(`${d.chars} 字`);
  if (typeof d.sources === 'number' && d.sources > 0) parts.push(`来自 ${d.sources} 个来源`);
  if (typeof d.decisions === 'number' && d.decisions > 0) parts.push(`已拍板 ${d.decisions} 条`);
  if (typeof d.elapsed_ms === 'number') parts.push(`耗时 ${formatRunElapsed(d.elapsed_ms)}`);
  if (typeof d.modules === 'number' && typeof d.modules_total === 'number' && d.modules_total > 0) {
    parts.push(`${d.modules}/${d.modules_total} 个模块已填`);
  }
  if (d.ai_available === false) parts.push('AI 暂时没返回内容，方案字段留空');
  if (step.state === 'error') parts.push('这一步失败了');
  return parts.join(' · ');
}

function RunStepIcon({ state }: { state: FusionRunStep['state'] }) {
  if (state === 'running') return <LoadingOutlined />;
  if (state === 'done') return <Text type="success"><CheckCircleOutlined /></Text>;
  return <Text type="danger"><CloseCircleOutlined /></Text>;
}

/* ===== AI 聊天熔炼进度（页签↔聊天联动） =====
 * 聊天是熔炼主线（方向→候选→挑定扩写→蓝图），阶段真值在后端
 * fusion_stage_state；本条把聊天进度同步到页签，用户不用猜做到哪、
 * 也不必把页签里三条手动路径当成必须再走一遍。 */
export const FUSION_CHAT_STAGES = [
  { key: 'direction', label: '定方向' },
  { key: 'candidates', label: '列候选' },
  { key: 'expansion', label: '挑定扩写' },
  { key: 'blueprint', label: '出蓝图' },
  { key: 'done', label: '已完成' },
] as const;

export function FusionChatProgress({ onOpenChat, opening, onReadSources }: {
  onOpenChat?: () => void;
  opening?: boolean;
  /** 一键让 AI 先通读未读完的源书（警告旁直接给动作，不让用户自己找） */
  onReadSources?: () => void;
}) {
  const chatStage = useFusionStore((st) => st.chatStage);
  const decisions = useFusionStore((st) => st.session?.decisions ?? []);
  if (!chatStage) return null;
  const started = chatStage.started;
  const idx = started ? FUSION_CHAT_STAGES.findIndex((x) => x.key === chatStage.stage) : -1;
  return (
    <div
      data-testid="fusion-chat-progress"
      style={{
        display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '6px 10px',
        padding: '8px 12px', marginBottom: 10, borderRadius: 8,
        border: '1px solid var(--ds-border)', background: 'var(--ds-surface-secondary)',
        fontSize: 12.5,
      }}
    >
      <Text strong style={{ fontSize: 12.5 }}>AI 聊天熔炼</Text>
      {started ? (
        <>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
            {FUSION_CHAT_STAGES.map((st, i) => (
              <span key={st.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                {i > 0 && <span style={{ color: 'var(--ds-text-tertiary)' }}>→</span>}
                <Tag
                  color={i === idx ? 'blue' : i < idx ? 'green' : undefined}
                  style={{ margin: 0, fontSize: 11.5, opacity: i > idx ? 0.55 : 1 }}
                >
                  {i < idx ? '✓ ' : ''}{st.label}
                </Tag>
              </span>
            ))}
          </span>
          {chatStage.picked_title && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              已挑定{chatStage.picked_no > 0 ? `候选 ${chatStage.picked_no}` : ''}《{chatStage.picked_title}》
            </Text>
          )}
          {decisions.length > 0 && (
            <Text type="secondary" style={{ fontSize: 12 }}>页签已拍板 {decisions.length} 条</Text>
          )}
          {chatStage.coverage_missing.length > 0 && (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <Text type="warning" style={{ fontSize: 12, fontFamily: 'inherit' }}>
                还有 {chatStage.coverage_missing.length} 本源书 AI 没通读完：
              </Text>
              {chatStage.coverage_missing.map((item) => (
                <Tag key={item} color="orange" style={{ margin: 0, fontSize: 11.5, fontFamily: 'inherit', whiteSpace: 'normal' }}>
                  {item}
                </Tag>
              ))}
              {onReadSources && (
                <Button size="small" loading={opening} onClick={onReadSources}>
                  让 AI 先通读源书
                </Button>
              )}
            </span>
          )}
        </>
      ) : (
        <Text type="secondary" style={{ fontSize: 12 }}>
          还没开始：点下方「开始 AI 熔炼」，AI 会先通读源书、问方向、列候选让你挑；进度会同步显示在这里。
        </Text>
      )}
      {onOpenChat && (
        <Button
          size="small"
          type={started ? 'default' : 'primary'}
          icon={<RobotOutlined />}
          loading={opening}
          data-testid="fusion-chat-progress-open"
          onClick={onOpenChat}
          style={{ marginLeft: 'auto' }}
        >
          {started ? '回 AI 面板继续熔炼' : '打开 AI 面板熔炼'}
        </Button>
      )}
    </div>
  );
}

function GenerationRunPanel() {
  const run = useFusionStore((s) => s.run);
  const minimized = useFusionStore((s) => s.runMinimized);
  const setRunMinimized = useFusionStore((s) => s.setRunMinimized);
  const abortRun = useFusionStore((s) => s.abortRun);

  if (run.status === 'idle') return null;

  const elapsed = formatRunElapsed(run.elapsedMs);
  const headline = run.status === 'running'
    ? `正在生成 · 已用 ${elapsed}`
    : run.status === 'done'
      ? `方案已生成 · 用时 ${elapsed}`
      : `生成未完成 · 用时 ${elapsed}`;

  /* 最小化：收起为悬浮状态条。状态留在 store 里，所以展开回来步骤与计时都是连续的。 */
  if (minimized) {
    return (
      <div
        data-testid="fusion-run-fab"
        style={{
          position: 'fixed',
          right: 24,
          bottom: 24,
          zIndex: DS_Z.fab,
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '8px 14px',
          borderRadius: 'var(--ds-radius-pill)',
          background: 'var(--ds-bg-surface-elevated)',
          border: '1px solid var(--ds-border-default)',
          boxShadow: 'var(--ds-shadow-floating)',
        }}
      >
        {run.status === 'running'
          ? <Spin size="small" />
          : run.status === 'done'
            ? <Text type="success"><CheckCircleOutlined /></Text>
            : <Text type="danger"><CloseCircleOutlined /></Text>}
        <Text data-testid="fusion-run-fab-text">{headline}</Text>
        <Button size="small" data-testid="fusion-run-expand" onClick={() => setRunMinimized(false)}>
          展开
        </Button>
      </div>
    );
  }

  return (
    <div data-testid="fusion-run-panel" style={{ marginBottom: 12 }}>
      <Card
        size="small"
        title={<Space><RobotOutlined />生成进度</Space>}
        extra={
          <Space>
            <Text type="secondary" data-testid="fusion-run-elapsed">已用 {elapsed}</Text>
            <Button size="small" data-testid="fusion-run-minimize" onClick={() => setRunMinimized(true)}>
              最小化
            </Button>
            {run.status === 'running' && (
              <Button size="small" danger data-testid="fusion-run-abort" onClick={abortRun}>
                中止
              </Button>
            )}
          </Space>
        }
      >
        <Space direction="vertical" style={{ width: '100%' }} size={6}>
          {run.steps.length === 0 && (
            <Text type="secondary">已发出生成请求，等待第一步进度……</Text>
          )}
          {run.steps.map((st) => (
            <div
              key={st.key}
              data-testid={`run-step-${st.key}`}
              data-step-state={st.state}
              style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}
            >
              <RunStepIcon state={st.state} />
              <Text strong={st.state === 'running'}>{st.label}</Text>
              <Text type="secondary" style={{ fontSize: 12 }}>{describeRunStep(st)}</Text>
            </div>
          ))}
          {run.status === 'error' && run.error && (
            <Text type="danger" data-testid="fusion-run-error">{run.error}</Text>
          )}
        </Space>
      </Card>
    </div>
  );
}

/* ================= 子 Tab：素材池 ================= */

function AssetPoolTab() {
  const { session: s, addAsset, updateAsset, removeAsset, toggleAssetSelected } = useFusionStore();
  const assets = s?.assets ?? [];
  const [showAddBox, setShowAddBox] = useState(false);
  const [draftTitle, setDraftTitle] = useState('');
  const [draftContent, setDraftContent] = useState('');
  const [draftType, setDraftType] = useState('other');
  const [editAsset, setEditAsset] = useState<{ id: string; title: string; modified: string } | null>(null);
  const [chapterViewer, setChapterViewer] = useState<{ title: string; chapters: ParsedAssetChapter[] } | null>(null);
  const [rankingBooks, setRankingBooks] = useState<RankingBook[]>([]);
  const [rankingLoading, setRankingLoading] = useState(false);
  const [rankingSelected, setRankingSelected] = useState<string[]>([]);

  const selectedCount = useMemo(() => assets.filter((a) => a.selected).length, [assets]);

  const loadRankingBooks = async () => {
    setRankingLoading(true);
    try {
      const res = await getRanking('fanqie', 'read', undefined, 'male', undefined, 200, 0);
      setRankingBooks((res?.books || []).filter((b) => b.name));
    } finally {
      setRankingLoading(false);
    }
  };

  const importRankingBooks = async (books: RankingBook[]) => {
    for (const b of books) {
      const content = [b.description, b.tags?.length ? `标签：${b.tags.join('、')}` : '', b.category ? `分类：${b.category}` : '']
        .filter(Boolean).join('\n\n');
      if (!content.trim()) continue;
      await addAsset({
        source_type: 'ranking',
        source_work_id: b.bookId || b.id,
        source_work_title: b.name,
        asset_type: 'overall_work',
        title: `《${b.name}》榜单样本`,
        content,
        source_excerpt: (b.description || '').slice(0, 200),
        selected: true,
      });
    }
    setRankingSelected([]);
  };

  const importRankingAssets = async () => {
    await importRankingBooks(rankingBooks.filter((b) => rankingSelected.includes(b.id)));
  };

  const importTopRanking = async () => {
    if (!rankingBooks.length) await loadRankingBooks();
    const fresh = rankingBooks.length ? rankingBooks : (await getRanking('fanqie', 'read', undefined, 'male', undefined, 200, 0)).books || [];
    await importRankingBooks(fresh.slice(0, 5));
  };

  const handleBatchSelect = async (nextSelected: boolean) => {
    for (const a of assets) {
      if (a.selected !== nextSelected) {
        await toggleAssetSelected(a.id, nextSelected);
      }
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {/* 紧凑工具栏：统计 + 批量勾选 + 补充素材开关 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <Space size={8} wrap>
          <Text type="secondary" style={{ fontSize: 12 }}>
            已选 <Text strong style={{ fontSize: 12 }}>{selectedCount}/{assets.length}</Text> 项参与融合
          </Text>
          {assets.length > 0 && (
            <>
              <Button size="small" type="link" style={{ padding: 0, height: 'auto', fontSize: 12 }} onClick={() => void handleBatchSelect(true)}>
                全选
              </Button>
              <Button size="small" type="link" style={{ padding: 0, height: 'auto', fontSize: 12 }} onClick={() => void handleBatchSelect(false)}>
                全不选
              </Button>
            </>
          )}
        </Space>
        <Button size="small" icon={<PlusOutlined />} onClick={() => setShowAddBox((v) => !v)}>
          {showAddBox ? '收起补充素材' : '补充素材'}
        </Button>
      </div>

      {/* 按需展开的补充素材区（扫榜导入 + 手动录入） */}
      {showAddBox && (
        <div
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-bg-canvas-secondary)',
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <Space wrap size={6}>
            <Button size="small" onClick={() => void loadRankingBooks()} loading={rankingLoading}>加载榜单</Button>
            <Select
              size="small"
              mode="multiple"
              value={rankingSelected}
              onChange={setRankingSelected}
              placeholder="从榜单补充源书"
              style={{ minWidth: 260 }}
              maxTagCount="responsive"
              options={rankingBooks.map((b) => ({ value: b.id, label: `《${b.name}》· ${b.category || ''}` }))}
            />
            <Button size="small" type="primary" disabled={!rankingSelected.length} onClick={() => void importRankingAssets()}>
              加入
            </Button>
            <Button size="small" onClick={() => void importTopRanking()}>导入前 5 本</Button>
          </Space>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <Space wrap size={6}>
              <Input
                size="small"
                placeholder="手动录入标题（如：核心冲突 / 爽点桥段）"
                value={draftTitle}
                onChange={(e) => setDraftTitle(e.target.value)}
                style={{ width: 220 }}
              />
              <Select
                size="small"
                value={draftType}
                onChange={setDraftType}
                style={{ width: 130 }}
                options={Object.entries(FUSION_ASSET_TYPE_LABELS).map(([k, v]) => ({ value: k, label: v }))}
              />
              <Button
                size="small"
                type="primary"
                icon={<PlusOutlined />}
                disabled={!draftTitle.trim() || !draftContent.trim()}
                onClick={() => {
                  addAsset({
                    source_type: 'manual',
                    source_work_title: '手动录入',
                    asset_type: draftType as never,
                    title: draftTitle.trim(),
                    content: draftContent.trim(),
                    selected: true,
                  });
                  setDraftTitle('');
                  setDraftContent('');
                }}
              >
                添加
              </Button>
            </Space>
            <Input.TextArea
              size="small"
              placeholder="输入素材内容或创作机制描述…"
              value={draftContent}
              onChange={(e) => setDraftContent(e.target.value)}
              rows={2}
            />
          </div>
        </div>
      )}

      {/* 紧凑素材列表行（取代旧版双层嵌套大卡片） */}
      {assets.length === 0 ? (
        <EmptyState size="compact" icon="library" title="暂无素材" description="可点击上方「选参考书」加入。" />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {assets.map((a) => {
            const preview = (a.modified_content || a.content || a.source_excerpt || '').replace(/\s+/g, ' ').trim();
            const range = fusionChapterRange(a.source_ref);
            const parsedChapters = range ? parseFusionAssetChapters(a.modified_content || a.content || '') : [];
            return (
              <div
                key={a.id}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 10,
                  padding: '8px 10px',
                  borderRadius: 8,
                  border: `1px solid ${a.selected ? 'var(--ds-border)' : 'var(--ds-border-subtle)'}`,
                  background: a.selected ? 'var(--ds-surface)' : 'var(--ds-bg-canvas-secondary)',
                  opacity: a.selected ? 1 : 0.6,
                }}
              >
                <Button
                  size="small"
                  type={a.selected ? 'primary' : 'default'}
                  icon={<CheckOutlined />}
                  onClick={() => void toggleAssetSelected(a.id, !a.selected)}
                  style={{ flexShrink: 0, marginTop: 2 }}
                  title={a.selected ? '已勾选参与融合，点击排除' : '已排除，点击勾选参与融合'}
                />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <Text strong ellipsis style={{ fontSize: 13, maxWidth: 320 }}>
                      {a.title}
                    </Text>
                    <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>
                      {range ? '原著章节' : (FUSION_ASSET_TYPE_LABELS[a.asset_type] || a.asset_type)}
                    </Tag>
                    {range && (
                      <Tag color="cyan" style={{ margin: 0, fontSize: 11 }}>
                        已选章节 {range.label}
                        {parsedChapters.length > 0 ? ` · 共 ${parsedChapters.length} 章` : ''}
                      </Tag>
                    )}
                    {range && parsedChapters.length > 0 && parsedChapters[0].no !== range.start && (
                      <Tooltip title={`正文实际起章为第 ${parsedChapters[0].no} 章，与选定范围不一致，建议重新选书`}>
                        <Tag color="warning" style={{ margin: 0, fontSize: 11 }}>
                          范围不符
                        </Tag>
                      </Tooltip>
                    )}
                    {a.modified_content && (
                      <Tag color="green" style={{ margin: 0, fontSize: 11 }}>已编辑</Tag>
                    )}
                  </div>
                  {preview && (
                    <div
                      style={{
                        marginTop: 3,
                        fontSize: 12,
                        color: 'var(--ds-text-secondary)',
                        display: '-webkit-box',
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                        lineHeight: 1.5,
                      }}
                    >
                      {preview}
                    </div>
                  )}
                </div>
                <Space size={4} style={{ flexShrink: 0 }}>
                  {range && (
                    <Tooltip title="查看已落库的选定章节正文（核对 AI 读取范围）">
                      <Button
                        size="small"
                        type="text"
                        icon={<EyeOutlined />}
                        onClick={() => setChapterViewer({ title: a.title, chapters: parsedChapters })}
                      >
                        章节
                      </Button>
                    </Tooltip>
                  )}
                  <Button
                    size="small"
                    type="text"
                    icon={<EditOutlined />}
                    onClick={() => setEditAsset({ id: a.id, title: a.title, modified: a.modified_content || a.content })}
                  >
                    编辑
                  </Button>
                  <Popconfirm
                    title="移除此素材？"
                    description="移除后不影响已保存方案。"
                    onConfirm={() => void removeAsset(a.id)}
                  >
                    <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                  </Popconfirm>
                </Space>
              </div>
            );
          })}
        </div>
      )}

      {/* 编辑「我的版本」弹窗 */}
      <Modal
        title="编辑素材内容"
        open={!!editAsset}
        onCancel={() => setEditAsset(null)}
        centered
        width={panelWidth(560)}
        footer={
          <Space>
            <Button onClick={() => setEditAsset(null)}>取消</Button>
            <Button
              type="primary"
              onClick={async () => {
                if (editAsset) {
                  await updateAsset(editAsset.id, { modified_content: editAsset.modified });
                }
                setEditAsset(null);
              }}
            >
              保存
            </Button>
          </Space>
        }
      >
        {editAsset && (
          <Space direction="vertical" style={{ width: '100%' }} size="middle">
            <Text strong>{editAsset.title}</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>
              可在此改写、精简或补充你的个人化设定，后续融合将以修改后的内容为准。
            </Text>
            <Input.TextArea
              rows={12}
              value={editAsset.modified}
              onChange={(e) => setEditAsset({ ...editAsset, modified: e.target.value })}
              placeholder="输入你的改造版本..."
            />
          </Space>
        )}
      </Modal>

      {/* 已选章节正文查看（核对 AI 读取范围） */}
      <Modal
        title={`已选章节正文${chapterViewer ? ` · ${chapterViewer.title}` : ''}`}
        open={!!chapterViewer}
        onCancel={() => setChapterViewer(null)}
        footer={<Button onClick={() => setChapterViewer(null)}>关闭</Button>}
        width={panelWidth(820)}
        styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
      >
        {chapterViewer && chapterViewer.chapters.length > 0 ? (
          <Space direction="vertical" style={{ width: '100%' }} size="middle">
            {chapterViewer.chapters.map((c) => (
              <div key={`${c.no}-${c.title}`}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Text strong style={{ fontSize: 13 }}>{c.title}</Text>
                  <Text type="secondary" style={{ fontSize: 11 }}>{c.text.length} 字</Text>
                </div>
                <pre
                  data-testid={`fusion-asset-chapter-${c.no}`}
                  style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12.5, lineHeight: 1.75, margin: '6px 0 0', fontFamily: 'inherit' }}
                >
                  {c.text}
                </pre>
              </div>
            ))}
          </Space>
        ) : (
          <EmptyState size="compact" icon="library" title="该素材没有可识别的章节正文" />
        )}
      </Modal>
    </div>
  );
}

/* ================= 孵化注入工具 =================
 * 把融合 Blueprint 的 8 个核心字段注入孵化项目上下文（stage_contents + blueprint 缺口填充）。
 * 只填空缺：作者已在孵化中心写过/改过的内容一律不覆盖（作者内容 = 当前真值）。
 */

const BLUEPRINT_TO_INCUBATION: Array<{
  field: keyof FusionBlueprint;
  stage: IncubationStageKey;
  blueprintField?: keyof ProjectBlueprint;
  stageField?: string; // 可选：stage_contents[stage].fields 的键名
}> = [
  { field: 'worldview', stage: 'world', blueprintField: 'world_direction' },
  { field: 'characters', stage: 'characters', blueprintField: 'character_direction' },
  { field: 'plot_framework', stage: 'outline', blueprintField: 'plot_direction' },
  { field: 'positioning', stage: 'outline', blueprintField: 'one_liner' },
  { field: 'selling_points', stage: 'outline', blueprintField: 'selling_point' },
  { field: 'story_core', stage: 'outline', blueprintField: 'story_core' },
  { field: 'target_reader', stage: 'outline', blueprintField: 'target_reader' },
  { field: 'main_conflict', stage: 'outline' },
  { field: 'opening_hook', stage: 'intro' },
  { field: 'pleasure_mechanism', stage: 'outline' },
  { field: 'rhythm', stage: 'outline' },
  { field: 'commercial_strategy', stage: 'category' },
  { field: 'writing_rules', stage: 'outline' },
];

export async function injectBlueprintToProject(
  project: IncubationProject,
  blueprint: FusionBlueprint,
  updateProject: (id: string, patch: Partial<IncubationProject>) => Promise<IncubationProject | null>
): Promise<void> {
  const stageContents = { ...(project.stage_contents || {}) } as Record<string, { draft?: string; fields?: Record<string, string> }>;
  const bpPatch: Partial<ProjectBlueprint> = {};
  let changedStage = false;

  for (const m of BLUEPRINT_TO_INCUBATION) {
    const text = (blueprint[m.field] as string | undefined)?.trim();
    if (!text) continue;
    // 阶段草稿只填空缺
    const cur = stageContents[m.stage] ?? {};
    if (!(cur.draft || '').trim()) {
      stageContents[m.stage] = { ...cur, draft: text };
      changedStage = true;
    }
    // 蓝图字段只填空缺
    if (m.blueprintField) {
      const curVal = project.blueprint?.[m.blueprintField];
      const curText = typeof curVal === 'string' ? curVal : '';
      if (!curText.trim()) {
        (bpPatch as Record<string, unknown>)[m.blueprintField] = text;
      }
    }  }
  if (changedStage || Object.keys(bpPatch).length > 0) {
    await updateProject(project.project_id, {
      ...(changedStage ? { stage_contents: stageContents } : {}),
      ...(Object.keys(bpPatch).length > 0
        ? { blueprint: { ...project.blueprint, ...bpPatch } }
        : {}),
    });
  }
}

/* ================= 子 Tab：融合方案 ================= */

/* ================= 子组件：和 AI 讨论（讨论 → 逐条拍板） ================= */

const DECISION_LABEL: Record<string, string> = {
  adopt: '已采纳',
  reject: '已否决',
  revise: '已改成你写的版本',
};

/**
 * 和 AI 讨论区块：AI 逐条给出"从哪本借什么 / 为什么借 / 会不会撞车"，作者逐条拍板。
 *
 * 这里刻意不出现"每本书占多少"：①作者无法判断「《凡骨》35%」意味着成品里哪几句是谁的；
 * ②占比把融合退化成加权平均，最容易产出没有作者主张的四不像；
 * ③真正的决策是逐条、有理由的判断。拍板结果（含否决理由）直接作为生成的硬约束。
 */
function DiscussBlock({ operator, need, onNeedChange }: {
  operator: string;
  need: string;
  onNeedChange: (v: string) => void;
}) {
  const { session: s, blueprint: bp, proposals, proposing, propose, decide } = useFusionStore();
  const decisions = s?.decisions ?? [];
  // 完成态真值：有内容的模块里作者已逐项采用了几项（与后端整体确认门禁同判据）
  const bpConfirmed = ((bp?.traceability?.confirmed_modules as string[] | undefined) ?? []);
  const bpFilledModules = bp ? BLUEPRINT_MODULES.filter((m) => String((bp as unknown as Record<string, unknown>)[m.key] || '').trim()) : [];
  const bpAdoptedCount = bpFilledModules.filter((m) => bpConfirmed.includes(m.key)).length;
  const bpRemaining = bpFilledModules.length - bpAdoptedCount;
  const [rejecting, setRejecting] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState('');
  const [revising, setRevising] = useState<string | null>(null);
  const [reviseText, setReviseText] = useState('');

  const decidedOf = (topic: string) => decisions.find((d) => d.topic === topic) ?? null;
  const rejectedDecisions = decisions.filter((d) => d.verdict === 'reject');

  const submitReject = async (topic: string, options: string[]) => {
    if (!rejectReason.trim()) {
      message.warning('写一句不要它的理由，生成时才会明确避开');
      return;
    }
    await decide({ topic, verdict: 'reject', chosen: '', rationale: rejectReason.trim(), options });
    setRejecting(null);
    setRejectReason('');
  };

  const submitRevise = async (topic: string, options: string[]) => {
    if (!reviseText.trim()) {
      message.warning('写下你想要的写法');
      return;
    }
    await decide({ topic, verdict: 'revise', chosen: reviseText.trim(), rationale: '', options });
    setRevising(null);
    setReviseText('');
  };

  return (
    <Card
      size="small"
      title={<Space><RobotOutlined />和 AI 讨论</Space>}
      extra={<Text type="secondary" style={{ fontSize: 12 }}>逐条拍板：采纳 / 否决 / 让我改</Text>}
    >
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        <Input.TextArea
          rows={2}
          value={need}
          onChange={(e) => onNeedChange(e.target.value)}
          placeholder="这次想做成什么样？（如「代价明确的力量体系」「不要无敌流」）—— AI 会据此逐条给主张"
        />
        <Space>
          <Button
            type="primary"
            ghost
            icon={<RobotOutlined />}
            loading={proposing}
            data-testid="fusion-propose"
            onClick={() => void propose(need, operator)}
          >
            让 AI 列出融合主张
          </Button>
          <Text type="secondary" style={{ fontSize: 12 }}>
            已拍板 {decisions.length} 条{decisions.length > 0 ? `（否决 ${rejectedDecisions.length} 条会写进生成约束）` : ''}
            {bpFilledModules.length > 0 ? ` · 方案模块已采用 ${bpAdoptedCount}/${bpFilledModules.length} 项${bpRemaining > 0 ? `，还差 ${bpRemaining} 项` : ''}` : ''}
          </Text>
        </Space>

        {rejectedDecisions.length > 0 && (
          <Alert
            type="info"
            showIcon
            description={`生成时会明确告诉 AI 不要用：${rejectedDecisions.map((d) => d.topic).join('、')}`}
          />
        )}

        {proposals.length === 0 ? (
          <EmptyState size="compact" icon="lightbulb" title="还没有主张" description="写下你的诉求，让 AI 逐条给建议，再一条条拍板。" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {proposals.map((p) => {
              const done = decidedOf(p.topic);
              return (
                <div
                  key={p.topic}
                  data-testid={`proposal-${p.topic}`}
                  style={{
                    border: '1px solid var(--ds-border)',
                    borderRadius: 8,
                    padding: '10px 12px',
                    background: done ? 'var(--ds-canvas-secondary)' : undefined,
                  }}
                >
                  <Space wrap style={{ marginBottom: 4 }}>
                    <Text strong>{p.topic}</Text>
                    {done && (
                      <Tag color={done.verdict === 'reject' ? 'red' : 'green'}>
                        <CheckOutlined /> {DECISION_LABEL[done.verdict] || '已拍板'}
                      </Tag>
                    )}
                  </Space>
                  <div style={{ fontSize: 13, lineHeight: 1.7 }}>
                    <div>{p.recommendation}</div>
                    {p.why && <div style={{ color: 'var(--ds-text-secondary)' }}>理由：{p.why}</div>}
                    {p.risk && <div style={{ color: 'var(--ds-status-warning-fg)' }}>风险：{p.risk}</div>}
                    {done && (done.chosen || done.rationale) && (
                      <div style={{ color: 'var(--ds-status-success-fg)' }}>
                        你的拍板：{done.chosen || done.rationale}
                      </div>
                    )}
                  </div>
                  {p.options.length > 0 && (
                    <Space wrap style={{ marginTop: 6 }}>
                      {p.options.map((o) => <Tag key={o}>{o}</Tag>)}
                    </Space>
                  )}

                  {rejecting === p.topic ? (
                    <Space direction="vertical" style={{ width: '100%', marginTop: 8 }}>
                      <Input
                        autoFocus
                        placeholder="为什么不要它？（会作为「不要用 X」传给生成）"
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                      />
                      <Space>
                        <Button size="small" danger data-testid="decision-reject-confirm" onClick={() => void submitReject(p.topic, p.options)}>确认否决</Button>
                        <Button size="small" onClick={() => { setRejecting(null); setRejectReason(''); }}>取消</Button>
                      </Space>
                    </Space>
                  ) : revising === p.topic ? (
                    <Space direction="vertical" style={{ width: '100%', marginTop: 8 }}>
                      <Input.TextArea
                        autoFocus
                        rows={2}
                        placeholder="改成你想怎么写（会作为生成约束）"
                        value={reviseText}
                        onChange={(e) => setReviseText(e.target.value)}
                      />
                      <Space>
                        <Button size="small" type="primary" data-testid="decision-revise-confirm" onClick={() => void submitRevise(p.topic, p.options)}>确认修改</Button>
                        <Button size="small" onClick={() => { setRevising(null); setReviseText(''); }}>取消</Button>
                      </Space>
                    </Space>
                  ) : (
                    <Space wrap style={{ marginTop: 8 }}>
                      <Button
                        size="small"
                        type="primary"
                        icon={<CheckOutlined />}
                        data-testid="decision-adopt"
                        onClick={() => void decide({
                          topic: p.topic, verdict: 'adopt', chosen: p.recommendation,
                          rationale: '', options: p.options,
                        })}
                      >
                        采纳
                      </Button>
                      <Button size="small" danger icon={<CloseOutlined />} data-testid="decision-reject" onClick={() => setRejecting(p.topic)}>否决</Button>
                      <Button
                        size="small"
                        icon={<EditOutlined />}
                        data-testid="decision-revise"
                        onClick={() => { setRevising(p.topic); setReviseText(p.recommendation); }}
                      >
                        让我改
                      </Button>
                    </Space>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Space>
    </Card>
  );
}

function BlueprintTab() {
  const {
    session: s, blueprint: bp, generating, adopting, adopt,
    generateStream, updateBlueprintFields, incubate, materialize, chatStage,
  } = useFusionStore();
  const navigate = useNavigate();
  const assets = (s?.assets ?? []).filter((a) => a.selected);

  const [operator, setOperator] = useState('skin_swap');
  const [customPrompt, setCustomPrompt] = useState('');
  const [template, setTemplate] = useState('double_deep');
  const decisions = s?.decisions ?? [];
  // 完成态真值：有内容的模块里作者已逐项采用了几项（与后端整体确认门禁同判据）
  const bpConfirmed = ((bp?.traceability?.confirmed_modules as string[] | undefined) ?? []);
  const bpFilledModules = bp ? BLUEPRINT_MODULES.filter((m) => String((bp as unknown as Record<string, unknown>)[m.key] || '').trim()) : [];
  const bpAdoptedCount = bpFilledModules.filter((m) => bpConfirmed.includes(m.key)).length;
  const bpRemaining = bpFilledModules.length - bpAdoptedCount;

  // 第一阶段：自动拆书提纯 + 3 套带评分原创方向比选
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [deconstruction, setDeconstruction] = useState<FusionDeconstructionItem[]>([]);
  const [candidates, setCandidates] = useState<FusionCandidateDirection[]>([]);
  const [pickedCandidateId, setPickedCandidateId] = useState<string | null>(null);

  const handleGenerateCandidates = async () => {
    if (!s?.id || assets.length === 0 || candidatesLoading) return;
    setCandidatesLoading(true);
    try {
      const res = await generateFusionCandidates(s.id, {
        operator,
        need: customPrompt.trim(),
      });
      if (!res.ai_available || res.candidates.length === 0) {
        message.warning(res.error || '未能生成候选方向，请稍后再试');
        return;
      }
      setDeconstruction(res.deconstruction);
      setCandidates(res.candidates);
      setPickedCandidateId(null);
      message.success(`已完成源书自动拆解，生成 ${res.candidates.length} 套原创方向供挑选`);
    } catch (e) {
      console.error('[百书熔炉] 生成候选方向失败:', e);
      message.error('自动拆解失败，请稍后再试');
    } finally {
      setCandidatesLoading(false);
    }
  };

  const handleExpandCandidate = (cand: FusionCandidateDirection) => {
    setPickedCandidateId(cand.id);
    const mergedPrompt = [
      `【已选定原创融合方向】《${cand.title}》— ${cand.tagline}`,
      `【题材标签】${cand.genre_tags.join(' / ')}`,
      `【核心机制重构】${cand.core_hook}`,
      `【融合去重逻辑】${cand.fusion_rationale}`,
      `【前 10 章主线预览】${cand.opening_10_chapters_preview}`,
      customPrompt.trim() ? `【作者补充诉求】${customPrompt.trim()}` : '',
      '请严格围绕此选定方向展开完整 14 模块蓝图，并在 plot_framework / opening_hook 中细化前 10 章章纲骨架与前三章钩子。',
    ].filter(Boolean).join('\n');
    void generateStream({
      operator,
      anti_trope_intensity: 0.5,
      prompt: mergedPrompt,
      template,
      decisions,
    });
  };

  const handleGenerate = () => {
    // 生成只受"作者逐条拍板的决策"约束；这里没有"每本书占多少"这回事。
    // 走流式：步骤面板的每一步都来自后端真实 stage 事件（再没有假进度条）。
    void generateStream({
      operator,
      anti_trope_intensity: 0.5,
      prompt: customPrompt.trim(),
      template,
      decisions,
    });
  };

  const [incubating, setIncubating] = useState(false);
  const [materializing, setMaterializing] = useState(false);
  const handleIncubate = async () => {
    if (incubating) return; // 防双击重复建项目
    const { isLoaded, loadProjects, createProject, updateProject, projects } = useIncubationStore.getState();
    if (!isLoaded) await loadProjects();
    // 同一方案已进入过孵化：直接打开已有项目，不重复建（此前每次点击新建一个）
    const existingId = String(
      (bp?.legacy_seed_json as Record<string, unknown> | undefined)?.incubation_project_id || '',
    );
    if (existingId) {
      const existing = (useIncubationStore.getState().projects ?? projects)
        .find((pr) => pr.project_id === existingId);
      if (existing) {
        message.info('该方案已进入孵化，打开已有项目');
        navigate(`/incubate/${existingId}/workspace`);
        return;
      }
    }
    setIncubating(true);
    try {
    // 每次融合生成的是全新创作方案，必须创建独立孵化项目容器，严禁复用并篡改已有的 active[0] 旧项目
    const newProject = await createProject();
    if (!newProject) {
      message.error('创建孵化项目失败');
      return;
    }
    const projectName = (s?.name && s.name !== '新建方案' && s.name !== '新建融合工作台') ? s.name : `融合方案：${bp?.positioning?.slice(0, 15) || '新作品'}`;
    // 注入融合方案到孵化蓝图
    if (bp) {
      await injectBlueprintToProject(newProject, bp, updateProject);
    }
    // 来源血缘：标记 fusion 来源，置 confirmed 即可直入工作区
    await updateProject(newProject.project_id, {
      project_name: projectName,
      selected_sources: ['fusion'],
      source_selection_status: 'confirmed',
      source_processing_status: { fusion: 'completed' },
      current_step: 'workspace',
      current_stage: 'world',
      status: 'in_progress',
    });
    const ok = await incubate(newProject.project_id, projectName);
    if (ok) {
      const effectiveId = String(
        (ok.legacy_seed_json as Record<string, unknown> | undefined)?.incubation_project_id
        || newProject.project_id,
      );
      message.success(effectiveId === newProject.project_id
        ? `融合方案已立项为全新孵化项目「${projectName}」`
        : '该方案已进入孵化，打开已有项目');
      navigate(`/incubate/${effectiveId}/workspace`);
    }
    } finally {
      setIncubating(false);
    }
  };

  const handleMaterialize = async () => {
    if (materializing) return; // 落地最长 120s，无 loading 时双击=重复请求
    setMaterializing(true);
    try {
      const res = await materialize();
      if (res?.novel_id) {
        navigate(`/chapters/${res.novel_id}`);
      }
    } finally {
      setMaterializing(false);
    }
  };

  return (
    <Space direction="vertical" style={{ width: '100%' }} size="middle">
      {/* 聊天已挑定时先说清状态，别让用户滚过三张手动卡才看到（复测D） */}
      {!bp && chatStage?.started && chatStage.stage !== 'direction' && (
        <EmptyState
          size="compact"
          icon="lightbulb"
          title={chatStage.picked_title
            ? `聊天里已挑定《${chatStage.picked_title}》，方案还没落到本页`
            : '聊天熔炼已在推进，方案还没落到本页'}
          description="不用在本页从头再走一遍：回 AI 面板继续扩写/出蓝图即可；下方三条是手动备选路径，想自己生成时再用。生成后仍需作者逐项确认。"
        />
      )}
      {/* 第一阶段：自动拆书提纯 + 3 套带评分原创方向比选 */}
      <Card
        size="small"
        title={
          <Space size={6}>
            <ThunderboltOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>第一步：自动拆书提纯 · 3 套原创方向比选</span>
          </Space>
        }
        extra={
          <Button
            type="primary"
            size="small"
            icon={<ThunderboltOutlined />}
            loading={candidatesLoading}
            disabled={assets.length === 0 || generating}
            onClick={() => void handleGenerateCandidates()}
          >
            {candidates.length > 0 ? '重新拆解 3 套方向' : '自动拆解并生成 3 套方向'}
          </Button>
        }
      >
        <Space direction="vertical" style={{ width: '100%' }} size="small">
          <Text type="secondary" style={{ fontSize: 12 }}>
            无需手工拆书：AI 自动从已选源书中剥离「可借鉴通用技巧」与「必须舍弃的独有设定」，给出 3 套原创融合方向（结构分只算完备度+可执行度−来源重合，不是商业潜力预测），点选后即刻展开完整蓝图与前 10 章骨架。这是手动备选路；主线候选制（8-12 个候选挑 1 个扩写）在上方 AI 面板。
          </Text>

          {deconstruction.length > 0 && (
            <Collapse
              size="small"
              ghost
              items={[
                {
                  key: 'decon',
                  label: `已自动拆解 ${deconstruction.length} 本源书（通用技巧 vs 剥离设定）`,
                  children: (
                    <Space direction="vertical" style={{ width: '100%' }} size="small">
                      {deconstruction.map((item, idx) => (
                        <div
                          key={`${item.source}-${idx}`}
                          style={{
                            padding: '8px 10px',
                            borderRadius: 6,
                            border: '1px solid var(--ds-border)',
                            background: 'var(--ds-surface)',
                          }}
                        >
                          <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
                            《{item.source}》
                          </Text>
                          {item.reusable_techniques.length > 0 && (
                            <div style={{ marginBottom: 4, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                              <Text type="secondary" style={{ fontSize: 11 }}>可借技巧：</Text>
                              {item.reusable_techniques.map((t, i) => (
                                <Tag key={i} color="green" style={{ margin: 0, fontSize: 11 }}>{t}</Tag>
                              ))}
                            </div>
                          )}
                          {item.avoid_elements.length > 0 && (
                            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                              <Text type="secondary" style={{ fontSize: 11 }}>已剥离设定：</Text>
                              {item.avoid_elements.map((t, i) => (
                                <Tag key={i} color="red" style={{ margin: 0, fontSize: 11 }}>{t}</Tag>
                              ))}
                            </div>
                          )}
                        </div>
                      ))}
                    </Space>
                  ),
                },
              ]}
            />
          )}

          {candidates.length > 0 && (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 10, marginTop: 4 }}>
              {candidates.map((cand, idx) => {
                const isPicked = pickedCandidateId === cand.id;
                return (
                  <Card
                    key={cand.id}
                    size="small"
                    style={{
                      borderColor: isPicked ? 'var(--ds-accent)' : 'var(--ds-border)',
                      background: 'var(--ds-surface)',
                    }}
                    title={
                      <Space size={6}>
                        <Tag color={idx === 0 ? 'gold' : 'blue'} style={{ margin: 0, fontWeight: 700 }}>
                          结构分 {cand.score}
                        </Tag>
                        <Text strong ellipsis style={{ maxWidth: 150 }}>《{cand.title}》</Text>
                      </Space>
                    }
                    actions={[
                      <Button
                        key="expand"
                        type={isPicked ? 'default' : 'primary'}
                        size="small"
                        loading={generating && isPicked}
                        disabled={generating}
                        onClick={() => handleExpandCandidate(cand)}
                      >
                        {isPicked ? '已选定 · 重新展开蓝图' : '选定此方向并展开完整蓝图'}
                      </Button>,
                    ]}
                  >
                    <Space direction="vertical" size={6} style={{ width: '100%' }}>
                      {cand.genre_tags.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                          {cand.genre_tags.map((g, i) => (
                            <Tag key={i} style={{ margin: 0, fontSize: 11 }}>{g}</Tag>
                          ))}
                        </div>
                      )}
                      {cand.tagline && (
                        <Text strong style={{ fontSize: 12, color: 'var(--ds-accent)' }}>
                          {cand.tagline}
                        </Text>
                      )}
                      {cand.core_hook && (
                        <Text style={{ fontSize: 12 }}>
                          <Text type="secondary">核心重构：</Text>{cand.core_hook}
                        </Text>
                      )}
                      {cand.opening_10_chapters_preview && (
                        <Text style={{ fontSize: 11 }} type="secondary">
                          前 10 章预览：{cand.opening_10_chapters_preview}
                        </Text>
                      )}
                    </Space>
                  </Card>
                );
              })}
            </div>
          )}
        </Space>
      </Card>

      {/* 和 AI 讨论 → 逐条拍板（取代"设各书占比"） */}
      <DiscussBlock operator={operator} need={customPrompt} onNeedChange={setCustomPrompt} />

      {/* 融合配方 */}
      <Card size="small" title="融合配方">
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Space wrap>
            <Text>融合方式：</Text>
            <Select value={operator} onChange={setOperator} style={{ width: 220 }} options={OPERATORS} />
            <Text>拆法：</Text>
            <Select
              value={template}
              onChange={setTemplate}
              style={{ width: 200 }}
              options={[
                { value: 'double_deep', label: '双书深拆' },
                { value: 'triple_puzzle', label: '三线拼图' },
                { value: 'one_deep_one_skin', label: '一本深拆·一本换皮' },
              ]}
            />
          </Space>
          <Space>
            <Button
              type="primary"
              icon={<RobotOutlined />}
              loading={generating}
              disabled={assets.length === 0}
              data-testid="fusion-generate"
              onClick={handleGenerate}
            >
              生成融合方案（AI 建议）
            </Button>
            {assets.length === 0 && (
              <Text type="warning">请先在素材池勾选至少一项素材</Text>
            )}
          </Space>
        </Space>
      </Card>

      {/* 方案模块（14 个结构化字段） */}
      {!bp ? (
        chatStage?.started && chatStage.stage !== 'direction' ? null : (
          <EmptyState size="compact" icon="lightbulb" title="尚未生成方案" description="主线是 AI 聊天熔炼（上方进度条）；也可以先「和 AI 讨论」逐条拍板，再点「生成融合方案」。AI 建议生成后仍需作者逐项确认。" />
        )
      ) : (
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          {bp.status === 'adopted' ? (
            <Alert type="success" showIcon
              description="这套方案你已确认采用，并已存为一个版本。可以「落地成书」，或继续改——改过后需要重新确认。" />
          ) : (
            <Alert type="warning" showIcon
              description={`AI 生成的是建议草稿，还没确认：有内容的 ${bpFilledModules.length} 项里你已采用 ${bpAdoptedCount} 项${bpRemaining > 0 ? `，还差 ${bpRemaining} 项` : ''}。每项可「采用 / 修改 / 丢弃」，全部采用后才能「确认采用」。`} />
          )}

          {/* 操作栏 */}
          <Card size="small" style={{ background: 'var(--ds-surface-secondary)' }}>
            <Space wrap>
              <Text strong>当前方案：{bp.version || '草稿'}</Text>
              <Tag color={bp.status === 'adopted' ? 'green' : 'orange'}>
                {bp.status === 'adopted' ? '已确认采用' : `AI 草稿 · 已采用 ${bpAdoptedCount}/${bpFilledModules.length} 项`}
              </Tag>
              <div style={{ flex: 1 }} />
              <Button
                type="primary"
                icon={<CheckOutlined />}
                loading={adopting}
                disabled={bp.status === 'adopted' || bpRemaining > 0}
                onClick={() => void adopt(bp.id)}
              >
                确认采用并存为版本
              </Button>
              <Button icon={<RocketOutlined />} type="primary" ghost loading={incubating}
                disabled={incubating} onClick={() => void handleIncubate()}>
                {(bp.legacy_seed_json as Record<string, unknown> | undefined)?.incubation_project_id
                  ? '打开孵化项目' : '进入孵化'}
              </Button>
              <Button type="primary" loading={materializing} disabled={materializing || bp.status !== 'adopted'} onClick={() => void handleMaterialize()}>
                {materializing ? '落地成书中…' : '落地成书'}
              </Button>
              {bp.status !== 'adopted' && (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {bpRemaining > 0 ? `还差 ${bpRemaining} 项没采用，采用完并确认后才能落地成书` : '先点「确认采用」，之后才能落地成书'}
                </Text>
              )}
            </Space>
          </Card>

          {BLUEPRINT_MODULES.map((m) => (
            <BlueprintModuleCard
              key={m.key}
              moduleKey={m.key}
              label={m.label}
              hint={m.hint}
              blueprint={bp}
              updateFields={updateBlueprintFields}
            />
          ))}
        </Space>
      )}
    </Space>
  );
}

/* ================= 子组件：方案模块卡片 ================= */

const BLUEPRINT_KEY_LABELS: Record<string, string> = {
  protagonist: '主角',
  original_male_lead: '原男主',
  original_female_lead: '原女主',
  antagonist: '主要反派',
  supporting: '关键配角',
  early_stage: '前期铺垫',
  middle_stage: '中期展开',
  climax_stage: '高潮爆发',
  ending_stage: '结局收束',
  name: '姓名',
  identity: '身份',
  personality: '性格',
  ability: '能力/金手指',
  role: '定位',
  goal: '核心目标',
  conflict: '核心冲突',
};

function formatDictChunk(dictStr: string): string {
  const pairs: string[] = [];
  const kvRe = /['"]([a-zA-Z0-9_]+)['"]\s*:\s*['"]([^'"]*)['"]/g;
  let m: RegExpExecArray | null;
  while ((m = kvRe.exec(dictStr)) !== null) {
    const label = BLUEPRINT_KEY_LABELS[m[1]] || m[1];
    const val = m[2].trim();
    if (val) pairs.push(`${label}：${val}`);
  }
  return pairs.length > 0 ? pairs.join('；') : dictStr;
}

/** 兜底清洗历史上后端 str(list) / str(dict) 与英文键名（如 protagonist / early_stage），渲染为清晰中文条目 */
function formatBlueprintText(raw: string): string {
  const s = (raw || '').trim();
  if (!s) return '';
  if (s.startsWith('[') && s.endsWith(']')) {
    try {
      const parsed = JSON.parse(s);
      if (Array.isArray(parsed)) {
        return parsed.map((x) => `· ${String(x).trim()}`).filter((x) => x !== '· ').join('\n');
      }
    } catch {
      const items = s.slice(1, -1).split(/['"]\s*,\s*['"]/).map((x) => x.replace(/^['"]|['"]$/g, '').trim()).filter(Boolean);
      if (items.length > 0) {
        return items.map((x) => `· ${x}`).join('\n');
      }
    }
  }
  return s
    .split('\n')
    .map((line) => {
      const m = line.match(/^\s*([a-zA-Z][a-zA-Z0-9_]*)\s*:\s*(.*)$/);
      if (!m) return line;
      const keyLabel = BLUEPRINT_KEY_LABELS[m[1]] || m[1];
      let val = m[2].trim();
      if (val.startsWith('{') && val.endsWith('}')) {
        val = formatDictChunk(val);
      }
      return `${keyLabel}：${val}`;
    })
    .join('\n');
}

function BlueprintModuleCard({
  moduleKey,
  label,
  hint,
  blueprint,
  updateFields,
}: {
  moduleKey: string;
  label: string;
  hint: string;
  blueprint: FusionBlueprint;
  updateFields: (patch: Partial<FusionBlueprint>) => Promise<void>;
}) {
  const rawValue = (blueprint[moduleKey as keyof FusionBlueprint] as string) || '';
  const value = formatBlueprintText(rawValue);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [adoptingModule, setAdoptingModule] = useState(false);
  const isConfirmed = blueprint.status === 'adopted';
  const confirmedModules = ((blueprint.traceability?.confirmed_modules as string[] | undefined) ?? []);
  const moduleAdopted = confirmedModules.includes(moduleKey);
  /** 逐模块采用真落库：写 confirmed_modules 并立即 flush，落库成功才报已采用 */
  const adoptModule = async () => {
    if (moduleAdopted || adoptingModule) return;
    setAdoptingModule(true);
    try {
      await updateFields({
        traceability: { ...blueprint.traceability, confirmed_modules: [...confirmedModules, moduleKey] },
        confirmed_modules: [...confirmedModules, moduleKey],
      } as never);
      await useFusionStore.getState().flushSave();
      const saved = useFusionStore.getState();
      const ok = ((saved.blueprint?.traceability?.confirmed_modules as string[] | undefined) ?? [])
        .includes(moduleKey) && saved.saveStatus !== 'error';
      if (ok) message.success(`「${label}」已采用`);
      else message.error(`「${label}」采用未落库，请重试`);
    } finally {
      setAdoptingModule(false);
    }
  };
  const patchClearingConfirmation = (patch: Record<string, unknown>) => ({
    ...patch,
    traceability: {
      ...blueprint.traceability,
      confirmed_modules: confirmedModules.filter((k) => k !== moduleKey),
    },
    confirmed_modules: confirmedModules.filter((k) => k !== moduleKey),
  });

  return (
    <Card
      size="small"
      title={
        <Space>
          <Text strong>{label}</Text>
          <Text type="secondary" style={{ fontWeight: 'normal', fontSize: 12 }}>{hint}</Text>
          {isConfirmed ? <Tag color="green">已确认</Tag>
            : moduleAdopted ? <Tag color="green">已采用</Tag>
            : value ? <Tag color="orange">待逐项采用</Tag> : null}
        </Space>
      }
      extra={
        !isConfirmed && (
          <Space size={4}>
            <Button size="small" type="primary" ghost disabled={!value || moduleAdopted}
              loading={adoptingModule} onClick={() => void adoptModule()}>
              {moduleAdopted ? '已采用' : '采用'}
            </Button>
            <Button size="small" onClick={() => {
              setEditing(true);
              setDraft(value);
            }}>
              修改
            </Button>
            <Button size="small" disabled={!value}
              onClick={() => void updateFields(patchClearingConfirmation({ [moduleKey]: '' }) as never)}>
              丢弃
            </Button>
          </Space>
        )
      }
    >
      {editing ? (
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input.TextArea
            rows={4}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="输入你的版本..."
          />
          <Space>
            <Button size="small" type="primary" onClick={() => {
              // 改过的内容要重新逐项采用，旧确认不冒充新版本
              void updateFields(patchClearingConfirmation({ [moduleKey]: draft }) as never);
              setEditing(false);
            }}>
              保存我的版本
            </Button>
            <Button size="small" onClick={() => setEditing(false)}>取消</Button>
          </Space>
        </Space>
      ) : value ? (
        <div style={{ whiteSpace: 'pre-wrap', fontSize: 13 }}>{value}</div>
      ) : (
        <Text type="secondary" style={{ fontSize: 13 }}>（尚未生成。生成方案后自动填充，或点击「修改」手动书写。）</Text>
      )}
    </Card>
  );
}

/* ================= 版本详情 / 版本比较 ================= */

/** 版本详情抽屉：查看某版本固化时的参与资产 + 方案字段快照 */
function VersionDetailDrawer({
  version,
  onClose,
}: {
  version: FusionVersion | null;
  onClose: () => void;
}) {
  const assets = Array.isArray(version?.assets_snapshot) ? version.assets_snapshot : [];
  const bp = version?.blueprint_snapshot || {};
  return (
    <Modal
      title={`版本详情${version ? ` · ${version.version}` : ''}`}
      open={!!version}
      onCancel={onClose}
      footer={null}
      centered
      width={panelWidth(600)}
    >
      {!version ? null : (
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Alert type="info" showIcon
            description={`保存于 ${version.created_at || '-'} · 用了 ${assets.length} 项素材 · 这里是当时保存的样子，不是现在的方案。`} />
          <Card size="small" title={`用到的素材（${assets.length} 项）`}>
            {assets.length === 0 ? (
              <Text type="secondary">这个版本没记录用到的素材</Text>
            ) : (
              <Space direction="vertical" size={6} style={{ width: '100%' }}>
                {assets.map((a, i) => {
                  const rec = a as Record<string, unknown>;
                  return (
                    <div key={i}>
                      <Space size={4}>
                        <Tag color="blue">{String(rec.asset_type_label || '素材')}</Tag>
                        <Text strong>{String(rec.title || '-')}</Text>
                        {rec.source_work_title ? (
                          <Text type="secondary">· {String(rec.source_work_title)}</Text>
                        ) : null}
                      </Space>
                      <div style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                        {String(rec.content || '')}
                      </div>
                    </div>
                  );
                })}
              </Space>
            )}
          </Card>
          <Card size="small" title="方案字段快照">
            {BLUEPRINT_MODULES.map((m) => {
              const v = String(bp[m.key] ?? '');
              return v ? (
                <div key={m.key} style={{ marginBottom: 10 }}>
                  <Text strong style={{ fontSize: 13 }}>{m.label}</Text>
                  <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: 'var(--ds-text-primary)', marginTop: 2 }}>
                    {v}
                  </div>
                </div>
              ) : null;
            })}
            {BLUEPRINT_MODULES.every((m) => !String(bp[m.key] ?? '')) && (
              <Text type="secondary">（版本方案字段为空）</Text>
            )}
          </Card>
        </Space>
      )}
    </Modal>
  );
}

/** 版本比较 Modal：逐字段对比两个版本的方案快照，不同项高亮 */
function VersionCompareModal({
  left,
  right,
  onClose,
}: {
  left: FusionVersion | null;
  right: FusionVersion | null;
  onClose: () => void;
}) {
  if (!left || !right) return null;
  const bpA = left.blueprint_snapshot || {};
  const bpB = right.blueprint_snapshot || {};
  const assetsA = Array.isArray(left.assets_snapshot) ? left.assets_snapshot : [];
  const assetsB = Array.isArray(right.assets_snapshot) ? right.assets_snapshot : [];
  const titleA = (a: Record<string, unknown>) => String(a.title || '');
  const assetKeysA = new Set(assetsA.map(titleA));
  const assetKeysB = new Set(assetsB.map(titleA));
  const onlyA = assetsA.filter((a) => !assetKeysB.has(titleA(a as Record<string, unknown>)));
  const onlyB = assetsB.filter((a) => !assetKeysA.has(titleA(a as Record<string, unknown>)));
  return (
    <Modal
      title={`版本比较：${left.version} ↔ ${right.version}`}
      open
      onCancel={onClose}
      footer={<Button onClick={onClose}>关闭</Button>}
      width={panelWidth(860)}
    >
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        <Alert type="info" showIcon
          description={`左列 ${left.version}（保存于 ${left.created_at || '-'}），右列 ${right.version}（保存于 ${right.created_at || '-'}）。红色 = 两版不同；绿色 = 仅出现在该版本。`} />
        <Card size="small" title="用到的素材对比">
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            <div>
              <Text strong>{left.version}（{assetsA.length} 项）</Text>
              <div style={{ marginTop: 6 }}>
                {assetsA.map((a, i) => (
                  <Tag key={i} color={onlyA.includes(a) ? 'green' : 'blue'}
                    style={{ marginBottom: 4 }}>{titleA(a as Record<string, unknown>) || '-'}</Tag>
                ))}
                {assetsA.length === 0 && <Text type="secondary">无素材</Text>}
              </div>
            </div>
            <div>
              <Text strong>{right.version}（{assetsB.length} 项）</Text>
              <div style={{ marginTop: 6 }}>
                {assetsB.map((a, i) => (
                  <Tag key={i} color={onlyB.includes(a) ? 'green' : 'blue'}
                    style={{ marginBottom: 4 }}>{titleA(a as Record<string, unknown>) || '-'}</Tag>
                ))}
                {assetsB.length === 0 && <Text type="secondary">无素材</Text>}
              </div>
            </div>
          </div>
        </Card>
        <Card size="small" title="方案字段对比">
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
            {BLUEPRINT_MODULES.map((m) => {
              const va = String(bpA[m.key] ?? '');
              const vb = String(bpB[m.key] ?? '');
              if (!va && !vb) return null;
              const diff = va !== vb;
              const color = diff ? 'var(--ds-error)' : 'var(--ds-text-secondary)';
              return (
                <div key={m.key} style={{ borderTop: '1px solid var(--ds-border-subtle)', paddingTop: 8 }}>
                  <Text strong style={{ fontSize: 12 }}>{m.label}</Text>
                  <div style={{ fontSize: 12, color: diff ? 'var(--ds-error)' : color, whiteSpace: 'pre-wrap', marginTop: 2, minHeight: 30 }}>
                    {va || '（空）'}
                  </div>
                  <div style={{ fontSize: 12, color: color, whiteSpace: 'pre-wrap', marginTop: 2, minHeight: 30 }}>
                    {vb || '（空）'}
                  </div>
                  {diff && <Text type="danger" style={{ fontSize: 11 }}>↑ {left.version} / ↓ {right.version} 不同</Text>}
                </div>
              );
            })}
            {BLUEPRINT_MODULES.every((m) => !String(bpA[m.key] ?? '') && !String(bpB[m.key] ?? '')) && (
              <Text type="secondary">两版本方案字段均为空</Text>
            )}
          </div>
        </Card>
      </Space>
    </Modal>
  );
}

/* ================= 子 Tab：原创检查 ================= */

function OriginalityTab() {
  const { session, blueprint: bp, originalityChecking, runOriginality } = useFusionStore();
  const report = bp?.originality_report as
    | Record<string, unknown> & {
        overall_score?: number | null;
        overall_originality?: string;
        source_dependency?: number | null;
        source_dependency_note?: string;
        structure_similarity_risk?: string;
        character_overlap?: string;
        plot_overlap?: string;
        suggestions?: string[];
        disclaimer?: string;
        warning?: string;
      }
    | undefined;

  const riskColor = (r: string) =>
    r === 'high' ? 'red' : r === 'medium' ? 'orange' : 'green';
  const riskLabel = (r?: string) =>
    r === 'high' ? '高风险' : r === 'medium' ? '中风险' : r === 'low' ? '低风险' : r || '—';

  const openAIOriginalityCheck = async (suggestions?: string[]) => {
    dispatchFusionPreparing({ phase: 'preparing', text: '正在准备原创度体检上下文…' });
    const skill = await resolveSessionSkillFor(session);
    if (!skill.ok) {
      dispatchFusionPreparing({
        phase: 'failed',
        text: '挂载的 Skill 读取失败或正文为空，原创度体检未开始。请更换或取消挂载 Skill 后重试。',
      });
      return;
    }
    const books = Array.from(
      new Map(
        (session?.assets ?? [])
          .filter((a) => a.selected && (a.source_work_title || a.title))
          .map((a) => {
            const title = (a.source_work_title || a.title || '').trim();
            return [title, { title }];
          }),
      ).values(),
    );
    const prompt = suggestions && suggestions.length > 0
      ? `请依据以下原创化建议，帮我逐项改写和去重，彻底剥离与源书重合的专有名词、人物关系与核心桥段：\n${suggestions.map((s, i) => `${i + 1}. ${s}`).join('\n')}`
      : '请对我当前的融合方案与上述源书进行深度原创度体检：逐项排查核心设定、金手指机制、主角人设与前十章主线是否存在高重合风险，并给出可直接替换的原创改写方案。';
    window.dispatchEvent(
      new CustomEvent('global-ai:start-fusion-smelt', {
        detail: {
          sessionId: session?.id,
          mode: 'discuss',
          books,
          skillId: skill.skillId,
          skillTitle: skill.skillTitle,
          skillContent: skill.skillContent,
          prompt,
        },
      }),
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
        <Space size={8} wrap>
          {bp ? (
            <Button
              size="small"
              type="primary"
              icon={<SafetyCertificateOutlined />}
              loading={originalityChecking}
              onClick={() => void runOriginality(bp.id)}
            >
              {report ? '重新检查' : '运行原创检查'}
            </Button>
          ) : null}
          <Button
            size="small"
            type={bp ? 'default' : 'primary'}
            icon={<RobotOutlined />}
            onClick={() => openAIOriginalityCheck(report?.suggestions)}
          >
            {report?.suggestions?.length ? '让 AI 按建议去重改写' : '让 AI 做原创度体检'}
          </Button>
        </Space>
        <Text type="secondary" style={{ fontSize: 11.5 }}>
          辅助评估方案与源书的重合度，供原创化参考
        </Text>
      </div>

      {report?.warning ? (
        <Alert type="warning" showIcon description={report.warning} />
      ) : report ? (
        <div
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
            <div>
              <Text type="secondary" style={{ fontSize: 11.5 }}>原创改造度</Text>
              <div>
                <Text strong style={{ fontSize: 20 }}>{report.overall_score ?? '—'}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}> /100</Text>
              </div>
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 11.5 }}>来源依赖度</Text>
              <div>
                <Text strong style={{ fontSize: 20 }}>{report.source_dependency ?? '—'}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}> /100</Text>
              </div>
            </div>
            <Space size={6} wrap style={{ marginLeft: 'auto' }}>
              <Tag color={riskColor(report.structure_similarity_risk || '')} style={{ margin: 0 }}>
                结构：{riskLabel(report.structure_similarity_risk)}
              </Tag>
              <Tag color={riskColor(report.character_overlap || '')} style={{ margin: 0 }}>
                人物：{riskLabel(report.character_overlap)}
              </Tag>
              <Tag color={riskColor(report.plot_overlap || '')} style={{ margin: 0 }}>
                剧情：{riskLabel(report.plot_overlap)}
              </Tag>
            </Space>
          </div>

          {report.overall_originality && (
            <Text style={{ whiteSpace: 'pre-wrap', fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
              {report.overall_originality}
            </Text>
          )}
          {report.source_dependency_note && (
            <Text type="secondary" style={{ whiteSpace: 'pre-wrap', fontSize: 12 }}>
              来源依赖：{report.source_dependency_note}
            </Text>
          )}
          {report.suggestions && report.suggestions.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4, paddingTop: 6, borderTop: '1px solid var(--ds-border-subtle)' }}>
              <Text strong style={{ fontSize: 12 }}>原创化改进建议</Text>
              {report.suggestions.map((s, i) => (
                <Text key={i} style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                  {i + 1}. {s}
                </Text>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div style={{ padding: '12px 0', textAlign: 'center', color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
          {bp ? '点击上方「运行原创检查」即可生成重合度报告。' : '点击上方「让 AI 做原创度体检」，结合参考书排查设定重合风险。'}
        </div>
      )}
    </div>
  );
}
