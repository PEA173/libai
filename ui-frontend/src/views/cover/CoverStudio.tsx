/**
 * CoverStudio — 作品封面创作页面
 *
 * 整体左中右三栏：
 *  - 左：生成记录栏（历史生成缩略图 + 提示词 + 时间，点击回看）
 *  - 中：封面生成预览区（3:4 画布 + 下载 / 设为封面）
 *  - 右：作品选择 / 模型选择 / 生图引擎（文生图、图生图）与参数配置
 */
import { pinyinFilterOption } from '@/utils/pinyinSearch';
import { bookCoverSrc } from '../../utils/cover';
import { useState, useEffect, useCallback, useMemo, useRef, type CSSProperties } from 'react';
import {
  App, Typography, Select, Segmented, Input, InputNumber, Slider, Button, Spin, Tooltip, Popover,
  message as antdMessage,
  Tag, Modal, Checkbox, Switch,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  PictureOutlined, DownloadOutlined, CheckOutlined, ReloadOutlined,
  HistoryOutlined, SettingOutlined, DeleteOutlined,
  ThunderboltOutlined, BookOutlined, RobotOutlined,
  StarOutlined, StarFilled, CheckSquareOutlined, QuestionCircleOutlined,
  BorderOuterOutlined, EyeOutlined, CopyOutlined, UploadOutlined, DownOutlined, UpOutlined,
  LeftOutlined, RightOutlined,
} from '@ant-design/icons';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useNovelStore } from '../../stores/useNovelStore';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { novelApi } from '../../api/novel';
import { STORES, put } from '../../utils/idb';
import { getRanking } from '../../services/rankingApi';
import type { Book } from '../../services/rankingApi';
import { coverFailureCopy, coverFailureLine } from '../../design-system/copy/plainCopy';
import { EmptyState } from '../../design-system/feedback';
import { coverFailureKindFromError } from './coverFailureKind';
import { generateText2Image, analyzeCoverStyle, generateCoverV2, generateCoverPrompt, coverDirector, getCoverStylePresets, trainCoverStylePreset } from '../../api/cover';
import type { CoverRatio, CoverQuality, CreationMode, CoverConcept, StyleData, CompositionData, CoverStylePreset, CoverTitleZoneCheck } from '../../api/cover';
import { sdEngineApi, type SDEngineStatus } from '../../api/sdEngine';
import { describeCoverModelMissing } from './coverModelMissing';
import {
  renderProceduralCoverDataUrl,
  buildJinjiangFontRegistryText,
} from './proceduralCoverCanvas';
import { CoverParamResizeHandle } from '../../components/cover/CoverParamResizeHandle';
import { StylePresetPicker } from '../../components/cover/StylePresetPicker';
import { COVER_PARAM_SAFE_BOTTOM } from '../../components/cover/coverParamPanelResize';
import { useCoverParamPanelWidth } from '../../components/cover/useCoverParamPanelWidth';
import {
  COVER_ANALYZE_COLOR_STATS_BUTTON,
  COVER_ANALYZE_COLOR_STATS_NOTICE,
  COVER_ANALYZE_NO_VISION_REASON,
  COVER_APPROACH_PROMPT,
  COVER_APPROACH_REFERENCE,
  COVER_CLEAR_PROMPT,
  COVER_CLEAR_REFERENCE,
  COVER_GENERATE_BUTTON,
  COVER_GENERATE_WITH_CONCEPT,
  COVER_GENERATING,
  COVER_NEED_COMP_ANALYSIS,
  COVER_NEED_REFERENCE,
  COVER_NEED_STYLE_ANALYSIS,
  COVER_PROMPT_USED_TITLE,
  COVER_PROMPT_USED_LANG_HINT,
  COVER_PROMPT_USED_TOGGLE,
  COVER_PROMPT_COPY_EN,
  COVER_PROMPT_COPY_ZH,
  COVER_PROMPT_COPIED,
  COVER_EXPORT_FAILED,
  COVER_READABILITY_TOO_MANY_LINES,
  COVER_READABILITY_TOO_SMALL,
  COVER_TITLE_FONT_LABEL,
  COVER_SELECTED_CONCEPT_LABEL,
  COVER_STATUS_COMP_DONE,
  COVER_STATUS_COMP_TODO,
  COVER_STATUS_PROMPT_EMPTY,
  COVER_STATUS_PROMPT_FILLED,
  COVER_STATUS_REF_COUNT,
  COVER_STATUS_STYLE_DONE,
  COVER_STATUS_STYLE_TODO,
} from '../../design-system/copy/plainCopy';
import CoverAnalysisResultCard from './CoverAnalysisResultCard';
import CoverApproachSwitch from './blocks/CoverApproachSwitch';
import CoverPromptBlock from './blocks/CoverPromptBlock';
import CoverReferenceBlock from './blocks/CoverReferenceBlock';
import CoverAnalysisStateBlock from './blocks/CoverAnalysisStateBlock';
import type { CoverAnalysisState } from './blocks/CoverAnalysisStateBlock';
import {
  deriveApproach,
  deriveReferenceMode,
  isReferenceMode,
  persistCreationMode,
  resolveInitialMode,
  type CreationApproach,
} from './coverApproach';
import { buildPromptRequest, buildReferenceRequest } from './coverRequestBuilders';
import { cleanNovelTitle } from './cleanNovelTitle';
import {
  RATIO_OPTIONS,
  RESOLUTION_PRESETS,
  ratioFromSize,
  resolveGenerationSize,
} from './coverCanvasOptions';
import { COVER_PLATFORMS, humanBytes, pickCanvasSize, planExports, type CoverPlatformId } from './coverPlatformSpecs';
import { readTitleReadability } from './coverTitleReadability';
import { browserCoverExportIo, runCoverExport, runMultiPlatformCoverExportZip } from './coverExportDownload';
import { layoutCoverOverlay, layoutPresetEffect } from './coverOverlayLayout';
import { COVER_FONT_OPTIONS, coverFontById, detectInstalledFont, loadCoverWebFont } from './coverFonts';
import { coverPromptLayoutClause, stripConflictingNegativeSpace } from './coverPromptLayout';
import CoverPlatformTargetsBlock from './blocks/CoverPlatformTargetsBlock';
import CoverExportPlanBlock from './blocks/CoverExportPlanBlock';
import { CoverTextStyleBlock } from './blocks/CoverTextStyleBlock';
import { coverPromptPanelUi } from './coverPromptUiState';
import { zhErr } from '../../api/client';
import { guardAnalysisModelPick, hasVisionModel, pickVisionModels } from './analyzeModel';
import { analyzeFailureCopyOf, classifyAnalyzeFailure } from './coverAnalyzeFailure';
import type { CoverAnalyzeFailureKind } from '../../design-system/copy/plainCopy';
import {
  DEFAULT_BACKGROUND_LUMINANCE,
  DEFAULT_COVER_TEXT_STYLE,
  DEFAULT_SCRIM_OPACITY,
  DEFAULT_STROKE_WIDTH,
  type CoverTextStyleState,
} from './coverTextStyleState';
import { DEFAULT_COVER_PLATFORM, type CoverTextPlatformId } from './coverCategoryPalette';
import { hexColor } from './coverTextStyleSpecs';
import { sampleImageBackgroundLuminance } from './coverTextBackgroundLuminance';

const { Text } = Typography;

/* ===== 主题感知样式 ===== */
function getStyles(_isDark: boolean) {
  return {
    bg: 'var(--ds-canvas)',
    panelBg: 'var(--ds-surface)',
    panelBorder: 'var(--ds-border)',
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    accent: 'var(--ds-accent)',
    /** 分组卡片底（抽到 blocks/ 的组件从这里取值，新文件里不许出现色值字面量） */
    groupBg: 'var(--ds-surface-subtle)',
    /** 强调块（提示条 / 状态条）底 */
    softBg: 'var(--ds-accent-subtle)',
  };
}

/* 比例 / 分辨率预设来自 coverCanvasOptions（唯一真源，含 2:3 与 1400×2100 口径） */

const QUALITY_OPTIONS: { label: string; value: CoverQuality }[] = [
  { label: '标准', value: 'standard' },
  { label: '高清', value: 'high' },
];

/* ===== 选封面弹窗：榜单分类（男频/女频） ===== */
// 分类列表与后端 crawler_simple.CATEGORY_MAP 保持一致（分类号由后端映射）
const MALE_CATEGORIES = [
  '玄幻脑洞', '传统玄幻', '东方仙侠', '西方奇幻', '都市高武', '都市修真',
  '都市日常', '都市脑洞', '都市种田', '科幻末世', '悬疑灵异', '悬疑脑洞',
  '历史古代', '历史脑洞', '战神赘婿', '抗战谍战', '游戏体育', '动漫衍生', '男频衍生',
];
const FEMALE_CATEGORIES = [
  '玄幻言情', '古风世情', '古代言情', '古言脑洞', '现言脑洞', '现代言情',
  '青春甜宠', '宫斗宅斗', '豪门总裁', '职场婚恋', '星际科幻', '科幻末世',
  '悬疑脑洞', '女频悬疑', '女频衍生', '游戏体育', '年代', '快穿', '种田', '民国言情',
];
// 后端架构中的分类名大而全，但实际有数据的为主流分类，保证选择器不过度膨胀

const PICKER_TABS: Record<string, { label: string; gender: string; rankType: string; categories: string[] }> = {
  male_reading: { label: '男频阅读榜', gender: 'male', rankType: '阅读榜', categories: MALE_CATEGORIES },
  male_new: { label: '男频新书榜', gender: 'male', rankType: '新书榜', categories: MALE_CATEGORIES },
  female_reading: { label: '女频阅读榜', gender: 'female', rankType: '阅读榜', categories: FEMALE_CATEGORIES },
  female_new: { label: '女频新书榜', gender: 'female', rankType: '新书榜', categories: FEMALE_CATEGORIES },
};

/* ===== 生成记录持久化（后端数据库） ===== */
interface CoverRecord {
  id: string;
  novelId?: string;
  engine: 'text2img' | 'img2img';
  imageUrl: string;
  prompt: string;
  negativePrompt?: string;
  modelId?: string;
  quality?: CoverQuality;
  ratio: CoverRatio;
  seed?: number | null;
  stylePreset?: string;
  conceptId?: string;
  conceptType?: string;
  conceptTitle?: string;
  creationMode?: string;
  titleText?: string;
  authorText?: string;
  labelText?: string;
  subtitleText?: string;
  sealText?: string;
  textBaked?: boolean;
  titlePosition?: 'top' | 'center' | 'bottom';
  verticalLayout?: boolean;
  titleColor?: string;
  labelBgColor?: string;
  labelFgColor?: string;
  authorColor?: string;
  targetPlatforms?: CoverPlatformId[];
  fontId?: string;
  layoutOverride?: string;
  texturePreset?: string;
  modelName?: string;
  createdAt: number;
}

import {
  listCoverRecords as apiListRecords,
  saveCoverRecord as apiSaveRecord,
  deleteCoverRecord as apiDeleteRecord,
  clearCoverRecords as apiClearRecords,
} from '@/api/cover';

/* ===== 封面收藏 / 浏览记录持久化 ===== */
interface CoverRefItem {
  id: string;       // 书籍 bookId 或上传唯一 id
  imageUrl: string; // 原始封面 URL 或 dataURL
  name: string;
  author: string;
  source: 'ranking' | 'upload';
  createdAt: number;
}
const FAVORITES_KEY = 'cover-studio-favorites';
function loadRefItems(key: string): CoverRefItem[] {
  try {
    const raw = localStorage.getItem(key);
    const arr = raw ? (JSON.parse(raw) as CoverRefItem[]) : [];
    return Array.isArray(arr) ? arr : [];
  } catch { return []; }
}
function saveRefItems(key: string, items: CoverRefItem[]): void {
  try { localStorage.setItem(key, JSON.stringify(items)); } catch { /* ignore */ }
}

/* ===== 排行榜浏览位置记忆（按榜单分类，每个榜单上百本书） ===== */
const PICKER_SCROLL_KEY = 'cover-picker-scroll';
function loadPickerScroll(): Record<string, number> {
  try {
    const raw = localStorage.getItem(PICKER_SCROLL_KEY);
    const obj = raw ? JSON.parse(raw) : {};
    return obj && typeof obj === 'object' ? obj : {};
  } catch { return {}; }
}
function savePickerScroll(map: Record<string, number>): void {
  try { localStorage.setItem(PICKER_SCROLL_KEY, JSON.stringify(map)); } catch { /* ignore */ }
}

/** 后端种子/质量回执：只有真发到上游才回显。被忽略时记录里必须留空并提示，
 * 绝不能拿请求值冒充已生效（否则复现/锁种子全是假的）。 */
export function coverReceipt(data: any): { seed: number | null; quality?: CoverQuality; ignored: string[] } {
  const ignored: string[] = [];
  if (data?.seed_ignored) ignored.push('复现编号未被当前模型通道接受，本次未生效');
  if (data?.quality_ignored) ignored.push('清晰度未被当前模型通道接受，本次未生效');
  return {
    seed: typeof data?.seed === 'number' ? data.seed : null,
    quality: data?.quality_used === 'standard' || data?.quality_used === 'high' ? data.quality_used : undefined,
    ignored,
  };
}

/**
 * embedded = 内嵌在「作品设置」页里，novelId 由该页直接给定。
 * 独立页时本组件自带 calc(100vh - 108px) 的全屏高度与作品下拉；
 * 内嵌时高度交回父容器（父页面自己有滚动区），作品下拉也不再出现——
 * 用户在作品设置页里已经选定了一本书，再让他选一次是多余的、也容易选错。
 */

/** 右栏分步折叠：按生成流程分组，默认只展开当前步（手风琴，一次一步）。 */
function CoverStepSection({ step, title, summary, open, onToggle, children }: {
  step: number;
  title: string;
  summary?: string;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <div
      data-testid={`cover-step-${step}`}
      data-open={open ? 'true' : 'false'}
      style={{
        border: '1px solid var(--ds-border)',
        borderRadius: 10,
        marginBottom: 10,
        overflow: 'hidden',
        background: 'var(--ds-surface)',
      }}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        style={{
          width: '100%', display: 'flex', alignItems: 'center', gap: 8,
          padding: '9px 12px', background: 'transparent', border: 'none',
          cursor: 'pointer', textAlign: 'left', font: 'inherit',
        }}
      >
        <span style={{
          width: 20, height: 20, borderRadius: '50%', flexShrink: 0,
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
          fontSize: 11, fontWeight: 700,
          background: open ? 'var(--ds-accent)' : 'var(--ds-surface-secondary)',
          color: open ? 'var(--ds-text-on-accent)' : 'var(--ds-text-secondary)',
        }}>{step}</span>
        <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)' }}>{title}</span>
        {!open && summary && (
          <span style={{
            marginLeft: 'auto', fontSize: 11, color: 'var(--ds-text-tertiary)',
            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '55%',
          }}>{summary}</span>
        )}
        <span style={{ marginLeft: open || !summary ? 'auto' : 0, color: 'var(--ds-text-tertiary)', fontSize: 10 }}>
          {open ? <UpOutlined /> : <DownOutlined />}
        </span>
      </button>
      {/* 折叠只藏不卸：参数状态/滚动位置不丢，展开即回原样 */}
      <div style={{ padding: '2px 10px 4px', display: open ? 'block' : 'none' }}>{children}</div>
    </div>
  );
}

