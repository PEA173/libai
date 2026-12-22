import { searchMatch } from '@/utils/pinyinSearch';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Space,
  Spin,
  Switch,
  Tag,
  Tooltip,
  Typography,
  message as antdMessage,
} from 'antd';
import client, { aiClient, unwrapData } from '@/api/client';
import { charactersApi, outlinesApi } from '@/api/creative';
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
  '适配 390px 手机端单列流畅交互，防止文字溢出截断',
];

/** ISO 时间戳 -> 本地可读（历史卡不再裸显 2026-12-18T16:37:16） */
export function formatPluginTime(raw: string): string {
  if (!raw) return '';
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw;
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 后端线并行下发的官方模板（builtin=true 出现在 workbench list）；未下发时如实提示不造假 */
export const OFFICIAL_TEMPLATE_SLUGS: Array<{ slug: string; label: string }> = [
  { slug: 'word-goal', label: '码字目标' },
  { slug: 'pomodoro', label: '番茄钟' },
  { slug: 'character-relations', label: '人物关系' },
  { slug: 'foreshadow-tracker', label: '伏笔追踪' },
  { slug: 'inspiration-dice', label: '灵感骰子' },
];

const ONE_SENTENCE_EXAMPLES = [
  '做一个码字目标进度条，能读我的字数统计，达标时庆祝一下',
  '做一个番茄钟，25 分钟专注 5 分钟休息，记录今天完成了几轮',
  '做一个人物关系图，能读我的人物表，点人物看他的关系',
  '做一个伏笔追踪器，能读大纲，帮我记哪些伏笔还没回收',
  '做一个灵感骰子，随机组合人物、地点和冲突给我开新章',
];

interface InstalledEntry {
  slug: string;
  name: string;
  version?: string;
  permissions?: string[];
  slots: MicroPluginSlot[];
}

/** 权限清单人话展示（安装/槽位/模板卡共用）；写回权限橙色突出，原始权限名放 title */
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

/** 四槽位选择：装完出现在哪，可多选，至少一个 */
const SlotPicker: React.FC<{
  value: MicroPluginSlot[];
  onChange: (next: MicroPluginSlot[]) => void;
  disabled?: boolean;
  compact?: boolean;
}> = ({ value, onChange, disabled, compact }) => (
  <div
    style={{
      display: 'flex',
      flexDirection: compact ? 'row' : 'column',
      flexWrap: compact ? 'wrap' : undefined,
      gap: compact ? '2px 12px' : 6,
    }}
  >
    {MICRO_PLUGIN_SLOTS.map((slot) => {
      const checked = value.includes(slot.value);
      return (
        <Checkbox
          key={slot.value}
          checked={checked}
          disabled={disabled || (checked && value.length === 1)}
          onChange={(e) => {
            const next = e.target.checked
              ? [...value, slot.value]
              : value.filter((x) => x !== slot.value);
            if (next.length > 0) onChange(next);
          }}
        >
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>{slot.label}</span>
          {!compact && (
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)', marginLeft: 6 }}>{slot.hint}</span>
          )}
        </Checkbox>
      );
    })}
  </div>
);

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
  const [viewport, setViewport] = useState<'desktop' | 'mobile'>('desktop');
  const [bindNovel, setBindNovel] = useState(true);
  const [previewNonce, setPreviewNonce] = useState(() => `n_${Date.now()}`);
  const [runtimeLogs, setRuntimeLogs] = useState<RuntimeLogEntry[]>([]);

  // 新建插件弹窗
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [newDesc, setNewDesc] = useState('');
  const [newCategory, setNewCategory] = useState('自定义工具');
  const [newSlots, setNewSlots] = useState<MicroPluginSlot[]>(['nav_page']);
  const [creating, setCreating] = useState(false);
  // 无选中插件时直接生成会自动建插件，槽位先在这里选好
  const [pendingSlots, setPendingSlots] = useState<MicroPluginSlot[]>(['nav_page']);
  const [listSearch, setListSearch] = useState('');
  // 顶部三件套页签：插件管理（原三栏）/ 一句话制作 / 官方模板库
  const [topTab, setTopTab] = useState<'manage' | 'onesentence' | 'templates'>('manage');
  const [onePrompt, setOnePrompt] = useState('');
  const [oneCreatedId, setOneCreatedId] = useState('');
  const [installedEntries, setInstalledEntries] = useState<InstalledEntry[]>([]);
  const [installedLoadFailed, setInstalledLoadFailed] = useState(false);
  const [templateSlots, setTemplateSlots] = useState<Record<string, MicroPluginSlot[]>>({});
  const [installingTemplateId, setInstallingTemplateId] = useState('');
  const [slotSaving, setSlotSaving] = useState(false);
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

  // 新建工程文件弹窗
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

  const handleRuntimeLog = useCallback((entry: MicroPluginRuntimeLog) => {
    setRuntimeLogs((prev) => [...prev.slice(-29), entry]);
  }, []);

  const novelContextPayload = useMemo(() => {
    if (!bindNovel || !currentNovel) return null;
    const rawContent = currentChapter?.content || '';
    const plainExcerpt = rawContent.replace(/<[^>]+>/g, '\n').replace(/\n{2,}/g, '\n').trim().slice(0, 1500);
    return {
      novelTitle: currentNovel.title || '',
      novelSummary: currentNovel.description || '',
      chaptersCount: Array.isArray(chapters) ? chapters.length : 0,
      firstChapterExcerpt: plainExcerpt,
    };
  }, [bindNovel, currentNovel, chapters, currentChapter]);

  /** 预览态真数据 handlers：绑定作品时人物/大纲/字数走真实接口与章节列表，未绑定明示错误 */
  const previewContextHandlers = useMemo<MicroPluginContextHandlers>(() => {
    // 绑定开关关掉就真不给数据（原 handlers 不看开关，关了照样读人物/大纲/字数）
    const novelId = bindNovel && currentNovel?.id ? String(currentNovel.id) : '';
    const trim = (resp: unknown, what: string) => {
      const raw = (resp as any)?.data ?? resp;
      if (!Array.isArray(raw)) throw new Error(`${what}接口返回异常（非列表）`);
      return {
        items: raw.slice(0, 200).map((it: any) => {
          const title = it.title ?? it.name ?? '';
          const content = String(it.content ?? '').slice(0, 4000);
          return { id: it.id, title, name: title, content, description: content, order: it.order };
        }),
        count: raw.length,
        truncated: raw.length > 200,
      };
    };
    return {
      getBook: () =>
        novelId && currentNovel
          ? { novelId, novelTitle: currentNovel.title || '', novelSummary: currentNovel.description || '' }
          : null,
      getCharacters: async () => {
        if (!novelId) throw new Error('预览未绑定作品：先在书架打开一部小说并开启「绑定作品」');
        const r = trim(await charactersApi.list(novelId), '人物');
        return { characters: r.items, count: r.count, truncated: r.truncated, source: 'charactersApi.list' };
      },
      getOutline: async () => {
        if (!novelId) throw new Error('预览未绑定作品：先在书架打开一部小说并开启「绑定作品」');
        const r = trim(await outlinesApi.list(novelId), '大纲');
        return { outlines: r.items, count: r.count, truncated: r.truncated, source: 'outlinesApi.list' };
      },
      getStats: () => {
        if (!novelId) throw new Error('预览未绑定作品：先在书架打开一部小说并开启「绑定作品」');
        const mine = (chapters || []).filter((c: any) => String(c.novelId) === novelId);
        const liveText = String(currentChapter?.content || '').replace(/<[^>]+>/g, '');
        const chapterWordCount = liveText.replace(/\s/g, '').length;
        let totalWordCount = 0;
        let sawCurrent = false;
        for (const c of mine as any[]) {
          if (String(c.id) === String(currentChapter?.id)) {
            totalWordCount += chapterWordCount;
            sawCurrent = true;
          } else {
            totalWordCount += Number(c.wordCount || 0);
          }
        }
        if (!sawCurrent) totalWordCount += chapterWordCount;
        return {
          chapterId: currentChapter?.id || '',
          chapterTitle: currentChapter?.title || '',
          chapterWordCount,
          totalWordCount,
          totalWords: totalWordCount,
          chapterCount: mine.length,
          degraded: mine.length === 0,
          source: 'chapter list wordCount + current chapter text',
        };
      },
    };
  }, [bindNovel, chapters, currentChapter, currentNovel]);

  const loadList = useCallback(async (preferId?: string) => {
    setLoadingList(true);
    try {
      const resp: any = await client.get('/plugins/workbench/list');
      const rawList = unwrapData(resp);
      const arr: MicroPluginSummary[] = Array.isArray(rawList) ? rawList : [];
      // 清除列表中现存（或同名重建）的 ID，避免删除守卫误伤后续生成
      arr.forEach((x) => deletedIdsRef.current.delete(x.id));
      setItems(arr);
      const nextId = preferId || selectedIdRef.current || (arr[0]?.id ?? '');
      if (nextId && arr.some((x) => x.id === nextId)) {
        setSelectedId(nextId);
      } else if (arr.length > 0) {
        setSelectedId(arr[0].id);
      } else {
        setSelectedId('');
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

  /** 已安装清单：四槽位各查一次现有 installed 端点，按 slug 合并出现位置 */
  const loadInstalled = useCallback(async () => {
    const results = await Promise.allSettled(
      MICRO_PLUGIN_SLOTS.map((slot) =>
        client.get('/plugins/workbench/installed', { params: { slot: slot.value } }),
      ),
    );
    const map = new Map<string, InstalledEntry>();
    results.forEach((r, i) => {
      if (r.status !== 'fulfilled') return;
      const arr = unwrapData(r.value as any);
      if (!Array.isArray(arr)) return;
      arr.forEach((x: any) => {
        const slug = x?.slug || x?.id;
        if (!slug) return;
        const prev = map.get(slug);
        if (prev) {
          if (!prev.slots.includes(MICRO_PLUGIN_SLOTS[i].value)) prev.slots.push(MICRO_PLUGIN_SLOTS[i].value);
        } else {
          map.set(slug, {
            slug,
            name: x?.name || slug,
            version: x?.version,
            permissions: Array.isArray(x?.permissions) ? x.permissions : undefined,
            slots: [MICRO_PLUGIN_SLOTS[i].value],
          });
        }
      });
    });
    setInstalledEntries([...map.values()]);
    // 任一槽位没读到都明示：只读到一部分时「已安装」清单不完整，不能装全
    setInstalledLoadFailed(results.some((r) => r.status !== 'fulfilled'));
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

  const handleCreate = async () => {
    if (!newName.trim()) {
      antdMessage.warning('请先填写微插件名称');
      return;
    }
    setCreating(true);
    try {
      const resp: any = await client.post('/plugins/workbench/create', {
        name: newName.trim(),
        description: newDesc.trim(),
        category: newCategory.trim() || '自定义工具',
        slots: newSlots,
      });
      const created = unwrapData(resp);
      if (!created?.id) throw new Error('后端没回新插件，创建未完成');
      setCreateOpen(false);
      setNewName('');
      setNewDesc('');
      setNewSlots(['nav_page']);
      antdMessage.success('微插件已创建');
      await loadList(created?.id);
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '创建微插件失败，请稍后再试');
    } finally {
      setCreating(false);
    }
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
          slots: pendingSlots,
        });
        const created = unwrapData<MicroPluginSummary>(createResp);
        if (!created?.id) {
          antdMessage.error('自动创建微插件失败，请手动点击左侧新建');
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
          antdMessage.warning(`已升级至 v${payload.plugin.version}，请查看右侧自检详情`);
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

  /** 一句话制作：强制新建插件→AI 生成→即时预览（不迭代当前选中插件） */
  const handleOneSentence = async () => {
    if (!onePrompt.trim()) {
      antdMessage.warning('先用一句话描述你想要的小工具');
      return;
    }
    if (isDirty) {
      antdMessage.warning('当前插件源码有未保存草稿，请先在「插件管理」保存或放弃后再一句话制作');
      return;
    }
    const id = await handleGenerate(onePrompt, { forceCreate: true });
    if (id) {
      setOneCreatedId(id);
      setOnePrompt('');
    }
  };

  /** 官方模板直接安装到所选槽位（现有 install 端点，权限清单在卡上明示） */
  const handleInstallTemplate = async (it: MicroPluginSummary) => {
    const slots = templateSlots[it.id] ?? normalizeSlots(it.slots);
    setInstallingTemplateId(it.id);
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(it.id)}/install`, { slots });
      if (!unwrapData(resp)) throw new Error('后端没回安装结果，安装未确认');
      const permNote = (it.permissions || []).map(microPluginPermissionLabel).join('、');
      antdMessage.success(
        `已安装官方模板「${it.name}」到${slots.map((x) => MICRO_PLUGIN_SLOT_LABEL[x] || x).join('、')}${permNote ? `（权限：${permNote}）` : ''}`,
      );
      window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
      onInstalled?.();
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '安装模板失败，请稍后再试');
    } finally {
      setInstallingTemplateId('');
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
      const slotNames = normalizeSlots(detail.slots)
        .map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s)
        .join('、');
      antdMessage.success(
        `${resp?.message || `已安装 ${detail.name} 到梨白插件库`}（出现位置：${slotNames}）${migratedNote}`,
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

  const handleChangeSlots = async (next: MicroPluginSlot[]) => {
    if (!detail || !selectedId) {
      setPendingSlots(next);
      return;
    }
    setSlotSaving(true);
    try {
      const resp: any = await client.put(`/plugins/workbench/${encodeURIComponent(selectedId)}/slots`, {
        slots: next,
      });
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        setDetail(updated);
        void loadList(selectedId);
        void loadInstalled();
        window.dispatchEvent(new CustomEvent('libai:micro-plugins-changed'));
        antdMessage.success(
          `安装位置已更新：${next.map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s).join('、')}（已安装的要重新安装后才搬到新位置）`,
        );
      } else {
        antdMessage.error('更新安装位置没得到后端确认，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '更新安装位置失败');
    } finally {
      setSlotSaving(false);
    }
  };

  const handleDuplicate = async (slug: string, switchToManage = false) => {
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(slug)}/duplicate`);
      const created = unwrapData(resp);
      if (!created?.id) throw new Error('后端没回新插件，复制未完成');
      antdMessage.success('已复制为我的插件，可以随便改');
      await loadList(created?.id);
      if (switchToManage) setTopTab('manage');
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

  const handleRestoreBuiltin = async () => {
    if (!selectedId) return;
    try {
      const resp: any = await client.post(`/plugins/workbench/${encodeURIComponent(selectedId)}/restore`);
      const updated: MicroPluginDetail | undefined = unwrapData<MicroPluginDetail>(resp);
      if (updated) {
        setDetail(updated);
        setActiveFile('index.html');
        setCodeDraft(updated.html || '');
        setRuntimeLogs([]);
        setPreviewNonce(`n_${Date.now()}`);
        antdMessage.success('已恢复内置模板出厂默认源码');
        void loadList(selectedId);
      } else {
        antdMessage.error('恢复默认没得到后端确认，请重试');
      }
    } catch (err: any) {
      antdMessage.error(err?.response?.data?.detail || '恢复默认失败');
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
    const usesHostOnly = /libai\s*\.\s*(novels|ai)\s*\.|context\s*\.\s*(chapter|selection|characters|outline|stats)\s*\./.test(merged);
    const blob = new Blob([merged], { type: 'text/html;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${detail.id}-v${detail.version}.html`;
    a.click();
    URL.revokeObjectURL(url);
    if (usesHostOnly) {
      antdMessage.warning('已导出离线 HTML：本地存档可用，但书架/AI/章节/人物/大纲/字数上下文离线不可用，点到会明确提示');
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
  const filteredItems = items.filter((it) => {
    const q = listSearch.trim().toLowerCase();
    if (!q) return true;
    return [it.name, it.category, it.description, it.id].some((x) =>
      searchMatch(String(x || ''), q),
    );
  });
  // 窄容器堆叠成单列（外层自己滚），宽容器三栏：左库收窄、中栏加宽、预览保宽。
  // 高度走父级 flex 链 100% 铺满（旧 calc(100dvh-268px) 猜壳层占用，底部白留一大截）；
  // minHeight 只作极矮窗口的下限，超了由壳主区滚动，不套娃。
  const stacked = boxWidth < 1024;
  const gridColumns = stacked
    ? 'minmax(0, 1fr)'
    : boxWidth < 1400
      ? '236px minmax(320px, 1fr) minmax(360px, 1.3fr)'
      : '264px minmax(380px, 1.15fr) minmax(420px, 1.35fr)';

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
  const oneDetail = detail && detail.id === oneCreatedId ? detail : null;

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
      {/* 顶部三件套页签 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', flexShrink: 0 }}>
        <Segmented
          size="large"
          value={topTab}
          onChange={(v) => setTopTab(v as 'manage' | 'onesentence' | 'templates')}
          options={[
            { label: '插件管理', value: 'manage' },
            { label: '一句话制作', value: 'onesentence' },
            { label: '官方模板库', value: 'templates' },
          ]}
        />
        <Text type="secondary" style={{ fontSize: 12 }}>
          {topTab === 'manage'
            ? '库、对话生成、预览/代码/控制台都在这里；已安装与权限清单见下方'
            : topTab === 'onesentence'
              ? '一句话描述，自动创建并生成，生成后可继续对话迭代'
              : '官方模板库，暂无第三方市场'}
        </Text>
      </div>

      {topTab === 'manage' && (
        <>
          {/* 已安装清单：出现位置 + 权限人话 */}
          <div
            style={{
              border: '1px solid var(--ds-border)',
              borderRadius: 12,
              background: 'var(--ds-surface)',
              padding: '8px 12px',
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              flexWrap: 'wrap',
              flexShrink: 0,
            }}
          >
            <strong style={{ fontSize: 12.5 }}>已安装到梨白（{installedEntries.length}）</strong>
            {installedLoadFailed ? (
              <Text type="danger" style={{ fontSize: 12 }}>
                已安装清单没读全（有槽位读取失败），下方清单可能不完整，请稍后刷新
              </Text>
            ) : installedEntries.length === 0 ? (
              <Text type="secondary" style={{ fontSize: 12 }}>
                暂未安装任何插件：在右侧预览通过自检后点「安装到插件库」，或去「官方模板库」一键安装
              </Text>
            ) : (
              installedEntries.map((entry) => {
                const perms =
                  entry.permissions ?? items.find((x) => x.id === entry.slug)?.permissions;
                return (
                  <span
                    key={entry.slug}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 4,
                      flexWrap: 'wrap',
                      border: '1px solid var(--ds-border)',
                      borderRadius: 8,
                      padding: '3px 8px',
                      fontSize: 12,
                    }}
                  >
                    <strong>{entry.name}</strong>
                    <Text type="secondary" style={{ fontSize: 11.5 }}>
                      {entry.slots.map((x) => MICRO_PLUGIN_SLOT_LABEL[x] || x).join('、')}
                    </Text>
                    {perms ? (
                      <MicroPluginPermissionTags permissions={perms} />
                    ) : (
                      <Text type="secondary" style={{ fontSize: 11 }}>权限见下方详情</Text>
                    )}
                  </span>
                );
              })
            )}
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: gridColumns,
              gridTemplateRows: stacked ? 'minmax(240px, auto) minmax(460px, auto) minmax(460px, auto)' : 'minmax(0, 1fr)',
              gap: 12,
              flex: 1,
              width: '100%',
              minWidth: 0,
              minHeight: stacked ? undefined : 480,
            }}
          >
      {/* 左栏：微插件列表与新建 */}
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
          <strong style={{ fontSize: 13 }}>微插件库 ({items.length})</strong>
          <Button type="primary" size="small" onClick={() => setCreateOpen(true)}>
            + 新建
          </Button>
        </div>
        <div style={{ padding: '8px 8px 0' }}>
          <Input
            size="small"
            allowClear
            value={listSearch}
            onChange={(e) => setListSearch(e.target.value)}
            placeholder="搜索名称 / 分类"
            aria-label="搜索微插件"
          />
        </div>
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {loadingList ? (
            <div style={{ padding: 24, textAlign: 'center' }}><Spin size="small" /></div>
          ) : filteredItems.length === 0 ? (
            <Empty
              description={items.length === 0 ? '暂无微插件' : '没有匹配的微插件'}
              image={Empty.PRESENTED_IMAGE_SIMPLE}
            />
          ) : (
            filteredItems.map((it) => {
              const active = it.id === selectedId;
              const fCount = it.fileCount ?? it.file_count ?? 2;
              return (
                <div
                  key={it.id}
                  onClick={() => requestSelectPlugin(it.id)}
                  style={{
                    padding: '9px 10px',
                    borderRadius: 8,
                    border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                    background: active ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span
                      style={{
                        fontSize: 13,
                        fontWeight: 600,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {it.name}
                    </span>
                    <Space size={4}>
                      {it.builtin && (
                        <Tag color="gold" style={{ margin: 0, fontSize: 10 }}>官方模板</Tag>
                      )}
                      <Tag style={{ margin: 0, fontSize: 10 }}>v{it.version}</Tag>
                    </Space>
                  </div>
                  <div
                    style={{
                      fontSize: 11,
                      color: 'var(--ds-text-tertiary)',
                      marginTop: 4,
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                    }}
                  >
                    <span>
                      {it.category} · {fCount} 个文件
                      {it.corrupted ? ' · 清单异常' : ''}
                      {' · '}
                      {normalizeSlots(it.slots).map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s).join('/')}
                    </span>
                    <Space size={2}>
                      <Tooltip title="复制一份为我的插件，随便改不影响原版">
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
                    {!it.builtin && (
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
                    )}
                    </Space>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 中栏：AI 多模态对话迭代 + 权限标签 + 自检 + 版本快照回滚 */}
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
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {detail?.name || 'AI 插件研发工作台'}
            </div>
            <Text
              type="secondary"
              style={{
                fontSize: 11,
                display: 'block',
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              离线安全沙盒 · 可读绑定作品信息、本地保存插件数据
            </Text>
          </div>
          <Space size={4}>
            {detail?.builtin && (
              <Popconfirm
                title="恢复此内置模板为出厂默认源码？"
                okText="恢复"
                cancelText="取消"
                onConfirm={() => void handleRestoreBuiltin()}
              >
                <Button size="small">恢复默认</Button>
              </Popconfirm>
            )}
            {detail && (
              <Tag color={checksPassed ? 'green' : 'red'} style={{ margin: 0 }}>
                {checksPassed ? `v${detail.version} · 自检通过` : `v${detail.version} · 未通过`}
              </Tag>
            )}
          </Space>
        </div>

        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column' }}>
        {/* 声明权限 + 当前版本安全与结构自检条 */}
        {detail && (
          <div
            style={{
              padding: '6px 12px',
              borderBottom: '1px solid var(--ds-border)',
              background: 'var(--ds-surface-subtle)',
              display: 'flex',
              flexWrap: 'wrap',
              gap: 4,
              alignItems: 'center',
            }}
          >
            <span style={{ fontSize: 11, fontWeight: 600 }}>权限清单</span>
            <MicroPluginPermissionTags permissions={detail.permissions} />
            {detail.checks?.checks.map((c, idx) => (
              <Tooltip key={idx} title={c.detail}>
                <Tag color={c.ok ? 'green' : 'red'} style={{ margin: 0, fontSize: 10 }}>
                  {c.ok ? '✓' : '✗'} {c.name}
                </Tag>
              </Tooltip>
            ))}
          </div>
        )}

        {/* 安装位置（四槽位）：有详情改当前插件，空态决定直接生成时建到哪 */}
        <div
          style={{
            padding: '6px 12px',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            flexWrap: 'wrap',
          }}
        >
          <Tooltip title="装完出现在哪，可多选。编辑器扩展能读章节/划词，写回须你逐次确认；孵化小部件带项目上下文；命令面板用 Ctrl+Shift+P 触发">
            <span style={{ fontSize: 11.5, fontWeight: 600, whiteSpace: 'nowrap' }}>安装位置</span>
          </Tooltip>
          <SlotPicker
            compact
            value={detail ? normalizeSlots(detail.slots) : pendingSlots}
            disabled={slotSaving}
            onChange={(next) => void handleChangeSlots(next)}
          />
          {slotSaving && <Spin size="small" />}
        </div>

        {/* 历史迭代记录与一键回滚 */}
        <div style={{ flex: 1, padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
          {loadingDetail ? (
            <div style={{ padding: 28, textAlign: 'center' }}><Spin /></div>
          ) : !detail ? (
            <Empty description="直接在下方描述需求即可开始，或在左侧选择/新建微插件" />
          ) : (
            <>
              {(detail.history || []).map((h, i) => {
                const canRollback = Boolean(h.hasSnapshot ?? h.has_snapshot) && h.version !== detail.version;
                return (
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
                      <Space size={6}>
                        {canRollback && (
                          <Popconfirm
                            title={`回滚到 v${h.version} 的历史快照？`}
                            okText="回滚"
                            cancelText="取消"
                            onConfirm={() => void handleRollback(h.version)}
                          >
                            <Button type="link" size="small" style={{ padding: 0, height: 'auto', fontSize: 11 }}>
                              回滚到此版
                            </Button>
                          </Popconfirm>
                        )}
                        <span style={{ fontSize: 10.5, color: 'var(--ds-text-tertiary)' }}>{formatPluginTime(h.timestamp)}</span>
                      </Space>
                    </div>
                    <div style={{ color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>{h.summary}</div>
                    {/* 自检全项已在中栏顶部展示，历史卡只留失败项，避免两遍绿标签占屏 */}
                    {Array.isArray(h.checks) && h.checks.some((c) => !c.ok) && (
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 6 }}>
                        {h.checks.filter((c) => !c.ok).map((c, idx) => (
                          <Tooltip key={idx} title={c.detail}>
                            <Tag color="red" style={{ margin: 0, fontSize: 10 }}>
                              ✗ {c.name}
                            </Tag>
                          </Tooltip>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
              {generating && (
                <div style={{ padding: 16, textAlign: 'center', borderRadius: 10, border: '1px dashed var(--ds-border)' }}>
                  <Spin tip="AI 正在编写页面并执行安全与结构自检…" />
                </div>
              )}
            </>
          )}
        </div>
        </div>

        {/* 快捷迭代提示 + 多模态参考图 + 输入框：固定底部，胶囊横滚不挤输入区 */}
        <div style={{ padding: '10px 12px 12px', borderTop: '1px solid var(--ds-border)', display: 'flex', flexDirection: 'column', gap: 8, flexShrink: 0 }}>
          <div style={{ display: 'flex', flexWrap: 'nowrap', gap: 4, overflowX: 'auto', paddingBottom: 2 }}>
            {QUICK_PROMPTS.map((q) => (
              <Tag
                key={q}
                title={q}
                style={{ margin: 0, fontSize: 11, cursor: 'pointer', flexShrink: 0 }}
                onClick={() => {
                  // 追加而不是覆盖：已写了一半的需求不能被胶囊整段冲掉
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
            autoSize={{ minRows: 5, maxRows: 9 }}
            style={{ minHeight: 104, fontSize: 13, lineHeight: 1.6 }}
            maxLength={8000}
            placeholder="描述你要让 AI 做什么（可附 1~2 张参考图；能读绑定作品信息、本地存档，装到编辑器后还能读章节）"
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
              {/* 窄栏时提示语让位：附参考图与发送按钮必须同行完整可见 */}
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

      {/* 右栏：离线 CSP 沙盒预览 + 多文件源码编辑 + 桥接与报错控制台 + 安装 */}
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
          <Segmented
            size="small"
            value={rightTab}
            disabled={!detail}
            onChange={(v) => setRightTab(v as 'preview' | 'code' | 'console')}
            options={[
              { label: '实时预览', value: 'preview' },
              { label: isDirty ? '工程源码 *' : '工程源码', value: 'code' },
              { label: errorCount > 0 ? `控制台 (${errorCount})` : '控制台', value: 'console' },
            ]}
          />
          <Space size={6} wrap>
            <Tooltip title={currentNovel ? `向沙盒注入只读作品信息：《${currentNovel.title}》` : '请先在书架打开一部小说以绑定作品上下文'}>
              <Space size={4} style={{ fontSize: 11 }}>
                <span>{currentNovel ? '绑定作品' : '绑定作品（未打开作品）'}</span>
                <Switch size="small" checked={bindNovel && Boolean(currentNovel)} disabled={!currentNovel} onChange={setBindNovel} />
              </Space>
            </Tooltip>
            {rightTab === 'preview' && (
              <Segmented
                size="small"
                value={viewport}
                onChange={(v) => setViewport(v as 'desktop' | 'mobile')}
                options={[
                  { label: '桌面', value: 'desktop' },
                  { label: '手机', value: 'mobile' },
                ]}
              />
            )}
            {rightTab === 'code' && (
              <Button type="primary" size="small" loading={savingCode} disabled={!isDirty} onClick={() => void handleSaveCode()}>
                保存 {activeFile}
              </Button>
            )}
            <Tooltip
              title={
                !detail
                  ? '先选择或新建微插件'
                  : isDirty
                    ? '请先保存源码草稿后再安装'
                    : !checksPassed
                      ? '当前版本未通过安全自检，禁止安装'
                      : `安装后出现在：${normalizeSlots(detail.slots).map((s) => MICRO_PLUGIN_SLOT_LABEL[s] || s).join('、')}`
              }
            >
              <Button
                size="small"
                type="primary"
                ghost
                loading={installing}
                disabled={!detail?.html || isDirty || !checksPassed}
                onClick={handleInstallToLibai}
              >
                安装到插件库
              </Button>
            </Tooltip>
            <Tooltip
              title={
                !detail
                  ? '先选择或新建微插件'
                  : isDirty
                    ? '请先保存源码草稿后再导出'
                    : !checksPassed
                      ? '当前版本未通过安全自检，禁止导出'
                      : '导出离线单文件 HTML（本地存档可用，书架/AI/章节离线不可用）'
              }
            >
              <Button size="small" disabled={!detail?.html || isDirty || !checksPassed} onClick={handleExportHtml}>
                导出
              </Button>
            </Tooltip>
          </Space>
        </div>

        {/* 多文件切换条（仅在工程源码模式显示） */}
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
            <Button size="small" style={{ fontSize: 11, height: 22 }} onClick={() => setNewFileOpen(true)}>
              + 新建文件
            </Button>
          </div>
        )}

        {/* 运行时报错拦截条 */}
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

        {detail && rightTab === 'preview' && (
          <div
            style={{
              padding: '4px 12px',
              borderBottom: '1px solid var(--ds-border)',
              fontSize: 11,
              color: 'var(--ds-text-tertiary)',
              flexShrink: 0,
            }}
          >
            预览数据与安装后的数据分开存，安装时可选择把预览数据迁移过去。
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
            padding: rightTab === 'preview' && viewport === 'mobile' ? 14 : 0,
          }}
        >
          {!detail ? (
            <div style={{ margin: 'auto' }}><Empty description="选择微插件即可实时预览" /></div>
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
              style={{
                width: viewport === 'mobile' ? 390 : '100%',
                height: '100%',
                border: viewport === 'mobile' ? '1px solid var(--ds-border)' : 'none',
                borderRadius: viewport === 'mobile' ? 18 : 0,
              }}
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
                  {detail ? (
                    <>
                      <Tag color="green">运行健康</Tag>
                      <div style={{ marginTop: 6 }}>当前沙盒预览零运行报错，已启用离线安全隔离保护。</div>
                    </>
                  ) : (
                    <div>还没有插件在运行。先选择或新建微插件，运行日志会出现在这里。</div>
                  )}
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

      {topTab === 'onesentence' && (
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              border: '1px solid var(--ds-accent)',
              borderRadius: 14,
              background: 'var(--ds-surface)',
              padding: '18px 20px',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            <div>
              <div style={{ fontSize: 20, fontWeight: 700 }}>一句话，做个专属小工具</div>
              <Text type="secondary" style={{ fontSize: 12.5 }}>
                描述你想要什么，梨白自动创建插件、让 AI 生成并即时预览；不满意就在下方继续对话改。插件能读什么由它声明的权限决定（只读人物/大纲/字数等），写回正文须你逐次确认。
              </Text>
            </div>
            <Input.TextArea
              value={onePrompt}
              onChange={(e) => setOnePrompt(e.target.value)}
              autoSize={{ minRows: 3, maxRows: 6 }}
              maxLength={2000}
              style={{ fontSize: 15, lineHeight: 1.6 }}
              placeholder="例如：做一个伏笔追踪器，能读大纲，帮我记哪些伏笔还没回收"
              aria-label="一句话描述你想要的插件"
              onPressEnter={(e) => {
                if (!e.shiftKey) {
                  e.preventDefault();
                  void handleOneSentence();
                }
              }}
            />
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {ONE_SENTENCE_EXAMPLES.map((ex) => (
                <Tag key={ex} style={{ margin: 0, cursor: 'pointer', fontSize: 12 }} onClick={() => setOnePrompt(ex)}>
                  {ex}
                </Tag>
              ))}
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12.5, fontWeight: 600 }}>装完出现在哪</span>
              <SlotPicker compact value={pendingSlots} onChange={setPendingSlots} />
              <span style={{ flex: 1 }} />
              {generating && (
                <Button danger onClick={() => abortCtrlRef.current?.abort()}>停止</Button>
              )}
              <Button
                type="primary"
                size="large"
                loading={generating}
                disabled={!onePrompt.trim()}
                onClick={() => void handleOneSentence()}
              >
                生成并预览
              </Button>
            </div>
            {generating && (
              <div style={{ textAlign: 'center', padding: 8 }}>
                <Spin tip="正在创建插件并让 AI 生成，完成后这里即时预览…" />
              </div>
            )}
          </div>

          {oneDetail ? (
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: stacked ? 'minmax(0, 1fr)' : 'minmax(0, 1.4fr) minmax(300px, 1fr)',
                gap: 12,
                minHeight: 460,
              }}
            >
              <div
                style={{
                  border: '1px solid var(--ds-border)',
                  borderRadius: 12,
                  background: 'var(--ds-surface)',
                  overflow: 'hidden',
                  display: 'flex',
                  flexDirection: 'column',
                  minHeight: 460,
                }}
              >
                <div style={{ padding: '8px 12px', borderBottom: '1px solid var(--ds-border)', display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <strong style={{ fontSize: 13 }}>{oneDetail.name}</strong>
                  <Tag color={checksPassed ? 'green' : 'red'} style={{ margin: 0 }}>
                    v{oneDetail.version} · {checksPassed ? '自检通过' : '自检未通过'}
                  </Tag>
                  <MicroPluginPermissionTags permissions={oneDetail.permissions} />
                </div>
                <MicroPluginHost
                  pluginId={oneDetail.id}
                  title={oneDetail.name}
                  html={detailFileContents['index.html'] || oneDetail.html || ''}
                  fileContents={detailFileContents}
                  permissions={oneDetail.permissions || []}
                  novelContext={novelContextPayload}
                  contextHandlers={previewContextHandlers}
                  mode="preview"
                  nonce={previewNonce}
                  paused={!active}
                  onRuntimeLog={handleRuntimeLog}
                  style={{ flex: 1, minHeight: 400 }}
                />
              </div>
              <div
                style={{
                  border: '1px solid var(--ds-border)',
                  borderRadius: 12,
                  background: 'var(--ds-surface)',
                  padding: 14,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 10,
                }}
              >
                <strong style={{ fontSize: 13 }}>继续对话迭代</strong>
                <Input.TextArea
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  autoSize={{ minRows: 4, maxRows: 8 }}
                  maxLength={8000}
                  placeholder="哪里不满意就直说，例如：把字号放大，进度条改成绿色"
                  aria-label="继续迭代这个插件"
                  onPressEnter={(e) => {
                    if (!e.shiftKey) {
                      e.preventDefault();
                      void handleGenerate();
                    }
                  }}
                />
                <Space wrap>
                  <Button type="primary" loading={generating} disabled={!prompt.trim()} onClick={() => void handleGenerate()}>
                    让 AI 继续改
                  </Button>
                  <Button
                    type="primary"
                    ghost
                    loading={installing}
                    disabled={!oneDetail.html || isDirty || !checksPassed}
                    onClick={handleInstallToLibai}
                  >
                    安装到插件库
                  </Button>
                  <Button onClick={() => setTopTab('manage')}>去插件管理看代码</Button>
                </Space>
                <div>
                  <div style={{ fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>安装位置（装完出现在哪）</div>
                  <SlotPicker
                    compact
                    value={normalizeSlots(oneDetail.slots)}
                    disabled={slotSaving}
                    onChange={(next) => void handleChangeSlots(next)}
                  />
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  权限清单见左侧预览上方：只读类权限只能看不能改；带「写回正文」的插件每次写入前都会弹窗让你确认。
                </Text>
              </div>
            </div>
          ) : (
            !generating && (
              <Empty description="生成后这里即时预览，并可继续对话迭代、改安装位置、一键安装" />
            )
          )}
        </div>
      )}

      {topTab === 'templates' && (
        <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div
            style={{
              border: '1px solid var(--ds-border)',
              borderRadius: 12,
              background: 'var(--ds-surface-subtle)',
              padding: '10px 14px',
              fontSize: 12.5,
            }}
          >
            <strong>官方模板库，暂无第三方市场。</strong>
            这里只有梨白官方内置模板，没有第三方上架、评分或下载量。「复制为我的插件」后可随便改；「直接安装」则按所选位置装到梨白，权限清单在每张卡上明示。
            {missingOfficial.length > 0 && (
              <div style={{ marginTop: 4, color: 'var(--ds-text-tertiary)' }}>
                本批官方模板中{missingOfficial.map((x) => `「${x.label}」`).join('、')}尚未出现在插件列表里（后端模板未下发或未启用），下方只展示已下发的模板。
              </div>
            )}
          </div>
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
              {builtinTemplates.map((it) => (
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
                    <Tag color="gold" style={{ margin: 0, fontSize: 10 }}>官方模板</Tag>
                    <Tag style={{ margin: 0, fontSize: 10 }}>v{it.version}</Tag>
                  </div>
                  <Text type="secondary" style={{ fontSize: 12.5 }}>
                    {it.description || '（暂无说明）'}
                  </Text>
                  <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'center' }}>
                    <span style={{ fontSize: 11.5, fontWeight: 600 }}>权限清单</span>
                    <MicroPluginPermissionTags permissions={it.permissions} />
                  </div>
                  <div>
                    <div style={{ fontSize: 11.5, fontWeight: 600, marginBottom: 4 }}>安装到</div>
                    <SlotPicker
                      compact
                      value={templateSlots[it.id] ?? normalizeSlots(it.slots)}
                      onChange={(next) => setTemplateSlots((prev) => ({ ...prev, [it.id]: next }))}
                    />
                  </div>
                  {(() => {
                    const installed = installedEntries.find((x) => x.slug === it.id);
                    return installed ? (
                      <Text type="secondary" style={{ fontSize: 11.5 }}>
                        已安装到：{installed.slots.map((x) => MICRO_PLUGIN_SLOT_LABEL[x] || x).join('、')}
                      </Text>
                    ) : null;
                  })()}
                  <Space wrap style={{ marginTop: 'auto' }}>
                    <Button size="small" onClick={() => void handleDuplicate(it.id, true)}>
                      复制为我的插件
                    </Button>
                    <Button
                      size="small"
                      type="primary"
                      loading={installingTemplateId === it.id}
                      onClick={() => void handleInstallTemplate(it)}
                    >
                      {installedEntries.some((x) => x.slug === it.id) ? '重新安装到所选位置' : '直接安装到所选位置'}
                    </Button>
                  </Space>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 新建微插件弹窗 */}
      <Modal
        open={createOpen}
        title="新建可视化微插件"
        okText="创建"
        cancelText="取消"
        confirmLoading={creating}
        okButtonProps={{ disabled: !newName.trim() }}
        zIndex={DS_Z.modal}
        onCancel={() => setCreateOpen(false)}
        onOk={() => void handleCreate()}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>插件名称 *</div>
            <Input
              value={newName}
              maxLength={32}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="例如：修仙境界战力计算器 / 人物谱线图 / 文字解谜番外"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>分类标签</div>
            <Input
              value={newCategory}
              maxLength={40}
              onChange={(e) => setNewCategory(e.target.value)}
              placeholder="世界观工具 / 发布预演 / 互动番外"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4 }}>一句话用途说明</div>
            <Input.TextArea
              value={newDesc}
              maxLength={500}
              onChange={(e) => setNewDesc(e.target.value)}
              rows={2}
              placeholder="创建后即可在中间栏直接用自然语言或参考截图让 AI 迭代界面"
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 6 }}>安装位置（装完出现在哪，可多选）</div>
            <SlotPicker value={newSlots} onChange={setNewSlots} />
          </div>
        </div>
      </Modal>

      {/* 新建附加工程文件弹窗 */}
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
