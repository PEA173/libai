import { searchMatch } from '@/utils/pinyinSearch';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Dropdown,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  message as antdMessage,
} from 'antd';
import client, { aiClient, unwrapData } from '@/api/client';
import {
  MicroPluginHost,
  buildOfflineMicroPluginHtml,
  countPreviewStorageKeys,
  microPluginPermissionLabel,
  migratePreviewStorage,
  type MicroPluginContextHandlers,
  type MicroPluginRuntimeLog,
} from '@/components/plugins/MicroPluginHost';
import {
  MICRO_PLUGIN_SLOTS,
  MICRO_PLUGIN_SLOT_LABEL,
  normalizeSlots,
  type MicroPluginSlot,
} from '@/components/plugins/microPluginSlots';
import {
  buildNovelContextHandlers,
  fetchFirstChapterContext,
  formatBookTitle,
  stripBookTitleMarks,
} from '@/components/plugins/microPluginContextHandlers';
import { DS_Z } from '@/design-system/tokens/layers';
import { useNovelStore } from '@/stores/useNovelStore';

const { Text } = Typography;

interface StaticCheckItem {
  name: string;
  ok: boolean;
  detail: string;
}

interface StaticCheckBundle {
  passed: boolean;
  checks: StaticCheckItem[];
}

interface MicroPluginSummary {
  id: string;
  name: string;
  description: string;
  category: string;
  version: string;
  permissions?: string[];
  slots?: string[];
  builtin: boolean;
  /** 官方模板被手改、且已有新版出厂时的冲突明示（后端 builtin_conflict）；空=无冲突 */
  builtin_conflict?: string;
  builtin_update_available?: boolean;
  corrupted?: boolean;
  fileCount?: number;
  file_count?: number;
  hasHtml?: boolean;
  has_html?: boolean;
  updatedAt?: string;
  updated_at?: string;
}

interface MicroPluginHistoryItem {
  version: string;
  prompt: string;
  summary: string;
  checks?: StaticCheckItem[];
  passed?: boolean;
  hasSnapshot?: boolean;
  has_snapshot?: boolean;
  timestamp: string;
}

interface MicroPluginDetail extends MicroPluginSummary {
  html: string;
  files: string[];
  fileContents?: Record<string, string>;
  file_contents?: Record<string, string>;
  history: MicroPluginHistoryItem[];
  checks?: StaticCheckBundle;
  snapshots?: string[];
  installed_synced?: boolean;
}

interface RuntimeLogEntry {
  level: 'error' | 'warn' | 'info';
  message: string;
  time: string;
}

const QUICK_PROMPTS = [
  '优化视觉排版与卡片间距，支持暗色与浅色切换按钮',
  '自动保存用户输入的数据，支持一键重置和导出 JSON',
  '自动读取书架里的作品列表并生成联动展示面板',
  '把界面做得更清爽，重点信息一眼能看到',
];

/** ISO 时间戳 -> 本地可读（历史卡不再裸显 2026-12-18T16:37:16） */
export function formatPluginTime(raw: string): string {
  if (!raw) return '';
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/**
 * 官方模板清单（与后端 STARTER_TEMPLATES 8 个对齐）+ 每个模板写死的最佳安装位置。
 * 点「安装」直达最佳位置，不让用户勾选；装完可在卡片上改位置（自动同步已装版本）。
 * 未下发时如实提示不造假。
 */
export const OFFICIAL_TEMPLATE_SLUGS: Array<{
  slug: string;
  label: string;
  defaultSlots: MicroPluginSlot[];
}> = [
  { slug: 'word-goal', label: '字数目标', defaultSlots: ['editor_panel', 'nav_page'] },
  { slug: 'pomodoro', label: '番茄钟', defaultSlots: ['nav_page', 'command'] },
  { slug: 'character-relations', label: '人物关系', defaultSlots: ['editor_panel', 'nav_page'] },
  { slug: 'foreshadow-tracker', label: '伏笔追踪', defaultSlots: ['editor_panel', 'nav_page'] },
  { slug: 'inspiration-dice', label: '灵感骰子', defaultSlots: ['nav_page', 'command'] },
  { slug: 'fanqie-feed-sim', label: '番茄风向标推荐模拟器', defaultSlots: ['nav_page'] },
  { slug: 'realm-power-calc', label: '境界战力与经济账本沙盘', defaultSlots: ['nav_page'] },
  { slug: 'world-map-sandbox', label: '互动世界地图与势力沙盘', defaultSlots: ['nav_page'] },
];

const ONE_SENTENCE_EXAMPLES = [
  '做一个码字目标进度条，能读我的字数统计，达标时庆祝一下',
  '做一个番茄钟，25 分钟专注 5 分钟休息，记录今天完成了几轮',
  '做一个人物关系图，能读我的人物表，点人物看他的关系',
  '做一个伏笔追踪器，能读大纲，帮我记哪些伏笔还没回收',
  '做一个灵感骰子，随机组合人物、地点和冲突给我开新章',
];

/** 一句话制作生成前不选位置：按需求关键词自适应 1 个位置，兜底导航独立页；装前/后下拉微调。 */
export function inferSlotsFromPrompt(prompt: string): MicroPluginSlot[] {
  const q = prompt || '';
  if (/孵化|脑洞|选题|开书|新书构思/.test(q)) return ['incubation_widget'];
  if (/命令面板|快捷键|快捷打开|随手打开/.test(q)) return ['command'];
  if (/章节|正文|划词|编辑器|字数|码字|伏笔|人物|大纲|写作时|写的时候/.test(q)) {
    return ['editor_panel'];
  }
  return ['nav_page'];
}

interface InstalledEntry {
  slug: string;
  name: string;
  version?: string;
  permissions?: string[];
  slots: MicroPluginSlot[];
}

/** 权限清单人话展示（展开详情时用）；写回权限橙色突出，原始权限名放 title */
export const MicroPluginPermissionTags: React.FC<{ permissions?: string[] }> = ({ permissions }) => {
  if (!permissions || permissions.length === 0) {
    return (
      <Text type="secondary" style={{ fontSize: 11 }}>
        未声明权限（读不到作品/人物/大纲，也不能调用 AI）
      </Text>
    );
  }
  return (
    <>
      {permissions.map((perm) => (
        <Tag
          key={perm}
          color={perm === 'context.chapter.write' ? 'orange' : 'blue'}
          title={perm}
          style={{ margin: 0, fontSize: 10.5 }}
        >
          {microPluginPermissionLabel(perm)}
        </Tag>
      ))}
    </>
  );
};

/**
 * 权限默认折叠只读不铺标签：只露「权限（N）详情」开关；
 * 含写正文权限时常驻橙色徽章（安全边界不降），点开才看全清单。
 */
const PermissionSummary: React.FC<{ permissions?: string[] }> = ({ permissions }) => {
  const [open, setOpen] = useState(false);
  const perms = permissions || [];
  const canWrite = perms.includes('context.chapter.write');
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
      {canWrite && (
        <Tag color="orange" style={{ margin: 0, fontSize: 10.5 }}>
          可写回正文（需确认）
        </Tag>
      )}
      <Button
        type="link"
        size="small"
        style={{ padding: 0, height: 'auto', fontSize: 11.5 }}
        onClick={() => setOpen((v) => !v)}
      >
        {perms.length === 0 ? '无权限 · 详情' : `权限（${perms.length}）${open ? '收起' : '详情'}`}
      </Button>
      {open && <MicroPluginPermissionTags permissions={perms} />}
    </span>
  );
};

/** 安装位置下拉微调（可多选、至少一个）；改完自动同步已安装版本，不再重装。 */
const SlotSelect: React.FC<{
  value: MicroPluginSlot[];
  onChange: (next: MicroPluginSlot[]) => void;
  disabled?: boolean;
  width?: number;
}> = ({ value, onChange, disabled, width = 230 }) => (
  <Select
    size="small"
    mode="multiple"
    value={value}
    disabled={disabled}
    style={{ width, maxWidth: '100%' }}
    maxTagCount={2}
    aria-label="安装位置"
    options={MICRO_PLUGIN_SLOTS.map((s) => ({ value: s.value, label: s.label, title: s.hint }))}
    onChange={(next: MicroPluginSlot[]) => {
      if (next.length > 0) onChange(next);
    }}
  />
);