export default function CoverStudio({ embedded = false, novelId, initialMode }: {
  embedded?: boolean;
  novelId?: string;
  /**
   * 初始创作模式：宿主页按入口显式指定时优先（测试与将来的深链入口要用）。
   * 不传则读存储，再兜底「写描述」——见 coverApproach.resolveInitialMode。
   */
  initialMode?: CreationMode;
}) {
  const appContext = App.useApp();
  // 无 <App> 祖先时 useApp 的 message/modal 可能不完整（测试/内嵌场景），回退静态 API
  const message = typeof appContext.message?.success === 'function' ? appContext.message : antdMessage;
  const modal = typeof appContext.modal?.confirm === 'function' ? appContext.modal : Modal;
  const { theme, models } = useSettingsStore();
  const isDark = theme === 'dark';
  const s = getStyles(isDark);
  const applyPresetTypography = (preset?: CoverStylePreset) => {
    if (!preset) return;
    const typo = preset.typography;
    if (typo) {
      if (typo.title_position) setTitlePosition(typo.title_position);
      if (typo.title_color) setTitleColor(typo.title_color);
      if (typeof typo.stroke === 'boolean') setTitleStroke(typo.stroke);
      if (typeof typo.stroke_width === 'number' && typo.stroke_width > 0) {
        setStrokeWidth(Math.max(1, Math.min(8, typo.stroke_width)));
      }
      if (typeof typo.glow_blur === 'number') setTitleGlow(typo.glow_blur > 0);
      if (typo.decoration) setTitleScrim(typo.decoration === 'bottom_scrim');
    }
    const pid = preset.platform_id;
    // 批3-10：目标平台（步5）是真源，选风格预设只决定风格/排版，
    // 不再静默覆盖用户多选的目标平台；配色平台仅在未选目标平台时跟随预设。
    if (pid === 'fanqie' || pid === 'qimao' || pid === 'qidian' || pid === 'feilu' || pid === 'jinjiang') {
      setTargetPlatforms((prev) => {
        if (prev.length === 0) setTextPlatform(pid);
        return prev;
      });
    }
  };

  const handleTrainStyle = async () => {
    if (refImages.length === 0) {
      message.warning('先切到「用参考图」，用「排行榜」选择 1~6 张封面作提取参考');
      return;
    }
    setTrainLoading(true);
    try {
      const name = trainName.trim() || `提取风格 ${new Date().toLocaleDateString('zh-CN')}`;
      const preset = await trainCoverStylePreset({ name, reference_images: refImages.slice(0, 6) });
      setStylePresets((prev) => [...prev.filter((p) => p.id !== preset.id), preset]);
      setStylePreset(preset.id);
      applyPresetTypography(preset);
      setTrainOpen(false);
      setTrainName('');
      message.success('提取完成：风格 + 构图 + 文字排版已写入预设（像素统计提取，非模型训练）');
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || '提取风格失败');
    } finally {
      setTrainLoading(false);
    }
  };

  const location = useLocation();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const queryNovelId = searchParams.get('novelId') || undefined;

  /* ===== 作品列表（与书架共享同一数据源，保持同步） ===== */
  const { novels: shelfNovels, loadNovels } = useNovelStore();
  const [selectedNovel, setSelectedNovel] = useState<string | undefined>(novelId || queryNovelId);
  // 内嵌时作品由父页面给定；独立页时支持 ?novelId=xxx 传参或缺省第一部作品
  useEffect(() => {
    const effective = novelId || queryNovelId;
    if (effective) {
      setSelectedNovel(effective);
    } else if (!selectedNovel && shelfNovels.length > 0) {
      setSelectedNovel(shelfNovels[0].id);
    }
  }, [novelId, queryNovelId, shelfNovels]);

  /* ===== 模型选择（云端生图模型 + 本地运行的 sd-server） ===== */
  const [sdStatus, setSdStatus] = useState<SDEngineStatus | null>(null);
  const [showSafeZone, setShowSafeZone] = useState(false);
  const [safeZoneIdx, setSafeZoneIdx] = useState(0);

  useEffect(() => {
    let cancelled = false;
    sdEngineApi
      .status()
      .then((st) => {
        if (!cancelled) setSdStatus(st);
      })
      .catch((err) => console.warn('[CoverStudio] 查询本地生图引擎状态失败', err));
    return () => {
      cancelled = true;
    };
  }, []);

  const imageModels = useMemo(() => {
    const cloud = models.filter((m) => (m.capabilities || []).includes('image'));
    if (sdStatus?.running) {
      const localLabel = '本地生图（已就绪）';
      return [
        ...cloud,
        {
          id: 'sd-server-local',
          name: localLabel,
          model: sdStatus.activeModelName || 'sd-server',
          provider: 'sd_server',
          capabilities: ['image'],
          isDefault: false,
          maxTokens: 0,
          temperature: 0,
        } as unknown as (typeof cloud)[number],
      ];
    }
    return cloud;
  }, [models, sdStatus]);
  const [selectedModel, setSelectedModel] = useState<string | undefined>(undefined);

  /* 质量环 P0-4：无生图模型时明示缺什么 + 一键补齐（下载引擎/模型/启动），
     补齐动作走既有 sd-engine 接口，进度与失败都明示，不静默消失。 */
  const [sdFixing, setSdFixing] = useState(false);
  const [sdFixMsg, setSdFixMsg] = useState('');
  const cloudImageCount = models.filter((m) => (m.capabilities || []).includes('image')).length;
  const coverMissing = describeCoverModelMissing(sdStatus, cloudImageCount);
  const handleCoverModelFix = useCallback(async () => {
    if (coverMissing.action === 'none') {
      navigate('/settings/local-engine');
      return;
    }
    setSdFixing(true);
    setSdFixMsg('');
    try {
      if (coverMissing.action === 'download-binary') {
        const r = await sdEngineApi.downloadBinary(sdStatus?.recommendedBinaryVariant || 'auto');
        setSdFixMsg(r.success
          ? '本地生图引擎已开始下载，下载进度在「本地推理引擎」设置页；下完再回来点一键下载模型。'
          : `引擎下载未启动：${r.message || '后端未返回原因'}`);
      } else if (coverMissing.action === 'download-model') {
        const r = await sdEngineApi.downloadModel(coverMissing.recommendedModelId);
        setSdFixMsg(r.success
          ? `推荐模型${coverMissing.recommendedModelName ? `（${coverMissing.recommendedModelName}）` : ''}已开始下载，进度在「本地推理引擎」设置页；下完点一键启动即可生图。`
          : `模型下载未启动：${r.message || '后端未返回原因'}`);
      } else if (coverMissing.action === 'start-engine') {
        const modelPath = sdStatus?.scannedModels?.[0]?.path || '';
        if (!modelPath) {
          setSdFixMsg('没找到可启动的本地模型文件，请去「本地推理引擎」设置页选择模型。');
          return;
        }
        const r = await sdEngineApi.start({ modelPath, lowVram: sdStatus?.lowVramRecommended });
        setSdStatus(r.status);
        setSdFixMsg(r.success ? '本地生图已启动，可以生成封面了。' : `本地生图启动失败：${r.message || '后端未返回原因'}`);
      }
      const st = await sdEngineApi.status().catch(() => null);
      if (st) setSdStatus(st);
    } catch (e: any) {
      setSdFixMsg(`一键补齐失败：${e?.response?.data?.detail || e?.message || String(e)}。可去「本地推理引擎」设置页手动处理。`);
    } finally {
      setSdFixing(false);
    }
  }, [coverMissing, navigate, sdStatus]);

  /* ===== 风格分析/Director模型选择 =====
   * T-255：参考图分析要模型「看得见图」，所以分析模型只从声明了 vision 的模型里选；
   * 本机一个都没有时，界面上不下拉、不假装能分析（见 COVER_ANALYZE_NO_VISION_REASON）。
   */
  const visionModels = pickVisionModels(models);
  const canAnalyzeImage = hasVisionModel(models);
  const [analysisModel, setAnalysisModel] = useState<string | undefined>(undefined);

  /* ===== 生图引擎与参数（V1 兼容） ===== */
  const engine = 'text2img';
  const [prompt, setPrompt] = useState('');
  const [negativePrompt, setNegativePrompt] = useState('');
  /* ===== 「提示词」块（T-267）=====
   * 用户要能自己写/粘贴提示词：留空 ⇒ 请求体不带 prompt（后端按风格+作品信息生成）；
   * 写了 ⇒ 原样带上，生成后靠 prompt_used 让用户核对「到底用没用我写的」。
   */
  /** 提示词来自扫榜预填：只在真有带入内容时标记，用户分得清哪些字是自己写的 */
  const [promptFromRanking, setPromptFromRanking] = useState(false);
  /** 整块折叠：默认展开；折叠状态只记在本次会话（模块变量），刷新回默认 */
  const [promptOpen, setPromptOpen] = useState(() => coverPromptPanelUi.open);
  /** 负向提示词折叠在同块内，默认收起 */
  const [negativeOpen, setNegativeOpen] = useState(false);
  /** 后端回的 prompt_used（没这个字段就整块不渲染，不留空壳） */
  const [promptUsed, setPromptUsed] = useState('');
  /** 后端回的中文对照（T-280：同一批参数确定性拼出，不调 LLM）；没给就不编 */
  const [promptUsedZh, setPromptUsedZh] = useState('');
  const [promptUsedOpen, setPromptUsedOpen] = useState(false);
  /** 刚复制的是哪一行（'en' | 'zh'），用于就地回「已复制」 */
  const [copiedPrompt, setCopiedPrompt] = useState<'' | 'en' | 'zh'>('');
  const [quality, setQuality] = useState<CoverQuality>('high');
  // 风格可控 + 种子复现
  const [stylePresets, setStylePresets] = useState<CoverStylePreset[]>([]);
  const [stylePresetsError, setStylePresetsError] = useState('');
  const [stylePresetsReload, setStylePresetsReload] = useState(0);
  const [trainOpen, setTrainOpen] = useState(false);
  const [trainName, setTrainName] = useState('');
  const [trainLoading, setTrainLoading] = useState(false);
  const [stylePreset, setStylePreset] = useState('fanqie_01');
  const activeStylePreset = useMemo(
    () => stylePresets.find((p) => p.id === stylePreset) || null,
    [stylePresets, stylePreset],
  );
  const isZeroAiPreset = activeStylePreset?.platform_spec?.allow_ai === false;
  // 融合 cover_studio.html 实时排字控制：底图压暗/柔焦/8 种排版布局
  const [presetTuneOpen, setPresetTuneOpen] = useState(false);
  const [bgScrimPct, setBgScrimPct] = useState(0);
  const [bgBlurPx, setBgBlurPx] = useState(0);
  const [presetLayoutOverride, setPresetLayoutOverride] = useState<string>('');
  const [styleStrength, setStyleStrength] = useState(0.8);
  const [seed, setSeed] = useState<number | undefined>(undefined);
  const [lockSeed, setLockSeed] = useState(false);
  const [ratio, setRatio] = useState<CoverRatio>('3:4');
  const [resolution, setResolution] = useState<string>('1080 × 1440');
  /* T-278：目标平台多选。选了它，画布/比例/分辨率全部跟随画布，不再让用户手调出矛盾值 */
  const [targetPlatforms, setTargetPlatforms] = useState<CoverPlatformId[]>([]);
  /** 上次下载的体积结算（真实字节，压过档才写 quality） */
  const [exportOutcome, setExportOutcome] = useState<{ bytes: number; quality: number | null; stillOver: boolean } | null>(null);
  const [refImages, setRefImages] = useState<string[]>([]); // 图生图参考图列表（dataURL 或远程 URL）
  const [pickerTarget, setPickerTarget] = useState<0 | 1>(0);
  const [refWeight, setRefWeight] = useState(0.8); // 参考图权重：人物/背景/场景约束强度
  const [textBaked, setTextBaked] = useState(false); // 后端已把书名/作者烧进图，下载时不再重复叠加

  /* ===== 封面文字叠加 ===== */
  const [titleText, setTitleText] = useState('');
  const [authorText, setAuthorText] = useState('');
  const [titlePosition, setTitlePosition] = useState<'top' | 'center' | 'bottom'>('top');
  /* T-313：文字配色拆成三层各自取色（书名 / 标签 / 作者名），标题色沿用原 state 不另开 */
  const [titleColor, setTitleColor] = useState(DEFAULT_COVER_TEXT_STYLE.mainTitleColor);
  const [labelBgColor, setLabelBgColor] = useState(DEFAULT_COVER_TEXT_STYLE.labelBgColor);
  const [labelFgColor, setLabelFgColor] = useState(DEFAULT_COVER_TEXT_STYLE.labelFgColor);
  const [authorColor, setAuthorColor] = useState(DEFAULT_COVER_TEXT_STYLE.authorColor);
  const [labelText, setLabelText] = useState('');
  /** 分层标题小字行 + 印章小字（批4-15） */
  const [subtitleText, setSubtitleText] = useState('');
  const [sealText, setSealText] = useState('');
  /** 叠字字体（批4-15：系统已装检测 + 免费字体清单，预览/烘焙共用） */
  const [fontId, setFontId] = useState('system');
  const [fontInstalled, setFontInstalled] = useState<Record<string, boolean>>({});
  const [verticalLayout, setVerticalLayout] = useState(false);
  const [texturePreset, setTexturePreset] = useState<'none' | 'paper' | 'grain' | 'bokeh'>('none');
  const [textPlatform, setTextPlatform] = useState<CoverTextPlatformId>(() => {
    try {
      return (localStorage.getItem('cover_text_platform') as CoverTextPlatformId) || DEFAULT_COVER_PLATFORM;
    } catch {
      return DEFAULT_COVER_PLATFORM;
    }
  });
  const [textGenre, setTextGenre] = useState(() => {
    try {
      return localStorage.getItem('cover_text_genre') || DEFAULT_COVER_TEXT_STYLE.genre;
    } catch {
      return DEFAULT_COVER_TEXT_STYLE.genre;
    }
  });
  /* T-424：题材按平台+频道选，存的是平台分类名；配色样式 genre 由它派生 */
  const [textCategory, setTextCategory] = useState(() => {
    try {
      return localStorage.getItem('cover_text_category') || DEFAULT_COVER_TEXT_STYLE.category;
    } catch {
      return DEFAULT_COVER_TEXT_STYLE.category;
    }
  });
  const [backgroundLuminance, setBackgroundLuminance] = useState(DEFAULT_BACKGROUND_LUMINANCE);
  const [titleStroke, setTitleStroke] = useState(true);
  const [strokeWidth, setStrokeWidth] = useState(DEFAULT_STROKE_WIDTH);
  const [titleGlow, setTitleGlow] = useState(false);
  const [titleScrim, setTitleScrim] = useState(false);
  const [scrimOpacity, setScrimOpacity] = useState(DEFAULT_SCRIM_OPACITY);
  const [showTitle, setShowTitle] = useState(true);
  /** 书名字号（画布像素）；null = 跟随画布自动（画布宽的 7%，与下载叠加层同一常量） */
  const [titleFontPx, setTitleFontPx] = useState<number | null>(null);

  /* ===== T-278：目标平台 → 画布 → 比例/分辨率 派生（单向，不写回状态）===== */
  const canvasChoice = useMemo(
    () => (targetPlatforms.length > 0 ? pickCanvasSize(targetPlatforms) : null),
    [targetPlatforms],
  );
  const generationSize = useMemo(
    () => resolveGenerationSize(targetPlatforms, ratio, resolution),
    [targetPlatforms, ratio, resolution],
  );
  /** 记录/界面用的比例标签：跟随画布时就按画布算，避免记录里写一个和画布矛盾的比例 */
  const effectiveRatio = useMemo<CoverRatio>(
    () => (canvasChoice ? ratioFromSize(canvasChoice.width, canvasChoice.height) : ratio),
    [canvasChoice, ratio],
  );
  const exportPlans = useMemo(
    () => (canvasChoice ? planExports(canvasChoice, targetPlatforms) : []),
    [canvasChoice, targetPlatforms],
  );
  const titleReadability = useMemo(
    () => readTitleReadability({ titleText, canvasWidth: generationSize.width, titleFontPx }),
    [titleText, generationSize.width, titleFontPx],
  );

  /* ===== T-230：右侧「封面参数」面板宽度可拖拽（手感对齐 T-229 对话列表） ===== */
  const {
    width: effectiveParamWidth,
    viewportWidth,
    commit: commitParamWidth,
    reset: resetParamWidth,
  } = useCoverParamPanelWidth();

  // 标记是否刚由扫榜预填了书名/作者，防止异步加载书架作品时将扫榜带入的书名覆盖成第一部书架作品
  const prefilledTitleFromRankingRef = useRef(false);

  // 从扫榜/书籍详情带来的封面词与参考封面预填（一次性消费，避免下次进入串词）
  useEffect(() => {
    try {
      const raw = sessionStorage.getItem('cover-prompt-prefill');
      if (!raw) return;
      const data = JSON.parse(raw) as {
        prompt?: string;
        negative_prompt?: string;
        title?: string;
        author?: string;
        cover_url?: string;
        use_reference?: boolean;
      };
      if (data.prompt) {
        setPrompt(data.prompt);
        // 同时将扫榜封面词同步为可直接在「用参考图」模式使用的概念方案
        const prefillConcept: CoverConcept = {
          concept_id: 'ranking_prefill_concept',
          concept_type: 'character',
          title: data.title ? `${cleanNovelTitle(data.title).slice(0, 8)}·扫榜封面词` : '扫榜封面提示词',
          visual_story: data.prompt,
          subject: '',
          character: '',
          environment: '',
          action: '',
          composition: '',
          camera: '',
          focal_point: '',
          color_palette: [],
          lighting: '',
          mood: '',
          negative_constraints: data.negative_prompt || 'no text, no watermark',
          key_elements: [],
          rationale: '来自扫榜书籍详情生成的 AI 封面提示词',
        };
        setConcepts([prefillConcept]);
        setSelectedConcept(prefillConcept);
        if (data.use_reference && data.cover_url) {
          setRefImages([data.cover_url, data.cover_url]);
          referenceModeMemory.current = 'style_and_comp';
          setCreationMode('style_and_comp');
        } else {
          // 带着描述进来却停在参考图形态 = 描述被隐藏，等于悄悄丢数据（T-274）
          setCreationMode((prev) => {
            if (isReferenceMode(prev)) referenceModeMemory.current = prev;
            return 'full_creation';
          });
        }
      } else if (data.use_reference && data.cover_url) {
        setRefImages([data.cover_url, data.cover_url]);
        referenceModeMemory.current = 'style_and_comp';
        setCreationMode('style_and_comp');
      }
      if (data.negative_prompt) {
        setNegativePrompt(data.negative_prompt);
        // 负向词带进来了就得让人看得见：默认收起等于悄悄生效
        setNegativeOpen(true);
      }
      if (data.prompt || data.negative_prompt) setPromptFromRanking(true);
      // 自动带出的是书名，不是整串作品名（署名尾巴在这里清掉；用户手改过就不再覆盖）
      if (data.title) {
        prefilledTitleFromRankingRef.current = true;
        setTitleText(cleanNovelTitle(data.title));
      }
      if (data.author) {
        setAuthorText(data.author);
      }
      sessionStorage.removeItem('cover-prompt-prefill');
    } catch (err) {
      console.warn('[CoverStudio] 封面词预填失败', err);
    }
  }, [location.key]);

  /** 只清提示词（正向 + 负向）：风格/尺寸/书名等用户自己调过的参数一概不动 */
  const clearPrefilledPrompt = useCallback(() => {
    setPrompt(''); setNegativePrompt(''); setPromptFromRanking(false);
  }, []);

  /** 折叠/展开提示词块：顺手写给模块变量，同一次会话里切走再回来还记得 */
  const togglePromptOpen = useCallback(() => {
    setPromptOpen((prev) => {
      coverPromptPanelUi.open = !prev;
      return !prev;
    });
  }, []);

  // 切换作品时，自动预填书名和作者名（若刚从扫榜带入了指定书名，首次自动挂载书架首作时不覆盖）
  const prevNovelIdRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (selectedNovel && selectedNovel !== prevNovelIdRef.current) {
      const isInitialAutoSelect = prevNovelIdRef.current === undefined;
      prevNovelIdRef.current = selectedNovel;
      if (isInitialAutoSelect && prefilledTitleFromRankingRef.current) {
        return;
      }
      const target = shelfNovels.find((n) => String(n.id) === String(selectedNovel));
      if (target) {
        // 书架里的作品名常带「《书名》 作者：某人」整串，书名框只填书名（T-266）
        setTitleText(cleanNovelTitle(target.title || ''));
        if (target.author) setAuthorText(target.author);
      }
    }
  }, [selectedNovel, shelfNovels]);

  /* ===== 生成状态 ===== */
  const [generating, setGenerating] = useState(false);
  const [batchProgress, setBatchProgress] = useState<{ current: number; total: number } | null>(null);
  const [titleZoneCheck, setTitleZoneCheck] = useState<CoverTitleZoneCheck | null>(null);
  const [genElapsedSec, setGenElapsedSec] = useState(0);
  useEffect(() => {
    if (!generating) {
      setGenElapsedSec(0);
      return undefined;
    }
    const startMs = Date.now();
    const timer = window.setInterval(() => {
      setGenElapsedSec(Math.floor((Date.now() - startMs) / 1000));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [generating]);
  const [aiWritingPrompt, setAiWritingPrompt] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  /* 右栏分步：默认只展开当前步——没配生图模型先停在第 1 步，配好了直接进第 2 步写描述；
     初始就是「用参考图」形态时直接展开第 2 步（与切形态展开步2 同口径，不把参考槽藏起来） */
  const initialApproachRef = useRef(deriveApproach(resolveInitialMode(initialMode)));
  const [openCoverStep, setOpenCoverStep] = useState<string>(() =>
    initialApproachRef.current === 'reference' || imageModels.length > 0 ? 'describe' : 'model');
  const coverStepTouchedRef = useRef(false);
  const toggleCoverStep = (key: string) => {
    coverStepTouchedRef.current = true;
    setOpenCoverStep((prev) => (prev === key ? '' : key));
  };
  /* 批3-12：初始展开步等模型异步加载完再定（用户手动切过就不再干预） */
  useEffect(() => {
    if (coverStepTouchedRef.current) return;
    if (models.length > 0 || sdStatus) {
      setOpenCoverStep(
        initialApproachRef.current === 'reference' || imageModels.length > 0 ? 'describe' : 'model',
      );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [models.length, sdStatus?.running]);
  const baseCoverInputRef = useRef<HTMLInputElement | null>(null);
  /* T-451：上一次生成失败「卡在哪一步 + 下一步做什么」。
     为什么要留一个常驻状态：toast 会自己消失，用户回头看不到「下一步做什么」就等于没提示。 */
  const [genFailure, setGenFailure] = useState<{ step: string; next: string } | null>(null);
  const [currentImage, setCurrentImage] = useState<string>('');
  /** 预览图实际显示尺寸（批2-6：DOM 叠字按显示宽等比，与烘焙同布局） */
  const [previewSize, setPreviewSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });
  const previewImgRef = useRef<HTMLImageElement | null>(null);
  /** 小图压测成品图（批2-7：离屏烘焙后缩到 thumb，不再 DOM 近似） */
  const [thumbImage, setThumbImage] = useState('');
  const [records, setRecords] = useState<CoverRecord[]>([]);
  /* P1-5 左栏折叠：null 表示还没手动切过——空记录默认收成窄条，有记录展开；
     手动点过展开/收起后就听用户的，不再被记录增减带着跑。 */
  const [recordsCollapsedChoice, setRecordsCollapsedChoice] = useState<boolean | null>(null);
  const recordsCollapsed = recordsCollapsedChoice ?? records.length === 0;
  const [previewRecord, setPreviewRecord] = useState<CoverRecord | null>(null);
  const [hoveredRecId, setHoveredRecId] = useState<string | null>(null);
  const [isCover, setIsCover] = useState(false);
  const [savingCover, setSavingCover] = useState(false);

  // 全局右键菜单可将图片作为待确认封面带入工作室；此处只预览，不自动改写作品。
  useEffect(() => {
    const state = location.state as { initialCoverImageUrl?: unknown } | null;
    const imageUrl = typeof state?.initialCoverImageUrl === 'string'
      ? state.initialCoverImageUrl.trim()
      : '';
    if (!imageUrl) return;
    setCurrentImage(imageUrl);
    setPreviewRecord(null);
    setIsCover(false);
  }, [location.key, location.state]);

  /* ===== T-313：三层文字配色（书名 / 标签 / 作者名）+ 推荐 + 背景亮度采样 ===== */
  /** 三层合成一份只读视图给面板与判定用；写回仍然各走各的 state */
  const coverTextStyle = useMemo<CoverTextStyleState>(
    () => ({
      platform: textPlatform,
      category: textCategory,
      genre: textGenre,
      mainTitleColor: titleColor,
      labelBgColor,
      labelFgColor,
      authorColor,
      stroke: titleStroke,
      strokeWidth,
      glow: titleGlow,
      scrim: titleScrim,
      scrimOpacity,
      backgroundLuminance,
    }),
    [textPlatform, textCategory, textGenre, titleColor, labelBgColor, labelFgColor, authorColor, titleStroke, strokeWidth, titleGlow, titleScrim, scrimOpacity, backgroundLuminance],
  );

  /** 改哪层写哪层：动书名色不许顺手改掉作者名 */
  const patchCoverTextStyle = useCallback((patch: Partial<CoverTextStyleState>) => {
    if (patch.platform !== undefined) {
      setTextPlatform(patch.platform);
      try { localStorage.setItem('cover_text_platform', patch.platform); } catch (e) { console.warn('缓存平台失败:', e); }
    }
    if (patch.category !== undefined) {
      setTextCategory(patch.category);
      try { localStorage.setItem('cover_text_category', patch.category); } catch (e) { console.warn('缓存分类失败:', e); }
    }
    if (patch.genre !== undefined) {
      setTextGenre(patch.genre);
      try { localStorage.setItem('cover_text_genre', patch.genre); } catch (e) { console.warn('缓存题材失败:', e); }
    }
    if (patch.mainTitleColor !== undefined) setTitleColor(patch.mainTitleColor);
    if (patch.labelBgColor !== undefined) setLabelBgColor(patch.labelBgColor);
    if (patch.labelFgColor !== undefined) setLabelFgColor(patch.labelFgColor);
    if (patch.authorColor !== undefined) setAuthorColor(patch.authorColor);
    if (patch.stroke !== undefined) setTitleStroke(patch.stroke);
    if (patch.strokeWidth !== undefined) setStrokeWidth(patch.strokeWidth);
    if (patch.glow !== undefined) setTitleGlow(patch.glow);
    if (patch.scrim !== undefined) setTitleScrim(patch.scrim);
    if (patch.scrimOpacity !== undefined) setScrimOpacity(patch.scrimOpacity);
    if (patch.backgroundLuminance !== undefined) setBackgroundLuminance(patch.backgroundLuminance);
  }, []);

  // 背景亮度取画布/参考图采样；取不到（还没图、跨域读不出）就按深底 0.08 估
  useEffect(() => {
    const source = currentImage || refImages[0] || '';
    if (!source) {
      setBackgroundLuminance(DEFAULT_BACKGROUND_LUMINANCE);
      return;
    }
    let cancelled = false;
    sampleImageBackgroundLuminance(source)
      .then((value) => { if (!cancelled) setBackgroundLuminance(value); })
      .catch(() => { if (!cancelled) setBackgroundLuminance(DEFAULT_BACKGROUND_LUMINANCE); });
    return () => { cancelled = true; };
  }, [currentImage, refImages]);

  /* 字体已装检测（批4-15）：挂载时测一遍清单，选字体时如实标注 */
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next: Record<string, boolean> = {};
      for (const opt of COVER_FONT_OPTIONS) {
        next[opt.id] = opt.id === 'system' ? true : detectInstalledFont(opt.family);
      }
      setFontInstalled(next);
    }, 0);
    return () => window.clearTimeout(timer);
  }, []);

  /* ===== V2 状态 ===== */
  /** 唯一真源：既有的 creationMode（枚举值一个不改，老记录与深链照旧可读）。
   *  形态只是它的派生视图，所以切换形态只改这一个 state（T-274）。 */
  const [creationMode, setCreationMode] = useState<CreationMode>(() => resolveInitialMode(initialMode));
  /** 参考图形态上次用过的子模式：不落盘、不进请求，只服务「清空最后一个槽后再切走切回」 */
  const referenceModeMemory = useRef<CreationMode>('style_and_comp');
  const [concepts, setConcepts] = useState<CoverConcept[]>([]);
  const [directorLoading, setDirectorLoading] = useState(false);
  const [exportingAll, setExportingAll] = useState(false);
  /* 导出不再弹框再问一遍平台（批2D）：目标平台创作时已选，点导出直接按所选导出；
     一个都没选时按全部 7 平台导出，按钮文案把套数写明。 */
  const [selectedConcept, setSelectedConcept] = useState<CoverConcept | null>(null);
  const [styleAnalysisLoading, setStyleAnalysisLoading] = useState(false);
  const [v2Style, setV2Style] = useState<StyleData | null>(null);
  /** 这次风格结果的来源：'color_stats' 时界面必须标注「未经模型看图」 */
  const [v2StyleSource, setV2StyleSource] = useState<'vision' | 'color_stats' | ''>('');
  const [v2Composition, setV2Composition] = useState<CompositionData | null>(null);
  /** 每次分析成功自增：分析结果卡据此滚进视野并高亮 2 秒（T-265） */
  const [analysisRevealToken, setAnalysisRevealToken] = useState(0);
  /** 这次分析失败了吗（失败也要有可见状态区，不许留白） */
  const [analysisFailed, setAnalysisFailed] = useState(false);
  /** 本次/上次分析已用秒数：60–70 秒的等待必须有可见进度 */
  const [analysisElapsed, setAnalysisElapsed] = useState(0);
  /** 上次尝试的来源，失败时照样如实标注 */
  const [analysisAttemptSource, setAnalysisAttemptSource] = useState<'' | 'vision' | 'color_stats'>('');
  /** 失败属于哪一类（T-425）：界面据此给一句中性说法 + 一句可执行下一步 */
  const [analysisFailure, setAnalysisFailure] = useState<CoverAnalyzeFailureKind>('unknown');
  /** 用户点了取消：结果回来也不再写进界面（不假装后端停下了） */
  const analysisCancelledRef = useRef(false);
  /** 分析请求代次（批1-2）：换图/取消/新分析都自增，旧结果回来直接丢弃 */
  const analysisGenRef = useRef(0);
  const analysisAbortRef = useRef<AbortController | null>(null);
  /** 来源文案按后端 source+实际模型名（批1-4），不写死「本地」 */
  const [v2StyleSourceLabel, setV2StyleSourceLabel] = useState('');
  /** 生成取消（批3-13） */
  const genAbortRef = useRef<AbortController | null>(null);
  const genCancelledRef = useRef(false);
  /** 最近一次生成失败类别（批量分类停/续，批3-13） */
  const lastGenFailureKindRef = useRef('');

  /* ===== 形态：真源是 creationMode，approach 只是派生视图（T-274） ===== */
  const approach: CreationApproach = deriveApproach(creationMode);
  /** 端点由形态决定：写描述 → V1 /cover/generate；用参考图 → V2 /cover/generate-v2 */
  const generateRoute: 'v1' | 'v2' = approach === 'prompt' ? 'v1' : 'v2';
  /** 描述是否已填（状态条用；留空也允许生成，后端按风格 + 作品信息补） */
  const handWrittenPrompt = prompt.trim().length > 0;
  /** 有没有可分析的参考图 */
  const hasRefImage = refImages.some(Boolean);
  /** 分析状态区的四态：进行中 > 失败 > 已得结果 > 还没分析 */
  const analysisState: CoverAnalysisState = styleAnalysisLoading
    ? 'running'
    : analysisFailed
      ? 'failed'
      : v2Style
        ? 'done'
        : 'idle';

  /** 清分析态（批1-2）：换图/删槽/选图/清空都走这里，旧图风格不许串到新图 */
  const clearAnalysisState = useCallback(() => {
    analysisGenRef.current += 1;
    analysisAbortRef.current?.abort();
    analysisAbortRef.current = null;
    analysisCancelledRef.current = true;
    setV2Style(null);
    setV2Composition(null);
    setV2StyleSource('');
    setV2StyleSourceLabel('');
    setAnalysisFailed(false);
    setAnalysisFailure('unknown');
    setAnalysisAttemptSource('');
    setStyleAnalysisLoading(false);
  }, []);

  /** 来源文案：按后端 source + 实际模型名渲染（批1-4） */
  const analysisSourceLabelOf = useCallback((source: string, actualModel?: string) => {
    if (source === 'color_stats') return '色彩统计估算（未经模型看图）';
    const picked = visionModels.find((m) => m.id === analysisModel);
    const name = (actualModel || picked?.name || picked?.model || '').trim();
    const isLocal = picked
      ? picked.provider === 'local' || picked.provider === 'ollama'
        || /localhost|127\.0\.0\.1/.test(picked.baseUrl || '')
        || (picked.name || '').includes('本地')
      : /local|ollama|qwen2\.5-vl/i.test(name);
    return name ? `${isLocal ? '本地' : '云端'}视觉模型 · ${name}` : '视觉模型看图';
  }, [visionModels, analysisModel]);

  /** 复制英文行 / 中文行（T-280）：拿到的就是界面上显示的那一串，不另算一条 */
  const copyPromptRow = useCallback(async (which: 'en' | 'zh') => {
    const text = which === 'en' ? promptUsed : promptUsedZh;
    if (!text) return;
    try {
      await navigator.clipboard?.writeText(text);
      setCopiedPrompt(which);
    } catch (err) {
      console.warn('[cover] 复制提示词失败', err);
      setCopiedPrompt('');
    }
  }, [promptUsed, promptUsedZh]);

  /* 分析计时：只在分析进行时每秒递增，停止即归零 */
  useEffect(() => {
    if (!styleAnalysisLoading) return;
    setAnalysisElapsed(0);
    const timer = setInterval(() => setAnalysisElapsed((seconds) => seconds + 1), 1000);
    return () => clearInterval(timer);
  }, [styleAnalysisLoading]);

  /* 记忆参考图子模式：落在带参考图的旧值上就更新，切走时不覆盖 */
  useEffect(() => {
    if (isReferenceMode(creationMode)) referenceModeMemory.current = creationMode;
  }, [creationMode]);

  /**
   * 切换形态：唯一入口。
   *
   * 这里**没有任何清除语句**（不 setConcepts / setV2Style / setRefImages / setPrompt）：
   * 分析参考图要花一次视觉模型调用（一次几十秒），用户来回切一次就白烧一次钱；
   * 而两形态的请求体是互斥的（coverRequestBuilders），根本不存在跨形态串数据的风险。
   * 也不许滚动、不许碰 analysisRevealToken —— 否则切换会把面板拉到底部。
   */
  const switchApproach = useCallback((next: CreationApproach) => {
    // 批3-12：切形态自动展开步2（上传槽/描述框直接可见，不藏着）
    coverStepTouchedRef.current = true;
    setOpenCoverStep('describe');
    if (next === deriveApproach(creationMode)) return;
    if (next === 'prompt') {
      if (creationMode !== 'full_creation') referenceModeMemory.current = creationMode;
      setCreationMode('full_creation');
      persistCreationMode('full_creation');
      return;
    }
    const nextMode = referenceModeMemory.current === 'full_creation'
      ? 'style_and_comp'
      : referenceModeMemory.current;
    setCreationMode(nextMode);
    persistCreationMode(nextMode);
  }, [creationMode]);

  /* ===== 加载后端封面记录（按当前作品隔离，未选作品时展示全部） ===== */
  useEffect(() => {
    apiListRecords(selectedNovel || undefined).then((dbRecords) => {
      const mapped: CoverRecord[] = dbRecords.map((r: any) => ({
        id: r.id,
        novelId: r.novel_id || '',
        engine: r.engine || 'text2img',
        imageUrl: r.image_url,
        prompt: r.prompt || '',
        negativePrompt: r.negative_prompt || '',
        modelId: r.model_id || '',
        quality: (r.quality || '') as CoverQuality,
        ratio: (r.ratio || '3:4') as CoverRatio,
        seed: typeof r.seed === 'number' ? r.seed : null,
        stylePreset: r.style_preset || '',
        conceptId: r.concept_id || '',
        conceptType: r.concept_type || '',
        conceptTitle: r.concept_title || '',
        creationMode: r.creation_mode || '',
        titleText: r.title_text || '',
        authorText: r.author_text || '',
        labelText: r.label_text || '',
        subtitleText: r.subtitle_text || '',
        sealText: r.seal_text || '',
        // 旧记录无 text_baked 字段时按来源推断（晋江零 AI 已烘字，恢复不双叠）
        textBaked: r.text_baked != null
          ? Boolean(r.text_baked)
          : r.model_id === 'procedural-zero-ai'
            || String(r.prompt || '').startsWith('[晋江零 AI 排版]'),
        titlePosition: ['top', 'center', 'bottom'].includes(r.title_position)
          ? r.title_position : undefined,
        verticalLayout: r.vertical_layout != null ? Boolean(r.vertical_layout) : undefined,
        titleColor: r.title_color || undefined,
        labelBgColor: r.label_bg_color || undefined,
        labelFgColor: r.label_fg_color || undefined,
        authorColor: r.author_color || undefined,
        targetPlatforms: String(r.target_platforms || '')
          .split(',').map((s: string) => s.trim()).filter(Boolean) as CoverPlatformId[],
        fontId: r.font_id || undefined,
        layoutOverride: r.layout_override || undefined,
        texturePreset: r.texture_preset || undefined,
        modelName: r.model_name || '',
        createdAt: r.created_at,
      }));
      setRecords(mapped);
    }).catch((err) => {
      console.warn('[CoverStudio] 加载历史生成记录失败:', err);
      message.warning('生成记录没取到，左侧记录栏暂时为空（不等于没有记录），稍后刷新重试');
    });
  }, [selectedNovel]);

  /* ===== 封面收藏 ===== */
  const [favorites, setFavorites] = useState<CoverRefItem[]>(() => loadRefItems(FAVORITES_KEY));

  /* ===== 选封面弹窗（图生图参考图） ===== */
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerTab, setPickerTab] = useState<'ranking' | 'favorites'>('ranking');
  const [pickerCategory, setPickerCategory] = useState<string>('male_reading');
  const [pickerSubCategory, setPickerSubCategory] = useState<string>('玄幻脑洞');
  const [pickerBooks, setPickerBooks] = useState<Book[]>([]);
  const [pickerLoading, setPickerLoading] = useState(false);
  const [pickerSelected, setPickerSelected] = useState<Book | null>(null);
  const [selectedFavIds, setSelectedFavIds] = useState<string[]>([]);
  const pickerScrollRef = useRef<HTMLDivElement>(null);
  const pickerScrollMap = useRef<Record<string, number>>(loadPickerScroll());

  /* ===== 加载书架作品与生图模型 ===== */
  useEffect(() => {
    loadNovels();
  }, [loadNovels]);

  useEffect(() => {
    if (imageModels.length === 0) {
      setSelectedModel(undefined);
      return;
    }
    if (!selectedModel || !imageModels.some((m) => m.id === selectedModel)) {
      // 用户指定：生图优先 agnes-image-2.5-flash；没有该模型时再走默认/首个。
      const preferred = imageModels.find(
        (m) => (m as any).modelId === 'agnes-image-2.5-flash'
          || (m.name || '').includes('agnes-image-2.5-flash'),
      );
      const def = preferred || imageModels.find((m) => m.isDefault) || imageModels[0];
      setSelectedModel(def.id);
    }
  }, [imageModels, selectedModel]);

  useEffect(() => {
    let cancelled = false;
    setStylePresetsError('');
    getCoverStylePresets()
      .then((list) => {
        if (cancelled) return;
        setStylePresets(list);
        if (list.length && !list.some((p) => p.id === stylePreset)) setStylePreset(list[0].id);
        if (!list.length) setStylePresetsError('后端返回了空清单');
      })
      .catch((err: any) => {
        if (cancelled) return;
        // 加载失败必须上屏明示，不能只打控制台让界面一直转「加载中」
        setStylePresetsError(err?.response?.data?.detail || err?.message || '未知错误');
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stylePresetsReload]);

  useEffect(() => {
    const vision = pickVisionModels(models);
    if (vision.length === 0) {
      // 没有能看图的模型就不要留一个"看起来能分析"的选中值
      setAnalysisModel(undefined);
      return;
    }
    if (!analysisModel || !vision.some((m) => m.id === analysisModel)) {
      const def = vision.find((m) => m.isDefault) || vision[0];
      setAnalysisModel(def.id);
    }
  }, [models, analysisModel]);

  /* 选择「分析模型」那一刻就拦：看不了图的模型不许被选中 */
  const handleAnalysisModelChange = useCallback((value: string) => {
    const verdict = guardAnalysisModelPick(models, value);
    if (!verdict.ok) {
      message.warning(verdict.reason);
      return;
    }
    setAnalysisModel(value);
  }, [models]);

  /* ===== 分辨率随比例联动 ===== */
  useEffect(() => {
    const presets = RESOLUTION_PRESETS[ratio];
    setResolution(presets[0].label);
  }, [ratio]);

  /* 排行榜封面（远程 URL）先经代理转 dataURL：后端直连外网图床常失败（DNS/防盗链） */
  const toAnalysisDataUrl = useCallback(async (imageUrl: string): Promise<string> => {
    if (!/^https?:\/\//.test(imageUrl)) return imageUrl;
    try {
      const resp = await fetch(`/api/v1/ranking/proxy-image?url=${encodeURIComponent(imageUrl)}`);
      if (resp.ok) {
        const blob = await resp.blob();
        const bytes = new Uint8Array(await blob.arrayBuffer());
        let binary = '';
        for (let k = 0; k < bytes.length; k++) binary += String.fromCharCode(bytes[k]);
        return `data:${blob.type || 'image/jpeg'};base64,${btoa(binary)}`;
      }
    } catch {
      // 代理失败回退原始 URL
    }
    return imageUrl;
  }, []);

  /* ===== V2: 参考图风格/构图分析（支持按槽位独立更新：0=风格参考，1=构图参考） ===== */
  const handleStyleAnalysis = useCallback(async (
    imageUrl: string,
    mode: 'vision' | 'color_stats' = 'vision',
    targetSlot?: 0 | 1,
  ) => {
    // 没有能看图的模型就别去撞上游：点了也不会成功，直接如实告诉用户
    if (mode === 'vision' && !canAnalyzeImage) {
      message.warning(COVER_ANALYZE_NO_VISION_REASON);
      return;
    }
    const gen = ++analysisGenRef.current;
    analysisCancelledRef.current = false;
    const abort = new AbortController();
    analysisAbortRef.current = abort;
    setAnalysisFailed(false);
    setAnalysisFailure('unknown');
    setAnalysisAttemptSource(mode === 'color_stats' ? 'color_stats' : 'vision');
    setStyleAnalysisLoading(true);
    try {
      const analysisUrl = await toAnalysisDataUrl(imageUrl);
      const res = await analyzeCoverStyle({
        reference_image: analysisUrl,
        // 色彩统计不看图，绑定视觉模型没有意义
        model_id: mode === 'vision' ? analysisModel : undefined,
        mode,
      }, { signal: abort.signal });
      if (analysisCancelledRef.current || gen !== analysisGenRef.current) return;
      // 以回包 source 为准；没回 source 不默认当 vision（批1-4，防 color_stats 被标成看图）
      const rawSource = res?.data?.source;
      const source = rawSource === 'color_stats' || rawSource === 'vision'
        ? rawSource
        : (mode === 'color_stats' ? 'color_stats' : '');
      setV2StyleSource(source);
      setV2StyleSourceLabel(
        source ? analysisSourceLabelOf(source, res?.data?.actual_model) : '分析来源未回传（后端未标注）',
      );
      if (res?.data?.style) {
        setAnalysisFailed(false);
        setAnalysisFailure('unknown');
        const hasDistinctSlots = Boolean(refImages[0] && refImages[1] && refImages[0] !== refImages[1]);
        if (targetSlot === 0 && hasDistinctSlots) {
          setV2Style(res.data.style);
          setV2Composition((prev) => prev || res.data.composition);
        } else if (targetSlot === 1 && hasDistinctSlots) {
          setV2Composition(res.data.composition);
          setV2Style((prev) => prev || res.data.style);
        } else {
          setV2Style(res.data.style);
          setV2Composition(res.data.composition);
        }
        setAnalysisRevealToken((token) => token + 1);
        if (source === 'color_stats') {
          message.warning(COVER_ANALYZE_COLOR_STATS_NOTICE);
        } else {
          message.success(targetSlot === 1 ? '构图参考分析完成' : '风格参考分析完成');
        }
      } else {
        setV2StyleSource('');
        setAnalysisFailed(true);
        setAnalysisFailure('reply_unusable');
      }
    } catch (err: unknown) {
      if (analysisCancelledRef.current || gen !== analysisGenRef.current) return;
      setV2StyleSource('');
      setV2StyleSourceLabel('');
      setAnalysisFailed(true);
      // 只说「哪一类失败」，说法与下一步都来自 plainCopy；
      // 上游原文/端点/状态码由后端折掉，这里也绝不把它当人话显示（T-425）。
      setAnalysisFailure(classifyAnalyzeFailure(err));
    } finally {
      setStyleAnalysisLoading(false);
    }
  }, [analysisModel, canAnalyzeImage, refImages, toAnalysisDataUrl, analysisSourceLabelOf]);

  /** 记录恢复所需的排版状态（批4-17）：落记录时一并保存 */
  const recordLayoutExtras = useCallback((baked: boolean) => ({
    subtitle_text: subtitleText,
    seal_text: sealText,
    text_baked: baked,
    title_position: titlePosition,
    vertical_layout: verticalLayout,
    title_color: titleColor,
    label_bg_color: labelBgColor,
    label_fg_color: labelFgColor,
    author_color: authorColor,
    target_platforms: targetPlatforms.join(','),
    font_id: fontId,
    layout_override: presetLayoutOverride,
    texture_preset: texturePreset,
  }), [subtitleText, sealText, titlePosition, verticalLayout, titleColor, labelBgColor, labelFgColor, authorColor, targetPlatforms, fontId, presetLayoutOverride, texturePreset]);

  const recordLayoutFields = useCallback((baked: boolean) => ({
    subtitleText,
    sealText,
    textBaked: baked,
    titlePosition,
    verticalLayout,
    titleColor,
    labelBgColor,
    labelFgColor,
    authorColor,
    targetPlatforms: [...targetPlatforms],
    fontId,
    layoutOverride: presetLayoutOverride,
    texturePreset,
  }), [subtitleText, sealText, titlePosition, verticalLayout, titleColor, labelBgColor, labelFgColor, authorColor, targetPlatforms, fontId, presetLayoutOverride, texturePreset]);

  /* ===== 用参考图形态：V2 /cover/generate-v2（请求体由 builder 拼，形态之外没有第二条判断） ===== */
  const generateWithReference = useCallback(async (overrideSeed?: number): Promise<boolean> => {
    const styleSlot = refImages[0] || '';
    const compSlot = refImages[1] || '';
    if (!styleSlot && !compSlot) {
      message.warning(COVER_NEED_REFERENCE);
      return false;
    }
    let activeConcept = selectedConcept;
    // 使用参考图后不再强制要求 AI Director 生成概念：优先用用户提示词，否则按当前作品/题材自动组装基础概念
    if (!activeConcept) {
      const targetNovel = shelfNovels.find((n) => String(n.id) === String(selectedNovel));
      const baseTitle = titleText.trim() || cleanNovelTitle(targetNovel?.title || '') || '小说封面';
      const baseStory = prompt.trim()
        || [
          `小说《${baseTitle}》封面设计`,
          textCategory ? `题材：${textCategory}` : '',
          targetNovel?.description ? targetNovel.description.slice(0, 120) : '',
        ].filter(Boolean).join('，');
      activeConcept = {
        concept_id: prompt.trim() ? 'user_prompt_concept' : 'reference_auto_concept',
        concept_type: 'character',
        title: `${baseTitle.slice(0, 8)}·参考图方案`,
        visual_story: baseStory,
        subject: baseTitle,
        character: '',
        environment: textCategory || '',
        action: '',
        composition: '',
        camera: '',
        focal_point: '',
        color_palette: [],
        lighting: '',
        mood: '',
        negative_constraints: negativePrompt.trim() || 'no text, no watermark',
        key_elements: [],
        rationale: '基于参考图风格与构图直接生成',
      };
    }
    let effectiveStyle = v2Style;
    let effectiveComp = v2Composition;
    // 若用户点的是「仅作参考」或双击选图尚未点分析，自动即时提取色彩/构图特征，确保参考图 100% 生效
    if ((styleSlot && !effectiveStyle) || (compSlot && !effectiveComp)) {
      try {
        if (styleSlot && !effectiveStyle) {
          const sUrl = await toAnalysisDataUrl(styleSlot);
          const sRes = await analyzeCoverStyle({ reference_image: sUrl, mode: 'color_stats' });
          if (sRes?.data?.style) {
            effectiveStyle = sRes.data.style;
            setV2Style(sRes.data.style);
            setV2StyleSource('color_stats');
            setV2StyleSourceLabel('色彩统计估算（未经模型看图）');
            if (!compSlot && sRes.data.composition && !effectiveComp) {
              effectiveComp = sRes.data.composition;
              setV2Composition(sRes.data.composition);
            }
          }
        }
        if (compSlot && !effectiveComp) {
          const cUrl = await toAnalysisDataUrl(compSlot);
          const cRes = await analyzeCoverStyle({ reference_image: cUrl, mode: 'color_stats' });
          if (cRes?.data?.composition) {
            effectiveComp = cRes.data.composition;
            setV2Composition(cRes.data.composition);
            if (!styleSlot && cRes.data.style && !effectiveStyle) {
              effectiveStyle = cRes.data.style;
              setV2Style(cRes.data.style);
            }
          }
        }
      } catch {
        // 即时提取失败时回退原校验提示
      }
    }
    if (styleSlot && !effectiveStyle) {
      message.warning(COVER_NEED_STYLE_ANALYSIS);
      return false;
    }
    if (compSlot && !effectiveComp) {
      message.warning(COVER_NEED_COMP_ANALYSIS);
      return false;
    }
    /* 子模式由槽位实际内容推导（单槽 / 双槽），不再让用户先选模式 */
    const referenceMode = deriveReferenceMode(styleSlot, compSlot, referenceModeMemory.current);
    referenceModeMemory.current = referenceMode;
    // 选了目标平台就按画布出图；没选则按手动比例 + 分辨率（resolveGenerationSize 统一算）
    const preset = generationSize;
    const actualSeed = typeof overrideSeed === 'number'
      ? overrideSeed
      : (lockSeed && seed != null ? seed : Math.floor(Math.random() * 2147483647));
    if (typeof overrideSeed === 'number' || !lockSeed) setSeed(actualSeed);
    setGenerating(true);
    setGenFailure(null);
    const abort = new AbortController();
    genAbortRef.current = abort;
    try {
      const res = await generateCoverV2(buildReferenceRequest({
        concept: activeConcept,
        style: effectiveStyle,
        composition: effectiveComp,
        creationMode: referenceMode,
        styleSlot,
        compSlot,
        referenceWeight: refWeight,
        width: preset.width,
        height: preset.height,
        quality,
        modelId: selectedModel,
        novelId: selectedNovel,
        negativePrompt,
        stylePreset,
        styleStrength,
        showTitle,
        titleText,
        authorText,
        labelText,
        seed: actualSeed,
        titlePosition,
        verticalTitle: verticalLayout,
        targetPlatforms,
      }), { signal: abort.signal });
      const imageUrl = res?.data?.image_url;
      if (!imageUrl) throw new Error('V2 生成结果缺少图片地址');
      const receipt = coverReceipt(res?.data);
      if (receipt.ignored.length) message.warning(receipt.ignored.join('；'));
      setCurrentImage(imageUrl);
      setTextBaked(false);
      setIsCover(false);
      setPromptUsed((res?.data?.prompt_used || '').trim());
      setPromptUsedZh((res?.data?.prompt_used_zh || '').trim());
      setPromptUsedOpen(false);
      // 后端 /generate-v2 已自动落库并返回 record_id；仅当未返回 record_id 时才回退调 POST /records，避免重复记录
      const backendRecordId = res?.data?.record_id || '';
      const saved = backendRecordId
        ? { id: backendRecordId }
        : await apiSaveRecord({
            novel_id: selectedNovel || '',
            engine: 'text2img',
            image_url: imageUrl,
            prompt: res?.data?.prompt_used || '',
            negative_prompt: res?.data?.negative_prompt_used || '',
            model_id: selectedModel || '',
            model_name: imageModels.find((m) => m.id === selectedModel)?.name || '',
            quality: receipt.quality ?? '',
            width: preset.width,
            height: preset.height,
            ratio: effectiveRatio,
            concept_id: activeConcept.concept_id,
            concept_type: activeConcept.concept_type,
            concept_title: activeConcept.title,
            creation_mode: referenceMode,
            seed: receipt.seed,
            style_preset: stylePreset || '',
            title_text: titleText,
            author_text: authorText,
            label_text: labelText,
            ...recordLayoutExtras(false),
          });
      const zoneCheck = res?.data?.title_zone_check ?? null;
      setTitleZoneCheck(zoneCheck);
      if (zoneCheck) {
        setTitleScrim(Boolean(zoneCheck.suggest_scrim));
      }
      const rec: CoverRecord = {
        id: saved?.id || String(Date.now()) + '-' + Math.random().toString(36).slice(2, 8),
        novelId: selectedNovel || '',
        engine: 'text2img',
        imageUrl,
        prompt: res?.data?.prompt_used || '',
        negativePrompt: res?.data?.negative_prompt_used || negativePrompt.trim() || '',
        modelId: selectedModel || '',
        quality: receipt.quality,
        ratio: effectiveRatio,
        seed: receipt.seed,
        stylePreset: stylePreset || '',
        conceptId: activeConcept.concept_id || '',
        conceptType: activeConcept.concept_type || '',
        conceptTitle: activeConcept.title || '',
        creationMode: referenceMode,
        titleText,
        authorText,
        labelText,
        ...recordLayoutFields(false),
        createdAt: Date.now(),
      };
      setRecords(prev => [rec, ...prev]);
      setPreviewRecord(rec);
      if (typeof overrideSeed !== 'number') {
        message.success('封面生成成功');
      }
      return true;
    } catch (err) {
      if (genCancelledRef.current || abort.signal.aborted) {
        lastGenFailureKindRef.current = 'cancelled';
        return false;
      }
      console.warn('[cover] 封面生成失败', err);
      // T-451：不许只留一句「请稍后再试」——要说清哪一步不行 + 下一步做什么
      const kind = coverFailureKindFromError(err);
      lastGenFailureKindRef.current = kind;
      setGenFailure(coverFailureCopy(kind));
      message.error(coverFailureLine(kind));
      return false;
    } finally {
      setGenerating(false);
    }
  }, [selectedConcept, prompt, shelfNovels, textCategory, v2Style, v2Composition, refImages, generationSize, effectiveRatio, quality, selectedModel, selectedNovel, negativePrompt, stylePreset, styleStrength, refWeight, titleText, authorText, labelText, showTitle, seed, lockSeed, imageModels, toAnalysisDataUrl, titlePosition, verticalLayout, targetPlatforms, recordLayoutExtras, recordLayoutFields]);

  /* ===== 写描述形态：V1 /cover/generate ===== */
  const generateWithPrompt = useCallback(async (overrideSeed?: number): Promise<boolean> => {
    // 选了目标平台就按画布出图；没选则按手动比例 + 分辨率（resolveGenerationSize 统一算）
    const preset = generationSize;
    const actualSeed = typeof overrideSeed === 'number'
      ? overrideSeed
      : (lockSeed && seed != null ? seed : Math.floor(Math.random() * 2147483647));
    if (typeof overrideSeed === 'number' || !lockSeed) setSeed(actualSeed);
    setGenerating(true);
    setGenFailure(null);
    const abort = new AbortController();
    genAbortRef.current = abort;
    try {
      const res = await generateText2Image(buildPromptRequest({
        prompt,
        negativePrompt,
        stylePreset,
        styleStrength,
        width: preset.width,
        height: preset.height,
        quality,
        modelId: selectedModel,
        novelId: selectedNovel,
        showTitle,
        titleText,
        authorText,
        seed: actualSeed,
        titlePosition,
        verticalTitle: verticalLayout,
        targetPlatforms,
      }), { signal: abort.signal });
      const imageUrl = res?.data?.image_url;
      if (!imageUrl) throw new Error('生成结果缺少图片地址');
      const receipt = coverReceipt(res?.data);
      if (receipt.ignored.length) message.warning(receipt.ignored.join('；'));
      setCurrentImage(imageUrl);
      setTextBaked(false);
      setIsCover(false);
      const usedPrompt = (res?.data?.prompt_used || '').trim();
      setPromptUsed(usedPrompt);
      setPromptUsedZh((res?.data?.prompt_used_zh || '').trim());
      setPromptUsedOpen(false);
      const saved = await apiSaveRecord({
        novel_id: selectedNovel || '',
        engine,
        image_url: imageUrl,
        prompt: usedPrompt || prompt.trim(),
        negative_prompt: negativePrompt.trim() || '',
        model_id: selectedModel || '',
        model_name: imageModels.find((m) => m.id === selectedModel)?.name || '',
        quality: receipt.quality ?? '',
        width: preset.width,
        height: preset.height,
        ratio: effectiveRatio,
        creation_mode: 'full_creation',
        seed: receipt.seed,
        style_preset: stylePreset || '',
        concept_id: selectedConcept?.concept_id || '',
        concept_type: selectedConcept?.concept_type || '',
        concept_title: selectedConcept?.title || '',
        title_text: titleText,
        author_text: authorText,
        label_text: labelText,
        ...recordLayoutExtras(false),
      });
      const zoneCheck = res?.data?.title_zone_check ?? null;
      setTitleZoneCheck(zoneCheck);
      if (zoneCheck) {
        setTitleScrim(Boolean(zoneCheck.suggest_scrim));
      }
      const rec: CoverRecord = {
        id: saved?.id || String(Date.now()) + '-' + Math.random().toString(36).slice(2, 8),
        novelId: selectedNovel || '',
        engine,
        imageUrl,
        prompt: usedPrompt || prompt.trim(),
        negativePrompt: negativePrompt.trim() || '',
        modelId: selectedModel || '',
        quality: receipt.quality,
        ratio: effectiveRatio,
        seed: receipt.seed,
        stylePreset: stylePreset || '',
        conceptId: selectedConcept?.concept_id || '',
        conceptType: selectedConcept?.concept_type || '',
        conceptTitle: selectedConcept?.title || '',
        creationMode: 'full_creation',
        titleText,
        authorText,
        labelText,
        ...recordLayoutFields(false),
        createdAt: Date.now(),
      };
      setRecords(prev => [rec, ...prev]);
      setPreviewRecord(rec);
      if (typeof overrideSeed !== 'number') {
        message.success('封面生成成功');
      }
      return true;
    } catch (err) {
      if (genCancelledRef.current || abort.signal.aborted) {
        lastGenFailureKindRef.current = 'cancelled';
        return false;
      }
      console.warn('[cover] 封面生成失败', err);
      const kind = coverFailureKindFromError(err);
      lastGenFailureKindRef.current = kind;
      setGenFailure(coverFailureCopy(kind));
      message.error(coverFailureLine(kind));
      return false;
    } finally {
      setGenerating(false);
    }
  }, [prompt, negativePrompt, engine, quality, generationSize, effectiveRatio, selectedModel, selectedNovel, stylePreset, styleStrength, selectedConcept, titleText, authorText, labelText, showTitle, seed, lockSeed, imageModels, titlePosition, verticalLayout, targetPlatforms, recordLayoutExtras, recordLayoutFields]);

  /* ===== 晋江零 AI 纯矢量程序化排版封面（完全不调用 AI 生图） ===== */
  const generateProceduralCover = useCallback(async () => {
    if (!activeStylePreset) return;
    setGenerating(true);
    setGenFailure(null);
    try {
      const novelObj = shelfNovels.find((n) => n.id === selectedNovel);
      const effectiveTitle = (titleText || cleanNovelTitle(novelObj?.title || '') || '未命名作品').trim();
      const effectiveAuthor = (authorText || novelObj?.author || '').trim();
      const canvasW = activeStylePreset.platform_spec?.canvas?.width || 1000;
      const canvasH = activeStylePreset.platform_spec?.canvas?.height || 1400;
      const imageUrl = renderProceduralCoverDataUrl(activeStylePreset, {
        title: effectiveTitle,
        author: effectiveAuthor,
        width: canvasW,
        height: canvasH,
        includeTypography: true,
        subtitle: labelText || '',
        layeredSubtitle: subtitleText || '',
        sealText: sealText || '',
        fontFamilyOverride: coverFontById(fontId).cssFamily,
      });
      if (!imageUrl) throw new Error('程序化画布渲染失败');
      setCurrentImage(imageUrl);
      setTextBaked(true);
      setIsCover(false);
      setPromptUsed('');
      setPromptUsedZh('');
      const saved = await apiSaveRecord({
        novel_id: selectedNovel || '',
        engine: 'text2img',
        image_url: imageUrl,
        prompt: `[晋江零 AI 排版] ${activeStylePreset.label} · ${effectiveTitle}`,
        negative_prompt: '',
        model_id: 'procedural-zero-ai',
        model_name: '纯矢量程序化排版（零 AI）',
        quality,
        width: canvasW,
        height: canvasH,
        ratio: '5:7',
        creation_mode: 'full_creation',
        title_text: effectiveTitle,
        author_text: effectiveAuthor,
        label_text: labelText,
        ...recordLayoutExtras(true),
      });
      const rec: CoverRecord = {
        id: saved?.id || String(Date.now()) + '-' + Math.random().toString(36).slice(2, 8),
        engine: 'text2img',
        imageUrl,
        prompt: `[晋江零 AI 排版] ${activeStylePreset.label} · ${effectiveTitle}`,
        ratio: '5:7',
        titleText: effectiveTitle,
        authorText: effectiveAuthor,
        labelText,
        ...recordLayoutFields(true),
        createdAt: Date.now(),
      };
      setRecords((prev) => [rec, ...prev]);
      setPreviewRecord(rec);
      message.success('已生成晋江零 AI 合规排版封面');
    } catch (err) {
      console.warn('[cover] 程序化封面生成失败', err);
      message.error('纯排版封面生成失败，请稍后重试');
    } finally {
      setGenerating(false);
    }
  }, [activeStylePreset, shelfNovels, selectedNovel, titleText, authorText, labelText, subtitleText, sealText, fontId, quality, message, recordLayoutExtras, recordLayoutFields]);

  /* ===== 生成：晋江零 AI 预设直出程序化画布；其余形态按写描述/用参考图分流 ===== */
  const handleGenerate = useCallback(async (overrideSeed?: number): Promise<boolean> => {
    if (typeof overrideSeed !== 'number') genCancelledRef.current = false;
    lastGenFailureKindRef.current = '';
    if (isZeroAiPreset && activeStylePreset) {
      await generateProceduralCover();
      return true;
    }
    return approach === 'prompt'
      ? generateWithPrompt(overrideSeed)
      : generateWithReference(overrideSeed);
  }, [isZeroAiPreset, activeStylePreset, generateProceduralCover, approach, generateWithPrompt, generateWithReference]);

  /** 取消生成（批3-13）：界面先停，后端不强求真停；批量随之停 */
  const cancelGenerate = useCallback(() => {
    genCancelledRef.current = true;
    genAbortRef.current?.abort();
    setGenerating(false);
    setBatchProgress(null);
    message.info('已取消生成（后端任务可能仍在跑，结果不会写回界面）');
  }, [message]);

  /* ===== 一键出 4 张候选（将每轮随机种子作为参数直接透传，避免固定种子闭包复现同一张） ===== */
  const handleGenerateBatch4 = useCallback(async () => {
    if (generating) return;
    genCancelledRef.current = false;
    const total = 4;
    let succeeded = 0;
    let stoppedEarly = false;
    const usedSeeds = new Set<number>();
    try {
      for (let i = 0; i < total; i += 1) {
        setBatchProgress({ current: i + 1, total });
        let nextSeed = Math.floor(Math.random() * 2147483646) + 1;
        while (usedSeeds.has(nextSeed)) {
          nextSeed = Math.floor(Math.random() * 2147483646) + 1;
        }
        usedSeeds.add(nextSeed);
        const ok = await handleGenerate(nextSeed);
        if (ok) succeeded += 1;
        // 批3-13：配置类失败（无模型/模型不存在/参数错）立即停，不重复失败 4 次；
        // 取消也停；偶发上游失败继续下一张。
        const kind = lastGenFailureKindRef.current;
        if (!ok && (genCancelledRef.current || kind === 'cancelled'
          || kind === 'no_image_model' || kind === 'image_model_missing'
          || kind === 'request_invalid' || kind === 'local_engine_down')) {
          stoppedEarly = true;
          break;
        }
      }
      if (genCancelledRef.current) {
        message.info(`已取消批量生成（已出 ${succeeded} 张）`);
      } else if (stoppedEarly && succeeded === 0) {
        // 失败原因已由单张 toast+横幅说明，不再叠一句笼统错误
      } else if (succeeded === total) {
        message.success(`已完成 ${succeeded}/${total} 张候选封面生成，可在左侧记录栏点选切换`);
      } else if (succeeded > 0) {
        message.warning(`已生成 ${succeeded}/${total} 张候选封面，其余生成失败请查看上方提示`);
      } else {
        message.error('本次批量生成未能成功出图，请检查模型配置后重试');
      }
    } catch (err) {
      console.warn('[CoverStudio] 批量生成候选封面中断:', err);
    } finally {
      setBatchProgress(null);
    }
  }, [generating, handleGenerate, message]);

  /* 清空只清当前形态的输入：另一形态的东西、封面文字、风格与尺寸一概不动 */
  const clearCurrentForm = useCallback(() => {
    if (approach === 'prompt') {
      setPrompt(''); setNegativePrompt(''); setPromptFromRanking(false);
      return;
    }
    clearRefSlot(0); clearRefSlot(1);
    clearAnalysisState();
    setConcepts([]); setSelectedConcept(null);
  }, [approach]);

  /* ===== AI 帮写封面提示词（借鉴星月写作：基于当前作品自动生成稳定无字底图提示词） ===== */
  const handleAiWritePrompt = useCallback(async () => {
    if (!selectedNovel) {
      message.warning('请先选择一部作品，AI 将根据作品简介与题材自动撰写画面提示词');
      return;
    }
    setAiWritingPrompt(true);
    try {
      const res = await generateCoverPrompt(String(selectedNovel));
      const generated = (res?.data?.prompt || (res as any)?.prompt || '').trim();
      if (!generated) {
        message.warning('AI 暂未返回有效提示词，请检查默认文本模型配置');
        return;
      }
      setPrompt(generated);
      setPromptFromRanking(false);
      setPromptOpen(true);
      message.success('已根据作品信息生成封面画面提示词');
    } catch (err) {
      console.warn('[CoverStudio] AI 帮写提示词失败:', err);
      message.error('AI 帮写失败，请检查模型配置后重试');
    } finally {
      setAiWritingPrompt(false);
    }
  }, [selectedNovel, message]);

  /* ===== 上传本地底图直接排版（零门槛稳定出图：支持豆包/即梦/本地图片导入后直接叠加书名排版） ===== */
  const handleBaseCoverFileChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    // 批2-9：与参考图上传同一口径校验（类型/大小），SVG/GIF 不收（设为封面会存成名实不符）
    const okTypes = ['image/png', 'image/jpeg', 'image/webp'];
    if (!okTypes.includes(file.type)) {
      message.warning('底图只支持 PNG / JPG / WebP，请换一张图片');
      return;
    }
    if (file.size > 15 * 1024 * 1024) {
      message.warning('底图不能超过 15 MB，请压缩后再上传');
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = typeof reader.result === 'string' ? reader.result : '';
      if (!dataUrl) return;
      const img = new Image();
      img.onload = () => {
        const w = img.naturalWidth || 0;
        const h = img.naturalHeight || 0;
        if (w < 100 || h < 100) {
          message.warning(`底图太小（${w}×${h}），至少需要 100×100，导出会糊`);
          return;
        }
        // 重置旧状态：textBaked 残留会让叠字消失，旧提示词卡不许挂在新图下
        setCurrentImage(dataUrl);
        setTextBaked(false);
        setPromptUsed('');
        setPromptUsedZh('');
        setTitleZoneCheck(null);
        setIsCover(false);
        setGenFailure(null);
        const targetRatio = generationSize.width / generationSize.height;
        const imgRatio = w / h;
        if (Math.abs(imgRatio - targetRatio) / targetRatio > 0.08) {
          message.warning(
            `底图是 ${w}×${h}，与当前画布比例不一致，导出时会中心裁切，重要内容别贴边`,
          );
        } else {
          message.success('已导入封面底图，可直接调整书名排版并下载或设为封面');
        }
        // 落一条记录可恢复（刷新不丢）
        void apiSaveRecord({
          novel_id: selectedNovel || '',
          engine: 'text2img',
          image_url: dataUrl,
          prompt: '[上传底图排版]',
          model_id: 'upload-base',
          model_name: '上传底图',
          quality,
          width: w,
          height: h,
          ratio: effectiveRatio,
          creation_mode: 'full_creation',
          title_text: titleText,
          author_text: authorText,
          label_text: labelText,
          ...recordLayoutExtras(false),
        }).then((saved) => {
          const rec: CoverRecord = {
            id: saved?.id || String(Date.now()),
            novelId: selectedNovel || '',
            engine: 'text2img',
            imageUrl: dataUrl,
            prompt: '[上传底图排版]',
            modelId: 'upload-base',
            quality,
            ratio: effectiveRatio,
            titleText,
            authorText,
            labelText,
            ...recordLayoutFields(false),
            createdAt: Date.now(),
          };
          setRecords((prev) => [rec, ...prev]);
          setPreviewRecord(rec);
        }).catch(() => setPreviewRecord(null));
      };
      img.onerror = () => message.error('读取图片失败，请重试');
      img.src = dataUrl;
    };
    reader.onerror = () => {
      console.warn('[CoverStudio] 读取本地底图失败');
      message.error('读取图片失败，请重试');
    };
    reader.readAsDataURL(file);
  }, [message, generationSize, selectedNovel, quality, effectiveRatio, titleText, authorText, labelText, recordLayoutExtras, recordLayoutFields]);

  /* ===== 风格+构图：两张参考图分别分析，再合并 ===== */
  const handlePairAnalysis = useCallback(async (mode: 'vision' | 'color_stats' = 'vision') => {
    const styleUrl = refImages[0];
    const compUrl = refImages[1] || styleUrl;
    if (!styleUrl) {
      message.warning('请先选择风格参考图和构图参考图');
      return;
    }
    if (mode === 'vision' && !canAnalyzeImage) {
      message.warning(COVER_ANALYZE_NO_VISION_REASON);
      return;
    }
    const gen = ++analysisGenRef.current;
    analysisCancelledRef.current = false;
    const abort = new AbortController();
    analysisAbortRef.current = abort;
    setAnalysisFailed(false);
    setAnalysisFailure('unknown');
    setAnalysisAttemptSource(mode);
    setStyleAnalysisLoading(true);
    try {
      const [proxiedStyle, proxiedComp] = await Promise.all([
        toAnalysisDataUrl(styleUrl),
        compUrl === styleUrl ? toAnalysisDataUrl(styleUrl) : toAnalysisDataUrl(compUrl),
      ]);
      const [styleRes, compRes] = await Promise.all([
        analyzeCoverStyle({ reference_image: proxiedStyle, model_id: mode === 'vision' ? analysisModel : undefined, mode }, { signal: abort.signal }),
        analyzeCoverStyle({ reference_image: proxiedComp, model_id: mode === 'vision' ? analysisModel : undefined, mode }, { signal: abort.signal }),
      ]);
      if (analysisCancelledRef.current || gen !== analysisGenRef.current) return;
      if (styleRes?.data?.style && compRes?.data?.composition) {
        setV2Style(styleRes.data.style);
        setV2Composition(compRes.data.composition);
        // 双槽也以回包 source 为准，不直接写尝试模式（批1-4）
        const rawSource = styleRes?.data?.source || compRes?.data?.source;
        const source = rawSource === 'color_stats' || rawSource === 'vision'
          ? rawSource
          : (mode === 'color_stats' ? 'color_stats' : '');
        setV2StyleSource(source);
        setV2StyleSourceLabel(
          source
            ? analysisSourceLabelOf(source, styleRes?.data?.actual_model || compRes?.data?.actual_model)
            : '分析来源未回传（后端未标注）',
        );
        setAnalysisRevealToken((token) => token + 1);
        if (mode === 'color_stats') {
          message.warning(COVER_ANALYZE_COLOR_STATS_NOTICE);
        } else {
          message.success(refImages.length > 1 ? '风格参考 + 构图参考分析完成' : '单图已同时分析风格与构图');
        }
      } else {
        setAnalysisFailed(true);
        setAnalysisFailure('reply_unusable');
      }
    } catch (err: unknown) {
      if (analysisCancelledRef.current || gen !== analysisGenRef.current) return;
      setAnalysisFailed(true);
      setAnalysisFailure(classifyAnalyzeFailure(err));
    } finally {
      if (gen === analysisGenRef.current) setStyleAnalysisLoading(false);
    }
  }, [refImages, analysisModel, canAnalyzeImage, toAnalysisDataUrl, analysisSourceLabelOf]);

  /* 取消：立刻停止等待（结果回来也不再写进界面），不假装后端停下了 */
  const cancelAnalysis = useCallback(() => {
    // 代次自增 + AbortController：旧请求回来不覆盖新结果（批1-2/P2）
    analysisGenRef.current += 1;
    analysisCancelledRef.current = true;
    analysisAbortRef.current?.abort();
    analysisAbortRef.current = null;
    setStyleAnalysisLoading(false);
  }, []);

  /* 未分析 / 失败时的那颗按钮：都走同一条分析链路，不另开一套逻辑 */
  const runAnalysisFromState = useCallback((mode: 'vision' | 'color_stats') => {
    const target = refImages.find(Boolean) || '';
    if (!target) return;
    if (refImages[0] && refImages[1]) {
      void handlePairAnalysis(mode);
      return;
    }
    const slot: 0 | 1 = refImages[0] ? 0 : 1;
    void handleStyleAnalysis(target, mode, slot);
  }, [refImages, handleStyleAnalysis, handlePairAnalysis]);

  const paintOverlayToCanvas = useCallback(
    (ctx: CanvasRenderingContext2D, w: number, h: number) => {
      if (textBaked) return;
      const blackInk = hexColor('000000');
      // 批3-11：版式/微调常驻且进烘焙（压暗/柔焦不再只活在预设模式）
      if (bgBlurPx > 0 && typeof document !== 'undefined') {
        try {
          const copy = document.createElement('canvas');
          copy.width = w;
          copy.height = h;
          const copyCtx = copy.getContext('2d');
          if (copyCtx) {
            copyCtx.drawImage(ctx.canvas, 0, 0);
            const scale = Math.max(1, Math.round((bgBlurPx / Math.max(1, generationSize.width)) * w));
            ctx.save();
            ctx.filter = `blur(${scale}px)`;
            ctx.drawImage(copy, -scale * 2, -scale * 2, w + scale * 4, h + scale * 4);
            ctx.restore();
            ctx.filter = 'none';
          }
        } catch {
          // 柔焦失败不阻断导出（预览侧 CSS 柔焦仍可见，属降级）
        }
      }
      if (bgScrimPct > 0) {
        ctx.save();
        ctx.globalAlpha = Math.min(0.85, bgScrimPct / 100);
        ctx.fillStyle = blackInk;
        ctx.fillRect(0, 0, w, h);
        ctx.restore();
      }
      const hasText = showTitle && Boolean(titleText || authorText || labelText || subtitleText || sealText);
      if (!hasText && texturePreset === 'none' && !titleScrim) return;

      if (titleScrim && showTitle) {
        ctx.globalAlpha = scrimOpacity;
        ctx.fillStyle = blackInk;
        ctx.fillRect(0, 0, w, h);
        ctx.globalAlpha = 1;
      }

      // P2-5：三档轻量质感叠加（纸纹 / 颗粒 / 光斑），预览侧同档可见（批2-6）
      if (texturePreset === 'paper') {
        ctx.save();
        ctx.globalAlpha = 0.08;
        ctx.strokeStyle = hexColor('F5EFE6');
        ctx.lineWidth = 1;
        const step = Math.max(4, Math.round(h / 120));
        for (let y = 0; y < h; y += step) {
          ctx.beginPath();
          ctx.moveTo(0, y);
          ctx.lineTo(w, y);
          ctx.stroke();
        }
        ctx.restore();
      } else if (texturePreset === 'grain') {
        ctx.save();
        ctx.fillStyle = hexColor('FFFFFF');
        for (let i = 0; i < 420; i += 1) {
          const gx = ((i * 733) % 997) / 997 * w;
          const gy = ((i * 419) % 991) / 991 * h;
          ctx.globalAlpha = (i % 3 === 0) ? 0.09 : 0.04;
          ctx.fillRect(gx, gy, 2, 2);
        }
        ctx.restore();
      } else if (texturePreset === 'bokeh') {
        ctx.save();
        const spots = [
          [0.18, 0.22, 0.14],
          [0.82, 0.28, 0.11],
          [0.25, 0.78, 0.16],
          [0.76, 0.72, 0.12],
        ];
        for (const [rx, ry, rr] of spots) {
          const cx = w * rx;
          const cy = h * ry;
          const rad = Math.min(w, h) * rr;
          ctx.globalAlpha = 0.16;
          ctx.fillStyle = hexColor('FFF0C8');
          ctx.beginPath();
          ctx.arc(cx, cy, rad, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }
      if (!hasText) return;

      // 批2-6：布局单一真源（与 DOM 预览/小图共用 layoutCoverOverlay）
      const effect = layoutPresetEffect(presetLayoutOverride);
      const fontFamily = coverFontById(fontId).cssFamily;
      const scaledTitleFontPx = titleFontPx != null && generationSize.width > 0
        ? Math.round(titleFontPx * (w / generationSize.width))
        : null;
      const layout = layoutCoverOverlay({
        width: w,
        height: h,
        titleText,
        subtitleText,
        labelText,
        authorText,
        sealText,
        position: effect?.position ?? titlePosition,
        vertical: effect?.vertical ?? verticalLayout,
        verticalColumn: effect?.verticalColumn ?? 'right',
        titleFontPx: scaledTitleFontPx,
        titleScale: effect?.titleScale ?? 1,
        measure: (text, fontPx, bold) => {
          ctx.font = `${bold ? 'bold ' : ''}${fontPx}px ${fontFamily}`;
          return ctx.measureText(text).width;
        },
      });

      const drawCentered = (
        text: string, x: number, y: number, size: number,
        color: string, bold: boolean, alpha = 1,
      ) => {
        ctx.font = `${bold ? 'bold ' : ''}${size}px ${fontFamily}`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        if (titleStroke) {
          ctx.strokeStyle = blackInk;
          ctx.globalAlpha = 0.8 * alpha;
          ctx.lineWidth = Math.max(1, Math.round(size * strokeWidth));
          ctx.strokeText(text, x, y);
        }
        if (titleGlow) {
          ctx.shadowColor = titleColor;
          ctx.shadowBlur = Math.round(size * 0.35);
        }
        ctx.fillStyle = color;
        ctx.globalAlpha = alpha;
        ctx.fillText(text, x, y);
        ctx.shadowBlur = 0;
        ctx.globalAlpha = 1;
      };

      if (labelText && layout.labelY != null) {
        ctx.font = `bold ${layout.labelSize}px ${fontFamily}`;
        const labelWidth = ctx.measureText(labelText).width + layout.labelSize * 1.2;
        ctx.fillStyle = labelBgColor;
        ctx.fillRect(w / 2 - labelWidth / 2, layout.labelY - layout.labelSize * 0.75, labelWidth, layout.labelSize * 1.5);
        ctx.fillStyle = labelFgColor;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(labelText, w / 2, layout.labelY);
      }
      if (subtitleText && layout.subtitleY != null) {
        drawCentered(subtitleText, w / 2, layout.subtitleY, layout.subtitleSize, authorColor, false, 0.92);
      }
      if (layout.vertical) {
        layout.vertical.chars.forEach((ch, idx) => {
          drawCentered(ch, layout.vertical!.colX, layout.vertical!.startY + idx * layout.vertical!.stepY, layout.vertical!.size, titleColor, true);
        });
      } else {
        layout.titleLines.forEach((line, idx) => {
          drawCentered(line, w / 2, layout.firstLineY + idx * layout.lineHeight, layout.titleSize, titleColor, true);
        });
      }
      if (authorText && layout.authorY != null) {
        drawCentered(authorText, w / 2, layout.authorY, layout.authorSize, authorColor, false, 0.88);
      }
      if (sealText && layout.seal) {
        const { x, y, box } = layout.seal;
        ctx.save();
        ctx.fillStyle = hexColor('B03A2E');
        ctx.globalAlpha = 0.92;
        ctx.fillRect(x - box / 2, y - box / 2, box, box);
        ctx.globalAlpha = 1;
        ctx.fillStyle = hexColor('FFFFFF');
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        const chars = Array.from(sealText).slice(0, 4);
        const sealFont = Math.min(layout.sealSize, box / Math.max(1, chars.length) * 0.92);
        ctx.font = `bold ${Math.max(8, Math.round(sealFont))}px ${fontFamily}`;
        chars.forEach((ch, idx) => {
          const cy = y + (idx - (chars.length - 1) / 2) * sealFont * 1.05;
          ctx.fillText(ch, x, cy);
        });
        ctx.restore();
      }
    },
    [
      textBaked, showTitle, titleText, subtitleText, sealText, labelText, authorText,
      verticalLayout, texturePreset, generationSize.width, titleFontPx, titlePosition,
      titleScrim, scrimOpacity, labelBgColor, labelFgColor, titleStroke, strokeWidth,
      titleGlow, titleColor, authorColor, bgScrimPct, bgBlurPx, presetLayoutOverride, fontId,
    ],
  );

  /* ===== 下载：先叠字，再过体积闸门（超限按建议质量档真重编码，见 coverExportDownload） ===== */
  // 选预设即所见：未生成 AI 底图时，自动实时渲染当前平台预设的 Canvas 排字预览
  const livePresetImage = useMemo(() => {
    if (!activeStylePreset || typeof document === 'undefined') return '';
    try {
      return renderProceduralCoverDataUrl(activeStylePreset, {
        title: titleText || '未命名作品',
        author: authorText || '',
        subtitle: labelText || '',
        layeredSubtitle: subtitleText || '',
        sealText: sealText || '',
        fontFamilyOverride: coverFontById(fontId).cssFamily,
        scrimOpacity: bgScrimPct,
        blurRadius: bgBlurPx,
        layoutOverride: presetLayoutOverride || undefined,
        titleColorOverride: titleColor || undefined,
        strokeWidthOverride: titleStroke ? strokeWidth : 0,
      });
    } catch (e) {
      console.warn('[CoverStudio] 实时预设预览渲染失败:', e);
      return '';
    }
  }, [activeStylePreset, titleText, authorText, labelText, subtitleText, sealText, fontId, bgScrimPct, bgBlurPx, presetLayoutOverride, titleColor, titleStroke, strokeWidth]);
  const displayImage = currentImage || livePresetImage;
  const isLivePresetMode = !currentImage && Boolean(livePresetImage);

  /* 预览显示尺寸测量（批2-6）：ResizeObserver 跟随图片实际渲染宽高 */
  useEffect(() => {
    const el = previewImgRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const update = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setPreviewSize((prev) =>
          Math.abs(prev.w - rect.width) < 1 && Math.abs(prev.h - rect.height) < 1
            ? prev
            : { w: rect.width, h: rect.height });
      }
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, [displayImage]);

  /* 小图压测成品图（批2-7）：离屏 Canvas 按平台 thumb 尺寸中心裁切+烘焙叠字，
     与导出同一 paint 路径，不再 DOM 近似。 */
  useEffect(() => {
    if (!displayImage) { setThumbImage(''); return undefined; }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      const thumbW = activeStylePreset?.platform_spec?.canvas?.thumb_width || 160;
      const thumbH = activeStylePreset?.platform_spec?.canvas?.thumb_height || 213;
      const img = new Image();
      img.crossOrigin = 'anonymous';
      img.onload = () => {
        if (cancelled) return;
        try {
          const canvas = document.createElement('canvas');
          canvas.width = thumbW;
          canvas.height = thumbH;
          const ctx = canvas.getContext('2d');
          if (!ctx) return;
          const targetRatio = thumbW / thumbH;
          const srcRatio = img.naturalWidth / Math.max(1, img.naturalHeight);
          let sw = img.naturalWidth;
          let sh = img.naturalHeight;
          if (srcRatio > targetRatio) sw = img.naturalHeight * targetRatio;
          else sh = img.naturalWidth / targetRatio;
          ctx.drawImage(
            img,
            (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) / 2, sw, sh,
            0, 0, thumbW, thumbH,
          );
          if (!isLivePresetMode) paintOverlayToCanvas(ctx, thumbW, thumbH);
          if (!cancelled) setThumbImage(canvas.toDataURL('image/png'));
        } catch {
          if (!cancelled) setThumbImage(displayImage);
        }
      };
      img.onerror = () => { if (!cancelled) setThumbImage(displayImage); };
      img.src = displayImage;
    }, 180);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [displayImage, isLivePresetMode, paintOverlayToCanvas, activeStylePreset]);

  /* ===== P2-1：AI 艺术总监（调用 /cover/director 生成 4 个视觉方向） ===== */
  const handleRunDirector = useCallback(async () => {
    const targetNovel = shelfNovels.find((n) => String(n.id) === String(selectedNovel));
    const novelTitle = titleText.trim() || cleanNovelTitle(targetNovel?.title || '') || '未命名作品';
    setDirectorLoading(true);
    try {
      const res = await coverDirector(
        selectedNovel
          ? { novel_id: selectedNovel, num_concepts: 4 }
          : {
              num_concepts: 4,
              incubation: {
                title: novelTitle,
                genres: [textCategory || (Array.isArray(targetNovel?.genre) ? targetNovel.genre[0] : targetNovel?.genre) || '玄幻'],
                intro: targetNovel?.description || prompt.trim() || novelTitle,
              },
            },
      );
      const list = Array.isArray(res?.data?.concepts) ? res.data.concepts : [];
      if (list.length === 0) {
        message.warning('未生成有效视觉方案，请补充作品简介后重试');
        return;
      }
      setConcepts(list);
      setSelectedConcept(list[0]);
      message.success(`AI 艺术总监已规划 ${list.length} 个视觉方向，点击任一方案填入提示词后再点生成封面`);
    } catch (err) {
      console.warn('[CoverStudio] AI 艺术总监规划失败:', err);
      message.error('视觉方向规划失败，请稍后再试');
    } finally {
      setDirectorLoading(false);
    }
  }, [shelfNovels, selectedNovel, titleText, textCategory, prompt, v2Style, v2Composition, message]);

  const handleApplyConcept = useCallback((c: CoverConcept) => {
    // 批1-5：真正选中方案（参考图形态生成用 selectedConcept，高亮与生成一致）
    setSelectedConcept(c);
    // 批4-14：负空间/画幅按当前标题位置与目标平台，不写死 top 30%/3:4
    const platformName = targetPlatforms.length > 0
      ? COVER_PLATFORMS.find((spec) => spec.id === targetPlatforms[0])?.name
      : undefined;
    const composed = [
      stripConflictingNegativeSpace([
        c.visual_story, c.subject, c.environment, c.composition, c.lighting, c.mood,
      ].filter(Boolean).join(', ')),
      coverPromptLayoutClause({
        position: titlePosition,
        vertical: verticalLayout,
        width: generationSize.width,
        height: generationSize.height,
        platformName,
      }),
    ].filter(Boolean).join(', ');
    if (composed) setPrompt(composed);
    if (c.negative_constraints) setNegativePrompt(c.negative_constraints);
    message.info(`已应用方案「${c.title}」`);
  }, [message, targetPlatforms, titlePosition, verticalLayout, generationSize]);

  /* ===== P2-4：按每个平台规范尺寸与体积上限一键导出 ===== */
  const handleExportAllPlatforms = useCallback(async (picked?: CoverPlatformId[]) => {
    if (!displayImage || exportingAll) return;
    const platforms: CoverPlatformId[] = picked && picked.length > 0
      ? [...picked]
      : targetPlatforms.length === 0
        ? COVER_PLATFORMS.map((p) => p.id)
        : [...targetPlatforms];
    setExportingAll(true);
    try {
      const base = (titleText.trim() || 'cover').replace(/[\\/:*?"<>|]+/g, '_') + '-' + Date.now();
      const { items: results, failures, zipFileName } = await runMultiPlatformCoverExportZip(
        {
          imageUrl: displayImage,
          fileBaseName: base,
          platforms,
          paint: isLivePresetMode ? undefined : paintOverlayToCanvas,
        },
        browserCoverExportIo,
      );
      const overList = results.filter((r) => r.stillOver);
      const failNames = failures
        .map((f) => COVER_PLATFORMS.find((spec) => spec.id === f.platform)?.shortName || f.platform)
        .join('、');
      if (failures.length > 0) {
        message.warning(
          `已导出 ${results.length} 套封面，${failures.length} 套失败（${failNames}）`
          + (overList.length > 0 ? `；其中 ${overList.length} 套仍超过体积上限` : ''),
        );
      } else if (overList.length === 0) {
        message.success(
          zipFileName
            ? `已按各平台尺寸与体积上限打包导出 ${results.length} 套封面（zip）`
            : `已按各平台尺寸与体积上限导出 ${results.length} 套封面`,
        );
      } else {
        message.warning(`已导出 ${results.length} 套封面（其中 ${overList.length} 套仍超过体积上限，建议适当精简画面细节）`);
      }
    } catch (err) {
      console.warn('[CoverStudio] 多平台一键导出失败:', err);
      message.error(COVER_EXPORT_FAILED);
    } finally {
      setExportingAll(false);
    }
  }, [displayImage, exportingAll, targetPlatforms, titleText, isLivePresetMode, paintOverlayToCanvas, message]);

  const handleDownload = useCallback(async () => {
    if (!displayImage) return;
    try {
      const outcome = await runCoverExport(
        {
          imageUrl: displayImage,
          fileBaseName: 'cover-' + Date.now(),
          targets: targetPlatforms,
          paint: isLivePresetMode ? undefined : paintOverlayToCanvas,
        },
        browserCoverExportIo,
      );
      setExportOutcome({ bytes: outcome.bytes, quality: outcome.quality, stillOver: outcome.stillOver });
      // 体积说明只在「需要压」或「超稳妥线」时出现；正常导出不啰嗦
      if (outcome.notice) message.info(outcome.notice);
    } catch (err) {
      console.warn('[cover] 封面导出失败', err);
      message.error(COVER_EXPORT_FAILED);
    }
  }, [displayImage, isLivePresetMode, paintOverlayToCanvas, targetPlatforms]);
  const handleDeleteRecord = async (id: string) => {
    try {
      await apiDeleteRecord(id);
    } catch {
      message.error('删除生成记录失败，记录还在，请重试');
      return;
    }
    setRecords(prev => prev.filter((r) => r.id !== id));
    if (previewRecord?.id === id) {
      setPreviewRecord(null);
      setCurrentImage('');
    }
  };

  /* ===== 风格+构图：两个固定槽位（0=风格，1=构图） ===== */
  const setRefSlot = (slot: 0 | 1, url: string) => {
    // 批1-2：换图/删槽清分析态，旧图风格不许串到新图（同图重复设置不清）
    if ((refImages[slot] || '') !== url) clearAnalysisState();
    setRefImages((prev) => {
      const next = [prev[0] || '', prev[1] || ''];
      next[slot] = url;
      return next;
    });
  };

  const handleRefUploadAt = (slot: 0 | 1) => (file: File) => {
    if (!file.type.startsWith('image/')) {
      message.warning('请上传图片格式文件（PNG / JPG / WebP）');
      return false;
    }
    if (file.size > 15 * 1024 * 1024) {
      message.warning('参考图不能超过 15 MB，请压缩后再上传');
      return false;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const rawUrl = String(reader.result || '');
      const img = new Image();
      img.onload = () => {
        const maxSide = 1024;
        const scale = Math.min(1, maxSide / Math.max(img.width || 1, img.height || 1));
        const tw = Math.max(1, Math.round(img.width * scale));
        const th = Math.max(1, Math.round(img.height * scale));
        try {
          const canvas = document.createElement('canvas');
          canvas.width = tw;
          canvas.height = th;
          const ctx = canvas.getContext('2d');
          if (ctx) {
            ctx.drawImage(img, 0, 0, tw, th);
            setRefSlot(slot, canvas.toDataURL('image/jpeg', 0.85));
            return;
          }
        } catch (err) {
          console.warn('[CoverStudio] 参考图压缩回退原图:', err);
        }
        setRefSlot(slot, rawUrl);
      };
      img.onerror = () => setRefSlot(slot, rawUrl);
      img.src = rawUrl;
    };
    reader.readAsDataURL(file);
    return false;
  };

  const clearRefSlot = (slot: 0 | 1) => setRefSlot(slot, '');

  /* ===== 收藏操作 ===== */
  const toggleFavorite = useCallback((item: CoverRefItem) => {
    setFavorites((prev) => {
      const exists = prev.some((f) => f.id === item.id);
      const next = exists ? prev.filter((f) => f.id !== item.id) : [item, ...prev];
      saveRefItems(FAVORITES_KEY, next);
      return next;
    });
  }, []);

  const isFavorite = useCallback((id: string) => favorites.some((f) => f.id === id), [favorites]);

  /* ===== 选封面弹窗（图生图参考图） ===== */

  const loadPickerBooks = useCallback(async () => {
    const tab = PICKER_TABS[pickerCategory];
    if (!tab) return;
    setPickerLoading(true);
    try {
      // 封面参考图来源固定为番茄小说，按男频/女频 + 榜单类型 + 细分分类查询
      const res = await getRanking('fanqie', tab.rankType, pickerSubCategory || undefined, tab.gender, undefined, 600);
      const books = Array.isArray(res?.books) ? res.books : [];
      setPickerBooks(books);
    } catch {
      setPickerBooks([]);
      message.error('排行榜加载失败，请稍后重试');
    } finally {
      setPickerLoading(false);
    }
  }, [pickerCategory, pickerSubCategory]);

  useEffect(() => {
    if (pickerOpen && pickerTab === 'ranking') loadPickerBooks();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pickerOpen, pickerTab, pickerCategory, pickerSubCategory]);

  /* 榜单加载完成后，恢复该分类上次浏览位置（每个榜单上百本书） */
  useEffect(() => {
    if (!pickerOpen || pickerTab !== 'ranking' || pickerLoading) return;
    const timer = requestAnimationFrame(() => {
      if (pickerScrollRef.current) {
        pickerScrollRef.current.scrollTop = pickerScrollMap.current[pickerCategory] || 0;
      }
    });
    return () => cancelAnimationFrame(timer);
  }, [pickerOpen, pickerTab, pickerCategory, pickerLoading]);

  const openCoverPicker = (target: 0 | 1 = 0) => {
    setPickerTarget(target);
    setPickerSelected(null);
    setPickerOpen(true);
  };

  const handlePickerScroll = () => {
    if (pickerScrollRef.current) {
      pickerScrollMap.current[pickerCategory] = pickerScrollRef.current.scrollTop;
      savePickerScroll(pickerScrollMap.current);
    }
  };

  const usePickerCover = (book: Book, analyze: boolean, mode: 'vision' | 'color_stats' = 'vision') => {
    if (!book.coverUrl) {
      message.warning('该作品没有封面，无法作为参考图');
      return;
    }
    const url = book.coverUrl as string;
    // 槽位固定（0=风格、1=构图）：从哪个槽打开的就填哪个槽，不再按旧模式二分（T-274）
    setRefSlot(pickerTarget, url);
    setPickerOpen(false);
    setPickerSelected(null);
    if (analyze) {
      message.success(mode === 'color_stats'
        ? `已选用《${book.name}》封面，开始按色彩估算…`
        : `已选用《${book.name}》封面，开始提取风格…`);
      void handleStyleAnalysis(url, mode, pickerTarget);
    } else {
      message.success(`已选用《${book.name}》封面作为参考图`);
    }
  };

  // 兼容旧调用：单击卡片只选中，不再“点一下就关闭”。
  const handlePickCover = (book: Book) => {
    if (!book.coverUrl) {
      message.warning('该作品没有封面，无法作为参考图');
      return;
    }
    setPickerSelected(book);
  };

  /* 使用收藏夹中勾选的封面（真多选：选 1 张填当前槽位，选 ≥2 张同时填入风格与构图槽位） */
  const handleUseFavorites = () => {
    const selected = favorites.filter((f) => selectedFavIds.includes(f.id));
    if (selected.length === 0) {
      message.warning('请先勾选要使用的封面');
      return;
    }
    if (selected.length >= 2) {
      clearAnalysisState();
      setRefImages([selected[0].imageUrl, selected[1].imageUrl]);
      setPickerOpen(false);
      message.success('已分别放入风格与构图参考槽位');
      return;
    }
    setRefSlot(pickerTarget, selected[0].imageUrl);
    setPickerOpen(false);
    message.success('已放入当前参考槽位');
  };

  const panelStyle: CSSProperties = {
    background: s.panelBg,
    border: `1px solid ${s.panelBorder}`,
    borderRadius: 10,
  };

  const labelStyle: CSSProperties = { fontSize: 12, color: s.textSecondary, marginBottom: 6, display: 'block' };

  /* 统一面板头部：图标徽章 + 标题 + 右侧操作 */
  const panelHeader = (icon: React.ReactNode, title: string, extra?: React.ReactNode) => (
    <div style={{ padding: '12px 14px', borderBottom: `1px solid ${s.panelBorder}`, display: 'flex', alignItems: 'center', gap: 10 }}>
      <div style={{
        width: 26, height: 26, borderRadius: 7, flexShrink: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'var(--ds-accent-subtle)',
        color: s.accent, fontSize: 14,
      }}>
        {icon}
      </div>
      <Text strong style={{ color: s.textPrimary, fontSize: 13 }}>{title}</Text>
      {extra}
    </div>
  );

  /* 右侧配置区字段分组卡片 */
  const groupStyle: CSSProperties = {
    background: s.groupBg,
    borderRadius: 8,
    padding: '12px 12px 0',
    marginBottom: 12,
  };

  /* 分组标题 */
  const groupTitleStyle: CSSProperties = {
    fontSize: 11,
    color: s.textSecondary,
    fontWeight: 600,
    letterSpacing: 0.5,
    marginBottom: 10,
    display: 'block',
  };

  /* 远程参考图（排行榜封面）经代理显示，本地 dataURL 直接显示 */
  const toDisplayUrl = (url: string) => url.startsWith('http')
    ? `/api/v1/ranking/proxy-image?url=${encodeURIComponent(url)}`
    : url;

  return (
    <div
      className="ds-cover-studio-container"
      style={{
        display: 'flex',
        gap: 12,
        // 页面本身不再产生第二层滚动：高度吃满父容器，横向溢出裁掉，
        // 只让右侧参数栏内部纵向滚动。
        height: embedded ? 'auto' : '100%',
        minHeight: 0,
        width: '100%',
        maxWidth: '100%',
        boxSizing: 'border-box',
        padding: 12,
        overflow: 'hidden',
        background: s.bg,
      }}
    >
      {/* ============ 左：生成记录栏（0 条时整栏不占宽，有记录才出现） ============ */}
      {records.length > 0 && (
      <div
        data-testid="cover-records-panel"
        data-collapsed={recordsCollapsed}
        style={{ ...panelStyle, width: recordsCollapsed ? 44 : 220, flexShrink: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden', transition: 'width 0.2s ease' }}
      >
        {recordsCollapsed ? (
          <button
            type="button"
            data-testid="cover-records-expand"
            aria-label={`展开生成记录（${records.length} 条）`}
            title={`展开生成记录（${records.length} 条）`}
            onClick={() => setRecordsCollapsedChoice(false)}
            style={{
              flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10,
              padding: '12px 0', border: 'none', background: 'transparent', cursor: 'pointer',
              color: s.textSecondary,
            }}
          >
            <RightOutlined style={{ fontSize: 11 }} />
            <HistoryOutlined style={{ fontSize: 14, color: s.accent }} />
            <span style={{ writingMode: 'vertical-rl', fontSize: 12, letterSpacing: 2 }}>生成记录</span>
            <Tag style={{ margin: 0, borderRadius: 10 }}>{records.length}</Tag>
          </button>
        ) : (
        <>
        {panelHeader(
          <HistoryOutlined />,
          '生成记录',
          <>
            <Tag style={{ marginLeft: 'auto', borderRadius: 10 }}>{records.length}</Tag>
            {records.length > 0 && (
              <Button
                type="text" size="small" style={{ fontSize: 11, color: s.textSecondary }}
                data-testid="cover-records-clear"
                onClick={() => {
                  // 批4-17：清空带 novelId 并二次确认，不误清其他作品
                  modal.confirm({
                    title: selectedNovel ? '清空当前作品的生成记录？' : '清空全部生成记录？',
                    content: selectedNovel
                      ? `只清当前作品的 ${records.length} 条记录，其他作品不受影响。此操作不可恢复。`
                      : `未选择作品，将清空全部 ${records.length} 条记录。此操作不可恢复。`,
                    okText: '清空',
                    okButtonProps: { danger: true },
                    cancelText: '取消',
                    onOk: async () => {
                      try {
                        await apiClearRecords(selectedNovel || undefined, !selectedNovel);
                      } catch {
                        message.error('清空生成记录失败，记录还在，请重试');
                        return;
                      }
                      setRecords([]);
                      setPreviewRecord(null);
                      setCurrentImage('');
                    },
                  });
                }}
              >
                清空
              </Button>
            )}
            <Tooltip title="收起生成记录栏">
              <Button
                type="text" size="small" icon={<LeftOutlined style={{ fontSize: 11 }} />}
                aria-label="收起生成记录栏"
                data-testid="cover-records-collapse"
                onClick={() => setRecordsCollapsedChoice(true)}
              />
            </Tooltip>
          </>
        )}
        <div style={{ flex: 1, overflowY: 'auto', padding: 10 }}>
          {(

            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {records.map((rec) => (
                <div
                  key={rec.id}
                  onClick={() => {
                    setCurrentImage(rec.imageUrl);
                    setPreviewRecord(rec);
                    setIsCover(false);
                    // 批4-17：恢复 textBaked/配色/位置/目标平台等排版状态，不双叠字
                    setTextBaked(Boolean(rec.textBaked));
                    if (rec.subtitleText !== undefined) setSubtitleText(rec.subtitleText);
                    if (rec.sealText !== undefined) setSealText(rec.sealText);
                    if (rec.titlePosition) setTitlePosition(rec.titlePosition);
                    if (rec.verticalLayout !== undefined) setVerticalLayout(rec.verticalLayout);
                    if (rec.titleColor) setTitleColor(rec.titleColor);
                    if (rec.labelBgColor) setLabelBgColor(rec.labelBgColor);
                    if (rec.labelFgColor) setLabelFgColor(rec.labelFgColor);
                    if (rec.authorColor) setAuthorColor(rec.authorColor);
                    if (rec.targetPlatforms && rec.targetPlatforms.length > 0) {
                      setTargetPlatforms(rec.targetPlatforms);
                    }
                    if (rec.fontId) setFontId(rec.fontId);
                    if (rec.layoutOverride !== undefined) setPresetLayoutOverride(rec.layoutOverride);
                    if (rec.texturePreset) {
                      setTexturePreset(rec.texturePreset as 'none' | 'paper' | 'grain' | 'bokeh');
                    }
                    if (rec.prompt) setPrompt(rec.prompt);
                    if (rec.negativePrompt !== undefined) setNegativePrompt(rec.negativePrompt);
                    if (rec.modelId && imageModels.some((m) => m.id === rec.modelId)) {
                      setSelectedModel(rec.modelId);
                    }
                    if (rec.quality && (rec.quality === 'standard' || rec.quality === 'high')) {
                      setQuality(rec.quality);
                    }
                    if (rec.ratio) setRatio(rec.ratio);
                    if (typeof rec.seed === 'number') { setSeed(rec.seed); setLockSeed(true); }
                    if (rec.stylePreset) setStylePreset(rec.stylePreset);
                    if (rec.titleText !== undefined && rec.titleText !== '') setTitleText(rec.titleText);
                    if (rec.authorText !== undefined && rec.authorText !== '') setAuthorText(rec.authorText);
                    if (rec.labelText !== undefined) setLabelText(rec.labelText);
                    if (
                      rec.creationMode === 'full_creation'
                      || rec.creationMode === 'style_reference'
                      || rec.creationMode === 'comp_reference'
                      || rec.creationMode === 'style_and_comp'
                    ) {
                      setCreationMode(rec.creationMode);
                    }
                    if (rec.conceptId) {
                      const matched = concepts.find((c) => c.concept_id === rec.conceptId);
                      setSelectedConcept(
                        matched || {
                          concept_id: rec.conceptId,
                          concept_type: (rec.conceptType || 'concept') as CoverConcept['concept_type'],
                          title: rec.conceptTitle || '历史视觉方案',
                          visual_story: rec.prompt || '',
                          subject: '',
                          character: '',
                          environment: '',
                          action: '',
                          composition: '',
                          camera: '',
                          focal_point: '',
                          color_palette: [],
                          lighting: '',
                          mood: '',
                          negative_constraints: rec.negativePrompt || '',
                          key_elements: [],
                          rationale: '',
                        },
                      );
                    }
                  }}
                  onMouseEnter={() => setHoveredRecId(rec.id)}
                  onMouseLeave={() => setHoveredRecId(null)}
                  style={{
                    position: 'relative',
                    display: 'flex', gap: 10, padding: 8, borderRadius: 8, cursor: 'pointer',
                    border: `1px solid ${previewRecord?.id === rec.id ? s.accent : 'transparent'}`,
                    background: previewRecord?.id === rec.id ? 'var(--ds-accent-subtle)' : 'transparent',
                    transition: 'background 0.2s, border-color 0.2s',
                  }}
                >
                  <img
                    src={rec.imageUrl}
                    alt=""
                    style={{ width: 48, height: 64, objectFit: 'cover', borderRadius: 4, flexShrink: 0, background: 'var(--ds-canvas-secondary)' }}
                  />
                  <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
                    <Text style={{ color: s.textPrimary, fontSize: 12, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {(rec as any).concept_title || rec.prompt || '(无提示词)'}
                    </Text>
                    <Text style={{ color: s.textSecondary, fontSize: 11 }}>
                      {(rec as any).concept_type ? `${(rec as any).concept_type} · ` : ''}{rec.engine === 'text2img' ? '文生图' : '图生图'} · {rec.ratio}
                    </Text>
                    <Text style={{ color: s.textSecondary, fontSize: 10, marginTop: 'auto' }}>
                      {new Date(rec.createdAt).toLocaleString('zh-CN')}
                    </Text>
                  </div>
                  <div style={{ position: 'absolute', top: 4, right: 4, opacity: hoveredRecId === rec.id ? 1 : 0, transition: 'opacity 0.2s' }}>
                    <Tooltip title="删除记录">
                      <Button
                        type="text" size="small" danger
                        icon={<DeleteOutlined />}
                        onClick={(e) => { e.stopPropagation(); handleDeleteRecord(rec.id); }}
                      />
                    </Tooltip>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
        </>
        )}
      </div>
      )}

      {/* ============ 中：封面预览区（宽度自适应：参数面板变宽它就变窄） ============ */}
      <div
        data-testid="cover-preview-panel"
        style={{ ...panelStyle, flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
      >
        {panelHeader(
          <PictureOutlined />,
          '封面预览',
          <>
            {isCover && <Tag color="success" style={{ borderRadius: 10 }}>已设为封面</Tag>}
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
              {currentImage && livePresetImage && (
                <Tooltip title="切回内置程序化预设底纹与实时排字">
                  <Button
                    size="small"
                    onClick={() => {
                      setCurrentImage('');
                      setPreviewRecord(null);
                      setTextBaked(false);
                    }}
                  >
                    切回预设底纹
                  </Button>
                </Tooltip>
              )}
              <Tooltip title="安全区：叠加当前平台裁切安全区辅助线（导出时不包含辅助线）">
                <Button
                  size="small"
                  type={showSafeZone ? 'primary' : 'default'}
                  ghost={showSafeZone}
                  icon={<BorderOuterOutlined />}
                  disabled={!displayImage}
                  aria-label="安全区"
                  aria-pressed={showSafeZone}
                  onClick={() => setShowSafeZone((v) => !v)}
                >
                  安全区
                </Button>
              </Tooltip>
              <Popover
                trigger="click"
                placement="bottomRight"
                title={
                  <span style={{ fontSize: 12 }}>
                    {activeStylePreset?.platform_spec?.canvas?.thumb_label || '手机双列小图压测'}
                    （{activeStylePreset?.platform_spec?.canvas?.thumb_width || 160}×{activeStylePreset?.platform_spec?.canvas?.thumb_height || 213}）
                  </span>
                }
                content={
                  displayImage ? (
                    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8 }}>
                      <div
                        data-testid="cover-thumb-baked"
                        style={{
                          position: 'relative',
                          width: activeStylePreset?.platform_spec?.canvas?.thumb_width || 160,
                          height: activeStylePreset?.platform_spec?.canvas?.thumb_height || 213,
                          borderRadius: 6,
                          overflow: 'hidden',
                          border: `1px solid ${s.panelBorder}`,
                          boxShadow: 'var(--ds-shadow-sm)',
                        }}
                      >
                        <img
                          src={thumbImage || displayImage}
                          alt="缩略图压测（烘焙成品）"
                          style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                        />
                      </div>
                      <Text style={{ fontSize: 11, color: s.textSecondary }}>
                        烘焙成品缩到真实榜单小图尺寸，1 秒内看清书名即合格
                      </Text>
                    </div>
                  ) : null
                }
              >
                <Tooltip title="小图压测">
                  <Button size="small" icon={<EyeOutlined />} disabled={!displayImage} aria-label="小图压测">
                    小图
                  </Button>
                </Tooltip>
              </Popover>
              <Button
                size="small" icon={<DownloadOutlined />}
                loading={exportingAll}
                disabled={!displayImage}
                title={!displayImage
                  ? '先生成或上传一张封面图，再导出'
                  : targetPlatforms.length > 0
                    ? `直接按已选的 ${targetPlatforms.length} 个目标平台尺寸与体积上限导出（zip），不再弹框重选`
                    : '未选目标平台：直接按全部 7 平台尺寸与体积上限导出（zip）'}
                onClick={() => { void handleExportAllPlatforms(); }}
              >
                导出（{targetPlatforms.length > 0 ? targetPlatforms.length : COVER_PLATFORMS.length} 套）
              </Button>
              <Button
                size="small"
                disabled={!displayImage}
                title={!displayImage ? '先生成或上传一张封面图，再下载' : '只下载当前这张带字封面图，不按平台裁切'}
                onClick={() => { void handleDownload(); }}
              >
                下载当前图
              </Button>
              <Button
                type="primary" icon={<CheckOutlined />}
                disabled={!displayImage || !selectedNovel || savingCover}
                title={!displayImage ? '先生成或上传一张封面图，再设为封面' : (!selectedNovel ? '先选择作品' : undefined)}
                loading={savingCover}
                onClick={async () => {
                  if (!selectedNovel || !displayImage) {
                    message.warning('请先选择作品和封面图片');
                    return;
                  }
                  setSavingCover(true);
                  try {
                    // 外站图片使用应用已有的同源图片代理，避免浏览器 CORS 导致静默失败。
                    const isRemoteUrl = /^https?:\/\//i.test(displayImage);
                    const isCrossOrigin = isRemoteUrl &&
                      new URL(displayImage, window.location.origin).origin !== window.location.origin;
                    const response = await fetch(
                      isCrossOrigin
                        ? `/api/v1/ranking/proxy-image?url=${encodeURIComponent(displayImage)}`
                        : displayImage,
                    );
                    if (!response.ok) throw new Error(`读取封面图片失败（HTTP ${response.status}）`);
                    const rawBlob = await response.blob();
                    let uploadBlob = rawBlob;
                    let uploadMime = (rawBlob.type || '').split(';')[0].toLowerCase() || 'image/jpeg';
                    let extension = ({ 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' } as Record<string, string>)[uploadMime] || 'jpg';

                    // 决策 3A：通过 Canvas 统一合成当前文字排版并自动压缩到 ≤2MB（避免自产无损 PNG 被 2MB 限制拦截且保留全部排版）
                    const needBakeOverlay = !isLivePresetMode && !textBaked && showTitle && Boolean(titleText || authorText || labelText || subtitleText || sealText);
                    if (needBakeOverlay || rawBlob.size > 1.9 * 1024 * 1024) {
                      const bmpUrl = URL.createObjectURL(rawBlob);
                      try {
                        const imgEl = await new Promise<HTMLImageElement>((resolve, reject) => {
                          const im = new Image();
                          im.onload = () => resolve(im);
                          im.onerror = () => reject(new Error('加载封面图片失败'));
                          im.src = bmpUrl;
                        });
                        const w = imgEl.naturalWidth || generationSize.width || 900;
                        const h = imgEl.naturalHeight || generationSize.height || 1200;
                        // 批4-16：超限自动降分辨率（质量梯度不够时逐档缩小），不甩给用户自己压
                        for (const scale of [1, 0.85, 0.7, 0.55, 0.42]) {
                          const cw = Math.max(200, Math.round(w * scale));
                          const ch = Math.max(200, Math.round(h * scale));
                          const canvas = document.createElement('canvas');
                          canvas.width = cw;
                          canvas.height = ch;
                          const ctx = canvas.getContext('2d');
                          if (!ctx) break;
                          ctx.drawImage(imgEl, 0, 0, cw, ch);
                          if (needBakeOverlay) paintOverlayToCanvas(ctx, cw, ch);
                          let fitted = false;
                          for (const q of [0.92, 0.85, 0.76, 0.65, 0.55]) {
                            const candidate = await new Promise<Blob | null>((res) => canvas.toBlob(res, 'image/jpeg', q));
                            if (candidate && candidate.size <= 1.95 * 1024 * 1024) {
                              uploadBlob = candidate;
                              uploadMime = 'image/jpeg';
                              extension = 'jpg';
                              fitted = true;
                              break;
                            }
                          }
                          if (fitted) break;
                        }
                      } finally {
                        URL.revokeObjectURL(bmpUrl);
                      }
                    }

                    if (uploadBlob.size > 2 * 1024 * 1024) {
                      throw new Error('封面图片压缩后仍超过 2 MB，请换一张细节更少的图');
                    }
                    const file = new File([uploadBlob], `cover-${selectedNovel}.${extension}`, { type: uploadMime });
                    const result = await novelApi.uploadCover(selectedNovel, file);
                    const coverUrl = result?.data?.coverUrl;
                    if (result?.code !== 0 || !coverUrl) {
                      throw new Error(result?.message || '服务器没有返回已保存的封面地址');
                    }
                    const store = useNovelStore.getState();
                    const updatedNovel = store.novels.find((novel) => novel.id === selectedNovel);
                    if (updatedNovel) {
                      const nextNovel = { ...updatedNovel, cover: coverUrl, updatedAt: new Date().toISOString() };
                      useNovelStore.setState((state) => ({
                        novels: state.novels.map((novel) => novel.id === selectedNovel ? nextNovel : novel),
                        currentNovel: state.currentNovel?.id === selectedNovel ? nextNovel : state.currentNovel,
                      }));
                      await put(STORES.NOVELS, nextNovel);
                    }
                    setCurrentImage(coverUrl);
                    setIsCover(true);
                    message.success('封面已上传并保存到作品');
                  } catch (error) {
                    // 同上：保存失败也只说人话，不把 axios/上游原文甩给用户
                    message.error(zhErr(error instanceof Error ? error.message : error));
                  } finally {
                    setSavingCover(false);
                  }
                }}
              >
                设为封面
              </Button>
            </div>
          </>
        )}
        <div style={{
          flex: 1, overflow: 'auto', display: 'flex', padding: 20,
          background: 'var(--ds-canvas)',
          backgroundImage: 'radial-gradient(var(--ds-border-subtle) 1px, transparent 1px)',
          backgroundSize: '20px 20px',
        }}>
          {displayImage ? (
            <div style={{ margin: 'auto', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10, width: '100%' }}>
              {/* 版式/微调常驻（批3-11）：生成/上传后保留，映射到烘焙布局 */}
              {(
                <div
                  data-testid="cover-live-preset-toolbar"
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 8,
                    padding: '6px 12px',
                    borderRadius: 8,
                    background: 'var(--ds-surface)',
                    border: `1px solid ${s.panelBorder}`,
                    fontSize: 11,
                    maxWidth: '100%',
                  }}
                >
                  <Tag color={isZeroAiPreset ? 'green' : 'blue'} style={{ margin: 0, fontSize: 11, whiteSpace: 'nowrap', flexShrink: 0 }}>
                    {isLivePresetMode ? (isZeroAiPreset ? '纯排版预览' : '预设预览') : '版式微调'}
                  </Tag>
                  <Select
                    size="small"
                    value={presetLayoutOverride}
                    data-testid="cover-layout-select"
                    onChange={(v) => {
                      setPresetLayoutOverride(v);
                      const effect = layoutPresetEffect(v);
                      if (effect) {
                        setTitlePosition(effect.position);
                        setVerticalLayout(effect.vertical);
                      }
                    }}
                    style={{ width: 152 }}
                    options={[
                      { value: '', label: '版式：跟随预设' },
                      { value: 'top_center', label: '顶部居中' },
                      { value: 'bottom_center', label: '底部居中' },
                      { value: 'center_bold', label: '视觉中心大字' },
                      { value: 'vertical_right', label: '右上经典竖排' },
                      { value: 'vertical_center', label: '居中出版竖排' },
                      { value: 'feilu_multiline_top', label: '飞卢顶部多行' },
                      { value: 'editorial_split', label: '杂志分栏排版' },
                      { value: 'diagonal_badge', label: '轻小说斜切标签' },
                    ]}
                  />
                  <Button size="small" type="text" onClick={() => setPresetTuneOpen((v) => !v)} aria-expanded={presetTuneOpen}>
                    微调{presetTuneOpen ? ' ▴' : ' ▾'}
                  </Button>
                  {presetTuneOpen && (<>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, minHeight: 28, color: s.textSecondary, whiteSpace: 'nowrap', flexShrink: 0 }}>
                    底图压暗
                    <Slider
                      min={0}
                      max={85}
                      value={bgScrimPct}
                      onChange={setBgScrimPct}
                      tooltip={{ formatter: (v) => `${v ?? 0}%` }}
                      style={{ width: 84, margin: '0 4px' }}
                    />
                    <span style={{ minWidth: 34, fontVariantNumeric: 'tabular-nums' }}>{bgScrimPct}%</span>
                  </span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, minHeight: 28, color: s.textSecondary, whiteSpace: 'nowrap', flexShrink: 0 }}>
                    柔焦
                    <Slider
                      min={0}
                      max={16}
                      value={bgBlurPx}
                      onChange={setBgBlurPx}
                      tooltip={{ formatter: (v) => `${v ?? 0}px` }}
                      style={{ width: 72, margin: '0 4px' }}
                    />
                    <span style={{ minWidth: 34, fontVariantNumeric: 'tabular-nums' }}>{bgBlurPx}px</span>
                  </span>
                  </>)}
                </div>
              )}
              <div style={{
                position: 'relative', maxWidth: '100%', maxHeight: 'calc(100vh - 240px)',
                borderRadius: 8, overflow: 'hidden', boxShadow: 'var(--ds-shadow-lg)',
              }}>
                <img
                  ref={previewImgRef}
                  src={displayImage}
                  alt="封面预览"
                  onLoad={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect();
                    if (rect.width > 0) setPreviewSize({ w: rect.width, h: rect.height });
                  }}
                  style={{
                    maxWidth: '100%', maxHeight: 'calc(100vh - 240px)', objectFit: 'contain', display: 'block',
                    filter: !isLivePresetMode && bgBlurPx > 0 ? `blur(${bgBlurPx / 4}px)` : undefined,
                  }}
                />
                {/* 底图压暗预览（与烘焙同档） */}
                {!isLivePresetMode && !textBaked && bgScrimPct > 0 && (
                  <div style={{
                    position: 'absolute', inset: 0, pointerEvents: 'none',
                    background: hexColor('000000'), opacity: Math.min(0.85, bgScrimPct / 100),
                  }} />
                )}
                {!isLivePresetMode && !textBaked && showTitle && titleScrim && (
                  <div
                    data-testid="cover-preview-scrim"
                    style={{
                      position: 'absolute', inset: 0,
                      background: hexColor('000000'),
                      opacity: scrimOpacity,
                      pointerEvents: 'none',
                    }}
                  />
                )}
                {/* 质感叠加预览（批2-6：选了能看见，与烘焙同档） */}
                {!isLivePresetMode && !textBaked && texturePreset !== 'none' && (
                  <div
                    data-testid="cover-preview-texture"
                    data-texture={texturePreset}
                    style={{
                      position: 'absolute', inset: 0, pointerEvents: 'none',
                      opacity: texturePreset === 'bokeh' ? 0.35 : 0.5,
                      backgroundImage: texturePreset === 'paper'
                        ? `repeating-linear-gradient(0deg, ${hexColor('F5EFE6')} 0 1px, transparent 1px 6px)`
                        : texturePreset === 'grain'
                          ? `radial-gradient(${hexColor('FFFFFF')} 0.6px, transparent 0.7px)`
                          : `radial-gradient(circle at 18% 22%, ${hexColor('FFF0C8')} 0 9%, transparent 16%), radial-gradient(circle at 82% 28%, ${hexColor('FFF0C8')} 0 7%, transparent 13%), radial-gradient(circle at 25% 78%, ${hexColor('FFF0C8')} 0 10%, transparent 17%)`,
                      backgroundSize: texturePreset === 'grain' ? '5px 5px' : undefined,
                    }}
                  />
                )}
                {/* 叠字预览：与烘焙共用 layoutCoverOverlay，按显示宽等比（批2-6） */}
                {!isLivePresetMode && !textBaked && showTitle
                  && (titleText || labelText || authorText || subtitleText || sealText)
                  && previewSize.w > 0 && (() => {
                    const effect = layoutPresetEffect(presetLayoutOverride);
                    const fontFamily = coverFontById(fontId).cssFamily;
                    const measureCanvas = document.createElement('canvas');
                    const measureCtx = measureCanvas.getContext('2d');
                    const layout = layoutCoverOverlay({
                      width: previewSize.w,
                      height: previewSize.h,
                      titleText, subtitleText, labelText, authorText, sealText,
                      position: effect?.position ?? titlePosition,
                      vertical: effect?.vertical ?? verticalLayout,
                      verticalColumn: effect?.verticalColumn ?? 'right',
                      titleFontPx: titleFontPx != null && generationSize.width > 0
                        ? Math.round(titleFontPx * (previewSize.w / generationSize.width))
                        : null,
                      titleScale: effect?.titleScale ?? 1,
                      measure: (text, fontPx, bold) => {
                        if (!measureCtx) return text.length * fontPx;
                        measureCtx.font = `${bold ? 'bold ' : ''}${fontPx}px ${fontFamily}`;
                        return measureCtx.measureText(text).width;
                      },
                    });
                    const centerText = (
                      text: string, y: number, size: number, color: string,
                      bold: boolean, testId: string, opacity = 1,
                    ) => (
                      <div
                        key={testId}
                        data-testid={testId}
                        style={{
                          position: 'absolute', left: 0, right: 0, top: y,
                          transform: 'translateY(-50%)', textAlign: 'center',
                          fontSize: size, fontWeight: bold ? 800 : 400, color, opacity,
                          lineHeight: 1.15, fontFamily, pointerEvents: 'none',
                          WebkitTextStroke: titleStroke
                            ? `${Math.max(0.5, size * strokeWidth * 2)}px ${hexColor('000000')}`
                            : undefined,
                          filter: titleGlow ? `drop-shadow(0 0 6px ${titleColor})` : undefined,
                        }}
                      >
                        {text}
                      </div>
                    );
                    return (
                      <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
                        {labelText && layout.labelY != null && (
                          <div
                            data-testid="cover-preview-label"
                            style={{
                              position: 'absolute', left: '50%', top: layout.labelY,
                              transform: 'translate(-50%, -50%)',
                              padding: '1px 8px', borderRadius: 3,
                              background: labelBgColor, color: labelFgColor,
                              fontSize: layout.labelSize, fontWeight: 700, fontFamily,
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {labelText}
                          </div>
                        )}
                        {subtitleText && layout.subtitleY != null
                          && centerText(subtitleText, layout.subtitleY, layout.subtitleSize, authorColor, false, 'cover-preview-subtitle', 0.92)}
                        {layout.vertical ? (
                          <div data-testid="cover-preview-title">
                            {layout.vertical.chars.map((ch, idx) => (
                              <div
                                key={idx}
                                style={{
                                  position: 'absolute',
                                  left: layout.vertical!.colX,
                                  top: layout.vertical!.startY + idx * layout.vertical!.stepY,
                                  transform: 'translate(-50%, -50%)',
                                  fontSize: layout.vertical!.size, fontWeight: 800,
                                  color: titleColor, fontFamily, lineHeight: 1,
                                  WebkitTextStroke: titleStroke
                                    ? `${Math.max(0.5, layout.vertical!.size * strokeWidth * 2)}px ${hexColor('000000')}`
                                    : undefined,
                                }}
                              >
                                {ch}
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div data-testid="cover-preview-title">
                            {layout.titleLines.map((line, idx) => (
                              <div
                                key={idx}
                                style={{
                                  position: 'absolute', left: 0, right: 0,
                                  top: layout.firstLineY + idx * layout.lineHeight,
                                  transform: 'translateY(-50%)', textAlign: 'center',
                                  fontSize: layout.titleSize, fontWeight: 800,
                                  color: titleColor, fontFamily, lineHeight: 1.15,
                                  whiteSpace: 'nowrap',
                                  WebkitTextStroke: titleStroke
                                    ? `${Math.max(0.5, layout.titleSize * strokeWidth * 2)}px ${hexColor('000000')}`
                                    : undefined,
                                  filter: titleGlow ? `drop-shadow(0 0 6px ${titleColor})` : undefined,
                                }}
                              >
                                {line}
                              </div>
                            ))}
                          </div>
                        )}
                        {authorText && layout.authorY != null
                          && centerText(authorText, layout.authorY, layout.authorSize, authorColor, false, 'cover-preview-author', 0.88)}
                        {sealText && layout.seal && (
                          <div
                            data-testid="cover-preview-seal"
                            style={{
                              position: 'absolute',
                              left: layout.seal.x, top: layout.seal.y,
                              width: layout.seal.box, height: layout.seal.box,
                              transform: 'translate(-50%, -50%)',
                              background: hexColor('B03A2E'), color: hexColor('FFFFFF'),
                              display: 'flex', flexDirection: 'column',
                              alignItems: 'center', justifyContent: 'center',
                              fontSize: Math.min(layout.sealSize, layout.seal.box / Math.max(1, Array.from(sealText).slice(0, 4).length) * 0.92),
                              fontWeight: 700, fontFamily, lineHeight: 1.05, opacity: 0.92,
                            }}
                          >
                            {Array.from(sealText).slice(0, 4).map((ch, idx) => (
                              <span key={idx}>{ch}</span>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })()}
                {/* 平台安全区（批2-8：按步5目标平台，多选可切换，带图例） */}
                {showSafeZone && (() => {
                  const targetId = targetPlatforms.length > 0
                    ? targetPlatforms[Math.min(safeZoneIdx, targetPlatforms.length - 1)]
                    : null;
                  const targetSpec = targetId
                    ? COVER_PLATFORMS.find((spec) => spec.id === targetId)
                    : null;
                  const sz = activeStylePreset?.platform_spec?.safe_zone;
                  const topPct = sz?.top_pct ?? 6;
                  const bottomPct = sz?.bottom_pct ?? 8;
                  const leftPct = sz?.left_pct ?? 6;
                  const rightPct = sz?.right_pct ?? 6;
                  const isFeilu = targetId === 'feilu'
                    || (!targetId && activeStylePreset?.platform_id === 'feilu');
                  const platformLabel = targetSpec?.name
                    || activeStylePreset?.platform_name
                    || '当前预设平台';
                  return (
                    <div data-testid="cover-safe-zone" style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}>
                      <div
                        style={{
                          position: 'absolute',
                          top: `${topPct}%`,
                          bottom: `${bottomPct}%`,
                          left: `${leftPct}%`,
                          right: `${rightPct}%`,
                          border: '2px dashed var(--ds-accent)',
                          borderRadius: 4,
                        }}
                      />
                      {isFeilu && (
                        <div
                          style={{
                            position: 'absolute',
                            top: 0,
                            left: 0,
                            right: 0,
                            height: '42%',
                            borderBottom: '2px dashed var(--ds-status-warning)',
                          }}
                        />
                      )}
                      <div
                        data-testid="cover-safe-zone-legend"
                        style={{
                          position: 'absolute', left: 6, bottom: 6, maxWidth: '92%',
                          padding: '3px 8px', borderRadius: 6, fontSize: 11,
                          background: 'var(--ds-surface)', color: 'var(--ds-text-primary)',
                          border: '1px solid var(--ds-border)', pointerEvents: 'auto',
                          display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap',
                        }}
                      >
                        <span>
                          {platformLabel} 安全区：上{topPct}% 下{bottomPct}% 左{leftPct}% 右{rightPct}%
                          {isFeilu ? '；黄线为左上 Logo 区/标题避让（上42%）' : ''}
                        </span>
                        {targetPlatforms.length > 1 && (
                          <Select
                            size="small"
                            value={Math.min(safeZoneIdx, targetPlatforms.length - 1)}
                            onChange={setSafeZoneIdx}
                            style={{ width: 92 }}
                            options={targetPlatforms.map((id, idx) => ({
                              value: idx,
                              label: COVER_PLATFORMS.find((spec) => spec.id === id)?.shortName || id,
                            }))}
                          />
                        )}
                      </div>
                    </div>
                  );
                })()}
                {/* 生成中覆盖层（批3-13：保留上一张预览，可取消，无假进度） */}
                {generating && (
                  <div
                    data-testid="cover-generating-overlay"
                    style={{
                      position: 'absolute', left: 10, right: 10, bottom: 10,
                      padding: '8px 12px', borderRadius: 8,
                      background: 'var(--ds-surface)', border: `1px solid ${s.panelBorder}`,
                      display: 'flex', alignItems: 'center', gap: 10, fontSize: 12,
                      color: s.textPrimary, boxShadow: 'var(--ds-shadow-sm)',
                    }}
                  >
                    <Spin size="small" />
                    <span style={{ flex: 1 }}>
                      {batchProgress
                        ? `正在生成第 ${batchProgress.current}/${batchProgress.total} 张候选封面…已耗时 ${genElapsedSec} 秒`
                        : `正在生成封面…已耗时 ${genElapsedSec} 秒`}
                      {' · '}
                      {selectedModel === 'sd-server-local'
                        ? '本地生图通常 20~90 秒'
                        : '云端生图耗时随模型而定'}
                    </span>
                    <Button size="small" danger onClick={cancelGenerate} data-testid="cover-generate-cancel">
                      取消生成
                    </Button>
                  </div>
                )}
              </div>
              {/* 晋江零 AI 合规栏：一键复制字体登记 + 导出 200×280 晋江标准尺寸 */}
              {isZeroAiPreset && activeStylePreset && (
                <div
                  style={{
                    width: '100%',
                    maxWidth: 480,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                    flexWrap: 'wrap',
                    padding: '6px 10px',
                    borderRadius: 8,
                    border: `1px solid ${s.panelBorder}`,
                    background: 'var(--ds-surface-subtle)',
                  }}
                >
                  <Text style={{ fontSize: 11, color: s.textSecondary }}>
                    晋江零 AI 合规 · 字体：{activeStylePreset.typography?.font_name || '思源宋体'}
                  </Text>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <Button
                      size="small"
                      type="text"
                      icon={<CopyOutlined />}
                      style={{ fontSize: 11, paddingInline: 6 }}
                      onClick={async () => {
                        const txt = buildJinjiangFontRegistryText(activeStylePreset, titleText);
                        try {
                          await navigator.clipboard.writeText(txt);
                          message.success('已复制晋江后台字体登记信息');
                        } catch {
                          message.info(txt);
                        }
                      }}
                    >
                      复制字体登记
                    </Button>
                    <Button
                      size="small"
                      type="default"
                      icon={<DownloadOutlined />}
                      style={{ fontSize: 11 }}
                      onClick={async () => {
                        if (!currentImage) return;
                        try {
                          // 与其它下载同一条体积闸门：200×280 + ≤500KB，超限自动转 JPEG 压档
                          const { items, failures } = await runMultiPlatformCoverExportZip(
                            {
                              imageUrl: currentImage,
                              fileBaseName: `晋江标准_200x280_${(titleText || 'cover').replace(/[\\/:*?"<>|]/g, '')}`,
                              platforms: ['jinjiang'],
                              // 与其它导出同一口径：书名/作者叠字必须烧进导出图，
                              // 否则预览有字、导出的 200×280 没字（paint 内部会跳过已烧字图）
                              paint: paintOverlayToCanvas,
                            },
                            browserCoverExportIo,
                          );
                          if (failures.length > 0 || items.length === 0) throw new Error('晋江导出失败');
                          if (items[0].stillOver) {
                            message.warning('已导出 200×280，但仍超过晋江 500KB 上限，建议精简画面细节');
                          } else {
                            message.success('已导出 200×280 晋江官方标准尺寸');
                          }
                        } catch (err) {
                          console.warn('[cover] 晋江 200x280 导出失败', err);
                          message.error('导出失败，请稍后重试');
                        }
                      }}
                    >
                      导出 200×280
                    </Button>
                  </div>
                </div>
              )}
              {/* 本次实际提示词：中英两行对照（T-280）。后端回 prompt_used 才渲染，不留空壳 */}
              {promptUsed && (
                <div
                  data-testid="cover-prompt-used"
                  style={{
                    width: '100%', maxWidth: 480, textAlign: 'left',
                    border: `1px solid ${s.panelBorder}`, borderRadius: 8,
                    background: 'var(--ds-surface-subtle)',
                    padding: '8px 10px', boxSizing: 'border-box',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    <Text strong style={{ fontSize: 12, color: s.textPrimary }}>
                      {COVER_PROMPT_USED_TITLE}
                    </Text>
                    <Text style={{ fontSize: 11, color: s.textSecondary }}>
                      {COVER_PROMPT_USED_LANG_HINT}
                    </Text>
                    <Button
                      size="small" type="text"
                      data-testid="cover-prompt-used-copy-en"
                      style={{ paddingInline: 4, fontSize: 11 }}
                      onClick={() => void copyPromptRow('en')}
                    >
                      {copiedPrompt === 'en' ? COVER_PROMPT_COPIED : COVER_PROMPT_COPY_EN}
                    </Button>
                    {promptUsedZh && (
                      <Button
                        size="small" type="text"
                        data-testid="cover-prompt-used-copy-zh"
                        style={{ paddingInline: 4, fontSize: 11 }}
                        onClick={() => void copyPromptRow('zh')}
                      >
                        {copiedPrompt === 'zh' ? COVER_PROMPT_COPIED : COVER_PROMPT_COPY_ZH}
                      </Button>
                    )}
                    <Button
                      type="link" size="small"
                      data-testid="cover-prompt-used-toggle"
                      style={{ paddingInline: 2, fontSize: 11, marginLeft: 'auto' }}
                      onClick={() => setPromptUsedOpen((v) => !v)}
                    >
                      {COVER_PROMPT_USED_TOGGLE(promptUsedOpen)}
                    </Button>
                  </div>
                  {/* 第一行：英文原文（等宽，可折叠——长串默认不占地方） */}
                  {promptUsedOpen && (
                    <Text
                      data-testid="cover-prompt-used-text"
                      style={{
                        display: 'block', marginTop: 6, fontSize: 11, lineHeight: 1.6,
                        color: s.textSecondary, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                        fontFamily: 'var(--ds-font-mono)',
                        maxHeight: 160, overflowY: 'auto',
                      }}
                    >
                      {promptUsed}
                    </Text>
                  )}
                  {/* 第二行：中文对照（常显；后端没给就不编假翻译） */}
                  {promptUsedZh && (
                    <Text
                      data-testid="cover-prompt-used-zh"
                      style={{
                        display: 'block', marginTop: 6, fontSize: 11, lineHeight: 1.6,
                        color: s.textPrimary, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                      }}
                    >
                      {promptUsedZh}
                    </Text>
                  )}
                </div>
              )}
              {previewRecord && (
                <Tooltip
                  title={(previewRecord as any).concept_title ? `方案：${(previewRecord as any).concept_title}` : `提示词：${previewRecord.prompt}`}
                  placement="bottom"
                >
                  <Text
                    style={{ color: s.textSecondary, fontSize: 12, maxWidth: 480, textAlign: 'center', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}
                  >
                    {(previewRecord as any).concept_title ? `方案：${(previewRecord as any).concept_title}` : `提示词：${previewRecord.prompt}`}
                  </Text>
                </Tooltip>
              )}
            </div>
          ) : (
            generating ? (
              <div style={{ margin: 'auto', textAlign: 'center' }} data-testid="cover-generating-empty">
                <Spin />
                <div style={{ marginTop: 10, color: s.textPrimary, fontSize: 13 }}>
                  正在生成封面…已耗时 {genElapsedSec} 秒
                </div>
                <Button size="small" danger style={{ marginTop: 10 }} onClick={cancelGenerate}>
                  取消生成
                </Button>
              </div>
            ) : (
              <div style={{ margin: 'auto' }}><EmptyState icon="image" title="还没有封面" description="在右侧按步骤配置后点击「生成封面」" /></div>
            )
          )}
        </div>
      </div>

      {/* ============ 右：配置区（宽度可拖，T-230） ============ */}
      <div
        data-testid="cover-param-panel"
        style={{
          ...panelStyle,
          position: 'relative',
          width: effectiveParamWidth,
          flexShrink: 0,
          minWidth: 0,
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          boxSizing: 'border-box',
        }}
      >
        <CoverParamResizeHandle
          width={effectiveParamWidth}
          viewportWidth={viewportWidth}
          onChange={commitParamWidth}
          onReset={resetParamWidth}
        />
        <div
          data-testid="cover-param-scroll"
          style={{
            flex: 1,
            minHeight: 0,
            overflowY: 'auto',
            overflowX: 'hidden',
            // 统一内边距 + 底部安全区：最后一屏内容不贴死底边，也不被右下角悬浮球压住
            padding: 10,
            paddingBottom: COVER_PARAM_SAFE_BOTTOM,
            boxSizing: 'border-box',
          }}
        >
        {panelHeader(<SettingOutlined />, '封面参数')}

        {/* 形态二选一：sticky 在滚动区顶部，切换时视口不动、控件始终在手边（T-274） */}
        <CoverApproachSwitch approach={approach} onChange={switchApproach} theme={s} />

        <CoverStepSection step={1} title="作品与模型" summary={imageModels.length === 0 ? '未配置生图模型' : (imageModels.find((m) => m.id === selectedModel)?.name || '已配置')} open={openCoverStep === 'model'} onToggle={() => toggleCoverStep('model')}>
        {/* 作品与模型（T-319）：切换器之后第一块——先确认画谁/用哪个模型，再谈怎么写 */}
        {/* 作品与模型 */}
        <div style={groupStyle} data-testid="cover-group-novel-model">

          {/* 作品选择（同步书架）。内嵌进「作品设置」时隐藏：当前作品由该页给定，
              再让用户选一次既多余又容易选到别的书，生成结果会落到错误的作品上 */}
          {!novelId && (
            <div style={{ marginBottom: 12 }}>
              <Text style={labelStyle}>作品</Text>
              <Select
                size="small" style={{ width: '100%' }} placeholder="选择作品"
                value={selectedNovel} onChange={setSelectedNovel}
                showSearch filterOption={pinyinFilterOption}
                options={shelfNovels.map((n) => ({ label: n.title || '未命名作品', value: n.id }))}
                suffix={<BookOutlined />}
              />
            </div>
          )}

          {/* 隐藏文件选择框：上传本地无字底图直接叠加书名排版 */}
          <input
            ref={baseCoverInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            style={{ display: 'none' }}
            onChange={handleBaseCoverFileChange}
          />

          {/* 模型选择（晋江零 AI 预设无需生图模型；其余支持云端生图 API、本地 sd-server 与上传底图直接排版） */}
          <div style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
              <Text style={{ ...labelStyle, marginBottom: 0 }}>生图模型</Text>
              {imageModels.length > 0 && (
                <Button
                  size="small"
                  type="link"
                  icon={<UploadOutlined />}
                  data-testid="cover-upload-base-btn"
                  style={{ padding: 0, height: 18, fontSize: 11 }}
                  onClick={() => baseCoverInputRef.current?.click()}
                >
                  上传图片排版
                </Button>
              )}
            </div>
            {isZeroAiPreset ? (
              <div
                style={{
                  border: '1px solid var(--ds-border-subtle)',
                  borderRadius: 8,
                  background: 'var(--ds-surface-subtle)',
                  padding: '8px 10px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 6,
                }}
              >
                <Text style={{ fontSize: 12, color: s.textPrimary }}>
                  纯排版封面（不用 AI 生图）
                </Text>
                <Tag color="success" style={{ margin: 0, fontSize: 11 }}>
                  晋江合规
                </Tag>
              </div>
            ) : imageModels.length === 0 ? (
              <div style={{
                border: '1px dashed var(--ds-border-subtle)',
                borderRadius: 10,
                background: 'var(--ds-surface-subtle)',
                padding: '14px 12px',
                display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8,
              }}>
                <div style={{
                  width: 40, height: 40, borderRadius: '50%',
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  background: 'var(--ds-accent-subtle)',
                  color: s.accent, fontSize: 18,
                }}>
                  <PictureOutlined />
                </div>
                <Text strong style={{ fontSize: 13, color: s.textPrimary }}>还没配置生图模型</Text>
                <div style={{ fontSize: 11, color: s.textSecondary, lineHeight: 1.7, maxWidth: 300 }}>
                  <div>现在缺：</div>
                  {coverMissing.missing.map((m) => (
                    <div key={m}>· {m}</div>
                  ))}
                  <div>补齐任一路径即可 AI 生图；也可以先上传图片排版。</div>
                </div>
                {sdFixMsg && (
                  <div role="status" style={{ fontSize: 11, color: s.textSecondary, lineHeight: 1.6, maxWidth: 300 }}>
                    {sdFixMsg}
                  </div>
                )}
                <Button
                  type="primary" size="small" block
                  icon={<ThunderboltOutlined />}
                  loading={sdFixing}
                  onClick={() => void handleCoverModelFix()}
                >
                  {coverMissing.actionLabel}
                </Button>
                <div style={{ display: 'flex', gap: 6, width: '100%', marginTop: 2 }}>
                  <Button
                    size="small" style={{ flex: 1 }}
                    icon={<SettingOutlined />}
                    onClick={() => navigate('/ai/models', { state: { from: 'cover-studio' } })}
                  >
                    配置云端生图
                  </Button>
                  <Button
                    size="small" style={{ flex: 1 }}
                    icon={<SettingOutlined />}
                    onClick={() => navigate('/settings/local-engine')}
                  >
                    本地引擎设置
                  </Button>
                </div>
                <Button
                  size="small"
                  block
                  icon={<UploadOutlined />}
                  onClick={() => baseCoverInputRef.current?.click()}
                >
                  上传图片排版
                </Button>
              </div>
            ) : (
              <Select
                size="small" style={{ width: '100%' }} placeholder="选择模型"
                value={selectedModel} onChange={setSelectedModel}
                options={imageModels.map((m) => ({ label: m.name || m.model, value: m.id }))}
                suffix={<RobotOutlined />}
              />
            )}
          </div>

          {/* 风格分析模型选择：仅在存在可用视觉模型时展示，无模型时不占空间 */}
          {visionModels.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 4 }}>
                <Text style={{ ...labelStyle, marginBottom: 0 }}>参考图分析</Text>
                <Tooltip title="用于分析参考图的画风与构图">
                  <QuestionCircleOutlined style={{ fontSize: 12, color: s.textSecondary, cursor: 'help' }} />
                </Tooltip>
              </div>
              {visionModels.length === 1 ? (
                <Text data-testid="cover-analysis-model-name" style={{ fontSize: 12, color: s.textSecondary }}>
                  {(() => {
                    const m = visionModels[0];
                    const isLocal = m.provider === 'local' || m.provider === 'ollama'
                      || /localhost|127\.0\.0\.1/.test(m.baseUrl || '')
                      || (m.name || '').includes('本地');
                    if (isLocal && sdStatus && !sdStatus.running) {
                      return `已配置：${m.name || m.model}（本地视觉模型未启动，点分析可能失败，可改用色彩估算）`;
                    }
                    return `已配置：${m.name || m.model}（${isLocal ? '本地' : '云端'}，点分析时验证可用性）`;
                  })()}
                </Text>
              ) : (
                <Select
                  size="small" style={{ width: '100%' }} placeholder="选择分析模型"
                  data-testid="cover-analysis-model-select"
                  value={analysisModel} onChange={handleAnalysisModelChange}
                  options={visionModels.map((m) => ({ label: m.name || m.model, value: m.id }))}
                  suffix={<RobotOutlined />}
                />
              )}
            </div>
          )}
        </div>

        </CoverStepSection>

        <CoverStepSection step={2} title={approach === 'prompt' ? '画面描述' : '参考图'} summary={approach === 'prompt' ? (prompt.trim() ? '已写描述' : '留空自动生成') : `${refImages.filter(Boolean).length} 张参考图`} open={openCoverStep === 'describe'} onToggle={() => toggleCoverStep('describe')}>
        {/* 专属块（T-319）：切换器 → 作品与模型 → **本形态专属块** → 封面文字。
            写描述形态给提示词块（用参考图没有提示词输入框，T-274）；两形态互斥渲染，永远只有一份。 */}
        {approach === 'prompt' && (
          <CoverPromptBlock
            prompt={prompt}
            negativePrompt={negativePrompt}
            prefill={promptFromRanking}
            open={promptOpen}
            negativeOpen={negativeOpen}
            theme={s}
            onPromptChange={setPrompt}
            onNegativeChange={setNegativePrompt}
            onToggleOpen={togglePromptOpen}
            onToggleNegative={() => setNegativeOpen((v) => !v)}
            onClearPrefill={clearPrefilledPrompt}
            onAiWritePrompt={() => void handleAiWritePrompt()}
            aiWritingPrompt={aiWritingPrompt}
          />
        )}

        {/* 专属块（T-319）：用参考图形态给参考图块，位置与提示词块完全一致。
            分析状态区是参考图区第一块（T-280），只读描述卡是边注、排在两槽位之后（T-320）。 */}
        {approach === 'reference' && (
          <>
            {(hasRefImage || analysisState !== 'idle') && (
              <CoverAnalysisStateBlock
                theme={s}
                state={analysisState}
                elapsedSeconds={analysisElapsed}
                hasImage={hasRefImage}
                source={analysisState === 'failed' ? analysisAttemptSource : v2StyleSource}
                sourceLabel={analysisState === 'failed' ? undefined : v2StyleSourceLabel || undefined}
                failureMessage={analysisState === 'failed' ? analyzeFailureCopyOf(analysisFailure).message : undefined}
                failureAction={analysisState === 'failed' ? analyzeFailureCopyOf(analysisFailure).action : undefined}
                onAnalyze={() => runAnalysisFromState('vision')}
                onCancel={cancelAnalysis}
                onRetry={() => runAnalysisFromState(analysisAttemptSource === 'color_stats' ? 'color_stats' : 'vision')}
              />
            )}
            <CoverReferenceBlock
              refImages={refImages}
              theme={s}
              canAnalyzeImage={canAnalyzeImage}
              analyzing={styleAnalysisLoading}
              onUpload={handleRefUploadAt}
              onOpenPicker={openCoverPicker}
              onClearSlot={clearRefSlot}
              onAnalyzeBoth={() => void handlePairAnalysis()}
              onAnalyzeColorStats={() => void handleStyleAnalysis(refImages[0], 'color_stats')}
              toDisplayUrl={toDisplayUrl}
            />
            {v2Style && (
              <CoverAnalysisResultCard
                style={v2Style}
                composition={v2Composition}
                source={v2StyleSource}
                sourceLabel={v2StyleSourceLabel || undefined}
                revealToken={analysisRevealToken}
              />
            )}
          </>
        )}

        </CoverStepSection>

        <CoverStepSection step={3} title="封面文字" summary={showTitle ? (titleText.trim() || '未填书名') : '不显示文字'} open={openCoverStep === 'text'} onToggle={() => toggleCoverStep('text')}>
        {/* 封面文字：紧跟本形态专属块——每次生成都要看一眼/可能改，不该埋在滑杆后面（T-266） */}
        <div style={groupStyle} data-testid="cover-group-cover-text">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
            <Text style={{ ...groupTitleStyle, marginBottom: 0 }}>显示书名与作者名</Text>
            <Switch size="small" data-testid="cover-title-toggle" checked={showTitle} onChange={setShowTitle} />
          </div>

          {showTitle && (
            <>
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>书名</Text>
                <Input
                  size="small" placeholder="输入书名"
                  data-testid="cover-title-input"
                  value={titleText} onChange={(e) => setTitleText(e.target.value)}
                  allowClear
                />
                <Text style={{ display: 'block', marginTop: 3, fontSize: 10, color: s.textSecondary }}>
                  只改封面上的字，不改作品名；作者名留空则封面不显示署名。
                </Text>
                {/* 缩略图可读性：只为「真的看不清」说一句，达标就闭嘴 */}
                {titleText.trim() && !titleReadability.ok && (
                  <Text
                    data-testid="cover-title-thumb-hint"
                    data-min-font={Math.ceil(titleReadability.minCanvasFontPx)}
                    style={{ display: 'block', marginTop: 4, fontSize: 10, color: s.accent }}
                  >
                    {COVER_READABILITY_TOO_SMALL(titleReadability.minCanvasFontPx)}
                  </Text>
                )}
                {titleText.trim() && titleReadability.ok && titleReadability.lines >= 3 && (
                  <Text
                    data-testid="cover-title-thumb-hint-lines"
                    style={{ display: 'block', marginTop: 4, fontSize: 10, color: s.accent }}
                  >
                    {COVER_READABILITY_TOO_MANY_LINES}
                  </Text>
                )}
              </div>
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>{COVER_TITLE_FONT_LABEL}</Text>
                <InputNumber
                  size="small" style={{ width: '100%' }} min={8} max={600}
                  data-testid="cover-title-font-input"
                  value={titleFontPx ?? undefined}
                  placeholder="留空自动"
                  onChange={(v) => setTitleFontPx(typeof v === 'number' ? v : null)}
                />
              </div>
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>分层小字（书名上方一行，可选）</Text>
                <Input
                  size="small" placeholder="如：都市高武 · 热血升级"
                  data-testid="cover-subtitle-input"
                  value={subtitleText} onChange={(e) => setSubtitleText(e.target.value)}
                  allowClear
                />
              </div>
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>作者名</Text>
                <Input
                  size="small" placeholder="输入作者名（可选）"
                  data-testid="cover-author-input"
                  value={authorText} onChange={(e) => setAuthorText(e.target.value)}
                  allowClear
                />
              </div>
              <div style={{ marginBottom: 10, display: 'flex', gap: 8, alignItems: 'flex-end' }}>
                <div style={{ flex: 1 }}>
                  <Text style={labelStyle}>书名角标 / 标签（可选）</Text>
                  <Input
                    size="small"
                    placeholder="如：热推 / 完结 / 精品"
                    maxLength={12}
                    data-testid="cover-label-input"
                    value={labelText}
                    onChange={(e) => setLabelText(e.target.value)}
                    allowClear
                  />
                </div>
                <Tooltip title="晋江/古风常用竖排书名排版">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, paddingBottom: 3 }}>
                    <Switch
                      size="small" checked={verticalLayout}
                      onChange={(v) => { setVerticalLayout(v); setPresetLayoutOverride(''); }}
                    />
                    <Text style={{ fontSize: 11, color: s.textSecondary }}>竖排</Text>
                  </div>
                </Tooltip>
              </div>
              <div style={{ marginBottom: 10, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <div style={{ flex: '1 1 120px', minWidth: 0 }}>
                  <Text style={labelStyle}>印章小字（右下角，可选）</Text>
                  <Input
                    size="small" placeholder="如：精品"
                    maxLength={4}
                    data-testid="cover-seal-input"
                    value={sealText} onChange={(e) => setSealText(e.target.value)}
                    allowClear
                  />
                </div>
                <div style={{ flex: 1.4 }}>
                  <Text style={labelStyle}>叠字字体</Text>
                  <Select
                    size="small" style={{ width: '100%' }}
                    data-testid="cover-font-select"
                    value={fontId}
                    onChange={setFontId}
                    options={COVER_FONT_OPTIONS.map((opt) => ({
                      value: opt.id,
                      label: `${opt.name}${opt.id === 'system' ? '' : fontInstalled[opt.id] ? '（已装）' : '（未装）'}`,
                    }))}
                  />
                </div>
              </div>
              {fontId !== 'system' && !fontInstalled[fontId] && (
                <div style={{ marginBottom: 10, fontSize: 11, color: s.textSecondary, lineHeight: 1.6 }}>
                  {coverFontById(fontId).note}。当前未检测到该字体，预览/导出回退近似字体。
                  {coverFontById(fontId).webCssUrl ? (
                    <Button
                      size="small" type="link" style={{ padding: '0 4px', height: 18, fontSize: 11 }}
                      data-testid="cover-font-load"
                      onClick={async () => {
                        const ok = await loadCoverWebFont(coverFontById(fontId));
                        setFontInstalled((prev) => ({ ...prev, [fontId]: ok }));
                        message[ok ? 'success' : 'warning'](
                          ok ? '字体已在线加载（不下载进仓库）' : '在线加载失败，请检查网络或系统安装该字体',
                        );
                      }}
                    >
                      在线加载（Google Fonts）
                    </Button>
                  ) : '请在系统安装该字体后刷新页面。'}
                </div>
              )}
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>画面质感叠加</Text>
                <Segmented
                  size="small"
                  block
                  value={texturePreset}
                  onChange={(v) => setTexturePreset(v as 'none' | 'paper' | 'grain' | 'bokeh')}
                  options={[
                    { label: '无', value: 'none' },
                    { label: '纸纹', value: 'paper' },
                    { label: '颗粒', value: 'grain' },
                    { label: '光斑', value: 'bokeh' },
                  ]}
                />
              </div>
              {titleZoneCheck && titleZoneCheck.legibility !== 'good' && (
                <div
                  style={{
                    marginBottom: 10,
                    padding: '6px 8px',
                    borderRadius: 6,
                    fontSize: 11,
                    background: s.softBg,
                    border: `1px solid ${s.panelBorder}`,
                    color: s.textSecondary,
                  }}
                >
                  {titleZoneCheck.hint}
                </div>
              )}
              <div style={{ marginBottom: 10 }}>
                <Text style={labelStyle}>位置</Text>
                <div data-testid="cover-title-position">
                  <Segmented size="small" block value={titlePosition}
                    onChange={(v) => { setTitlePosition(v as any); setPresetLayoutOverride(''); }}
                    options={[
                      { label: '顶部', value: 'top' },
                      { label: '居中', value: 'center' },
                      { label: '底部', value: 'bottom' },
                    ]}
                  />
                </div>
              </div>
              {/* 封面文字配色与可读性 */}
              <CoverTextStyleBlock
                theme={s}
                value={coverTextStyle}
                onChange={patchCoverTextStyle}
              />
            </>
          )}
        </div>

        {/* 当前形态的状态：两档各说各的，不共用一套措辞 */}
        <div
          data-testid="cover-approach-status"
          style={{
            marginBottom: 12, padding: '8px 10px', borderRadius: 8,
            background: s.softBg, border: '1px solid ' + s.panelBorder, fontSize: 11,
          }}
        >
          <Text strong style={{ fontSize: 11, color: s.accent }}>
            {approach === 'prompt' ? COVER_APPROACH_PROMPT : COVER_APPROACH_REFERENCE}
          </Text>
          <div style={{ marginTop: 5, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {approach === 'prompt' ? (
              <Tag color={handWrittenPrompt ? 'green' : 'orange'}>
                {handWrittenPrompt ? COVER_STATUS_PROMPT_FILLED : COVER_STATUS_PROMPT_EMPTY}
              </Tag>
            ) : (
              <>
                <Tag color={refImages.some(Boolean) ? 'green' : 'orange'}>
                  {COVER_STATUS_REF_COUNT(refImages.filter(Boolean).length)}
                </Tag>
                <Tag color={v2Style ? 'green' : 'orange'}>
                  {v2Style ? COVER_STATUS_STYLE_DONE : COVER_STATUS_STYLE_TODO}
                </Tag>
                <Tag color={v2Composition ? 'green' : 'orange'}>
                  {v2Composition ? COVER_STATUS_COMP_DONE : COVER_STATUS_COMP_TODO}
                </Tag>
              </>
            )}
          </div>
        </div>

        {approach === 'reference' && (
          <div data-testid="cover-ref-weight-block" style={{ marginTop: 4, marginBottom: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 5, minWidth: 0 }}>
                <Text style={{ ...labelStyle, marginBottom: 0, minWidth: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>贴近参考图程度</Text>
                <Tooltip title="越高越贴近参考封面的人物造型、服装、背景与场景；80% 以上会强约束同款布局">
                  <QuestionCircleOutlined style={{ fontSize: 12, color: s.textSecondary, cursor: 'help', flexShrink: 0 }} />
                </Tooltip>
              </div>
              <Text style={{ fontSize: 11, color: s.textSecondary, flexShrink: 0, whiteSpace: 'nowrap', minWidth: 36, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{Math.round(refWeight * 100)}%</Text>
            </div>
            <Slider
              min={0}
              max={1}
              step={0.05}
              value={refWeight}
              onChange={setRefWeight}
              tooltip={{ formatter: (v) => String(Math.round((v || 0) * 100)) + '%' }}
            />
          </div>
        )}

        </CoverStepSection>

        <CoverStepSection step={4} title="风格与参数" summary={activeStylePreset ? `${activeStylePreset.platform_name || ''} ${activeStylePreset.label}`.trim() : '默认风格'} open={openCoverStep === 'style'} onToggle={() => toggleCoverStep('style')}>
          {/* 风格预设（独立于参考图） */}
          <div style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <Text style={labelStyle}>风格预设</Text>
              {approach === 'reference' && (
                <Button size="small" type="link" style={{ padding: 0, height: 18, fontSize: 11 }} onClick={() => setTrainOpen(true)}>
                  提取风格
                </Button>
              )}
            </div>
            {/* T-236：预设的视觉细节已在卡片悬停提示里，这里不再单独占一行说明 */}
            <StylePresetPicker
              presets={stylePresets}
              loadError={stylePresetsError}
              onRetryLoad={() => setStylePresetsReload((v) => v + 1)}
              value={stylePreset}
              onChange={(id) => { setStylePreset(id); applyPresetTypography(stylePresets.find((p) => p.id === id)); }}
            />
          </div>

          {/* 高级参数折叠区（默认已优化：避免新手误调强度/种子把画面调崩） */}
          <div style={{ ...groupStyle, padding: '8px 12px', marginBottom: 12 }} data-testid="cover-group-advanced">
            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              style={{
                width: '100%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                background: 'transparent',
                border: 'none',
                padding: 0,
                cursor: 'pointer',
                color: s.textSecondary,
                fontSize: 11,
                fontWeight: 600,
              }}
            >
              <span>生成参数（可不调）</span>
              {advancedOpen ? <UpOutlined style={{ fontSize: 10 }} /> : <DownOutlined style={{ fontSize: 10 }} />}
            </button>
            {advancedOpen && (
              <div style={{ marginTop: 10 }}>
                {/* 风格强度：构图参考不锁画风，隐藏这一项 */}
                {creationMode !== 'comp_reference' && (
                  <div style={{ marginBottom: 12 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <Text style={labelStyle}>风格明显程度</Text>
                      <Text style={{ fontSize: 11, color: s.textSecondary, minWidth: 36, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{Math.round(styleStrength * 100)}%</Text>
                    </div>
                    <Slider
                      min={0.2}
                      max={1}
                      step={0.1}
                      value={styleStrength}
                      onChange={setStyleStrength}
                      tooltip={{ formatter: (v) => `${Math.round((v || 0) * 100)}%` }}
                    />
                  </div>
                )}

                {/* 种子：固定后可复现同一张图 */}
                <div style={{ marginBottom: 12 }}>
                  <Text style={labelStyle}>复现编号（想再出同一张图时用）</Text>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <InputNumber
                      size="small"
                      style={{ flex: 1 }}
                      min={0}
                      max={2147483647}
                      value={seed}
                      onChange={(v) => setSeed(typeof v === 'number' ? v : undefined)}
                      placeholder="随机"
                    />
                    <Switch
                      size="small"
                      checked={lockSeed}
                      onChange={setLockSeed}
                      checkedChildren="锁定"
                      unCheckedChildren="随机"
                    />
                  </div>
                  <Text style={{ display: 'block', marginTop: 4, fontSize: 10, color: s.textSecondary }}>
                    {lockSeed ? '已锁定：相同描述和风格能再出同一张图。' : '每次生成都不一样；锁定后能再出同一张图。'}
                  </Text>
                </div>

                {/* 生成质量 */}
                <div style={{ marginBottom: 4 }}>
                  <Text style={labelStyle}>图片清晰度</Text>
                  <Select size="small" style={{ width: '100%' }} value={quality} onChange={setQuality}
                    options={QUALITY_OPTIONS} />
                </div>
              </div>
            )}
          </div>

          {/* P2-1：AI 艺术总监（一键规划 4 个差异化视觉方向） */}
          <div
            style={{
              background: s.groupBg,
              borderRadius: 8,
              padding: '10px 12px',
              marginBottom: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <Text strong style={{ fontSize: 11.5, color: s.textPrimary }}>AI 艺术总监（4 方案）</Text>
              <Button
                size="small"
                icon={<RobotOutlined />}
                loading={directorLoading}
                data-testid="cover-director-button"
                onClick={() => void handleRunDirector()}
              >
                {concepts.length > 0 ? '重新规划' : '规划 4 个方向'}
              </Button>
            </div>
            {concepts.length === 0 ? (
              <Text style={{ fontSize: 10.5, color: s.textSecondary, display: 'block', lineHeight: 1.5 }}>
                先想 4 个画面方向，点选一个填入描述，再点下方生成封面。
              </Text>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                {concepts.slice(0, 4).map((c) => {
                  const active = selectedConcept?.concept_id === c.concept_id;
                  return (
                    <button
                      key={c.concept_id}
                      type="button"
                      onClick={() => handleApplyConcept(c)}
                      style={{
                        textAlign: 'left',
                        padding: '6px 8px',
                        borderRadius: 6,
                        cursor: 'pointer',
                        border: active ? `1.5px solid ${s.accent}` : `1px solid ${s.panelBorder}`,
                        background: active ? 'var(--ds-accent-subtle)' : s.panelBg,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 3,
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4 }}>
                        <Text strong style={{ fontSize: 11, color: s.textPrimary }} ellipsis>
                          {c.title}
                        </Text>
                        <Tag style={{ margin: 0, fontSize: 9.5 }}>{c.concept_type}</Tag>
                      </div>
                      <Text style={{ fontSize: 10, color: s.textSecondary, lineHeight: 1.35 }} ellipsis={{ tooltip: c.visual_story }}>
                        {c.visual_story}
                      </Text>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

        </CoverStepSection>

        <CoverStepSection step={5} title="平台与尺寸" summary={targetPlatforms.length > 0 ? targetPlatforms.map((id) => COVER_PLATFORMS.find((p) => p.id === id)?.shortName).filter(Boolean).join('、') : `手动 ${ratio}`} open={openCoverStep === 'platform'} onToggle={() => toggleCoverStep('platform')}>
          {/* 目标平台（T-278）：选了它，画布/比例/分辨率全部跟随，手调项整块不渲染 */}
          <CoverPlatformTargetsBlock
            selected={targetPlatforms}
            canvas={canvasChoice}
            theme={s}
            onChange={(next) => {
              setTargetPlatforms(next);
              // 批3-10：配色平台跟随目标平台首选（真源是步5）
              const first = next[0];
              if (first === 'fanqie' || first === 'qimao' || first === 'qidian' || first === 'feilu' || first === 'jinjiang') {
                setTextPlatform(first);
              }
            }}
          />

          {targetPlatforms.length === 0 && (
            <>
              {/* 可视化图片比例卡片（借鉴星月写作：一眼直观选择封面画幅） */}
              <div style={{ marginBottom: 12 }}>
                <Text style={labelStyle}>图片比例</Text>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 6 }}>
                  {RATIO_OPTIONS.map((opt) => {
                    const active = ratio === opt.value;
                    const parts = String(opt.value).split(':').map(Number);
                    const rw = parts[0] || 3;
                    const rh = parts[1] || 4;
                    const maxDim = 18;
                    const boxW = rw >= rh ? maxDim : Math.max(8, Math.round((rw / rh) * maxDim));
                    const boxH = rh >= rw ? maxDim : Math.max(8, Math.round((rh / rw) * maxDim));
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setRatio(opt.value as CoverRatio)}
                        style={{
                          display: 'flex',
                          flexDirection: 'column',
                          alignItems: 'center',
                          justifyContent: 'center',
                          gap: 4,
                          padding: '8px 4px',
                          borderRadius: 8,
                          cursor: 'pointer',
                          border: active ? `1.5px solid ${s.accent}` : `1px solid ${s.panelBorder}`,
                          background: active ? 'var(--ds-accent-subtle)' : s.softBg,
                          color: active ? s.accent : s.textPrimary,
                          fontSize: 11,
                          fontWeight: active ? 600 : 400,
                        }}
                      >
                        <span
                          style={{
                            width: boxW,
                            height: boxH,
                            borderRadius: 2,
                            border: `1.5px solid ${active ? s.accent : s.textSecondary}`,
                            display: 'inline-block',
                          }}
                        />
                        <span>{opt.label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 分辨率 */}
              <div style={{ marginBottom: 12 }}>
                <Text style={labelStyle}>分辨率</Text>
                <Select size="small" style={{ width: '100%' }} value={resolution} onChange={setResolution}
                  options={RESOLUTION_PRESETS[ratio].map((r) => ({ label: r.label, value: r.label }))} />
              </div>
            </>
          )}

          {/* 导出面板（T-278）：逐平台尺寸 / 裁切像素 / 缩放倍数 + 一键按各平台规范导出 */}
          <CoverExportPlanBlock
            plans={exportPlans}
            theme={s}
            verdict={exportOutcome ? { bytesLabel: humanBytes(exportOutcome.bytes), quality: exportOutcome.quality, stillOver: exportOutcome.stillOver } : null}
          />

        </CoverStepSection>

        {approach === 'reference' && selectedConcept && (
          <div style={{ marginTop: 6, padding: '6px 10px', background: s.softBg, borderRadius: 6, fontSize: 11 }}>
            <Text style={{ color: s.accent }}>{COVER_SELECTED_CONCEPT_LABEL}</Text>
            <Text style={{ color: s.textPrimary }}>{selectedConcept.title}</Text>
            <Text style={{ color: s.textSecondary, marginLeft: 4 }}>{selectedConcept.concept_type}</Text>
          </div>
        )}
        <div style={{ marginTop: 10, textAlign: 'center' }}>
          <Button type="text" size="small" icon={<ReloadOutlined />} onClick={clearCurrentForm}>
            {approach === 'prompt' ? COVER_CLEAR_PROMPT : COVER_CLEAR_REFERENCE}
          </Button>
        </div>
        </div>
        {/* 吸底操作栏（P1-5）：生成封面 + 一键出 4 张候选。
            挂在滚动区之外、面板底部常驻——任意滚动位置都完整可见，
            失败行/清空等滚动内容在它上方，不再把它顶出视口。 */}
        <div
          data-testid="cover-generate-dock"
          style={{
            flexShrink: 0,
            padding: '10px 88px 12px 10px',
            background: s.panelBg,
            borderTop: `1px solid ${s.panelBorder}`,
          }}
        >
        {/* T-451：失败常驻一行（toast 会消失，这一行不会）——哪一步不行 + 下一步做什么 */}
        {genFailure && (
          <div
            data-testid="cover-generate-failure"
            role="alert"
            style={{
              marginBottom: 8,
              padding: '8px 10px',
              borderRadius: 6,
              border: '1px solid ' + s.panelBorder,
              background: s.softBg,
              fontSize: 12,
              color: s.textPrimary,
              lineHeight: 1.6,
            }}
          >
            <div style={{ fontWeight: 600 }}>{genFailure.step}</div>
            <div style={{ color: s.textSecondary }}>{genFailure.next}</div>
          </div>
        )}
          <div style={{ display: 'flex', gap: 8 }}>
            <Button
              type="primary" block icon={<ThunderboltOutlined />} loading={generating && !batchProgress}
              disabled={generating || (imageModels.length === 0 && !isZeroAiPreset)}
              title={imageModels.length === 0 && !isZeroAiPreset ? '还没有能出图的模型，先在第 1 步配置，或用零 AI 预设排版导出' : undefined}
              data-testid="cover-generate-button"
              data-generate-route={generateRoute}
              onClick={() => void handleGenerate()}
              style={{ flex: 1, background: s.accent, borderColor: s.accent }}
            >
              {generating && !batchProgress
                ? COVER_GENERATING
                : isZeroAiPreset
                  ? '生成零 AI 排版封面'
                  : approach === 'reference' && selectedConcept
                    ? COVER_GENERATE_WITH_CONCEPT(selectedConcept.title)
                    : COVER_GENERATE_BUTTON}
            </Button>
            {!isZeroAiPreset && (
              <Tooltip title="一次生成 4 张不一样的候选封面，便于对比挑选">
                <Button
                  icon={<PictureOutlined />}
                  loading={Boolean(batchProgress)}
                  disabled={generating || imageModels.length === 0}
                  data-testid="cover-generate-batch4-button"
                  onClick={() => void handleGenerateBatch4()}
                >
                  {batchProgress ? `${batchProgress.current}/${batchProgress.total}` : '出 4 张'}
                </Button>
              </Tooltip>
            )}
          </div>
        </div>
      </div>

      {/* ============ 选封面弹窗（排行榜 / 封面收藏） ============ */}
      <Modal
        title="选择封面作为参考图"
        open={pickerOpen}
        onCancel={() => setPickerOpen(false)}
        footer={null}
        width={panelWidth(760)}
        styles={{ body: { padding: 16 } }}
      >
        <Segmented
          size="small" block value={pickerTab}
          onChange={(v) => setPickerTab(v as 'ranking' | 'favorites')}
          options={[
            { label: '排行榜', value: 'ranking' },
            { label: `封面收藏${favorites.length > 0 ? `（${favorites.length}）` : ''}`, value: 'favorites' },
          ]}
          style={{ marginBottom: 12 }}
        />

        {/* 排行榜：按男频/女频 + 榜单类型分类，记住上次浏览位置 */}
        {pickerTab === 'ranking' && (
          <>
            <Segmented
              size="small" block value={pickerCategory}
              onChange={(v) => { setPickerCategory(v as string); setPickerBooks([]); }}
              options={Object.entries(PICKER_TABS).map(([key, val]) => ({ label: val.label, value: key }))}
              style={{ marginBottom: 12 }}
            />
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <Text style={{ fontSize: 12, color: s.textSecondary, flexShrink: 0 }}>细分分类</Text>
              <Select
                size="small" style={{ flex: 1 }}
                value={pickerSubCategory}
                onChange={setPickerSubCategory}
                options={(PICKER_TABS[pickerCategory]?.categories || []).map((c) => ({ label: c, value: c }))}
                showSearch
                filterOption={pinyinFilterOption}
                placeholder="选择分类"
              />
            </div>
            {pickerLoading ? (
              <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
            ) : pickerBooks.length === 0 ? (
              <EmptyState size="compact" icon="trending" title="暂无榜单数据" description="请稍后重试" />
            ) : (
              <div
                ref={pickerScrollRef}
                onScroll={handlePickerScroll}
                style={{ maxHeight: '55vh', overflowY: 'auto', paddingRight: 4 }}
              >
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10 }}>
                  {pickerBooks.map((book) => {
                    const fav = isFavorite(book.bookId || book.id);
                    return (
                      <div
                        key={book.id}
                        onClick={() => handlePickCover(book)}
                        onDoubleClick={() => { if (book.coverUrl) usePickerCover(book, false); }}
                        title={`${book.name} · ${book.author}（单击选中，双击直接使用）`}
                        style={{
                          position: 'relative', cursor: 'pointer', borderRadius: 8, overflow: 'hidden',
                          border: `2px solid ${pickerSelected?.id === book.id ? s.accent : s.panelBorder}`,
                          background: s.panelBg,
                          transition: 'border-color 0.2s',
                          opacity: book.coverUrl ? 1 : 0.55,
                        }}
                        onMouseEnter={(e) => { (e.currentTarget as HTMLDivElement).style.borderColor = s.accent; }}
                        onMouseLeave={(e) => { (e.currentTarget as HTMLDivElement).style.borderColor = pickerSelected?.id === book.id ? s.accent : s.panelBorder; }}
                      >
                        {pickerSelected?.id === book.id && (
                          <div style={{
                            position: 'absolute', top: 4, left: 4, zIndex: DS_Z.control,
                            width: 20, height: 20, borderRadius: '50%',
                            background: s.accent, color: 'var(--ds-neutral-0)',
                            display: 'flex', alignItems: 'center', justifyContent: 'center',
                            boxShadow: 'var(--ds-shadow-sm)',
                          }}>
                            <CheckOutlined style={{ fontSize: 12 }} />
                          </div>
                        )}
                        <div style={{ position: 'absolute', top: 4, right: 4, zIndex: DS_Z.control }}>
                          <Tooltip title={fav ? '取消收藏' : '收藏封面'}>
                            <Button
                              type="text" size="small"
                              icon={fav ? <StarFilled style={{ color: 'var(--ds-warning)' }} /> : <StarOutlined />}
                              onClick={(e) => {
                                e.stopPropagation();
                                if (!book.coverUrl) { message.warning('该作品没有封面，无法收藏'); return; }
                                toggleFavorite({
                                  id: book.bookId || book.id,
                                  imageUrl: book.coverUrl,
                                  name: book.name,
                                  author: book.author || '',
                                  source: 'ranking',
                                  createdAt: Date.now(),
                                });
                              }}
                            />
                          </Tooltip>
                        </div>
                        {book.coverUrl ? (
                          <img
                            src={bookCoverSrc(book.coverUrl)}
                            alt={book.name}
                            loading="lazy"
                            style={{ width: '100%', aspectRatio: '3/4', objectFit: 'cover', display: 'block', background: 'var(--ds-canvas-secondary)' }}
                            onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                          />
                        ) : (
                          <div style={{ width: '100%', aspectRatio: '3/4', display: 'flex', alignItems: 'center', justifyContent: 'center', color: s.textSecondary, background: 'var(--ds-surface-secondary)' }}>
                            无封面
                          </div>
                        )}
                        <div style={{ padding: '6px 8px' }}>
                          <Text style={{ color: s.textPrimary, fontSize: 12, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {book.name}
                          </Text>
                          <Text style={{ color: s.textSecondary, fontSize: 11 }}>{book.author}</Text>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 选中后再确认，避免误点直接关闭弹窗；可一键提取风格 */}
            <div style={{
              display: 'flex', alignItems: 'center', gap: 10, marginTop: 12,
              paddingTop: 10, borderTop: `1px solid ${s.panelBorder}`,
            }}>
              {pickerSelected ? (
                <>
                  <img
                    src={bookCoverSrc(pickerSelected.coverUrl || '')}
                    alt={pickerSelected.name}
                    style={{ width: 34, height: 46, objectFit: 'cover', borderRadius: 4, background: 'var(--ds-canvas-secondary)' }}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Text style={{ display: 'block', fontSize: 12, color: s.textPrimary }} ellipsis>
                      《{pickerSelected.name}》
                    </Text>
                    <Text style={{ fontSize: 11, color: s.textSecondary }}>
                      {pickerSelected.author || '未知作者'} · 将作为风格/构图参考（不会传入生图模型）
                    </Text>
                    {!canAnalyzeImage && (
                      <Text data-testid="cover-picker-no-vision" style={{ fontSize: 11, color: s.textSecondary }}>
                        {COVER_ANALYZE_NO_VISION_REASON}
                      </Text>
                    )}
                  </div>
                  <Button size="small" onClick={() => usePickerCover(pickerSelected, false)}>
                    仅作参考
                  </Button>
                  <Button
                    size="small" type="primary" icon={<RobotOutlined />}
                    disabled={!canAnalyzeImage}
                    onClick={() => usePickerCover(pickerSelected, true)}
                  >
                    使用并分析风格
                  </Button>
                  {!canAnalyzeImage && (
                    <Button size="small" onClick={() => usePickerCover(pickerSelected, true, 'color_stats')}>
                      {COVER_ANALYZE_COLOR_STATS_BUTTON}
                    </Button>
                  )}
                </>
              ) : (
                <Text style={{ fontSize: 12, color: s.textSecondary }}>
                  单击封面选中，双击直接使用；选中后可点「使用并分析风格」自动提取风格
                </Text>
              )}
            </div>
          </>
        )}

        {/* 封面收藏：多选 */}
        {pickerTab === 'favorites' && (
          <>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
              <Text style={{ fontSize: 12, color: s.textSecondary }}>
                勾选后可一次使用多张收藏封面作为参考
              </Text>
              <Button
                type="primary" size="small" icon={<CheckSquareOutlined />}
                disabled={selectedFavIds.length === 0}
                onClick={handleUseFavorites}
                style={{ marginLeft: 'auto' }}
              >
                使用所选封面{selectedFavIds.length > 0 ? `（${selectedFavIds.length}）` : ''}
              </Button>
            </div>
            {favorites.length === 0 ? (
              <EmptyState size="compact" icon="image" title="暂无收藏封面" description="可在排行榜中点击星标收藏" />
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10 }}>
                {favorites.map((item) => {
                  const checked = selectedFavIds.includes(item.id);
                  return (
                    <div
                      key={item.id}
                      onClick={() => {
                        setSelectedFavIds((prev) => checked ? prev.filter((x) => x !== item.id) : [...prev, item.id]);
                      }}
                      title={`${item.name} · ${item.author}`}
                      style={{
                        position: 'relative', cursor: 'pointer', borderRadius: 8, overflow: 'hidden',
                        border: `1px solid ${checked ? s.accent : s.panelBorder}`, background: s.panelBg,
                        transition: 'border-color 0.2s',
                      }}
                    >
                      <div style={{ position: 'absolute', top: 4, left: 4, zIndex: DS_Z.control }}>
                        <Checkbox checked={checked} />
                      </div>
                      <div style={{ position: 'absolute', top: 4, right: 4, zIndex: DS_Z.control }}>
                        <Tooltip title="取消收藏">
                          <Button
                            type="text" size="small" danger icon={<DeleteOutlined />}
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleFavorite(item);
                              setSelectedFavIds((prev) => prev.filter((x) => x !== item.id));
                            }}
                          />
                        </Tooltip>
                      </div>
                      <img
                        src={toDisplayUrl(item.imageUrl)}
                        alt={item.name}
                        loading="lazy"
                        style={{ width: '100%', aspectRatio: '3/4', objectFit: 'cover', display: 'block', background: 'var(--ds-canvas-secondary)' }}
                        onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                      />
                      <div style={{ padding: '6px 8px' }}>
                        <Text style={{ color: s.textPrimary, fontSize: 12, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {item.name}
                        </Text>
                        <Text style={{ color: s.textSecondary, fontSize: 11 }}>{item.author}</Text>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </Modal>      <Modal
        title="用榜单封面提取风格"
        open={trainOpen}
        onCancel={() => setTrainOpen(false)}
        onOk={() => void handleTrainStyle()}
        okText="开始提取"
        confirmLoading={trainLoading}
        destroyOnHidden
      >
        <Text style={{ fontSize: 12, color: s.textSecondary }}>
          当前参考图 {refImages.length} 张。提取（像素统计，非模型训练）会得到：色彩/光影/质感（风格）、主体位置/景别/留白（构图）、标题区/字色/描边（文字排版）。
        </Text>
        <Input
          style={{ marginTop: 12 }}
          placeholder="给这个风格起名，例如：暗红电影感"
          value={trainName}
          onChange={(e) => setTrainName(e.target.value)}
          maxLength={30}
        />
      </Modal>

    </div>
  );
}