const slotNames = (slots: MicroPluginSlot[]) =>
  slots.map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s).join('、');

export const PluginWorkbench: React.FC<{ onInstalled?: () => void; active?: boolean }> = ({
  onInstalled,
  active = true,
}) => {
  const currentNovel = useNovelStore((s) => s.currentNovel);
  const chapters = useNovelStore((s) => s.chapters);
  const currentChapter = useNovelStore((s) => s.currentChapter);

  const [items, setItems] = useState<MicroPluginSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [selectedId, setSelectedId] = useState<string>('');
  const [detail, setDetail] = useState<MicroPluginDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [prompt, setPrompt] = useState('');
  const [refImages, setRefImages] = useState<string[]>([]);
  const [generating, setGenerating] = useState(false);
  const [savingCode, setSavingCode] = useState(false);
  const [installing, setInstalling] = useState(false);

  const [activeFile, setActiveFile] = useState<string>('index.html');
  const [codeDraft, setCodeDraft] = useState('');
  const [rightTab, setRightTab] = useState<'preview' | 'code' | 'console'>('preview');
  const [previewNonce, setPreviewNonce] = useState(() => `n_${Date.now()}`);
  const [runtimeLogs, setRuntimeLogs] = useState<RuntimeLogEntry[]>([]);

  const [listSearch, setListSearch] = useState('');
  const [hoverId, setHoverId] = useState('');
  // 两页签：官方模板 / 一句话制作·我的插件（对话迭代与预览同页，不再三页签套娃）
  const [topTab, setTopTab] = useState<'templates' | 'mine'>('templates');
  const [onePrompt, setOnePrompt] = useState('');
  const [installedEntries, setInstalledEntries] = useState<InstalledEntry[]>([]);
  const [installedLoadFailed, setInstalledLoadFailed] = useState(false);
  const [installingTemplateId, setInstallingTemplateId] = useState('');
  const [restoringTemplateId, setRestoringTemplateId] = useState('');
  const [firstChapterCtx, setFirstChapterCtx] = useState<{
    novelId: string;
    chaptersCount: number;
    firstChapterExcerpt: string;
  } | null>(null);
  const [slotSavingSlug, setSlotSavingSlug] = useState('');
  // 官方模板试用预览（弹窗，不污染「我的插件」选中态）
  const [previewItem, setPreviewItem] = useState<MicroPluginSummary | null>(null);
  const [previewDetail, setPreviewDetail] = useState<MicroPluginDetail | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewLogs, setPreviewLogs] = useState<RuntimeLogEntry[]>([]);
  // 三栏分档按工作台自身容器宽度（设置页内嵌时比窗口窄一截，按窗口宽分档会挤爆预览）
  const [boxWidth, setBoxWidth] = useState(() => (typeof window !== 'undefined' ? window.innerWidth : 1600));
  const rootRef = useRef<HTMLDivElement | null>(null);
  const promptInputRef = useRef<any>(null);

  useEffect(() => {
    const el = rootRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) setBoxWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // 新建工程文件弹窗（从「更多」菜单打开）
  const [newFileOpen, setNewFileOpen] = useState(false);
  const [newFileName, setNewFileName] = useState('');

  // 竞态与取消控制 refs
  const loadSeqRef = useRef(0);
  const selectedIdRef = useRef('');
  const deletedIdsRef = useRef<Set<string>>(new Set());
  const abortCtrlRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  useEffect(() => {
    return () => {
      abortCtrlRef.current?.abort();
    };
  }, []);

  const detailFileContents = useMemo(() => {
    const rawMap = detail?.fileContents ?? detail?.file_contents ?? {};
    if (detail?.html && !rawMap['index.html']) {
      return { ...rawMap, 'index.html': detail.html };
    }
    return rawMap;
  }, [detail]);

  const savedActiveContent = detailFileContents[activeFile] ?? (activeFile === 'index.html' ? detail?.html || '' : '');
  const isDirty = Boolean(detail && codeDraft !== savedActiveContent);
  const checksPassed = Boolean(detail?.checks?.passed);
  const failedChecks = (detail?.checks?.checks || []).filter((c) => !c.ok);

  const handleRuntimeLog = useCallback((entry: MicroPluginRuntimeLog) => {
    setRuntimeLogs((prev) => [...prev.slice(-29), entry]);
  }, []);

  // 首章摘录/章数真拉（预览模板读 chaptersCount/firstChapterExcerpt，不拿当前章冒充首章）
  useEffect(() => {
    const novelId = currentNovel?.id ? String(currentNovel.id) : '';
    if (!novelId) {
      setFirstChapterCtx(null);
      return;
    }
    let cancelled = false;
    fetchFirstChapterContext(novelId)
      .then((ctx) => {
        if (!cancelled) setFirstChapterCtx({ novelId, ...ctx });
      })
      .catch(() => {
        if (!cancelled) setFirstChapterCtx({ novelId, chaptersCount: 0, firstChapterExcerpt: '' });
      });
    return () => {
      cancelled = true;
    };
  }, [currentNovel?.id]);

  // 有打开作品自动绑定并显示书名，不再放灰开关；未打开时宿主如实提示读不到
  const novelContextPayload = useMemo(() => {
    if (!currentNovel) return null;
    const novelId = String(currentNovel.id);
    const mine = (chapters || []).filter((c: any) => String(c.novelId ?? c.novel_id ?? '') === novelId);
    const fetched = firstChapterCtx?.novelId === novelId ? firstChapterCtx : null;
    return {
      novelId,
      // 裸书名：模板自己包《》时不拼双书名号
      novelTitle: stripBookTitleMarks(currentNovel.title || ''),
      novelSummary: currentNovel.description || '',
      chaptersCount: fetched ? fetched.chaptersCount : mine.length,
      firstChapterExcerpt: fetched?.firstChapterExcerpt || '',
    };
  }, [currentNovel, chapters, firstChapterCtx]);

  /** 预览态真数据 handlers：与其它宿主共用同一实现（人物含关系边/大纲/字数含今日/伏笔只读） */
  const previewContextHandlers = useMemo<MicroPluginContextHandlers>(
    () =>
      buildNovelContextHandlers({
        novelId: currentNovel?.id,
        novelTitle: currentNovel?.title || '',
        novelSummary: currentNovel?.description || '',
        chapters,
        currentChapter,
        unboundMessage: '预览未绑定作品：先在书架打开一部小说',
      }),
    [chapters, currentChapter, currentNovel],
  );

  const loadList = useCallback(async (preferId?: string) => {
    setLoadingList(true);
    try {
      const resp: any = await client.get('/plugins/workbench/list');
      const rawList = unwrapData(resp);
      const arr: MicroPluginSummary[] = Array.isArray(rawList) ? rawList : [];
      // 清除列表中现存（或同名重建）的 ID，避免删除守卫误伤后续生成
      arr.forEach((x) => deletedIdsRef.current.delete(x.id));
      setItems(arr);
      // 「我的插件」只选自建/复制，不混官方模板
      const mine = arr.filter((x) => !x.builtin);
      const keep = selectedIdRef.current;
      const nextId =
        preferId && mine.some((x) => x.id === preferId)
          ? preferId
          : keep && mine.some((x) => x.id === keep)
            ? keep
            : (mine[0]?.id ?? '');
      setSelectedId(nextId);
      if (!nextId) {
        setDetail(null);
        setCodeDraft('');
      }
    } catch (err) {
      console.error('[PluginWorkbench] 加载微插件列表失败:', err);
      antdMessage.error('加载微插件列表失败，请稍后再试');
    } finally {
      setLoadingList(false);
    }
  }, []);

  /** 已装状态只查一次（无 slot 参数返回全量+各自位置），仅用于卡/项标徽章，不再挂横幅清单 */
  const loadInstalled = useCallback(async () => {
    try {
      const resp: any = await client.get('/plugins/workbench/installed');
      const arr = unwrapData(resp);
      if (!Array.isArray(arr)) throw new Error('已安装清单返回异常');
      setInstalledEntries(
        arr
          .filter((x: any) => x?.slug || x?.id)
          .map((x: any) => ({
            slug: x.slug || x.id,
            name: x?.name || x.slug || x.id,
            version: x?.version,
            permissions: Array.isArray(x?.permissions) ? x.permissions : undefined,
            slots: normalizeSlots(x?.slots),
          })),
      );
      setInstalledLoadFailed(false);
    } catch (err) {
      console.error('[PluginWorkbench] 加载已安装状态失败:', err);
      setInstalledLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void loadInstalled();
    const onChanged = () => void loadInstalled();
    window.addEventListener('libai:micro-plugins-changed', onChanged);
    return () => window.removeEventListener('libai:micro-plugins-changed', onChanged);
  }, [loadInstalled]);

  const loadDetail = useCallback(async (slug: string) => {
    if (!slug) return;
    const seq = ++loadSeqRef.current;
    setLoadingDetail(true);
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(slug)}`);
      if (seq !== loadSeqRef.current) return;
      const d: MicroPluginDetail | null = unwrapData<MicroPluginDetail>(resp) ?? null;
      if (d) {
        setDetail(d);
        setActiveFile('index.html');
        setCodeDraft(d.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}_${seq}`);
      }
    } catch (err) {
      if (seq !== loadSeqRef.current) return;
      console.error('[PluginWorkbench] 加载微插件详情失败:', err);
      antdMessage.error('加载微插件详情失败，请稍后再试');
    } finally {
      if (seq === loadSeqRef.current) setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    if (selectedId) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const requestSelectPlugin = (nextId: string) => {
    if (nextId === selectedId) return;
    if (isDirty) {
      Modal.confirm({
        title: '当前源码有未保存修改',
        content: '切换微插件将丢弃尚未保存的源码草稿，确定继续切换吗？',
        okText: '放弃草稿并切换',
        cancelText: '留在这里',
        zIndex: DS_Z.modal,
        onOk: () => setSelectedId(nextId),
      });
      return;
    }
    setSelectedId(nextId);
  };

  const requestSwitchFile = (fname: string) => {
    if (fname === activeFile) return;
    const applySwitch = () => {
      setActiveFile(fname);
      setCodeDraft(detailFileContents[fname] ?? '');
    };
    if (isDirty) {
      Modal.confirm({
        title: `${activeFile} 有未保存修改`,
        content: '切换文件将丢弃当前编辑草稿，确定切换吗？',
        okText: '放弃并切换',
        cancelText: '继续编辑',
        zIndex: DS_Z.modal,
        onOk: applySwitch,
      });
      return;
    }
    applySwitch();
  };

  const handleUploadRefImages = (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const remain = Math.max(0, 2 - refImages.length);
    if (remain === 0) {
      antdMessage.warning('最多附带 2 张参考截图');
      return;
    }
    Array.from(files).slice(0, remain).forEach((file) => {
      if (!file.type.startsWith('image/')) return;
      if (file.size > 4 * 1024 * 1024) {
        antdMessage.warning(`图片 ${file.name} 超过 4MB，请压缩后上传`);
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        if (typeof reader.result === 'string') {
          setRefImages((prev) => (prev.length < 2 ? [...prev, reader.result as string] : prev));
        }
      };
      reader.readAsDataURL(file);
    });
  };

  const handleGenerate = async (
    overridePrompt?: string,
    opts?: { forceCreate?: boolean },
  ): Promise<string | null> => {
    if (generating) return null;
    if (isDirty && !opts?.forceCreate) {
      antdMessage.warning('当前源码有未保存草稿，AI 生成会覆盖它；请先保存或放弃草稿再生成');
      return null;
    }
    const q = (overridePrompt ?? prompt).trim();
    if (!q) {
      antdMessage.warning('请输入你想要 AI 实现或优化的功能描述');
      return null;
    }

    let targetSlug = selectedId;
    if (!targetSlug || opts?.forceCreate) {
      try {
        const autoName = q.replace(/\s+/g, ' ').slice(0, 18);
        const createResp: any = await client.post('/plugins/workbench/create', {
          name: autoName || '新建微插件',
          description: q.slice(0, 120),
          category: '自定义工具',
          // 生成前不选位置：按需求自适应，生成后下拉微调
          slots: inferSlotsFromPrompt(q),
        });
        const created = unwrapData<MicroPluginSummary>(createResp);
        if (!created?.id) {
          antdMessage.error('自动创建微插件失败，请重试');
          return null;
        }
        targetSlug = created.id;
        selectedIdRef.current = targetSlug;
        setSelectedId(targetSlug);
        await loadList(targetSlug);
      } catch (err: any) {
        antdMessage.error(err?.response?.data?.detail || err?.message || '自动创建微插件失败');
        return null;
      }
    }

    abortCtrlRef.current?.abort();
    const ctrl = new AbortController();
    abortCtrlRef.current = ctrl;

    setGenerating(true);
    try {
      const resp: any = await aiClient.post(
        `/plugins/workbench/${encodeURIComponent(targetSlug)}/generate`,
        {
          prompt: q,
          novel_context: novelContextPayload,
          reference_images: refImages,
        },
        { signal: ctrl.signal },
      );
      if (deletedIdsRef.current.has(targetSlug) || selectedIdRef.current !== targetSlug) {
        return null;
      }
      const payload = unwrapData(resp);
      if (payload?.plugin) {
        const passed = Boolean(payload?.checks?.passed ?? payload.plugin?.checks?.passed);
        setDetail(payload.plugin);
        setActiveFile('index.html');
        setCodeDraft(payload.plugin.html || '');
        setPrompt('');
        setRefImages([]);
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        setRightTab('preview');
        if (payload?.reference_image_fallback) {
          antdMessage.warning('当前模型不支持看图，参考图未被模型读取，本次按纯文字描述生成');
        }
        if (payload?.truncated_context_warning) {
          antdMessage.info(`已升级至 v${payload.plugin.version}（源码较长，已按上限截断上下文迭代）`);
        } else if (passed) {
          antdMessage.success(`已升级至 v${payload.plugin.version}，安全与结构自检全部通过`);
        } else {
          antdMessage.warning(`已升级至 v${payload.plugin.version}，自检未通过项见插件名下方`);
        }
        void loadList(targetSlug);
        return targetSlug;
      }
      antdMessage.error('AI 生成没返回可用插件，本次未升级，请重试');
      return null;
    } catch (err: any) {
      if (err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError') {
        antdMessage.info('已取消本次生成');
        return null;
      }
      antdMessage.error(err?.response?.data?.detail || 'AI 生成失败，请检查模型配置后重试');
      return null;
    } finally {
      if (abortCtrlRef.current === ctrl) {
        setGenerating(false);
        abortCtrlRef.current = null;
      }
    }
  };

  /** 一句话制作：强制新建插件→AI 生成→同页预览+对话迭代（不迭代当前选中插件） */
  const handleOneSentence = async () => {
    if (!onePrompt.trim()) {
      antdMessage.warning('先用一句话描述你想要的小工具');
      return;
    }
    if (isDirty) {
      antdMessage.warning('当前插件源码有未保存草稿，请先保存或放弃后再一句话制作');
      return;
    }
    const id = await handleGenerate(onePrompt, { forceCreate: true });
    if (id) setOnePrompt('');
  };

  /** 官方模板一键安装到写死的最佳位置；装完提示可改位置（卡上下拉，自动同步已装） */
  const handleInstallTemplate = async (it: MicroPluginSummary) => {
    const slots =
      OFFICIAL_TEMPLATE_SLUGS.find((x) => x.slug === it.id)?.defaultSlots ?? normalizeSlots(it.slots);
    setInstallingTemplateId(it.id);
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(it.id)}/install`, { slots });
      if (!unwrapData(resp)) throw new Error('后端没回安装结果，安装未确认');
      const writeNote = (it.permissions || []).includes('context.chapter.write')
        ? '；它可写回正文，每次写入前都会弹窗让你确认'
        : '';
      antdMessage.success(`已安装「${it.name}」到${slotNames(slots)}，可在卡片上改位置${writeNote}`);
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
      onInstalled?.();
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '安装模板失败，请稍后再试');
    } finally {
      setInstallingTemplateId('');
    }
  };

  /** 官方模板试用预览：拉详情在弹窗里真跑，不装也能看 */
  const openPreview = async (it: MicroPluginSummary) => {
    setPreviewItem(it);
    setPreviewDetail(null);
    setPreviewLogs([]);
    setPreviewLoading(true);
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(it.id)}`);
      const d: MicroPluginDetail | null = unwrapData<MicroPluginDetail>(resp) ?? null;
      if (!d) throw new Error('后端没回模板详情');
      setPreviewDetail(d);
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '加载试用预览失败，请稍后再试');
      setPreviewItem(null);
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleSaveCode = async () => {
    if (!selectedId) return;
    setSavingCode(true);
    try {
      const resp: any = activeFile === 'index.html'
        ? await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/source`, {
            html: codeDraft,
            summary: '工作台源码手改保存',
          })
        : await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/file`, {
            filename: activeFile,
            content: codeDraft,
          });
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        setDetail(updated);
        const contents = updated.fileContents ?? updated.file_contents ?? {};
        setCodeDraft(contents[activeFile] ?? updated.html ?? '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success(`${activeFile} 已保存（v${updated.version}）`);
        void loadList(selectedId);
      } else {
        antdMessage.error('保存没得到后端确认，源码可能没存上，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '保存失败，请检查文件内容是否通过安全与格式校验');
    } finally {
      setSavingCode(false);
    }
  };

  const handleCreateExtraFile = async () => {
    if (!selectedId) return;
    const fname = newFileName.trim();
    if (!fname) {
      antdMessage.warning('请输入文件名（如 style.css 或 app.js）');
      return;
    }
    try {
      const starter = fname.endsWith('.css')
        ? '/* 微插件附加样式 */\n'
        : fname.endsWith('.js')
          ? '// 微插件附加脚本\n'
          : '';
      const resp: any = await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/file`, {
        filename: fname,
        content: starter,
      });
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        setDetail(updated);
        setActiveFile(fname);
        setCodeDraft(starter);
        setRightTab('code');
        setNewFileOpen(false);
        setNewFileName('');
        antdMessage.success(`已新建文件 ${fname}`);
      } else {
        antdMessage.error('新建文件没得到后端确认，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '新建文件失败');
    }
  };

  const doInstall = async (migratePreview: boolean) => {
    if (!selectedId || !detail) return;
    setInstalling(true);
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/install`, {
        slots: normalizeSlots(detail.slots),
      });
      let migratedNote = '';
      if (migratePreview) {
        const moved = migratePreviewStorage(selectedId);
        if (moved > 0) migratedNote = `，已迁移 ${moved} 条预览数据`;
      }
      antdMessage.success(
        `${resp?.message || `已安装 ${detail.name} 到梨白插件库`}（出现位置：${slotNames(normalizeSlots(detail.slots))}，可改位置）${migratedNote}`,
      );
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
      onInstalled?.();
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '安装失败，请稍后再试');
    } finally {
      setInstalling(false);
    }
  };

  const handleInstallToLibai = () => {
    if (!selectedId || !detail) return;
    if (isDirty) {
      antdMessage.warning('请先保存当前源码草稿后再安装');
      return;
    }
    if (!checksPassed) {
      antdMessage.error('当前版本未通过安全与结构自检，禁止安装');
      return;
    }
    const previewKeys = countPreviewStorageKeys(selectedId);
    if (previewKeys > 0) {
      Modal.confirm({
        title: '预览数据要带到正式版吗？',
        content: `预览和已安装的数据是分开存的。你在预览里存了 ${previewKeys} 条数据，安装后默认读不到；可以选择迁移过去（已有同名数据不覆盖）。`,
        okText: '迁移并安装',
        cancelText: '不迁移，直接安装',
        // 两个按钮都是安装动作：禁止点 X/Esc/遮罩误触发 onCancel 直接安装，必须明确二选一
        closable: false,
        maskClosable: false,
        keyboard: false,
        zIndex: DS_Z.modal,
        onOk: () => doInstall(true),
        onCancel: () => doInstall(false),
      });
      return;
    }
    void doInstall(false);
  };

  /** 改位置自动同步已装版本（后端 installed_synced 如实回报），不再提示重新安装 */
  const handleChangeSlots = async (slug: string, next: MicroPluginSlot[]) => {
    if (!slug || next.length === 0) return;
    setSlotSavingSlug(slug);
    try {
      const resp: any = await client.put(`/plugins/workbench/${encodeURIComponent(slug)}/slots`, {
        slots: next,
      });
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        if (slug === selectedIdRef.current) setDetail(updated);
        void loadList(selectedIdRef.current || undefined);
        window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
        antdMessage.success(
          updated.installed_synced
            ? `位置已更新并同步到已安装版本：${slotNames(next)}，立即生效`
            : `位置已更新：${slotNames(next)}（安装后出现在这里）`,
        );
      } else {
        antdMessage.error('更新安装位置没得到后端确认，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '更新安装位置失败');
      void loadInstalled();
    } finally {
      setSlotSavingSlug('');
    }
  };

  const handleDuplicate = async (slug: string) => {
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(slug)}/duplicate`);
      const created = unwrapData(resp);
      if (!created?.id) throw new Error('后端没回新插件，复制未完成');
      antdMessage.success('已复制为我的插件，可以随便改');
      setPreviewItem(null);
      await loadList(created?.id);
      setTopTab('mine');
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '复制失败，请稍后再试');
    }
  };

  const handleRollback = async (targetVersion: string) => {
    if (!selectedId) return;
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/rollback`, {
        version: targetVersion,
      });
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        setDetail(updated);
        setActiveFile('index.html');
        setCodeDraft(updated.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success(`已回滚至快照 v${targetVersion}（当前版本 v${updated.version}）`);
        void loadList(selectedId);
      } else {
        antdMessage.error('回滚没得到后端确认，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '回滚失败，请稍后再试');
    }
  };

  /**
   * 恢复官方模板出厂默认：POST /plugins/workbench/{slug}/restore。
   * 口径：恢复默认 = 回出厂清单——后端整套重置源码与 manifest
   * （name/permissions/slots/version，附带工程文件清除，builtin_conflict 清空）。
   * 卡片与「更多」菜单共用；已安装的恢复后按出厂位置自动重新安装同步，
   * 否则已装副本还是旧源码/旧位置。插件本地存档（localStorage）不删。
   */
  const handleRestoreBuiltin = async (slugArg?: string) => {
    const slug = slugArg || selectedId;
    if (!slug) return;
    setRestoringTemplateId(slug);
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(slug)}/restore`);
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (!updated) {
        antdMessage.error('恢复默认没得到后端确认，请重试');
        return;
      }
      if (slug === selectedIdRef.current) {
        setDetail(updated);
        setActiveFile('index.html');
        setCodeDraft(updated.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
      }
      if (previewItem?.id === slug) {
        setPreviewDetail(updated);
        setPreviewLogs([]);
      }
      const installed = installedEntries.find((x) => x.slug === slug);
      if (installed) {
        try {
          const factorySlots = normalizeSlots(updated.slots);
          const installResp: any = await client.post(
            `/plugins/workbench/${encodeURIComponent(slug)}/install`,
            { slots: factorySlots.length ? factorySlots : installed.slots },
          );
          if (!unwrapData(installResp)) throw new Error('后端没回安装结果');
          antdMessage.success('已恢复出厂默认并同步到出厂安装位置（插件本地存档保留）');
        } catch (installErr: any) {
          antdMessage.warning(
            `已恢复出厂默认源码，但同步已安装版本失败（${installErr?.response?.data?.detail || installErr?.message || '未知原因'}），请在卡片上点「重新安装」`,
          );
        }
      } else {
        antdMessage.success('已恢复内置模板出厂默认（源码与清单，插件本地存档保留）');
      }
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
      void loadList(selectedIdRef.current || undefined);
      void loadInstalled();
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '恢复默认失败');
    } finally {
      setRestoringTemplateId('');
    }
  };

  const handleDelete = async (slug: string) => {
    try {
      deletedIdsRef.current.add(slug);
      if (selectedIdRef.current === slug) {
        abortCtrlRef.current?.abort();
      }
      const resp: any = await client.delete(`/plugins/workbench/${encodeURIComponent(slug)}`);
      const data = unwrapData(resp);
      if (data && data.deleted === false) throw new Error('后端说这个插件不存在，没删掉任何东西');
      antdMessage.success('已删除微插件');
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
      await loadList();
    } catch (err) {
      // 删除失败必须恢复守卫，否则后续对同一插件点生成会被静默吞掉
      deletedIdsRef.current.delete(slug);
      console.error('[PluginWorkbench] 删除微插件失败:', err);
      antdMessage.error('删除失败，请稍后再试');
    }
  };

  const handleExportHtml = () => {
    if (!detail?.html) return;
    if (isDirty) {
      antdMessage.warning('当前源码草稿尚未保存，请先保存并通过安全自检后再导出');
      return;
    }
    if (!checksPassed) {
      antdMessage.error('当前版本未通过安全/结构自检，禁止导出');
      return;
    }
    const exportCtx = (detail.permissions || []).includes('context.book.read') && novelContextPayload
      ? { novelTitle: novelContextPayload.novelTitle, novelSummary: novelContextPayload.novelSummary, chaptersCount: novelContextPayload.chaptersCount }
      : null;
    const merged = buildOfflineMicroPluginHtml(detail.html, detailFileContents, detail.id, exportCtx);
    const usesHostOnly = /libai\s*\.\s*(novels|ai)\s*\.|context\s*\.\s*(chapter|selection|characters|outline|stats|foreshadows)\s*\./.test(merged);
    const blob = new Blob([merged], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${detail.id}-v${detail.version}.html`;
    a.click();
    URL.revokeObjectURL(url);
    if (usesHostOnly) {
      antdMessage.warning('已导出离线 HTML：本地存档可用，但书架/AI/章节/人物/大纲/字数/伏笔上下文离线不可用，点到会明确提示');
    } else {
      antdMessage.success('已导出离线单文件 HTML（本地存档可用）');
    }
  };

  const handleFixRuntimeErrors = () => {
    const errorsOnly = runtimeLogs.filter((l) => l.level === 'error');
    if (errorsOnly.length === 0) return;
    const summary = errorsOnly.slice(-5).map((l) => `- ${l.message}`).join('\n');
    void handleGenerate(`右侧沙盒预览捕获到以下运行时错误，请定位并彻底修复，保持原有功能和样式：\n${summary}`);
  };

  const errorCount = runtimeLogs.filter((l) => l.level === 'error').length;
  const myItems = items.filter((it) => !it.builtin);
  const filteredMyItems = myItems.filter((it) => {
    const q = listSearch.trim().toLowerCase();
    if (!q) return true;
    return [it.name, it.category, it.description, it.id].some((x) =>
      searchMatch(String(x || ''), q),
    );
  });
  const installedBySlug = useMemo(
    () => new Map(installedEntries.map((x) => [x.slug, x])),
    [installedEntries],
  );
  // 窄容器堆叠成单列（外层自己滚），宽容器三栏：左列表收窄、中栏对话、预览保宽。
  const stacked = boxWidth < 1024;
  const gridColumns = stacked
    ? 'minmax(0, 1fr)'
    : boxWidth < 1400
      ? '216px minmax(320px, 1fr) minmax(360px, 1.3fr)'
      : '240px minmax(380px, 1.15fr) minmax(420px, 1.35fr)';

  const builtinTemplates = items
    .filter((it) => it.builtin)
    .sort((a, b) => {
      const order = OFFICIAL_TEMPLATE_SLUGS.map((x) => x.slug);
      const ia = order.indexOf(a.id);
      const ib = order.indexOf(b.id);
      return (ia === -1 ? order.length : ia) - (ib === -1 ? order.length : ib);
    });
  const missingOfficial = OFFICIAL_TEMPLATE_SLUGS.filter(
    (x) => !builtinTemplates.some((it) => it.id === x.slug),
  );
  const rollbackVersions = (detail?.history || []).filter(
    (h) => Boolean(h.hasSnapshot ?? h.has_snapshot) && h.version !== detail?.version,
  );

  return (
    <div
      ref={rootRef}
      data-testid="micro-plugin-workbench"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 12,
        flex: 1,
        width: '100%',
        minWidth: 0,
        minHeight: 0,
        alignSelf: 'stretch',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', flexShrink: 0 }}>
        <Segmented
          size="large"
          value={topTab}
          onChange={(v) => setTopTab(v as 'templates' | 'mine')}
          options={[
            { label: '官方模板', value: 'templates' },
            { label: '一句话制作 / 我的插件', value: 'mine' },
          ]}
        />
        {installedLoadFailed && (
          <Text type="danger" style={{ fontSize: 12 }}>
            已安装状态没读到，徽章可能不准，请稍后刷新
          </Text>
        )}
      </div>

      {topTab === 'templates' && (
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
          {loadingList ? (
            <div style={{ padding: 32, textAlign: 'center' }}><Spin /></div>
          ) : builtinTemplates.length === 0 ? (
            <Empty description="暂无已下发的官方模板（插件列表里没有 builtin 模板）" />
          ) : (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))',
                gap: 12,
              }}
            >
              {builtinTemplates.map((it) => {
                const installed = installedBySlug.get(it.id);
                const bestSlots =
                  OFFICIAL_TEMPLATE_SLUGS.find((x) => x.slug === it.id)?.defaultSlots ??
                  normalizeSlots(it.slots);
                return (
                  <div
                    key={it.id}
                    style={{
                      border: '1px solid var(--ds-border)',
                      borderRadius: 12,
                      background: 'var(--ds-surface)',
                      padding: 14,
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 14 }}>{it.name}</strong>
                      {installed && (
                        <Tag color="green" style={{ margin: 0, fontSize: 10 }}>已安装</Tag>
                      )}
                    </div>
                    <Text
                      type="secondary"
                      style={{
                        fontSize: 12.5,
                        display: '-webkit-box',
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: 'vertical',
                        overflow: 'hidden',
                      }}
                    >
                      {it.description || '（暂无说明）'}
                    </Text>
                    <PermissionSummary permissions={it.permissions} />
                    {(it.builtin_conflict || it.builtin_update_available) && (
                      <div
                        data-testid={`builtin-conflict-${it.id}`}
                        role="alert"
                        style={{
                          border: '1px solid var(--ds-warning, #d97706)',
                          borderRadius: 8,
                          padding: '8px 10px',
                          fontSize: 12,
                          lineHeight: 1.7,
                          color: 'var(--ds-text)',
                          background: 'var(--ds-surface-muted, transparent)',
                        }}
                      >
                        <strong>你改过这个官方模板，新版出厂没有自动覆盖。</strong>
                        <div>{it.builtin_conflict || '官方模板已有新版出厂，你的改动已保留未覆盖。'}</div>
                        <div>
                          想保留改动：先点「复制去改」留底；想用新版：点下方「恢复默认」回出厂清单
                          （源码、权限与安装位置一起重置，插件本地存档保留）。
                        </div>
                      </div>
                    )}
                    {installed ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span style={{ fontSize: 11.5, fontWeight: 600 }}>位置</span>
                        <SlotSelect
                          width={210}
                          value={installed.slots}
                          disabled={slotSavingSlug === it.id}
                          onChange={(next) => void handleChangeSlots(it.id, next)}
                        />
                        {slotSavingSlug === it.id && <Spin size="small" />}
                      </div>
                    ) : (
                      <Text type="secondary" style={{ fontSize: 11.5 }}>
                        将装到：{slotNames(bestSlots)}（装后可改位置）
                      </Text>
                    )}
                    <Space wrap style={{ marginTop: 'auto' }}>
                      <Button size="small" onClick={() => void openPreview(it)}>
                        试用预览
                      </Button>
                      <Button size="small" onClick={() => void handleDuplicate(it.id)}>
                        复制去改
                      </Button>
                      <Popconfirm
                        title={`恢复「${it.name}」为出厂默认？`}
                        description="会覆盖这个官方模板当前的源码与清单设置（名称、权限、安装位置回出厂，附带文件清除）；已安装的会自动按出厂位置重新安装同步，插件本地存档保留。想保留改动请先「复制去改」。"
                        okText="恢复默认"
                        cancelText="取消"
                        onConfirm={() => void handleRestoreBuiltin(it.id)}
                      >
                        <Button size="small" loading={restoringTemplateId === it.id}>
                          恢复默认
                        </Button>
                      </Popconfirm>
                      <Button
                        size="small"
                        type="primary"
                        loading={installingTemplateId === it.id}
                        onClick={() => void handleInstallTemplate(it)}
                      >
                        {installed ? '重新安装' : '一键安装'}
                      </Button>
                    </Space>
                  </div>
                );
              })}
            </div>
          )}
          {!loadingList && missingOfficial.length > 0 && (
            <Text type="secondary" style={{ fontSize: 11.5 }}>
              {missingOfficial.map((x) => `「${x.label}」`).join('、')}尚未出现在插件列表里（后端模板未下发或未启用），上方只展示已下发的模板。
            </Text>
          )}
        </div>
      )}

      {topTab === 'mine' && (
        <>
          {/* 一句话制作：不选位置直接生成，位置自适应、生成后下拉微调 */}
          <div
            style={{
              border: '1px solid var(--ds-accent)',
              borderRadius: 14,
              background: 'var(--ds-surface)',
              padding: '14px 16px',
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
              flexShrink: 0,
            }}
          >
            <div style={{ fontSize: 16, fontWeight: 700 }}>一句话，做个专属小工具</div>
            <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start', flexWrap: 'wrap' }}>
              <Input.TextArea
                value={onePrompt}
                onChange={(e) => setOnePrompt(e.target.value)}
                autoSize={{ minRows: 2, maxRows: 4 }}
                maxLength={2000}
                style={{ flex: 1, minWidth: 280, fontSize: 14, lineHeight: 1.6 }}
                placeholder="例如：做一个伏笔追踪器，能读大纲，帮我记哪些伏笔还没回收"
                aria-label="一句话描述你想要的插件"
                onPressEnter={(e) => {
                  if (!e.shiftKey) {
                    e.preventDefault();
                    void handleOneSentence();
                  }
                }}
              />
              <Space direction="vertical" size={6}>
                <Button
                  type="primary"
                  size="large"
                  loading={generating}
                  disabled={!onePrompt.trim()}
                  onClick={() => void handleOneSentence()}
                >
                  生成并预览
                </Button>
                {generating && (
                  <Button danger onClick={() => abortCtrlRef.current?.abort()}>停止</Button>
                )}
              </Space>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {ONE_SENTENCE_EXAMPLES.map((ex) => (
                <Tag key={ex} style={{ margin: 0, cursor: 'pointer', fontSize: 12 }} onClick={() => setOnePrompt(ex)}>
                  {ex}
                </Tag>
              ))}
            </div>
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: gridColumns,
              gridTemplateRows: stacked ? 'minmax(200px, auto) minmax(460px, auto) minmax(460px, auto)' : 'minmax(0, 1fr)',
              gap: 12,
              flex: 1,
              width: '100%',
              minWidth: 0,
              minHeight: stacked ? undefined : 440,
            }}
          >
            {/* 左栏：我的插件（只列自建/复制，瘦身为名+已装点+悬浮复制/删除） */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                border: '1px solid var(--ds-border)',
                borderRadius: 12,
                background: 'var(--ds-surface)',
                overflow: 'hidden',
                minWidth: 0,
                minHeight: 0,
              }}
            >
              <div
                style={{
                  padding: '10px 12px',
                  borderBottom: '1px solid var(--ds-border)',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                }}
              >
                <strong style={{ fontSize: 13 }}>我的插件 ({myItems.length})</strong>
              </div>
              <div style={{ padding: '8px 8px 0' }}>
                <Input
                  size="small"
                  allowClear
                  value={listSearch}
                  onChange={(e) => setListSearch(e.target.value)}
                  placeholder="搜索名称 / 分类"
                  aria-label="搜索我的插件"
                />
              </div>
              <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
                {loadingList ? (
                  <div style={{ padding: 24, textAlign: 'center' }}><Spin size="small" /></div>
                ) : filteredMyItems.length === 0 ? (
                  <Empty
                    description={myItems.length === 0 ? '还没有自己的插件，上面一句话做一个，或去官方模板复制去改' : '没有匹配的插件'}
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                  />
                ) : (
                  filteredMyItems.map((it) => {
                    const active = it.id === selectedId;
                    const installed = installedBySlug.has(it.id);
                    return (
                      <div
                        key={it.id}
                        onClick={() => requestSelectPlugin(it.id)}
                        onMouseEnter={() => setHoverId(it.id)}
                        onMouseLeave={() => setHoverId('')}
                        style={{
                          padding: '7px 10px',
                          borderRadius: 8,
                          border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                          background: active ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                      >
                        {installed && (
                          <span
                            title="已安装"
                            style={{
                              width: 7,
                              height: 7,
                              borderRadius: '50%',
                              background: 'var(--ds-success, #52c41a)',
                              flexShrink: 0,
                            }}
                          />
                        )}
                        <span
                          style={{
                            fontSize: 13,
                            fontWeight: 600,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            flex: 1,
                            minWidth: 0,
                          }}
                        >
                          {it.name}
                        </span>
                        {it.corrupted && (
                          <Tag color="red" style={{ margin: 0, fontSize: 10 }}>清单异常</Tag>
                        )}
                        {(hoverId === it.id || active) && (
                          <Space size={2} style={{ flexShrink: 0 }}>
                            <Tooltip title="复制一份，随便改不影响原版">
                              <Button
                                type="link"
                                size="small"
                                style={{ padding: 0, height: 'auto', fontSize: 11 }}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  void handleDuplicate(it.id);
                                }}
                              >
                                复制
                              </Button>
                            </Tooltip>
                            <Popconfirm
                              title="确定删除这个微插件吗？"
                              okText="删除"
                              cancelText="取消"
                              onConfirm={(e) => {
                                e?.stopPropagation();
                                void handleDelete(it.id);
                              }}
                            >
                              <Button
                                type="link"
                                size="small"
                                danger
                                style={{ padding: 0, height: 'auto', fontSize: 11 }}
                                onClick={(e) => e.stopPropagation()}
                              >
                                删除
                              </Button>
                            </Popconfirm>
                          </Space>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            {/* 中栏：对话迭代 + 权限折叠 + 位置下拉 + 历史 */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                border: '1px solid var(--ds-border)',
                borderRadius: 12,
                background: 'var(--ds-surface)',
                overflow: 'hidden',
                minWidth: 0,
                minHeight: 0,
              }}
            >
              <div
                style={{
                  padding: '10px 14px',
                  borderBottom: '1px solid var(--ds-border)',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                  flexShrink: 0,
                }}
              >
                <div style={{ fontSize: 13.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {detail?.name || '对话迭代'}
                </div>
                {detail && (
                  <Tag color={checksPassed ? 'green' : 'red'} style={{ margin: 0 }}>
                    {checksPassed ? `v${detail.version} · 自检通过` : `v${detail.version} · 未通过`}
                  </Tag>
                )}
              </div>

              {detail && (
                <div
                  style={{
                    padding: '6px 12px',
                    borderBottom: '1px solid var(--ds-border)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    flexWrap: 'wrap',
                    flexShrink: 0,
                  }}
                >
                  <PermissionSummary permissions={detail.permissions} />
                  {/* 自检只显异常：全过不铺绿标签，未过才露红项 */}
                  {failedChecks.map((c, idx) => (
                    <Tooltip key={idx} title={c.detail}>
                      <Tag color="red" style={{ margin: 0, fontSize: 10 }}>✗ {c.name}</Tag>
                    </Tooltip>
                  ))}
                  <span style={{ flex: 1 }} />
                  <Tooltip title="装完出现在哪，可多选，改完自动同步已安装版本。编辑器扩展能读章节/划词，写回须你逐次确认；命令面板用 Ctrl+Shift+P 触发">
                    <span style={{ fontSize: 11.5, fontWeight: 600, whiteSpace: 'nowrap' }}>位置</span>
                  </Tooltip>
                  <SlotSelect
                    width={200}
                    value={normalizeSlots(detail.slots)}
                    disabled={slotSavingSlug === detail.id}
                    onChange={(next) => void handleChangeSlots(detail.id, next)}
                  />
                  {slotSavingSlug === detail.id && <Spin size="small" />}
                </div>
              )}

              <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
                {loadingDetail ? (
                  <div style={{ padding: 28, textAlign: 'center' }}><Spin /></div>
                ) : !detail ? (
                  <Empty description="上面一句话做一个，或在左侧选择已有插件继续对话改" />
                ) : (
                  <>
                    {(detail.history || []).map((h, i) => (
                      <div
                        key={`${h.version}-${i}`}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 10,
                          border: '1px solid var(--ds-border)',
                          background: 'var(--ds-surface-subtle)',
                          fontSize: 12,
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                          <Space size={6}>
                            <Tag color="blue" style={{ margin: 0 }}>v{h.version}</Tag>
                            <strong style={{ fontSize: 12 }}>{h.prompt || '版本更新'}</strong>
                          </Space>
                          <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>{formatPluginTime(h.timestamp)}</span>
                        </div>
                        <div style={{ color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>{h.summary}</div>
                        {Array.isArray(h.checks) && h.checks.some((c) => !c.ok) && (
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                            {h.checks.filter((c) => !c.ok).map((c, idx) => (
                              <Tooltip key={idx} title={c.detail}>
                                <Tag color="red" style={{ margin: 0, fontSize: 10 }}>✗ {c.name}</Tag>
                              </Tooltip>
                            ))}
                          </div>
                        )}
                      </div>
                    ))}
                    {generating && (
                      <div style={{ padding: 16, textAlign: 'center', borderRadius: 10, border: '1px dashed var(--ds-border)' }}>
                        <Spin tip="AI 正在编写页面并执行安全与结构自检…" />
                      </div>
                    )}
                  </>
                )}
              </div>

              {/* 快捷迭代 + 参考图 + 输入框 */}
              <div style={{ padding: '10px 12px 12px', borderTop: '1px solid var(--ds-border)', display: 'flex', flexDirection: 'column', gap: 8, flexShrink: 0 }}>
                <div style={{ display: 'flex', flexWrap: 'nowrap', gap: 4, overflowX: 'auto', paddingBottom: 2 }}>
                  {QUICK_PROMPTS.map((q) => (
                    <Tag
                      key={q}
                      title={q}
                      style={{ margin: 0, fontSize: 11, cursor: 'pointer', flexShrink: 0 }}
                      onClick={() => {
                        setPrompt((prev) => (prev.trim() ? `${prev.replace(/\s+$/, '')}；${q}` : q));
                        promptInputRef.current?.focus?.();
                      }}
                    >
                      {q}
                    </Tag>
                  ))}
                </div>

                {refImages.length > 0 && (
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    {refImages.map((src, idx) => (
                      <div key={idx} style={{ position: 'relative', width: 52, height: 52, borderRadius: 6, overflow: 'hidden', border: '1px solid var(--ds-border)' }}>
                        <img src={src} alt="参考图" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                        <Button
                          size="small"
                          danger
                          type="text"
                          style={{ position: 'absolute', top: 0, right: 0, padding: '0 4px', height: 18, fontSize: 10, background: 'var(--ds-surface)' }}
                          onClick={() => setRefImages((prev) => prev.filter((_, i) => i !== idx))}
                        >
                          ×
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                <Input.TextArea
                  ref={promptInputRef}
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  autoSize={{ minRows: 4, maxRows: 8 }}
                  style={{ minHeight: 88, fontSize: 13, lineHeight: 1.6 }}
                  maxLength={8000}
                  placeholder="哪里不满意就直说（可附 1~2 张参考图；能读绑定作品信息、本地存档，装到编辑器后还能读章节）"
                  aria-label="继续迭代这个插件"
                  onPressEnter={(e) => {
                    if (!e.shiftKey) {
                      e.preventDefault();
                      void handleGenerate();
                    }
                  }}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'nowrap' }}>
                  <Space size={8} style={{ minWidth: 0 }}>
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/*"
                      multiple
                      style={{ display: 'none' }}
                      onChange={(e) => {
                        handleUploadRefImages(e.target.files);
                        e.target.value = '';
                      }}
                    />
                    <Button size="small" onClick={() => fileInputRef.current?.click()} disabled={refImages.length >= 2}>
                      附参考图 ({refImages.length}/2)
                    </Button>
                    {boxWidth >= 1260 && (
                      <Text type="secondary" style={{ fontSize: 11, whiteSpace: 'nowrap' }}>
                        Enter 发送 · Shift+Enter 换行
                      </Text>
                    )}
                  </Space>
                  <Space size={6}>
                    {generating && (
                      <Button size="small" danger onClick={() => abortCtrlRef.current?.abort()}>
                        停止
                      </Button>
                    )}
                    <Button
                      type="primary"
                      size="small"
                      loading={generating}
                      disabled={!prompt.trim()}
                      onClick={() => void handleGenerate()}
                    >
                      让 AI 生成 / 迭代
                    </Button>
                  </Space>
                </div>
              </div>
            </div>

            {/* 右栏：实时预览为主，源码/控制台/回滚/导出/恢复默认收「更多」 */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                border: '1px solid var(--ds-border)',
                borderRadius: 12,
                background: 'var(--ds-surface)',
                overflow: 'hidden',
                minWidth: 0,
                minHeight: 0,
              }}
            >
              <div
                style={{
                  padding: '8px 12px',
                  borderBottom: '1px solid var(--ds-border)',
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                  flexWrap: 'wrap',
                  flexShrink: 0,
                }}
              >
                <Space size={8}>
                  <strong style={{ fontSize: 13 }}>
                    {rightTab === 'preview' ? '实时预览' : rightTab === 'code' ? `工程源码${isDirty ? ' *' : ''}` : '控制台'}
                  </strong>
                  {rightTab !== 'preview' && (
                    <Button size="small" onClick={() => setRightTab('preview')}>返回预览</Button>
                  )}
                  {currentNovel && (
                    <Text type="secondary" style={{ fontSize: 11.5 }}>
                      已绑定{formatBookTitle(currentNovel.title)}
                    </Text>
                  )}
                </Space>
                <Space size={6} wrap>
                  {rightTab === 'code' && (
                    <Button type="primary" size="small" loading={savingCode} disabled={!isDirty} onClick={() => void handleSaveCode()}>
                      保存 {activeFile}
                    </Button>
                  )}
                  <Tooltip
                    title={
                      !detail
                        ? '先选择或生成一个插件'
                        : isDirty
                          ? '请先保存源码草稿后再安装'
                          : !checksPassed
                            ? '当前版本未通过安全自检，禁止安装'
                            : `安装后出现在：${slotNames(normalizeSlots(detail.slots))}`
                    }
                  >
                    <Button
                      size="small"
                      type="primary"
                      loading={installing}
                      disabled={!detail?.html || isDirty || !checksPassed}
                      onClick={handleInstallToLibai}
                    >
                      安装使用
                    </Button>
                  </Tooltip>
                  <Dropdown
                    disabled={!detail}
                    menu={{
                      items: [
                        { key: 'code', label: isDirty ? '工程源码 *' : '工程源码' },
                        { key: 'newfile', label: '新建文件' },
                        {
                          key: 'console',
                          label: errorCount > 0 ? `控制台 (${errorCount} 条报错)` : '控制台',
                        },
                        {
                          key: 'rollback',
                          label: '版本回滚',
                          disabled: rollbackVersions.length === 0,
                          children: rollbackVersions.map((h) => ({
                            key: `rollback:${h.version}`,
                            label: `回滚到 v${h.version}`,
                          })),
                        },
                        {
                          key: 'export',
                          label: '导出离线 HTML',
                          disabled: !detail?.html || isDirty || !checksPassed,
                        },
                        ...(detail?.builtin
                          ? [{ key: 'restore', label: '恢复默认' }]
                          : []),
                      ],
                      onClick: ({ key }) => {
                        if (key === 'code') setRightTab('code');
                        else if (key === 'console') setRightTab('console');
                        else if (key === 'newfile') setNewFileOpen(true);
                        else if (key === 'export') handleExportHtml();
                        else if (key === 'restore') {
                          Modal.confirm({
                            title: '恢复此内置模板为出厂默认源码？',
                            okText: '恢复',
                            cancelText: '取消',
                            zIndex: DS_Z.modal,
                            onOk: () => void handleRestoreBuiltin(),
                          });
                        } else if (key.startsWith('rollback:')) {
                          const v = key.slice('rollback:'.length);
                          Modal.confirm({
                            title: `回滚到 v${v} 的历史快照？`,
                            okText: '回滚',
                            cancelText: '取消',
                            zIndex: DS_Z.modal,
                            onOk: () => void handleRollback(v),
                          });
                        }
                      },
                    }}
                  >
                    <Button size="small">更多</Button>
                  </Dropdown>
                </Space>
              </div>

              {rightTab === 'code' && detail && (
                <div
                  style={{
                    padding: '6px 12px',
                    borderBottom: '1px solid var(--ds-border)',
                    background: 'var(--ds-surface-subtle)',
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    flexWrap: 'wrap',
                  }}
                >
                  {(detail.files || ['index.html', 'manifest.json']).map((fname) => (
                    <Tag
                      key={fname}
                      color={fname === activeFile ? 'blue' : undefined}
                      style={{ margin: 0, cursor: 'pointer', fontSize: 11 }}
                      onClick={() => requestSwitchFile(fname)}
                    >
                      {fname}
                    </Tag>
                  ))}
                </div>
              )}

              {/* 运行时报错自动露出红条 + 让 AI 修复（只显异常） */}
              {errorCount > 0 && (
                <div
                  style={{
                    padding: '6px 12px',
                    borderBottom: '1px solid var(--ds-border)',
                    background: 'var(--ds-error-bg)',
                    color: 'var(--ds-error)',
                    fontSize: 11.5,
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    gap: 8,
                  }}
                >
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    运行时捕获 {errorCount} 条异常：{runtimeLogs.filter((l) => l.level === 'error').slice(-1)[0]?.message}
                  </span>
                  <Space size={4}>
                    <Button size="small" onClick={() => setRightTab('console')}>查看</Button>
                    <Button size="small" type="primary" danger loading={generating} onClick={handleFixRuntimeErrors}>
                      让 AI 修复报错
                    </Button>
                  </Space>
                </div>
              )}

              <div
                style={{
                  flex: 1,
                  minHeight: 0,
                  background: 'var(--ds-surface-subtle)',
                  display: 'flex',
                  justifyContent: 'center',
                  alignItems: 'stretch',
                  overflow: 'hidden',
                }}
              >
                {!detail ? (
                  <div style={{ margin: 'auto' }}><Empty description="生成或选择插件即可实时预览" /></div>
                ) : rightTab === 'preview' ? (
                  <MicroPluginHost
                    pluginId={detail.id}
                    title={detail.name}
                    html={detailFileContents['index.html'] || detail.html || ''}
                    fileContents={detailFileContents}
                    permissions={detail.permissions || []}
                    novelContext={novelContextPayload}
                    contextHandlers={previewContextHandlers}
                    mode="preview"
                    nonce={previewNonce}
                    paused={!active}
                    onRuntimeLog={handleRuntimeLog}
                    style={{ width: '100%', height: '100%' }}
                  />
                ) : rightTab === 'code' ? (
                  <Input.TextArea
                    value={codeDraft}
                    onChange={(e) => setCodeDraft(e.target.value)}
                    style={{
                      width: '100%',
                      height: '100%',
                      border: 'none',
                      borderRadius: 0,
                      resize: 'none',
                      fontFamily: 'var(--ds-font-mono)',
                      fontSize: 12,
                      lineHeight: 1.6,
                    }}
                  />
                ) : (
                  <div style={{ width: '100%', height: '100%', overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {runtimeLogs.length === 0 ? (
                      <div style={{ margin: 'auto', textAlign: 'center', color: 'var(--ds-text-secondary)', fontSize: 12.5 }}>
                        <Tag color="green">运行健康</Tag>
                        <div style={{ marginTop: 6 }}>当前沙盒预览零运行报错。</div>
                      </div>
                    ) : (
                      runtimeLogs.map((l, idx) => (
                        <div
                          key={idx}
                          style={{
                            padding: '8px 10px',
                            borderRadius: 8,
                            border: '1px solid var(--ds-border)',
                            background: 'var(--ds-surface)',
                            fontFamily: 'var(--ds-font-mono)',
                            fontSize: 11.5,
                            color: l.level === 'error' ? 'var(--ds-error)' : l.level === 'warn' ? 'var(--ds-warning)' : 'var(--ds-text-secondary)',
                          }}
                        >
                          [{l.time}] [{l.level.toUpperCase()}] {l.message}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        </>
      )}

      {/* 官方模板试用预览弹窗 */}
      <Modal
        open={Boolean(previewItem)}
        title={previewItem ? `试用预览 · ${previewItem.name}` : '试用预览'}
        width={860}
        zIndex={DS_Z.modal}
        onCancel={() => setPreviewItem(null)}
        footer={
          previewItem ? (
            <Space>
              <Button onClick={() => void handleDuplicate(previewItem.id)}>复制去改</Button>
              <Button
                type="primary"
                loading={installingTemplateId === previewItem.id}
                onClick={() => void handleInstallTemplate(previewItem)}
              >
                {installedBySlug.has(previewItem.id) ? '重新安装' : '一键安装'}
              </Button>
            </Space>
          ) : null
        }
      >
        {previewItem && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <Space size={8} wrap>
              <Text type="secondary" style={{ fontSize: 12.5 }}>{previewItem.description}</Text>
              <PermissionSummary permissions={previewItem.permissions} />
              {currentNovel && (
                <Text type="secondary" style={{ fontSize: 11.5 }}>已绑定{formatBookTitle(currentNovel.title)}</Text>
              )}
            </Space>
            {previewLogs.some((l) => l.level === 'error') && (
              <div
                style={{
                  padding: '6px 10px',
                  borderRadius: 8,
                  background: 'var(--ds-error-bg)',
                  color: 'var(--ds-error)',
                  fontSize: 11.5,
                }}
              >
                预览运行时报错：{previewLogs.filter((l) => l.level === 'error').slice(-1)[0]?.message}
              </div>
            )}
            <div style={{ height: 520, border: '1px solid var(--ds-border)', borderRadius: 10, overflow: 'hidden' }}>
              {previewLoading || !previewDetail ? (
                <div style={{ padding: 40, textAlign: 'center' }}><Spin /></div>
              ) : (
                <MicroPluginHost
                  pluginId={previewDetail.id}
                  title={previewDetail.name}
                  html={previewDetail.html || ''}
                  fileContents={previewDetail.fileContents ?? previewDetail.file_contents ?? {}}
                  permissions={previewDetail.permissions || []}
                  novelContext={novelContextPayload}
                  contextHandlers={previewContextHandlers}
                  mode="preview"
                  nonce={`trial_${previewDetail.id}`}
                  paused={!active}
                  onRuntimeLog={(e) => setPreviewLogs((prev) => [...prev.slice(-9), e])}
                  style={{ width: '100%', height: '100%' }}
                />
              )}
            </div>
          </div>
        )}
      </Modal>

      {/* 新建附加工程文件弹窗（更多菜单） */}
      <Modal
        open={newFileOpen}
        title="新建工程文件"
        okText="新建"
        cancelText="取消"
        zIndex={DS_Z.modal}
        onCancel={() => setNewFileOpen(false)}
        onOk={() => void handleCreateExtraFile()}
      >
        <Input
          value={newFileName}
          maxLength={64}
          onChange={(e) => setNewFileName(e.target.value)}
          placeholder="例如：style.css 或 app.js（在 index.html 用相对路径引入）"
        />
      </Modal>
    </div>
  );
};

export default PluginWorkbench;
