import React, { useState, useEffect, useCallback, useMemo, useRef, lazy, Suspense } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Card, Button, Spin, List, Input, InputNumber, Tag, Typography, Empty, Modal,
  Space, Divider, message, Select, Checkbox, Dropdown, Alert, Slider, Collapse, Switch, Tooltip, Segmented,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  SearchOutlined, PlusOutlined, EyeOutlined, CopyOutlined,
  ReloadOutlined, RobotOutlined,
  LinkOutlined, HistoryOutlined, ThunderboltOutlined, BookOutlined, FireOutlined,
} from '@ant-design/icons';
import { useParams } from 'react-router-dom';
import { aiClient } from '@/api/client';
import { inspirationApi, streamPoolSource, autoSelectMaterials } from '@/api/incubate';
import { useIncubationStore, type IncubationProject } from '@/stores/useIncubationStore';
import { countTitleChars } from '@/utils/textCount';
import { loadIdeationPrefs, saveIdeationPrefs } from '@/utils/incubationAdaptive';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { injectBlueprintToProject } from '@/views/fusion/FusionWorkspace';
import type { PoolSourceCard, MarketAnalysisRef, BrainholeSummaryItem } from '@/api/incubate';
import type { SourceCardItem } from '@/types/incubation';

const FusionWorkspace = lazy(() => import('../fusion/FusionWorkspace'));
/* 对标选书：与百书熔炼同一套选书面板，只挑 1–5 本、不建融合会话 */
const FusionBookPicker = lazy(() => import('../fusion/FusionBookPicker'));
import type { PickedBenchmarkBook } from '../fusion/FusionBookPicker';
import {
  aggregateTopicChips,
  boardSpecs,
  buildBenchmarkText,
  grabBenchmark,
  type GrabResult,
  type PlatformGroup,
  type TopicChip,
} from './benchmarkBoards';
const { Title, Text, Paragraph } = Typography;

interface InspirationObject {
  id: string;
  title: string;
  source_type: string;
  user_note: string;
  evidence: string;
  usage: 'reference' | 'core' | 'contrast';
  source_work: string;
  created_at: string;
  project_id?: string; // 关联的项目ID（可选）
}



interface InspirationIdeationWorkbenchProps {
  sourceKey: 'inspiration_ideation';
  onComplete?: () => void;
  project: IncubationProject;
}

/** 我的灵感 Tab - 仅显示已关联到当前项目的灵感，支持从全局导入 */
function InspirationTab({ project, projectId, onComplete, onGoFullPlan }: {
  project: IncubationProject;
  projectId?: string;
  /** 整页「完成本步并继续」：原先挂在第二张卡标题栏，合并后落到同一张卡底部 */
  onComplete?: () => void;
  /** 切到「出完整方案」分页 */
  onGoFullPlan?: () => void;
}) {
  const updateProject = useIncubationStore((s) => s.updateProject);
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const [inspirations, setInspirations] = useState<InspirationObject[]>([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [hasSubmittedSearch, setHasSubmittedSearch] = useState(false);
  const [searchResults, setSearchResults] = useState<InspirationObject[]>([]);
  const [searching, setSearching] = useState(false);
  const [alsoSaveGlobal, setAlsoSaveGlobal] = useState(() => loadIdeationPrefs().alsoSaveGlobal);
  useEffect(() => { saveIdeationPrefs({ ...loadIdeationPrefs(), alsoSaveGlobal }); }, [alsoSaveGlobal]);
  const [selectedInspiration, setSelectedInspiration] = useState<InspirationObject | null>(null);
  const [showDetailModal, setShowDetailModal] = useState(false);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [showImportModal, setShowImportModal] = useState(false);
  const [globalInspirations, setGlobalInspirations] = useState<InspirationObject[]>([]);
  const [importLoading, setImportLoading] = useState(false);
  const [selectedForImport, setSelectedForImport] = useState<string[]>([]);
  const [creating] = useState(false);
  const [newInspiration, setNewInspiration] = useState({
    title: '', source_type: 'manual' as const, user_note: '', evidence: '',
    usage: 'reference' as const, source_work: '',
  });
  /* 内联快速记录：用户直接写下自己的灵感要点，自动保存到本地防刷新/切页丢失 */
  const noteStorageKey = projectId ? `libai_ideation_note_${projectId}` : '';
  const [quickNote, setQuickNote] = useState(() => {
    if (!noteStorageKey) return '';
    try {
      return window.localStorage.getItem(noteStorageKey) || '';
    } catch {
      return '';
    }
  });
  const [noteSavedAt, setNoteSavedAt] = useState<string>('');

  // 切换项目时读取对应的已保存草稿
  useEffect(() => {
    if (!noteStorageKey) return;
    try {
      const saved = window.localStorage.getItem(noteStorageKey) || '';
      setQuickNote(saved);
    } catch {
      // ignore storage error
    }
  }, [noteStorageKey]);

  // 输入框内容变更后自动防抖保存（300ms）
  useEffect(() => {
    if (!noteStorageKey) return;
    const timer = window.setTimeout(() => {
      try {
        if (quickNote) {
          window.localStorage.setItem(noteStorageKey, quickNote);
          const d = new Date();
          const pad = (n: number) => String(n).padStart(2, '0');
          setNoteSavedAt(`${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`);
        } else {
          window.localStorage.removeItem(noteStorageKey);
          setNoteSavedAt('');
        }
      } catch {
        // ignore storage quota error
      }
    }, 300);
    return () => window.clearTimeout(timer);
  }, [noteStorageKey, quickNote]);
  /* 今日爆款榜对标：榜单来自与「AI 扫榜」同一条实时链路，胶囊由真实书目聚合 */
  const [benchmark, setBenchmark] = useState<GrabResult | null>(null);
  const [benchmarkLoading, setBenchmarkLoading] = useState(false);
  /* 失败原因留在脸上：抓榜要串多个平台，3 秒消失的 toast 等于没告知 */
  const [benchmarkError, setBenchmarkError] = useState('');
  const [topicChips, setTopicChips] = useState<TopicChip[]>([]);
  /** 只抓当前题材 / 全部题材（用户可切换） */
  const [topicScope, setTopicScope] = useState<'all' | 'topic'>('all');
  const [pickerOpen, setPickerOpen] = useState(false);

  /** 篇幅与频道：抓哪个平台的榜由这两个定位决定，用户改定位后重新抓即可 */
  const storyLength: 'long' | 'short' = project.blueprint?.story_length === 'short' ? 'short' : 'long';
  const channel: 'male' | 'female' = project.blueprint?.channel === 'female' ? 'female' : 'male';
  /** 「只抓当前题材」用的关键词：分类 + 核心流派 + 关键标签 */
  const topicKeys = useMemo(() => {
    const bp = (project.blueprint ?? {}) as unknown as Record<string, unknown>;
    const list = (v: unknown): string[] => Array.isArray(v)
      ? v.map(String).map((s) => s.trim()).filter(Boolean)
      : typeof v === 'string' ? v.split(/[,，、]/).map((s) => s.trim()).filter(Boolean) : [];
    return [String(bp.category ?? '').trim(), ...list(bp.core_genres), ...list(bp.key_tags)].filter(Boolean);
  }, [project.blueprint]);

  /** 把后端回报的抓取时间转成人话；后端说不清就显示「时间未知」，不编"刚刚" */
  const asOfText = useMemo(() => {
    const stamps = (benchmark?.groups ?? []).map((g) => g.asOf).filter(Boolean) as string[];
    if (stamps.length === 0) return '';
    const d = new Date(stamps.sort()[0]);
    if (Number.isNaN(d.getTime())) return '';
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${d.getMonth() + 1}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }, [benchmark]);

  /**
   * 一键抓今日爆款榜做对标。
   * silent=true 用于进页面时静默取胶囊数据：只更新胶囊，不动用户正在写的输入框。
   */
  const handleGrabBenchmark = useCallback(async (silent = false) => {
    setBenchmarkLoading(true);
    setBenchmarkError('');
    try {
      const specs = boardSpecs(storyLength, channel);
      const result = await grabBenchmark(specs, {
        channel: storyLength === 'short' ? 'short' : channel,
        topics: topicScope === 'topic' ? topicKeys : [],
        topN: 5,
      });
      setBenchmark(result);
      setTopicChips(aggregateTopicChips(result.groups.flatMap((g) => g.books), 5));
      if (result.bookCount === 0) {
        setBenchmarkError(
          result.failed.length > 0
            ? `${result.failed.join('、')} 这次没有返回书目（可能是上游限流或该榜今日未更新），换个时间再抓`
            : topicScope === 'topic'
              ? `今日各平台榜单中暂未筛到「${String(project.blueprint?.category || '当前题材')}」相关书目`
              : '没有抓到任何书目，请稍后重试'
        );
        return;
      }
      if (silent) return;
      const fullText = buildBenchmarkText(result.groups, {
        length: storyLength,
        channel: storyLength === 'short' ? 'male' : channel,
      });
      setQuickNote(fullText);
      const staleNote = result.groups.some((g) => g.stale) ? '（部分榜单非今日数据，已标注）' : '';
      message.success(`已抓 ${result.platformCount} 个榜单、${result.bookCount} 本爆款，已直接填入上方输入框${staleNote}`);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      setBenchmarkError(`抓榜失败：${msg}`);
    } finally {
      setBenchmarkLoading(false);
    }
  }, [storyLength, channel, topicScope, topicKeys, asOfText, project.blueprint?.category]);

  /** 进页面先静默抓一次，热门题材胶囊才有真实数据可点（失败不打扰，点按钮可重试） */
  useEffect(() => {
    void handleGrabBenchmark(true);
    // 只在篇幅/频道/题材范围/主分类变化时重抓
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [storyLength, channel, topicScope, project.blueprint?.category]);

  /** 手选对标书：选完直接当对标材料，不建融合会话 */
  const handlePickBenchmark = useCallback((picked: PickedBenchmarkBook[]) => {
    if (picked.length === 0) return;
    const groups: PlatformGroup[] = [{
      spec: {
        platform: 'manual',
        platformLabel: '自选对标',
        rankType: '手动选择',
        gender: storyLength === 'short' ? 'short' : channel,
      },
      books: picked.map((b, i) => ({
        id: b.id,
        rank: b.rank ?? i + 1,
        name: b.title,
        author: b.author,
        category: b.category,
        words: 0,
        status: '',
        platform: b.platform ?? 'manual',
        heat: b.heat ?? 0,
        heatTrend: 'stable' as const,
        collectionCount: 0,
        rating: 0,
        tags: b.tags ?? [],
        description: b.description,
      })),
    }];
    setBenchmark({ groups, platformCount: 1, bookCount: picked.length, failed: [] });
    setBenchmarkError('');
    setQuickNote(buildBenchmarkText(groups, {
      length: storyLength,
      channel: storyLength === 'short' ? 'male' : channel,
    }));
    message.success(`已选 ${picked.length} 本作为对标，已填入上方输入框`);
  }, [storyLength, channel]);

  /** 点题材胶囊：输入框为空就起个头，已有内容就接在后面 */
  const applyChip = useCallback((name: string) => {
    setQuickNote((prev) => {
      const head = `【${name}】`;
      const cur = prev.trim();
      if (!cur) return head;
      if (cur.includes(head)) return prev;
      return `${cur}\n${head}`;
    });
  }, []);

  const handleQuickAdd = async (alsoGlobal = alsoSaveGlobal) => {
    const note = quickNote.trim();
    if (!note) { message.warning('请先写下灵感要点'); return; }
    const sourceCard: SourceCardItem = {
      type: 'inspiration',
      id: `insp_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`,
      title: note.slice(0, 24),
      content: note,
      metadata: { source_type: 'manual' },
      added_at: new Date().toISOString(),
    };
    try {
      const res = await appendSourceCards(projectId!, [sourceCard as unknown as Record<string, unknown>]);
      // 没写进去就不能清空输入框、更不能报成功：用户看到的「已存入」必须是事实
      if (!res.ok) { message.error(`记录失败：${res.reason ?? '素材未写入项目'}`); return; }
      let globalSyncFailed = false;
      if (alsoGlobal) {
        try {
          await inspirationApi.create({
            title: sourceCard.title,
            source_type: 'manual',
            user_note: note,
            usage: 'reference',
          });
        } catch (err) {
          globalSyncFailed = true;
          console.warn('[InspirationTab] 同步存入全局灵感箱失败:', err);
        }
      }
      setQuickNote('');
      if (res.added > 0) {
        if (alsoGlobal && globalSyncFailed) {
          message.warning('灵感已存入当前项目，但同步到全局灵感箱失败');
        } else {
          message.success(alsoGlobal ? '灵感已存入项目与全局灵感箱' : '灵感已存入素材库');
        }
      } else {
        message.success('这条灵感已在素材库中，未重复添加');
      }
      loadProjectInspirations();
    } catch (e: unknown) {
      message.error(`记录失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  // 获取当前项目已关联的灵感ID集合
  const projectSourceCards = useMemo(() => 
    (project.ai_content?.source_cards || []).filter((c: SourceCardItem) => c.type === 'inspiration'),
    [project.ai_content?.source_cards]
  );
  const projectInspirationIds = useMemo(() => 
    new Set(projectSourceCards.map((c: SourceCardItem) => c.id)),
    [projectSourceCards]
  );

  // 加载全局灵感箱（用于导入）
  const loadGlobalInspirations = useCallback(async () => {
    setImportLoading(true);
    try {
      const res = await inspirationApi.list({ limit: 200, status: 'active' });
      const data = res?.data ?? res;
      setGlobalInspirations(Array.isArray(data) ? data : (data?.items || []));
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`加载全局灵感失败: ${err?.response?.data?.detail || err?.message || String(e)}`);
    } finally {
      setImportLoading(false);
    }
  }, []);

  // 加载项目关联的灵感
  const loadProjectInspirations = useCallback(async () => {
    if (projectSourceCards.length === 0) {
      setInspirations([]);
      return;
    }
    // 如果项目有关联的灵感，从全局加载详情（或直接用source_cards中的数据）
    // 这里为了简单，直接从source_cards构建显示数据
    const mapped: InspirationObject[] = projectSourceCards.map((card: SourceCardItem) => ({
      id: card.id,
      title: card.title,
      source_type: 'manual',
      user_note: card.content,
      evidence: '',
      usage: 'reference' as const,
      source_work: '',
      created_at: card.added_at,
      project_id: projectId,
    }));
    setInspirations(mapped);
  }, [projectSourceCards, projectId]);

  useEffect(() => {
    loadProjectInspirations();
  }, [loadProjectInspirations]);

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearching(true);
    try {
      const res = await inspirationApi.search({ query: searchQuery, limit: 20 });
      const data = res?.data ?? res;
      setSearchResults(Array.isArray(data) ? data : (data?.items || []));
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`搜索失败: ${err?.response?.data?.detail || err?.message || String(e)}`);
    } finally {
      setSearching(false);
    }
  };

  const handleCreate = async () => {
    if (!newInspiration.title.trim()) { message.warning('请填写标题'); return; }
    setShowCreateModal(false);
    try {
      await inspirationApi.create(newInspiration);
      message.success('灵感已创建到全局灵感箱');
      setNewInspiration({ title: '', source_type: 'manual', user_note: '', evidence: '', usage: 'reference', source_work: '' });
      // 创建后自动关联到当前项目
      const createdRes = await inspirationApi.search({ query: newInspiration.title, limit: 1 });
      const created = (createdRes?.data ?? createdRes)?.items?.[0];
      if (created) {
        await handleAddToProject(created);
      }
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`创建失败: ${err?.response?.data?.detail || err?.message || String(e)}`);
    }
  };

  // 将灵感关联到当前项目（加入source_cards）；返回是否真的写进了素材库
  const handleAddToProject = async (item: InspirationObject): Promise<boolean> => {
    try {
      const sourceCard: SourceCardItem = {
        type: 'inspiration',
        id: item.id,
        title: item.title,
        content: item.user_note || item.evidence || '无备注',
        metadata: { source_type: item.source_type, usage: item.usage, source_work: item.source_work },
        added_at: new Date().toISOString(),
      };
      const res = await appendSourceCards(projectId!, [sourceCard as unknown as Record<string, unknown>]);
      if (!res.ok) {
        message.error(`关联失败：${res.reason ?? '素材未写入项目'}`);
        return false;
      }
      message.success(res.added > 0 ? '已关联到素材库' : '该灵感已在素材库中');
      loadProjectInspirations(); // 刷新
      return true;
    } catch (e: unknown) {
      message.error(`关联失败: ${e instanceof Error ? e.message : String(e)}`);
      return false;
    }
  };

  // 批量从全局导入
  const handleBatchImport = async () => {
    if (selectedForImport.length === 0) {
      message.warning('请选择要导入的灵感');
      return;
    }
    const toImport = globalInspirations.filter(i => selectedForImport.includes(i.id));
    let imported = 0;
    for (const item of toImport) {
      if (await handleAddToProject(item)) imported += 1;
    }
    setSelectedForImport([]);
    setShowImportModal(false);
    // 逐条失败原因已由 handleAddToProject 报出，这里只把「实际导入几笔」说准，不拿勾选数当结果
    if (imported === toImport.length) message.success(`已导入 ${imported} 条灵感`);
    else if (imported > 0) message.warning(`只导入了 ${imported}/${toImport.length} 条，其余未写入`);
    else message.error('一条都没写进素材库');
  };

  const handleAddToPool = async (item: InspirationObject) => {
    // 这里是追加素材文本（供后续 AI 参考）
    try {
      const updated = await updateProject(projectId!, {
        ai_content: {
          ...project.ai_content,
          sources_text: (project.ai_content?.sources_text || '') + `\n\n[灵感] ${item.title}: ${item.evidence || item.user_note}`.slice(0, 2000),
        },
      });
      if (!updated) {
        message.error('未保存：当前项目不在数据源中（页面可能已切换），请刷新后重试');
        return;
      }
      message.success('已存为素材文本');
    } catch (e: unknown) {
      message.error(`加入失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  // 过滤：仅在主动提交搜索后切换到全局搜索结果，输入过程保持当前项目灵感列表可见
  const displayInspirations = hasSubmittedSearch && searchQuery.trim() ? searchResults : inspirations;

  return (
    <div>
      <Card style={{ marginBottom: 16 }}>
        {/* 统一输入与 AI 扩展工作区：写想法、抓爆款榜对标、选数量与 AI 扩展合一 */}
        <IdeationSection
          project={project}
          projectId={projectId}
          direction={quickNote}
          benchmark={benchmark}
          ideaComposer={
            <>
              <Input.TextArea
                data-testid="inspiration-note"
                value={quickNote}
                onChange={e => setQuickNote(e.target.value)}
                placeholder="写一句灵感，或点「抓今日爆款榜对标」/ 任一热门题材自动填入；留空则按定位自由发散"
                rows={quickNote.includes('\n') ? 8 : 3}
                style={{ fontSize: 13, lineHeight: 1.7, marginBottom: 8 }}
              />
              <Space style={{ marginBottom: 8, width: '100%', justifyContent: 'space-between' }} wrap>
                <Space size={6} wrap>
                  <Dropdown
                    trigger={['click']}
                    disabled={!quickNote.trim()}
                    menu={{
                      items: [
                        { key: 'project', label: '只存本项目', onClick: () => { setAlsoSaveGlobal(false); void handleQuickAdd(false); } },
                        { key: 'global', label: '同时存入全局灵感箱', onClick: () => { setAlsoSaveGlobal(true); void handleQuickAdd(true); } },
                      ],
                    }}
                  >
                    <Button size="small" icon={<PlusOutlined />} disabled={!quickNote.trim()}>
                      记下这个想法 ▾
                    </Button>
                  </Dropdown>
                  <Button
                    size="small"
                    icon={<FireOutlined />}
                    onClick={() => void handleGrabBenchmark()}
                    loading={benchmarkLoading}
                  >
                    抓今日爆款榜对标
                  </Button>
                  <Button size="small" icon={<BookOutlined />} onClick={() => setPickerOpen(true)}>
                    选对标书
                  </Button>
                  {noteSavedAt && quickNote.trim() && (
                    <Text type="secondary" style={{ fontSize: 11 }} data-testid="note-autosaved-hint">
                      已自动保存 {noteSavedAt}
                    </Text>
                  )}
                </Space>
                <Space size={6} wrap align="center" data-testid="benchmark-result">
                  {benchmark && benchmark.bookCount > 0 && (
                    <Text type="secondary" style={{ fontSize: 11.5 }}>
                      已抓 {benchmark.bookCount} 本对标{asOfText ? ` · ${asOfText}` : ''}
                      {topicScope === 'topic' ? `（只抓「${String(project.blueprint?.category ?? '当前题材')}」）` : '（全部题材）'}
                    </Text>
                  )}
                  {topicKeys.length > 0 && (
                    <Button
                      size="small"
                      type="link"
                      style={{ paddingInline: 4, fontSize: 11.5 }}
                      onClick={() => setTopicScope(topicScope === 'topic' ? 'all' : 'topic')}
                    >
                      {topicScope === 'topic' ? '改抓全部题材' : `只抓「${String(project.blueprint?.category ?? '当前题材')}」`}
                    </Button>
                  )}
                </Space>
              </Space>

              {benchmark && benchmark.groups.some((g) => g.stale) && (
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 8, fontSize: 12 }}
                  description="部分榜单被后端标记为非今日数据（过期或今日未更新），请当趋势参考，不要当成今天的实时榜。"
                />
              )}

              {/* 抓榜失败：留在输入框下方，直到下次抓成功；按当前题材无书时提供一键切回全部题材 */}
              {benchmarkError && (
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 8, fontSize: 12 }}
                  description={benchmarkError}
                  action={
                    topicScope === 'topic' ? (
                      <Button size="small" onClick={() => setTopicScope('all')}>
                        切回全部题材
                      </Button>
                    ) : undefined
                  }
                />
              )}

              {/* 热门题材胶囊：由这次抓到的真实书目聚合，点一下填进输入框 */}
              {topicChips.length > 0 && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 10 }}>
                  <Text type="secondary" style={{ fontSize: 11.5, marginRight: 2 }}>热门题材：</Text>
                  {topicChips.map((c) => (
                    <Tooltip key={c.name} title={`在榜 ${c.count} 本 · 来自 ${c.platforms} 个平台（各平台热度单位不同，不跨平台相加）`}>
                      <Button
                        size="small"
                        shape="round"
                        autoInsertSpace={false}
                        data-testid={`topic-chip-${c.name}`}
                        onClick={() => applyChip(c.name)}
                      >
                        {c.name}
                      </Button>
                    </Tooltip>
                  ))}
                </div>
              )}
            </>
          }
          benchmarkBar={null}
          footer={
            onComplete || onGoFullPlan ? (
              <Space size={8} wrap>
                {onGoFullPlan && (
                  <Button onClick={onGoFullPlan} data-testid="ideation-go-full-plan">
                    {storyLength === 'short' ? '方向定了？去「出完整方案」把整篇短篇搭起来 →' : '方向定了？去「出完整方案」把整本书搭起来 →'}
                  </Button>
                )}
                {onComplete && (
                  <Button type="primary" onClick={onComplete} data-testid="ideation-complete">
                    完成本步并继续 →
                  </Button>
                )}
              </Space>
            ) : null
          }
        />

        {/* 素材库默认收起：首屏只留「写想法 → 选参考 → 让 AI 扩展」 */}
        <Collapse
          ghost
          style={{ marginTop: 4 }}
          items={[
            {
              key: 'library',
              label: (
                <Space size={8}>
                  <Text strong style={{ fontSize: 13 }}>已记灵感</Text>
                  <Text type="secondary" style={{ fontSize: 11.5 }}>
                    {inspirations.length} 条（源书素材在「出完整方案」页）
                  </Text>
                </Space>
              ),
              children: (
                <>
        <Space style={{ marginBottom: 12, justifyContent: 'space-between', width: '100%' }} wrap>
          <Space>
            <Input
              placeholder="搜索全局灵感箱（回车搜索）"
              value={searchQuery}
              onChange={e => {
                const val = e.target.value;
                setSearchQuery(val);
                if (!val.trim()) {
                  setHasSubmittedSearch(false);
                  setSearchResults([]);
                }
              }}
              onPressEnter={() => { setHasSubmittedSearch(true); void handleSearch(); }}
              allowClear
              style={{ width: 280, minWidth: 160, maxWidth: '100%' }}
              prefix={<SearchOutlined />}
            />
            <Button type="primary" onClick={() => { setHasSubmittedSearch(true); void handleSearch(); }} loading={searching} icon={<SearchOutlined />}>搜索</Button>
          </Space>
          <Button icon={<LinkOutlined />} onClick={() => { loadGlobalInspirations(); setShowImportModal(true); }}>从全局灵感箱导入</Button>
        </Space>

        {hasSubmittedSearch && searchResults.length > 0 && searchQuery.trim() && (
          <Divider style={{ margin: '8px 0' }}>全局搜索结果 ({searchResults.length})</Divider>
        )}

        <List
          dataSource={displayInspirations}
          renderItem={item => {
            const isInProject = projectInspirationIds.has(item.id);
            return (
              <List.Item
                actions={[
                  <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => { setSelectedInspiration(item); setShowDetailModal(true); }}>查看</Button>,
                  !isInProject ? (
                    <Button type="link" size="small" icon={<LinkOutlined />} onClick={() => handleAddToProject(item)}>关联到项目</Button>
                  ) : (
                    <Button type="link" size="small" icon={<CopyOutlined />} onClick={() => handleAddToPool(item)}>存为素材文本</Button>
                  ),
                ].filter(Boolean)}
              >
                <List.Item.Meta
                  title={
                    <Space>
                      <Text strong>{item.title}</Text>
                      {isInProject && <Tag color="green">已关联</Tag>}
                      <Tag color={item.source_type === 'ranking' ? 'gold' : item.source_type === 'book_analysis' ? 'cyan' : item.source_type === 'ai_reader' ? 'purple' : 'blue'}>
                        {item.source_type}
                      </Tag>
                    </Space>
                  }
                  description={
                    <Space direction="vertical" style={{ width: '100%' }}>
                      <Text type="secondary" style={{ fontSize: 12 }}>{item.user_note || item.evidence || '无备注'}</Text>
                      {item.source_work && <Text type="secondary" style={{ fontSize: 11 }}>来源作品: {item.source_work}</Text>}
                    </Space>
                  }
                />
              </List.Item>
            );
          }}
          locale={{
            emptyText: (
              <div
                style={{
                  padding: '14px 0',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 4,
                }}
              >
                <SearchOutlined style={{ fontSize: 22, color: 'var(--ds-text-tertiary)' }} />
                <span style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                  {hasSubmittedSearch && searchQuery.trim() ? '无搜索结果' : '项目暂无关联灵感'}
                </span>
                {(!hasSubmittedSearch || !searchQuery.trim()) && (
                  <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>
                    在上方写下第一条想法（一句也行），或点击「从全局灵感箱导入」
                  </span>
                )}
              </div>
            ),
          }}
        />
                </>
              ),
            },
          ]}
        />
      </Card>

      {/* 详情弹窗 */}
      <Modal
        title={selectedInspiration?.title}
        open={showDetailModal}
        onCancel={() => { setShowDetailModal(false); setSelectedInspiration(null); }}
        width={600}
        footer={null}
      >
        {selectedInspiration && (
          <div style={{ padding: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Tag color={selectedInspiration.source_type === 'ranking' ? 'gold' : selectedInspiration.source_type === 'book_analysis' ? 'cyan' : 'blue'}>
                {selectedInspiration.source_type}
              </Tag>
              <Divider>你的想法/备注</Divider>
              <Paragraph>{selectedInspiration.user_note || '—'}</Paragraph>
              {selectedInspiration.evidence && <>
                <Divider>证据/原文片段</Divider>
                <Paragraph style={{ background: 'var(--ds-surface-subtle)', padding: 12, borderRadius: 6 }}>{selectedInspiration.evidence}</Paragraph>
              </>}
              {selectedInspiration.source_work && <>
                <Divider>来源作品</Divider>
                <Text>{selectedInspiration.source_work}</Text>
              </>}
              <Divider>素材角色</Divider>
              <Tag color={selectedInspiration.usage === 'core' ? 'red' : selectedInspiration.usage === 'contrast' ? 'orange' : 'blue'}>
                {selectedInspiration.usage === 'core' ? '核心素材（生成优先采用）'
                  : selectedInspiration.usage === 'contrast' ? '对比素材（只作反例）'
                  : '参考素材（可借鉴）'}
              </Tag>
            </Space>
          </div>
        )}
      </Modal>

      {/* 新建弹窗 */}
      <Modal
        title="新建灵感（将保存到全局灵感箱）"
        open={showCreateModal}
        onCancel={() => setShowCreateModal(false)}
        onOk={handleCreate}
        okButtonProps={{ loading: creating }}
        width={600}
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input placeholder="标题" value={newInspiration.title} onChange={e => setNewInspiration({ ...newInspiration, title: e.target.value })} />
          <Input.TextArea placeholder="你的想法/备注" rows={3} value={newInspiration.user_note} onChange={e => setNewInspiration({ ...newInspiration, user_note: e.target.value })} />
          <Input.TextArea placeholder="证据/原文片段" rows={2} value={newInspiration.evidence} onChange={e => setNewInspiration({ ...newInspiration, evidence: e.target.value })} />
          <Space>
            <Input placeholder="来源作品" value={newInspiration.source_work} onChange={e => setNewInspiration({ ...newInspiration, source_work: e.target.value })} style={{ width: 200 }} />
            <Select value={newInspiration.usage} onChange={v => setNewInspiration({ ...newInspiration, usage: v })} style={{ width: 220 }} aria-label="素材角色">
              <Select.Option value="reference">参考素材（可借鉴）</Select.Option>
              <Select.Option value="core">核心素材（生成优先采用）</Select.Option>
              <Select.Option value="contrast">对比素材（只作反例）</Select.Option>
            </Select>
          </Space>
        </Space>
      </Modal>

      {/* 从全局导入弹窗 */}
      <Modal
        title="从全局灵感箱导入到当前项目"
        open={showImportModal}
        onCancel={() => { setShowImportModal(false); setSelectedForImport([]); }}
        width={panelWidth(800)}
        footer={[
          <Button key="cancel" onClick={() => { setShowImportModal(false); setSelectedForImport([]); }}>取消</Button>,
          <Button key="confirm" type="primary" onClick={handleBatchImport} loading={importLoading} disabled={selectedForImport.length === 0}>
            导入选中 ({selectedForImport.length})
          </Button>,
        ]}
      >
        <div style={{ maxHeight: 400, overflow: 'auto' }}>
          <List
            dataSource={globalInspirations}
            renderItem={item => (
              <List.Item
                actions={[
                  <Checkbox
                    checked={selectedForImport.includes(item.id)}
                    onChange={e => setSelectedForImport(prev => 
                      e.target.checked ? [...prev, item.id] : prev.filter(id => id !== item.id)
                    )}
                  />,
                ]}
              >
                <List.Item.Meta
                  title={<Text strong>{item.title}</Text>}
                  description={
                    <Space direction="vertical" style={{ width: '100%' }}>
                      <Tag color={item.source_type === 'ranking' ? 'gold' : item.source_type === 'book_analysis' ? 'cyan' : 'blue'}>
                        {item.source_type}
                      </Tag>
                      <Text type="secondary" style={{ fontSize: 12 }}>{item.user_note || item.evidence || '无备注'}</Text>
                    </Space>
                  }
                />
              </List.Item>
            )}
            locale={{ emptyText: <Empty description="全局灵感箱为空" /> }}
          />
        </div>
      </Modal>

      {/* 对标选书：与百书熔炼同一套面板，选 1–5 本即可，不进章节范围与 Skill 那一步 */}
      {pickerOpen && (
        <Suspense fallback={null}>
          <FusionBookPicker
            open={pickerOpen}
            mode="benchmark"
            onClose={() => setPickerOpen(false)}
            onPick={handlePickBenchmark}
          />
        </Suspense>
      )}
    </div>
  );
}

/** AI 扩展区 - 与「写下你已有的想法」合并进同一个操作面板，不再拆成上下两块 */
function IdeationSection({ project, projectId, direction, benchmark, ideaComposer, benchmarkBar, footer }: {
  project: IncubationProject;
  projectId?: string;
  /** 用户写下的灵感原文，同时就是「围绕什么发散」的方向；为空则按定位自由发散 */
  direction: string;
  /** 上方已抓到的今日爆款榜：生成时自动作为错位参考，不再单独抓第二次 */
  benchmark: GrabResult | null;
  /** 合并进同一面板的「写下想法 + 抓榜/选书 + 题材胶囊」区域 */
  ideaComposer?: React.ReactNode;
  /** 今日爆款榜对标摘要与展开区 */
  benchmarkBar?: React.ReactNode;
  footer?: React.ReactNode;
}) {
  const [previewCards, setPreviewCards] = useState<PoolSourceCard[]>([]);
  const [confirmedCards, setConfirmedCards] = useState<PoolSourceCard[]>([]);
  /** 本次生成附带的「市场分析参考（题材/脑洞/点子方向）+ 思考过的脑洞 + 20 项概括」 */
  const [marketAnalysis, setMarketAnalysis] = useState<MarketAnalysisRef | null>(null);
  const [ideasConsidered, setIdeasConsidered] = useState<string[]>([]);
  const [chosenIdea, setChosenIdea] = useState('');
  const [brainholeSummary, setBrainholeSummary] = useState<BrainholeSummaryItem[]>([]);
  const [generating, setGenerating] = useState(false);
  const [genError, setGenError] = useState<string>('');
  const [count, setCount] = useState(() => loadIdeationPrefs().count);
  /** 爆款熔炉融合：默认开启，6 维爆款基因跨平台拆解转译融合；关闭则围绕用户输入方向独立原创发散 */
  const [fuseMode, setFuseMode] = useState(() => loadIdeationPrefs().fuseMode);
  /** 熔炉融合侧重配方：默认自动多配方混搭 */
  const [fuseStyle, setFuseStyle] = useState<'auto' | 'fast_payoff' | 'brainhole_rule' | 'persona_contrast' | 'suspense_long'>(() => loadIdeationPrefs().fuseStyle as 'auto' | 'fast_payoff' | 'brainhole_rule' | 'persona_contrast' | 'suspense_long');
  /** 熔炉可选增强：生成前并发抓取所选/各平台榜首对标书的免费前 3 章正文（黄金三章）喂给 AI 拆解 */
  const [readOpeningChapters, setReadOpeningChapters] = useState(() => loadIdeationPrefs().readOpeningChapters);
  const [chapterFetchStatus, setChapterFetchStatus] = useState('');
  /** 生成已耗时（秒）：双路并行后整组约 40-90 秒，仍需给等待预期 */
  const [genElapsed, setGenElapsed] = useState(0);
  /** 25 秒内没有任何流式增量 = 后端可能失联，明示而不是让页面假装活着 */
  const [genStale, setGenStale] = useState(false);
  const genLastDeltaRef = useRef(0);
  const genAbortRef = useRef<AbortController | null>(null);
  /** 双路并行生成的实时流：思考（reasoning）与草稿（content）增量 */
  interface GenStreamPart { label: string; reasoning: string; draft: string; chars: number; err: string; }
  const [genStreams, setGenStreams] = useState<GenStreamPart[]>([]);
  const streamBoxRefs = useRef<(HTMLDivElement | null)[]>([]);

  // 思考/草稿面板自动滚底：始终看到最新输出
  useEffect(() => {
    streamBoxRefs.current.forEach((el) => { if (el) el.scrollTop = el.scrollHeight; });
  }, [genStreams]);
  const [temperature, setTemperature] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem('libai_ideation_temperature'));
      if (Number.isFinite(saved) && saved >= 0.1 && saved <= 1.0) return saved;
    } catch (err) {
      console.warn('[AIExpandSection] 读取创造性偏好失败:', err);
    }
    return 0.8;
  });
  useEffect(() => {
    try {
      window.localStorage.setItem('libai_ideation_temperature', String(temperature));
    } catch (err) {
      console.warn('[AIExpandSection] 保存创造性偏好失败:', err);
    }
  }, [temperature]);
  // 固定脑洞：用户强制指定的创作要素（如「末世」「国家」「学姐」「多子多福」），
  // 会作为硬性前提写进 prompt，AI 必须真实落到每个方案里。
  const [mustInclude, setMustInclude] = useState<string[]>([]);
  const [mustExclude, setMustExclude] = useState<string[]>([]);
  const [selectedPreview, setSelectedPreview] = useState<string[]>([]);
  const [showDetailModal, setShowDetailModal] = useState(false);
  const [selectedCard, setSelectedCard] = useState<PoolSourceCard | null>(null);
  const [generationHistory, setGenerationHistory] = useState<{cards: PoolSourceCard[], timestamp: string}[]>([]);
  /** 后端约束自检返回的偏差（排除词命中 / 必含要素未覆盖） */
  const [constraintWarnings, setConstraintWarnings] = useState<string[]>([]);

  const blueprint = project.blueprint || {};
  // 蓝图字段兼容：分类与标签面板按 string[] 写入 core_genres/key_tags，
  // 历史数据可能是逗号字符串；统一归一化为 string[]，避免 .split 崩溃导致 AI构思 Tab 白屏。
  const toList = (v: unknown): string[] =>
    Array.isArray(v)
      ? v.map(String).map((s) => s.trim()).filter(Boolean)
      : typeof v === 'string'
        ? v.split(',').map((s) => s.trim()).filter(Boolean)
        : [];
  const anchors = useMemo(() => ({
    story_length: blueprint.story_length || 'long',
    // 短篇不分男女频，不再向 AI 透传历史 channel
    channel: blueprint.story_length === 'short' ? '' : (blueprint.channel || ''),
    category: blueprint.category || '',
    genres: toList(blueprint.core_genres),
    tags: toList(blueprint.key_tags),
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [blueprint]);

  // ===== 流程关联：把前面流程素材库中的素材作为真实参考传给 AI 生成 =====
  // V26.5: 优先级重排 + 拆书卡改喂结构化提炼（可复用手法/金手指/爽点公式）——
  // 原实现喂 genes 的 JSON 截断片段（模型读不出东西），且旧测试卡挤占窗口
  const poolEntries = useMemo((): Array<{ id: string; selfDesc: string; content: string }> => {
    // V26.5b: 素材跟随「处理来源」勾选；V26.5c: 附稳定 id 与一句话自述（自动选材索引用）
    const selected: string[] = (project.selected_sources ?? []) as string[];
    const allowRanking = selected.includes('ranking');
    const allowBook = selected.includes('book_analysis');
    const allowIdea = selected.includes('inspiration_ideation');
    const cards = (project.ai_content?.source_cards ?? []) as Record<string, any>[];
    const entries: Array<{ id: string; selfDesc: string; content: string }> = [];
    for (const c of cards) {
      if (c?.type === 'ranking') {
        if (!allowRanking) continue;
        entries.push({
          id: `rk:${c.id ?? c.book_id}`,
          selfDesc: `《${c.book_title ?? ''}》${c.category || ''} 热度${c.heat ?? '?'}｜简介：${String(c.description || '').slice(0, 60)}`,
          content: `【扫榜选中的书·用户钦点】《${c.book_title ?? ''}》(作者:${c.book_author || '未知'}, 分类:${c.category || ''}, 热度:${c.heat ?? '未知'}) 简介:${String(c.description || '').replace(/\s+/g, ' ').trim()}`,
        });
      } else if (c?.type === 'book_analysis') {
        // 扫榜拆书（origin=ranking）跟随「AI 扫榜」来源；上传拆书跟随「拆书分析」来源
        const belongsToRanking = c.origin === 'ranking';
        if (belongsToRanking ? !allowRanking : !allowBook) continue;
        // 结构化提炼：coverage 里的可复用手法/金手指/爽点公式才是创意阶段的真金白银
        const cov = c.coverage || {};
        const report = cov.report || {};
        const techniques = (report.reusable_techniques || report.reusableTechniques || [])
          .map((t: unknown) => (typeof t === 'string' ? t : (t as { label?: string })?.label))
          .filter(Boolean)
          .slice(0, 8);
        const gf = report.golden_finger || report.goldenFinger;
        const cpf = report.cool_point_formula || report.coolPointFormula;
        const parts: string[] = [];
        if (techniques.length) parts.push(`可复用手法: ${techniques.join(' / ')}`);
        if (gf && gf.name && gf.name !== '无') {
          parts.push(`金手指: ${gf.name}（机制: ${gf.mechanism || '未写'}；代价: ${gf.cost_limit || gf.costLimit || '未写'}）`);
        }
        if (cpf && (cpf.trigger_pattern || cpf.triggerPattern)) {
          parts.push(`爽点公式: ${cpf.trigger_pattern || cpf.triggerPattern}`);
        }
        // V26.6: 剧情事件卡——桥段级借鉴素材
        const eventCards = cov.eventCards ?? cov.event_cards ?? [];
        if (Array.isArray(eventCards) && eventCards.length) {
          parts.push(
            '剧情事件: ' +
              eventCards.slice(0, 5).map((ev: { stage?: string; title?: string; storyline?: string }) => (
                `${ev.stage || ''}「${ev.title}」${ev.storyline ? `（${String(ev.storyline).slice(0, 70)}…）` : ''}`
              )).join(' / '),
          );
        }
        const originLabel = c.origin === 'ranking' ? '扫榜拆书' : '用户上传拆书';
        const head = parts.length ? parts.join('；').slice(0, 90) : `拆书要点摘要：${JSON.stringify(c.genes ?? {}).slice(0, 60)}`;
        entries.push({
          id: `bk:${c.id ?? c.book_id}`,
          selfDesc: `《${c.book_title ?? c.book_id ?? ''}》${originLabel}｜${head}`,
          content: parts.length
            ? `【拆书手法·${originLabel}】《${c.book_title ?? c.book_id ?? ''}》: ${parts.join('；')}`
            : `【拆书结果·${originLabel}】《${c.book_title ?? c.book_id ?? ''}》:${JSON.stringify(c.genes ?? {}).slice(0, 300)}`,
        });
      } else if (c?.type === 'inspiration' || c?.type === 'ai_ideation') {
        if (!allowIdea) continue;
        // 素材角色三值真语义（此前只存不用）：core 必须优先采用其机制、
        // reference 可借鉴、contrast 只作反例对照不得照搬
        const role = String(c.metadata?.usage || c.metadata?.material_role || 'reference');
        const roleLabel = role === 'core' ? '核心素材·生成时优先采用其机制'
          : role === 'contrast' ? '对比素材·只作反例对照，禁止照搬其设定'
          : '参考素材·可借鉴';
        entries.push({
          id: `idea:${c.id ?? String(c.title ?? '').slice(0, 12)}`,
          selfDesc: `灵感「${c.title ?? ''}」（${roleLabel.split('·')[0]}）：${String(c.content || '').slice(0, 60)}`,
          content: `【${roleLabel}】${c.title ?? ''}：${String(c.content || '').slice(0, 200)}`,
        });
      } else if (c?.type === 'user_upload') {
        if (!allowBook) continue;
        entries.push({
          id: `up:${c.id ?? String(c.title ?? '').slice(0, 12)}`,
          selfDesc: `上传素材「${c.title ?? ''}」：${String(c.content || '').slice(0, 60)}`,
          content: `【作者上传素材】${c.title ?? ''}：${String(c.content || '').slice(0, 300)}`,
        });
      }
    }
    // 顺序即优先级：用户钦点的扫榜书 > 拆书手法 > 灵感 > 上传素材
    return entries;
  }, [project.ai_content, project.selected_sources]);
  // V26.5c: 自动选材开关（默认开）——AI 按自述索引挑最相关的卡再生成
  const [autoSelectOn, setAutoSelectOn] = useState(() => loadIdeationPrefs().autoSelectOn);
  // 批4C 自适应：构思开关记住上次选择，下次打开不用重选
  useEffect(() => {
    saveIdeationPrefs({ ...loadIdeationPrefs(), count, fuseMode, fuseStyle, readOpeningChapters, autoSelectOn });
  }, [count, fuseMode, fuseStyle, readOpeningChapters, autoSelectOn]);
  const [autoSelectInfo, setAutoSelectInfo] = useState('');
  // V28: 缝合模式——把 2 本以上「毫不相关」的书缝成一个脑洞。脑洞只到概念层
  // （一句话概念+核心冲突+首个钩子），世界观/力量体系的实体搭建留给后续孵化阶段
  const [stitchMode, setStitchMode] = useState(false);
  const [stitchIds, setStitchIds] = useState<string[]>([]);
  /** 本次缝合生成实际用到的书名（采纳时写进卡片标注，如「缝合自：《A》 × 《B》」） */
  const stitchBooksRef = useRef<string[]>([]);
  // 书类素材（扫榜/拆书卡）：缝合模式的原料。id 前缀 rk:/bk: 来自 poolEntries
  const bookEntries = useMemo(
    () => poolEntries.filter((e) => e.id.startsWith('rk:') || e.id.startsWith('bk:')),
    [poolEntries],
  );
  const effStitchIds = useMemo(
    () => (stitchIds.length ? stitchIds : bookEntries.slice(0, 2).map((e) => e.id)),
    [stitchIds, bookEntries],
  );
  /** 缝合工序提示词：抽象功能 → 缝合点（三模式）→ 概念层脑洞卡。随 custom_prompt 注入 */
  const stitchPrompt = [
    '【缝合模式】下面提供 2 本以上拆书资料，请严格执行缝合工序，产出「缝合脑洞」：',
    '1. 分别提炼每本书的「抽象功能」——它给读者什么体验、核心机制起什么作用；禁止出现任何原书专有名词（书名/人名/招式/地名）；',
    '2. 产 3 个「缝合点」，三种模式各一：目标置换（A 的外壳装 B 的内核）/ 身份错位（把 B 的主角身份扔进 A 的世界规则）/ 设定缝合（找两套规则共同争夺的稀缺变量）；每个缝合点必须说明「两个元素交互后产生了什么第三样东西」（1+1>2，不是物理拼贴）；',
    '3. 每个缝合点生成 1 张脑洞卡，只到概念层：一句话概念 + 核心冲突 + 首个钩子。不要展开世界观细节/力量体系/人设（那些由后续孵化阶段按各自路由注入拆书情报后再搭建）。',
    '底盘规则取自其中一本书的世界（指明用哪本的哪条规则），外来元素必须给出「它在本地世界的存在理由」，否则宁可不用。',
  ].join('\n');
  const poolCounts = useMemo(() => {
    // 与 poolMaterials 同一套来源过滤：流程关联数字 = 实际会传给 AI 的素材数
    const selected: string[] = (project.selected_sources ?? []) as string[];
    const allowRanking = selected.includes('ranking');
    const allowBook = selected.includes('book_analysis');
    const allowIdea = selected.includes('inspiration_ideation');
    const cards = (project.ai_content?.source_cards ?? []) as Record<string, any>[];
    let ranking = 0;
    let book = 0;
    let idea = 0;
    let upload = 0;
    for (const c of cards) {
      if (c?.type === 'ranking') {
        if (allowRanking) ranking += 1;
      } else if (c?.type === 'book_analysis') {
        if (c.origin === 'ranking' ? allowRanking : allowBook) book += 1;
      } else if (c?.type === 'inspiration' || c?.type === 'ai_ideation') {
        if (allowIdea) idea += 1;
      } else if (c?.type === 'user_upload') {
        if (allowBook) upload += 1;
      }
    }
    return { total: ranking + book + idea + upload, ranking, book, idea, upload };
  }, [project.ai_content, project.selected_sources]);

  // 不自动生成：打开页面时锚点可能为空或后端未就绪，避免一进入来源就弹「生成失败」。
  // AI 生成只由用户显式点击「生成创意方案」触发。
  // 生成期间每秒更新耗时提示
  useEffect(() => {
    if (!generating) return;
    setGenElapsed(0);
    const timer = setInterval(() => setGenElapsed((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [generating]);

  // 失联检测：流式增量断了 45 秒才提示偏慢（避免长文本思考/格式整理阶段误报掉线）
  useEffect(() => {
    if (!generating) return;
    const timer = setInterval(() => {
      if (Date.now() - genLastDeltaRef.current > 45000) setGenStale(true);
    }, 3000);
    return () => clearInterval(timer);
  }, [generating]);

  const generateCards = useCallback(async () => {
    setGenerating(true);
    setGenError('');
    setGenStale(false);
    setConstraintWarnings([]);
    genLastDeltaRef.current = Date.now();
    setGenStreams([
      { label: 'AI 构思', reasoning: '', draft: '', chars: 0, err: '' },
    ]);
    try {
      // V28: 缝合模式——只用勾选的书类卡，绕过「挑最相关」的自动选材（缝合要的
      // 恰恰是最不相关的组合），并注入缝合工序提示词；产出固定 3 张（三模式各一）
      // 方向＝输入框里那段话；为空则由后端按定位自由发散
      let effCustom = direction.trim();
      let effCount = count || 12;
      let pickedEntries = poolEntries.slice(0, effCount);
      stitchBooksRef.current = [];
      if (stitchMode) {
        const chosen = bookEntries.filter((e) => effStitchIds.includes(e.id));
        if (chosen.length < 2) {
          message.warning('缝合模式需要至少勾选 2 本书（扫榜/拆书卡）。请先在「AI 扫榜/拆书分析」加入书籍，或在下方选择框里多选');
          setGenerating(false);
          return;
        }
        pickedEntries = chosen;
        effCustom = [direction.trim(), stitchPrompt].filter(Boolean).join('\n\n');
        effCount = 3;
        // 记录缝合来源书名（采纳时写进卡片，素材库与下游投喂都能看到出处）
        stitchBooksRef.current = chosen
          .map((e) => /《([^》]+)》/.exec(e.selfDesc)?.[1] || /《([^》]+)》/.exec(e.content)?.[1] || '')
          .filter(Boolean);
        setAutoSelectInfo(`缝合模式：强制使用勾选的 ${chosen.length} 本书（绕过自动选材），产 3 个缝合脑洞`);
      }
      // 今日爆款对标：若输入框里已填入对标清单（含「爆款榜 Top」），不再重复拼接第二份导致 prompt 翻倍卡顿
      if (benchmark && benchmark.bookCount > 0 && !effCustom.includes('爆款榜 Top')) {
        const benchLength: 'long' | 'short' = blueprint.story_length === 'short' ? 'short' : 'long';
        const benchChannel: 'male' | 'female' = blueprint.channel === 'female' ? 'female' : 'male';
        const benchText = buildBenchmarkText(benchmark.groups, {
          length: benchLength,
          channel: benchLength === 'short' ? 'male' : benchChannel,
        });
        effCustom = [effCustom, `【今日爆款对标（${benchmark.bookCount} 本，仅作趋势与错位参考，不要照抄书名与桥段）】\n${benchText}`]
          .filter(Boolean)
          .join('\n\n');
      }
      if (!fuseMode) {
        effCustom = [`【创作模式：围绕用户输入方向独立原创发散，不强制多书熔炉缝合】`, effCustom].filter(Boolean).join('\n\n');
      } else if (fuseStyle !== 'auto') {
        const styleLabelMap: Record<Exclude<typeof fuseStyle, 'auto'>, string> = {
          fast_payoff: '快节奏强爽感',
          brainhole_rule: '强脑洞规则流',
          persona_contrast: '极致人设反差',
          suspense_long: '悬念伏笔长线',
        };
        const label = styleLabelMap[fuseStyle];
        if (label) {
          effCustom = [`【融合侧重：${label}】`, effCustom].filter(Boolean).join('\n\n');
        }
      }
      // V26.5c: 自动选材（默认开）——AI 读一句话自述索引挑出最相关的 ≤N 张；
      // 失败/空结果回退为「按优先级取前 N 张」，绝不因此中断生成
      let pickNote = '';
      if (!stitchMode && autoSelectOn && poolEntries.length > 0) {
        try {
          const picked = await autoSelectMaterials(
            anchors,
            poolEntries.map((e) => ({ id: e.id, self_desc: e.selfDesc })),
            count || 12,
          );
          if (picked.length > 0) {
            const byId = new Map(poolEntries.map((e) => [e.id, e]));
            pickedEntries = picked.map((p) => byId.get(p.id)).filter(Boolean) as typeof poolEntries;
            const reasons = picked.map((p) => p.reason).filter(Boolean).slice(0, 2).join('；');
            pickNote = `AI 自动选材：从 ${poolEntries.length} 张中挑出 ${pickedEntries.length} 张` + (reasons ? `（${reasons}）` : '');
          } else {
            pickNote = '自动选材未命中（候选与定位均不相关），按优先级取前 ' + pickedEntries.length + ' 张';
          }
        } catch {
          pickNote = '自动选材失败，已按优先级取前 ' + pickedEntries.length + ' 张';
        }
      }
      // 核心素材不许被自动选材漏掉：强制并入本次生成素材
      if (!stitchMode) {
        const coreEntries = poolEntries.filter((e) => e.content.startsWith('【核心素材'));
        const pickedIds = new Set(pickedEntries.map((e) => e.id));
        const missingCore = coreEntries.filter((e) => !pickedIds.has(e.id));
        if (missingCore.length > 0) {
          pickedEntries = [...missingCore, ...pickedEntries];
          pickNote = [pickNote, `核心素材 ${coreEntries.length} 份已强制纳入`].filter(Boolean).join('；');
        }
      }
      setAutoSelectInfo(pickNote);
      // 流式生成：挂接 AbortController，上游卡顿时允许用户随时停止重来
      genAbortRef.current?.abort();
      const abortCtrl = new AbortController();
      genAbortRef.current = abortCtrl;

      // 可选增强：按需读取当前已抓取（或手选）的全部对标书正文（短篇每本全读，长篇每本读前 10 章）
      const extraChapterMaterials: string[] = [];
      setChapterFetchStatus('');
      if (fuseMode && readOpeningChapters && benchmark?.groups?.length) {
        const isManualPick = benchmark.groups[0]?.spec.platform === 'manual';
        const candidateBooks: Array<{ id: string; name: string; platform: string }> = [];
        const seenIds = new Set<string>();
        const pushBook = (b: { id?: string; name?: string; platform?: string }, fallbackPlatform: string) => {
          const bid = String(b.id || '').trim();
          if (!bid || seenIds.has(bid)) return;
          seenIds.add(bid);
          candidateBooks.push({
            id: bid,
            name: String(b.name || bid),
            platform: String(b.platform && b.platform !== 'manual' ? b.platform : fallbackPlatform),
          });
        };
        if (isManualPick) {
          for (const b of benchmark.groups[0].books.slice(0, 25)) {
            pushBook(b, 'fanqie');
          }
        } else {
          // 轮询交错收集当前已抓取的全部对标书（最多 25 本），确保每个平台抓到的每一本都被读取
          const nonEmpty = benchmark.groups.filter((g) => g.books.length > 0);
          const maxLen = nonEmpty.reduce((m, g) => Math.max(m, g.books.length), 0);
          for (let idx = 0; idx < maxLen && candidateBooks.length < 25; idx++) {
            for (const g of nonEmpty) {
              if (idx < g.books.length && candidateBooks.length < 25) {
                pushBook(g.books[idx], g.spec.platform);
              }
            }
          }
        }
        if (candidateBooks.length > 0) {
          const isShortProj = blueprint.story_length === 'short';
          const unit = isShortProj ? '节' : '章';
          const chaptersPerBook = isShortProj ? 1 : 10;
          const scopeDesc = isManualPick
            ? `所选全部 ${candidateBooks.length} 本`
            : `已抓取全部 ${candidateBooks.length} 本`;
          const totalIntroHint = benchmark.bookCount > candidateBooks.length
            ? `全部 ${benchmark.bookCount} 本完整${isShortProj ? '导语' : '简介'}已送入 + `
            : '';
          setChapterFetchStatus(
            isShortProj
              ? `${totalIntroHint}正在读取${scopeDesc}的免费部分正文…`
              : `${totalIntroHint}正在读取${scopeDesc}的免费前 10 章正文…`
          );
          try {
            const resp = await aiClient.post(
              '/incubate/benchmark-chapters',
              { books: candidateBooks, chapters: chaptersPerBook },
              { signal: abortCtrl.signal },
            );
            const payload = resp?.data?.data ?? resp?.data ?? {};
            const fetchedBooks = Array.isArray(payload.books) ? payload.books : [];
            const totalChs = Number(payload.total_chapters_fetched ?? payload.totalChaptersFetched ?? 0);
            const fetchedNames: string[] = [];
            for (const item of fetchedBooks) {
              const chs = Array.isArray(item.chapters) ? item.chapters : [];
              if (chs.length === 0) continue;
              if (item.name) fetchedNames.push(`《${item.name}》`);
              const body = chs
                .map((c: { chapter_number?: number; chapterNumber?: number; title?: string; excerpt?: string }) =>
                  `【第${c.chapter_number ?? c.chapterNumber ?? ''}${unit} ${c.title || ''}】\n${c.excerpt || ''}`
                )
                .join('\n\n');
              extraChapterMaterials.push(
                isShortProj
                  ? `【对标书真实开篇正文】《${item.name || ''}》（${item.platform || ''}）\n${body}`
                  : `【对标书真实前十章正文】《${item.name || ''}》（${item.platform || ''}）\n${body}`
              );
            }
            if (totalChs > 0) {
              const nameList = fetchedNames.length > 0 ? `：${fetchedNames.join('、')}` : '';
              setChapterFetchStatus(
                isShortProj
                  ? `${totalIntroHint}已阅读 ${fetchedNames.length}/${candidateBooks.length} 本免费部分${nameList}，正在拆爆款套路…`
                  : `${totalIntroHint}已读 ${fetchedNames.length}/${candidateBooks.length} 本共 ${totalChs} 章免费正文${nameList}，正在拆爆款套路…`
              );
            } else {
              setChapterFetchStatus(`${totalIntroHint}未拉取到可直读的免费部分，已自动按完整${isShortProj ? '导语' : '简介'}继续按套路融合`);
            }
          } catch (fetchErr) {
            if (abortCtrl.signal.aborted) {
              throw fetchErr;
            }
            console.warn('[AIExpandSection] 抓取免费部分正文失败，已降级为简介融合:', fetchErr);
            setChapterFetchStatus(`${totalIntroHint}读取免费部分超时，已自动按完整${isShortProj ? '导语' : '简介'}继续按套路融合`);
          }
        }
        // 正文抓取结束后重置流式心跳计时，避免把抓取耗时误算为模型无输出
        genLastDeltaRef.current = Date.now();
        setGenStale(false);
      }

      const result = await streamPoolSource(
        'ai', anchors, {}, [...extraChapterMaterials, ...pickedEntries.map((e) => e.content)],
        {
          must_include: mustInclude,
          must_exclude: mustExclude,
          custom_prompt: effCustom,
          temperature,
          count: effCount,
        },
        {
          onDelta: (part, _label, kind, content) => {
            genLastDeltaRef.current = Date.now();
            setGenStale(false);
            setGenStreams((prev) => prev.map((p, i) => i === part ? {
              ...p,
              // 完整保留全部思考与草稿内容（不再 slice(-4000) 截断），保证生成后回看与生成时完全一致
              reasoning: kind === 'reasoning' ? (p.reasoning + content) : p.reasoning,
              draft: kind === 'content' ? (p.draft + content) : p.draft,
              chars: p.chars + content.length,
            } : p));
          },
          onPartialCards: (cards) => {
            if (cards.length > 0) setPreviewCards(cards);
          },
          onSideError: (part, detail) => {
            setGenStreams((prev) => prev.map((p, i) => i === part ? { ...p, err: detail } : p));
          },
        },
        abortCtrl.signal,
      );
      if (result?.cards?.length) {
        setPreviewCards(result.cards);
        setMarketAnalysis(result.market_analysis ?? null);
        setIdeasConsidered(Array.isArray(result.ideas_considered) ? result.ideas_considered : []);
        setChosenIdea(typeof result.chosen_idea === 'string' ? result.chosen_idea : '');
        setBrainholeSummary(Array.isArray(result.brainhole_summary) ? result.brainhole_summary : []);
        setGenerationHistory(prev => [{ cards: result.cards, timestamp: new Date().toISOString() }, ...prev.slice(0, 9)]);
        setGenError('');
        if (result.violations?.length) {
          // 如实反馈约束偏差：不假装完全满足用户硬性要求
          setConstraintWarnings(result.violations);
          message.warning(`生成了 ${result.cards.length} 个方案，但有 ${result.violations.length} 项固定脑洞要求未完全满足`);
        } else {
          setConstraintWarnings([]);
          message.success(`生成了 ${result.cards.length} 个创意方案，勾选后采纳到素材库`);
        }
      } else {
        setGenError(
          result?.degraded
            ? 'AI 未返回足够的创意方案，请在「模型与设置」中确认可用模型后点击「重新生成」再试。'
            : 'AI 未返回方案，请点击「重新生成」再试，或先在上方记录你的想法。'
        );
      }
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      const rawDetail = String(err?.response?.data?.detail || err?.message || '').trim();
      const isTechnical = !rawDetail || /HTTP\s+\d{3}|[{}\[\]]|INVALID_ARGUMENT|Traceback|Error:/i.test(rawDetail) || rawDetail.length > 100;
      setGenError(
        isTechnical
          ? '本次生成未能完成，请稍后再试；若多次失败，请在「模型与设置」中检查当前所选模型。'
          : `${rawDetail}，请稍后再试。`
      );
      console.error('AI 构思生成失败:', e);
    } finally {
      setGenStale(false);
      setGenerating(false);
      setChapterFetchStatus((prev) =>
        prev ? prev.replace(/，正在拆爆款套路…$/, '（已参与本次套路拆解）') : ''
      );
    }
  }, [anchors, mustInclude, mustExclude, direction, benchmark, fuseMode, fuseStyle, readOpeningChapters, blueprint.story_length, blueprint.channel, temperature, count, poolEntries, autoSelectOn, stitchMode, bookEntries, effStitchIds, stitchPrompt]);

  // 素材库写入统一走 store 的原子追加（批量/并发不丢卡）
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const updateProject = useIncubationStore((s) => s.updateProject);
  const currentProject = useIncubationStore((s) =>
    projectId ? s.projects.find((p) => p.project_id === projectId) : undefined
  );
  const currentTitle = currentProject?.blueprint?.title || '';

  const handleAdoptTitleCard = useCallback(
    async (card: PoolSourceCard) => {
      if (!projectId) return;
      const cleanTitle = (card.title || '').replace(/^[《「『"'\s]+|[》」』"'\s]+$/g, '').trim();
      if (!cleanTitle) return;
      // 同时尝试从方案正文中提取「200字简介」或短篇「开篇导语」：若对应框还是空的，顺手帮作者填入
      let extractedIntro = '';
      const introMatch = /\*\*(?:200字简介|开篇导语)\*\*[：:]\s*\n?([\s\S]*?)(?=\n\s*\*\*(?:黄金前三章节奏|前三节节奏)\*\*|$)/.exec(card.content || '');
      if (introMatch && introMatch[1]) {
        extractedIntro = introMatch[1].trim().slice(0, 500);
      }
      const isShort = blueprint.story_length === 'short';
      const existingIntro = (isShort ? (currentProject?.blueprint?.lead || currentProject?.blueprint?.intro || '') : (currentProject?.blueprint?.intro || '')).trim();
      const blueprintPatch: Record<string, unknown> = { title: cleanTitle };
      if (!existingIntro && extractedIntro) {
        if (isShort) {
          blueprintPatch.lead = extractedIntro;
        } else {
          blueprintPatch.intro = extractedIntro;
        }
      }
      try {
        await updateProject(projectId, { blueprint: blueprintPatch });
        message.success(
          !existingIntro && extractedIntro
            ? `已采用书名《${cleanTitle}》，并同步填入下方简介`
            : `已采用书名《${cleanTitle}》`
        );
      } catch (err) {
        console.warn('[AIExpandSection] 采用书名失败:', err);
        message.error('采用书名失败，请稍后再试');
      }
    },
    [projectId, currentProject?.blueprint?.intro, updateProject],
  );

  const toSourceCard = (card: PoolSourceCard) => {
    // V28: 缝合卡带来源标注——内容首行「〔缝合自：…〕」随卡入库，
    // 素材库列表与下游投喂（【素材库灵感】title：content）都能看到出处
    const books = stitchBooksRef.current;
    const stitchTag = stitchMode && books.length >= 2
      ? `〔缝合自：${books.join(' × ')}〕`
      : '';
    return {
      type: 'ai_ideation' as const,
      id: `ai_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      title: card.title,
      content: stitchTag ? `${stitchTag}\n${card.content}` : card.content,
      metadata: {
        category: card.category,
        temperature,
        customPrompt: direction,
        ...(stitchTag ? { stitch_books: books } : {}),
      },
      added_at: new Date().toISOString(),
    };
  };

  const handleAddToPool = async (card: PoolSourceCard) => {
    try {
      const res = await appendSourceCards(projectId!, [toSourceCard(card)]);
      if (!res.ok) { message.error(`加入失败：${res.reason ?? '素材未写入项目'}`); return; }
      message.success('已采纳，已存入素材库');
    } catch (e: unknown) {
      message.error(`加入失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleConfirmSelected = async () => {
    const selected = previewCards.filter(c => selectedPreview.includes(c.title));
    if (selected.length === 0) {
      message.warning('请先勾选要采用的方案');
      return;
    }
    // 批量一次性原子追加（不再逐张循环——旧写法基于过期快照会互相覆盖丢方案）
    try {
      const res = await appendSourceCards(projectId!, selected.map(toSourceCard));
      if (!res.ok) { message.error(`采纳失败：${res.reason ?? '素材未写入项目'}`); return; }
      setPreviewCards(prev => prev.filter(c => !selectedPreview.includes(c.title)));
      setConfirmedCards(prev => [...prev, ...selected]);
      setSelectedPreview([]);
      message.success(`已采纳 ${res.added} 个方案`);
    } catch (e: unknown) {
      message.error(`采纳失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleAddAllPreview = async () => {
    if (previewCards.length === 0) return;
    try {
      const res = await appendSourceCards(projectId!, previewCards.map(toSourceCard));
      if (!res.ok) { message.error(`采纳失败：${res.reason ?? '素材未写入项目'}`); return; }
      setConfirmedCards(prev => [...prev, ...previewCards]);
      setPreviewCards([]);
      message.success(`已全部采纳 ${res.added} 个方案`);
    } catch (e: unknown) {
      message.error(`采纳失败: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const categoryColors: Record<string, string> = {
    world_variable: 'blue', gold_finger: 'purple', character: 'cyan',
    conflict: 'red', plot: 'green', satisfaction: 'gold', genre: 'geekblue', tag: 'orange',
  };
  /** 后端返回英文维度 key，直接展示用户看不懂，统一翻译成中文维度名 */
  const categoryLabels: Record<string, string> = {
    world_variable: '世界设定', world: '世界观', gold_finger: '金手指',
    character: '人物', conflict: '冲突', plot: '剧情', satisfaction: '爽点',
    trope: '桥段', genre: '题材', tag: '标签',
  };
  const categoryLabel = (c?: string) => categoryLabels[c ?? ''] ?? '创意维度';

  const renderCardList = (cards: PoolSourceCard[], title: string, isPreview: boolean) => {
    if (cards.length === 0) return null;
    return (
      <div style={{ marginTop: 14, borderTop: '1px dashed var(--ds-border-subtle)', paddingTop: 10 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <Title level={5} style={{ margin: 0 }}>{title} ({cards.length})</Title>
          {isPreview && selectedPreview.length > 0 && (
            <Space>
              <Text type="secondary">已选 {selectedPreview.length} 个</Text>
              <Button type="primary" size="small" icon={<CopyOutlined />} onClick={handleConfirmSelected}>
                采用选中方案
              </Button>
            </Space>
          )}
        </div>

        <List
          dataSource={cards}
          renderItem={(card, idx) => (
            <List.Item
              style={{ alignItems: 'flex-start', padding: '14px 0' }}
              actions={[
                isPreview ? (
                  <Checkbox
                    checked={selectedPreview.includes(card.title)}
                    onChange={e => setSelectedPreview(prev =>
                      e.target.checked ? [...prev, card.title] : prev.filter(t => t !== card.title)
                    )}
                  />
                ) : (
                  <Tag color="green">已采用</Tag>
                ),
                <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => { setSelectedCard(card); setShowDetailModal(true); }}>详情</Button>,
              ]}
            >
              <List.Item.Meta
                title={
                  <Space size={8} wrap>
                    <Tag color="blue" style={{ margin: 0 }}>选题 {idx + 1}</Tag>
                    <Text strong style={{ fontSize: 15 }}>《{card.title}》</Text>
                  </Space>
                }
                description={
                  <div className="ds-markdown" style={{ marginTop: 8, fontSize: 13, lineHeight: 1.8, color: 'var(--ds-text-primary)' }}>
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{card.content}</ReactMarkdown>
                  </div>
                }
              />
            </List.Item>
          )}
          locale={{ emptyText: <Empty description="暂无创意方案" /> }}
        />
        {isPreview && previewCards.length > 0 && (
          <Space style={{ marginTop: 8 }}>
            <Button type="primary" icon={<CopyOutlined />} onClick={handleAddAllPreview}>
              全部采用
            </Button>
          </Space>
        )}
        {isPreview && previewCards.length > 0 && (
          <div style={{ marginTop: 16 }} data-testid="quick-adopt-title-cards">
            <Text type="secondary" style={{ display: 'block', fontSize: 12.5, marginBottom: 8 }}>
              点一个书名直接采用（共识别 {previewCards.length} 个）：
            </Text>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {previewCards.map((card, idx) => {
                const cleanTitle = (card.title || '').replace(/^[《「『"'\s]+|[》」』"'\s]+$/g, '').trim();
                const charCount = countTitleChars(cleanTitle);
                const adopted = Boolean(currentTitle && currentTitle === cleanTitle);
                return (
                  <button
                    key={`${cleanTitle}_${idx}`}
                    type="button"
                    onClick={() => void handleAdoptTitleCard(card)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 12,
                      width: '100%',
                      padding: '12px 16px',
                      borderRadius: 10,
                      border: adopted ? '1px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                      background: adopted ? 'var(--ds-primary-subtle, var(--ds-surface))' : 'var(--ds-surface)',
                      cursor: 'pointer',
                      textAlign: 'left',
                      transition: 'border-color 0.15s ease, background 0.15s ease',
                    }}
                  >
                    <span
                      style={{
                        fontSize: 14.5,
                        fontWeight: 600,
                        color: 'var(--ds-text-primary)',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {cleanTitle}
                    </span>
                    <span
                      style={{
                        fontSize: 12.5,
                        color: adopted ? 'var(--ds-primary)' : 'var(--ds-status-success-fg)',
                        flexShrink: 0,
                        fontWeight: 500,
                      }}
                    >
                      {charCount}字 · {adopted ? '已采用' : '采用'}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <div>
      {/* 合并后的统一操作面板：写想法 + 抓榜 + 数量 + AI 扩展 + 高级设置全部收敛在这一块 */}
      <div
        data-testid="unified-idea-panel"
        style={{
          marginBottom: 12,
          padding: '14px 16px',
          borderRadius: 10,
          border: '1px solid var(--ds-border-default)',
          background: 'var(--ds-surface-subtle)',
        }}
      >
        {ideaComposer}

        {/* AI 扩展主操作行：左主操作、右状态上下文，紧跟输入与题材胶囊 */}
        <div
          style={{
            borderTop: '1px solid var(--ds-border-subtle)',
            paddingTop: 10,
            marginTop: 2,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 10 }}>
            <Space wrap align="center" size={8}>
              <Text type="secondary" style={{ fontSize: 12.5 }}>生成数量</Text>
              <InputNumber
                size="small"
                min={1}
                max={30}
                step={1}
                value={count}
                onChange={(v) => {
                  if (v === null || v === undefined) return;
                  const n = Math.min(30, Math.max(1, Math.round(Number(v))));
                  if (Number.isFinite(n)) setCount(n);
                }}
                style={{ width: 68 }}
                aria-label="生成数量"
              />
              <Text type="secondary" style={{ fontSize: 12.5 }}>个</Text>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {fuseMode && benchmark && benchmark.bookCount > 0
                  ? `借 ${benchmark.bookCount} 本对标的套路融合`
                  : fuseMode
                    ? '借爆款套路融合（抓到对标后生效）'
                    : '独立发散，不借爆款套路'}
              </Text>
              <Button
                type="primary"
                icon={generating ? <Spin size="small" /> : <RobotOutlined />}
                onClick={generateCards}
                loading={generating}
                data-testid="ideation-generate"
              >
                {generating
                  ? `生成中…已进行 ${genElapsed} 秒`
                  : direction.trim() ? 'AI 围绕这段扩展' : 'AI 自由发散'}
              </Button>
              {generating && (
                <Button
                  size="small"
                  danger
                  onClick={() => {
                    genAbortRef.current?.abort();
                    genAbortRef.current = null;
                    setGenerating(false);
                    setGenStale(false);
                    message.info('已停止生成，可直接重试或切换模型');
                  }}
                >
                  停止生成
                </Button>
              )}
              {(previewCards.length > 0 || confirmedCards.length > 0 || Boolean(genError)) && (
                <Button
                  size="small"
                  icon={<ReloadOutlined />}
                  onClick={async () => { setPreviewCards([]); await generateCards(); }}
                  disabled={generating}
                >
                  重新生成
                </Button>
              )}
              {generationHistory.length > 0 && (
                <Dropdown
                  menu={{
                    items: generationHistory.slice(0, 5).map((h, idx) => ({
                      label: `历史 ${idx + 1} - ${new Date(h.timestamp).toLocaleTimeString()} (${h.cards.length}个)`,
                      key: `hist_${idx}`,
                      onClick: () => setPreviewCards(h.cards),
                    })),
                  }}
                >
                  <Button icon={<HistoryOutlined />} size="small">历史</Button>
                </Dropdown>
              )}
            </Space>

          </div>

          {chapterFetchStatus && (
            <div style={{ fontSize: 12, marginTop: 6, color: 'var(--ds-accent)' }}>
              {chapterFetchStatus}
            </div>
          )}
          {generating && (
            <div
              style={{
                fontSize: 12,
                marginTop: 8,
                color:
                  genStale && !(genStreams[0]?.draft || '').trim().endsWith('}')
                    ? 'var(--ds-status-error-fg)'
                    : 'var(--ds-text-secondary)',
              }}
            >
              {genStale
                ? (genStreams[0]?.draft || '').trim().endsWith('}')
                  ? '草稿已生成完毕，正在整理与校验方案格式，请稍候…'
                  : '⚠ 已 45 秒没有任何输出——模型响应偏慢，可继续等待或点击「停止生成」重试'
                : `生成中（思考+草稿已输出 ${genStreams[0]?.chars ?? 0} 字），整组完成约 60-90 秒，下方实时显示 AI 思考与草稿`}
            </div>
          )}

          {poolCounts.total > 0 && (
            <div style={{ marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12, color: 'var(--ds-status-success-fg)' }}>
                ✦ 流程关联：生成时将参考素材库里的 {poolCounts.total} 份素材
                （扫榜书 {poolCounts.ranking} · 拆书 {poolCounts.book} · 灵感 {poolCounts.idea} · 上传 {poolCounts.upload}）
                <Switch
                  size="small"
                  checked={autoSelectOn}
                  onChange={setAutoSelectOn}
                  checkedChildren="AI 自动选材"
                  unCheckedChildren="全部都带上"
                  style={{ marginLeft: 8 }}
                />
              </Text>
            </div>
          )}
          {autoSelectInfo ? (
            <Text type="secondary" style={{ fontSize: 11.5, color: 'var(--ds-accent)', display: 'block', marginTop: 4 }}>
              ✧ {autoSelectInfo}
            </Text>
          ) : null}

          {/* V28: 缝合模式——把 2 本以上毫不相关的书缝成一个脑洞（只到概念层） */}
          {bookEntries.length >= 2 && (
            <div style={{ marginTop: 6 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Switch
                  size="small"
                  checked={stitchMode}
                  onChange={(v) => {
                    setStitchMode(v);
                    if (v && stitchIds.length === 0) {
                      setStitchIds(bookEntries.slice(0, 2).map((e) => e.id));
                    }
                  }}
                  checkedChildren="拼书出脑洞"
                  unCheckedChildren="拼书出脑洞"
                />
                <Text type="secondary" style={{ fontSize: 11.5 }}>
                  勾 2 本以上不相关的书 → AI 先找能拼到一起的点，再出 3 张脑洞卡
                </Text>
              </div>
              {stitchMode && (
                <Select
                  mode="multiple"
                  size="small"
                  allowClear
                  placeholder="选择要缝合的书（至少 2 本）"
                  value={effStitchIds}
                  onChange={(v: string[]) => setStitchIds(v)}
                  options={bookEntries.map((e) => ({ value: e.id, label: e.selfDesc.slice(0, 60) }))}
                  style={{ width: '100%', marginTop: 6 }}
                  maxTagCount={4}
                />
              )}
            </div>
          )}

          {/* 高级设置（可选）默认折叠：双列紧凑排版 */}
          <Collapse
            ghost
            size="small"
            style={{ marginTop: 6 }}
            items={[
              {
                key: 'advanced',
                label: (
                  <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>高级设置</span>
                ),
                children: (
                  <div style={{ paddingTop: 2 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
                      <Checkbox
                        checked={fuseMode}
                        onChange={(e) => setFuseMode(e.target.checked)}
                        data-testid="ideation-fuse-checkbox"
                      >
                        借爆款套路融合（推荐）
                      </Checkbox>
                      {fuseMode && (
                        <Select
                          size="small"
                          value={fuseStyle}
                          onChange={setFuseStyle}
                          style={{ width: 150 }}
                          aria-label="融合侧重"
                          data-testid="ideation-fuse-style"
                          options={[
                            { value: 'auto', label: '自动搭配（推荐）' },
                            { value: 'fast_payoff', label: '偏快节奏强爽感' },
                            { value: 'brainhole_rule', label: '偏强脑洞规则流' },
                            { value: 'persona_contrast', label: '偏极致人设反差' },
                            { value: 'suspense_long', label: '偏悬念伏笔长线' },
                          ]}
                        />
                      )}
                      {fuseMode && benchmark && benchmark.bookCount > 0 && (
                        <Checkbox
                          checked={readOpeningChapters}
                          onChange={(e) => setReadOpeningChapters(e.target.checked)}
                          data-testid="ideation-read-chapters-checkbox"
                        >
                          {blueprint.story_length === 'short'
                            ? `附带读对标作品免费部分（全部 ${benchmark.bookCount} 本）`
                            : `附带读对标书前 10 章正文（全部 ${benchmark.bookCount} 本）`}
                        </Checkbox>
                      )}
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
                      <Tooltip
                        title={
                          <div style={{ lineHeight: 1.8 }}>
                            <div>模型温度：控制方案的「发散程度」，只影响本页的脑洞生成。</div>
                            <div>· <b>0.8（默认）</b>＝创意与贴合定位的均衡值</div>
                            <div>· 调高（0.85+）：自动启用反套路发散 + 锁定位与格式保护，脑洞更大且稳定出卡</div>
                            <div>· 调低（0.5-）：紧贴主流爆款套路，稳妥保守</div>
                          </div>
                        }
                      >
                        <Text type="secondary" style={{ fontSize: 12.5, cursor: 'help' }}>创造性</Text>
                      </Tooltip>
                      <Slider
                        min={0} max={1} step={0.05}
                        value={temperature}
                        onChange={setTemperature}
                        style={{ width: 150, margin: '4px 0' }}
                        tooltip={{ formatter: (v) => (typeof v === 'number' ? v.toFixed(2) : `${v}`) }}
                      />
                      <Text style={{ fontSize: 12.5, minWidth: 30 }}>{temperature.toFixed(2)}</Text>
                      <Button size="small" autoInsertSpace={false} onClick={() => setTemperature(0.8)}>重置</Button>
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
                      <div>
                        <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, marginBottom: 4 }}>
                          <Text strong style={{ fontSize: 12.5 }}>固定脑洞（必须包含）</Text>
                          <Text type="secondary" style={{ fontSize: 11.5 }}>回车添加</Text>
                        </div>
                        <Select
                          mode="tags"
                          size="small"
                          value={mustInclude}
                          onChange={(v) => setMustInclude(v as string[])}
                          placeholder="如：末世、国家、开局、学姐"
                          style={{ width: '100%' }}
                          tokenSeparators={[',', '，', '、', ' ']}
                          open={false}
                          suffixIcon={null}
                          maxTagCount="responsive"
                        />
                      </div>
                      <div>
                        <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, marginBottom: 4 }}>
                          <Text strong style={{ fontSize: 12.5 }}>排除要素（禁止出现）</Text>
                          <Text type="secondary" style={{ fontSize: 11.5 }}>回车添加</Text>
                        </div>
                        <Select
                          mode="tags"
                          size="small"
                          value={mustExclude}
                          onChange={(v) => setMustExclude(v as string[])}
                          placeholder={project.blueprint?.story_length === 'short' ? '如：系统、签到、长篇套话' : '如：系统、重生、金手指'}
                          style={{ width: '100%' }}
                          tokenSeparators={[',', '，', '、', ' ']}
                          open={false}
                          suffixIcon={null}
                          maxTagCount="responsive"
                        />
                      </div>
                    </div>
                  </div>
                ),
              },
            ]}
          />
        </div>
      </div>

      {benchmarkBar}

      {generating && genStreams.length > 0 && (          <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
            {genStreams.map((p, i) => (
              <div
                key={i}
                style={{
                  flex: 1,
                  minWidth: 0,
                  border: '1px solid var(--ds-border-default)',
                  borderRadius: 6,
                  background: 'var(--ds-surface-subtle)',
                  padding: '6px 10px',
                  maxHeight: 230,
                  overflow: 'auto',
                }}
              >
                <div style={{ fontSize: 12, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Tag color={p.err ? 'red' : 'blue'} style={{ marginRight: 0 }}>{p.err ? '调用失败' : p.label}</Tag>
                  <Text type="secondary" style={{ fontSize: 11 }}>
                    {p.err ? p.err.slice(0, 60) : p.chars > 0 ? `已输出 ${p.chars} 字` : '正在连接模型…'}
                  </Text>
                </div>
                <div
                  ref={(el) => { streamBoxRefs.current[i] = el; }}
                  style={{ fontSize: 12, lineHeight: '19px', color: 'var(--ds-text-secondary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}
                >
                  {[
                    p.reasoning ? `【思考】${p.reasoning}` : '',
                    p.draft ? `【草稿】${p.draft}` : '',
                  ].filter(Boolean).join('\n') || '等待首个思考字节…'}
                </div>
              </div>
            ))}
          </div>
        )}

      {constraintWarnings.length > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="固定脑洞要求未完全满足"
          description={
            <ul style={{ margin: '4px 0 0', paddingLeft: 18, fontSize: 12.5 }}>
              {constraintWarnings.map((w, i) => <li key={i}>{w}</li>)}
              <li style={{ color: 'var(--ds-text-secondary)' }}>
                可点「重新生成」再试；若反复不达标，建议减少必含要素数量，或把最重要的 1-2 个写进「额外要求」。
              </li>
            </ul>
          }
          closable
          onClose={() => setConstraintWarnings([])}
        />
      )}

      {!generating && genStreams.some((p) => Boolean(p.reasoning.trim() || p.draft.trim())) && (
        <Collapse
          ghost
          size="small"
          style={{ marginTop: 8, marginBottom: 4 }}
          items={[
            {
              key: 'thinking-history',
              label: (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  查看本次 AI 完整思考过程（{genStreams.reduce((sum, p) => sum + p.reasoning.length, 0)} 字）
                </Text>
              ),
              children: (
                <div
                  style={{
                    maxHeight: 480,
                    overflow: 'auto',
                    resize: 'vertical',
                    padding: '10px 12px',
                    borderRadius: 6,
                    background: 'var(--ds-surface-subtle)',
                    border: '1px solid var(--ds-border-default)',
                    fontSize: 12,
                    lineHeight: 1.75,
                    color: 'var(--ds-text-secondary)',
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                  }}
                >
                  {genStreams
                    .map((p) =>
                      [
                        p.reasoning ? `【思考】${p.reasoning}` : '',
                        p.draft ? `【草稿】${p.draft}` : '',
                      ]
                        .filter(Boolean)
                        .join('\n\n')
                    )
                    .filter(Boolean)
                    .join('\n\n---\n\n')}
                </div>
              ),
            },
          ]}
        />
      )}

      {(marketAnalysis || ideasConsidered.length > 0 || brainholeSummary.length > 0) && (
        <div
          data-testid="market-analysis-panel"
          style={{
            margin: '10px 0 6px',
            padding: '10px 12px',
            border: '1px solid var(--ds-border)',
            borderRadius: 8,
            background: 'var(--ds-surface)',
            fontSize: 12.5,
            lineHeight: 1.7,
            color: 'var(--ds-text-secondary)',
          }}
        >
          <div style={{ fontWeight: 600, color: 'var(--ds-text)', marginBottom: 6 }}>
            本次市场分析参考（题材 / 脑洞 / 点子方向）
            {marketAnalysis?.source === 'database' ? ' · 数据侧' : marketAnalysis ? ' · 模型+数据' : ''}
          </div>
          {marketAnalysis && (
            <div style={{ display: 'grid', gap: 4 }}>
              <div><strong>题材：</strong>{marketAnalysis.themes?.length ? marketAnalysis.themes.join('、') : '暂无'}</div>
              <div><strong>脑洞：</strong>{marketAnalysis.brainholes?.length ? marketAnalysis.brainholes.join('；') : '暂无'}</div>
              <div><strong>点子方向：</strong>{marketAnalysis.idea_directions?.length ? marketAnalysis.idea_directions.join('；') : '暂无'}</div>
            </div>
          )}
          {ideasConsidered.length > 0 && (
            <details style={{ marginTop: 6 }}>
              <summary style={{ cursor: 'pointer' }}>思考过的脑洞（{ideasConsidered.length} 个，含淘汰项）</summary>
              <ol style={{ margin: '4px 0 0 18px', padding: 0 }}>
                {ideasConsidered.map((x, i) => <li key={i}>{x}</li>)}
              </ol>
            </details>
          )}
          {chosenIdea && (
            <div style={{ marginTop: 6 }}>
              <strong>选中最合适的脑洞：</strong>{chosenIdea}
            </div>
          )}
          {brainholeSummary.length > 0 && (
            <details style={{ marginTop: 6 }}>
              <summary style={{ cursor: 'pointer' }}>脑洞完整概括（{brainholeSummary.length}/20 项）</summary>
              <div style={{ marginTop: 4 }}>
                {brainholeSummary.map((item) => (
                  <div key={item.index}><strong>{item.index}. {item.field || '条目'}：</strong>{item.content}</div>
                ))}
              </div>
            </details>
          )}
        </div>
      )}
      {renderCardList(previewCards, 'AI 生成的创意方案（勾选后采纳）', true)}
      {renderCardList(confirmedCards, '已采纳（在素材库）', false)}

      {/* 空态不再放提示：主按钮就在上方；只在失败时给出可重试的报错 */}
      {!generating && previewCards.length === 0 && confirmedCards.length === 0 && genError && (
        <div style={{ marginTop: 8 }}>
          <Alert
            type="error"
            showIcon
            message="AI 构思生成失败"
            description={
              <span style={{ whiteSpace: 'pre-wrap', fontSize: 12.5 }}>{genError}</span>
            }
            action={
              <Button type="primary" size="small" icon={<ReloadOutlined />} onClick={generateCards} disabled={generating}>
                重新生成
              </Button>
            }
          />
        </div>
      )}

      <Modal
        title={selectedCard?.title}
        open={showDetailModal}
        onCancel={() => { setShowDetailModal(false); setSelectedCard(null); }}
        width={600}
        footer={null}
      >
        {selectedCard && (
          <div style={{ padding: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Tag color={categoryColors[selectedCard.category] || 'blue'}>{categoryLabel(selectedCard.category)}</Tag>
              <Divider>内容</Divider>
              <div className="ds-markdown" style={{ fontSize: 13.5, lineHeight: 1.85, color: 'var(--ds-text-primary)' }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{selectedCard.content}</ReactMarkdown>
              </div>
              <Divider>操作</Divider>
              <Button type="primary" onClick={() => { handleAddToPool(selectedCard); setShowDetailModal(false); }}>采用此方案</Button>
            </Space>
          </div>
        )}
      </Modal>

      {/* 收尾动作落在这张卡底部：合并后不再有第二张卡的标题栏按钮 */}
      {footer && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 14 }}>
          {footer}
        </div>
      )}
    </div>
  );
}

export const InspirationIdeationWorkbench: React.FC<InspirationIdeationWorkbenchProps> = ({ 
  onComplete, 
  project 
}) => {
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const projectId = routeProjectId || project?.project_id;
  const savedFusionSessionId = (project.ai_content as Record<string, any> | undefined)?.fusion_session_id as string | undefined;
  const isShort = project.blueprint?.story_length === 'short';
  const [workbenchMode, setWorkbenchMode] = useState<'furnace' | 'ideation'>('ideation');
  const updateProject = useIncubationStore((s) => s.updateProject);
  const [linkInspOpen, setLinkInspOpen] = useState(false);
  const [linkInspChecked, setLinkInspChecked] = useState<Set<string>>(new Set());
  const boxInspirations = useInspirationBoxStore((s) => s.items);
  const boxLoading = useInspirationBoxStore((s) => s.loading);

  const handleConfirmLinkInspirations = async () => {
    const selectedIds = Array.from(linkInspChecked);
    if (selectedIds.length === 0) {
      message.warning('请至少选择 1 条灵感');
      return;
    }
    const selectedObjs = boxInspirations.filter((it: any) => selectedIds.includes(it.id));
    const inspirationRefs = selectedObjs.map((it: any) => ({
      id: it.id,
      title: it.title,
      source_type: it.source_type,
      user_note: it.user_note,
    }));
    const currentSourceContent = project.stage_contents?.source || {};
    const currentFields = currentSourceContent.fields || {};
    let existingRefs: Array<{ id: string; title: string; source_type: string; user_note: string }> = [];
    if (currentFields.inspiration_refs) {
      try {
        const parsed = JSON.parse(currentFields.inspiration_refs);
        if (Array.isArray(parsed)) existingRefs = parsed;
      } catch (err) {
        console.warn('解析已关联灵感失败，重置列表:', err);
      }
    }
    const mergedRefs = [...existingRefs];
    for (const ref of inspirationRefs) {
      if (!mergedRefs.some((r) => r.id === ref.id)) mergedRefs.push(ref);
    }
    const existingCards = Array.isArray(project.ai_content?.source_cards)
      ? [...project.ai_content.source_cards]
      : [];
    const nowIso = new Date().toISOString();
    for (const ref of inspirationRefs) {
      const cardId = `insp_box_${ref.id}`;
      if (!existingCards.some((c) => c.id === cardId || (c.type === 'inspiration' && c.title === ref.title))) {
        existingCards.push({
          type: 'inspiration',
          id: cardId,
          title: ref.title || '未命名灵感',
          content: ref.user_note || ref.title || '',
          added_at: nowIso,
        });
      }
    }
    try {
      await updateProject(project.project_id, {
        stage_contents: {
          ...project.stage_contents,
          source: {
            ...currentSourceContent,
            fields: {
              ...currentFields,
              inspiration_refs: JSON.stringify(mergedRefs),
            },
          },
        },
        ai_content: {
          ...project.ai_content,
          source_cards: existingCards,
        },
      });
      message.success(`已关联 ${inspirationRefs.length} 条灵感到当前孵化项目`);
      setLinkInspOpen(false);
      setLinkInspChecked(new Set());
    } catch (e: any) {
      message.error(`关联失败: ${e?.message || String(e)}`);
    }
  };
  useEffect(() => {
    if (!(project.selected_sources ?? []).includes('fusion')) return;
    const nextSources = (project.selected_sources ?? []).filter((s: string) => s !== 'fusion');
    if (!nextSources.includes('inspiration_ideation')) {
      nextSources.push('inspiration_ideation');
    }
    const nextStatus = { ...(project.source_processing_status ?? {}) };
    if (nextStatus.fusion === 'completed' && nextStatus.inspiration_ideation !== 'completed') {
      nextStatus.inspiration_ideation = 'completed';
    }
    delete nextStatus.fusion;
    void updateProject(project.project_id, {
      selected_sources: nextSources,
      source_processing_status: nextStatus,
    });
  }, [project.project_id, project.selected_sources, project.source_processing_status, updateProject]);
  /** 极速 7 行起点卡开书弹窗（借鉴写域“最小锚点直开第一章”思路） */
  const [starterCardOpen, setStarterCardOpen] = useState(false);
  const [starterSaving, setStarterSaving] = useState(false);
  const [starterCard, setStarterCard] = useState({
    title: '',
    protagonist: '',
    desire: '',
    goldenFinger: '',
    hook: '',
    openingScene: '',
    avoidPitfalls: '',
  });
  const appendSourceCardsTop = useIncubationStore((s) => s.appendSourceCards);

  const handleSaveStarterCard = async () => {
    if (!starterCard.protagonist.trim() && !starterCard.hook.trim() && !starterCard.openingScene.trim()) {
      message.warning(isShort ? '请至少填写主角、核心卖点或第一节开局中的一项' : '请至少填写主角、核心卖点或第一章开局中的一项');
      return;
    }
    setStarterSaving(true);
    try {
      const lines = [
        starterCard.title.trim() ? `【暂定书名】${starterCard.title.trim()}` : '',
        starterCard.protagonist.trim() ? `【主角身份】${starterCard.protagonist.trim()}` : '',
        starterCard.desire.trim() ? `【想要什么】${starterCard.desire.trim()}` : '',
        starterCard.goldenFinger.trim() ? `【${isShort ? '底牌/证据' : '底牌/金手指'}】${starterCard.goldenFinger.trim()}` : '',
        starterCard.hook.trim() ? `【核心卖点】${starterCard.hook.trim()}` : '',
        starterCard.openingScene.trim() ? `【${isShort ? '第一节从哪开始' : '第一章从哪开始'}】${starterCard.openingScene.trim()}` : '',
        starterCard.avoidPitfalls.trim() ? `【绝不碰的雷点】${starterCard.avoidPitfalls.trim()}` : '',
      ].filter(Boolean);
      const cardItem = {
        type: 'inspiration',
        id: `starter_${Date.now().toString(36)}`,
        title: starterCard.title.trim() ? `起点卡 · ${starterCard.title.trim()}` : '7 行起点卡',
        content: lines.join('\n'),
        metadata: { source_type: 'starter_card' },
        added_at: new Date().toISOString(),
      };
      const appendRes = await appendSourceCardsTop(project.project_id, [cardItem]);
      if (!appendRes?.ok) {
        message.error(`保存起点卡失败：${appendRes?.reason ?? '素材未能写入当前项目'}`);
        return;
      }
      await updateProject(project.project_id, {
        ...(starterCard.title.trim() ? { name: starterCard.title.trim() } : {}),
        source_processing_status: {
          ...(project.source_processing_status ?? {}),
          inspiration_ideation: 'completed',
        },
      });
      message.success(
        starterCard.title.trim()
          ? `7 行起点卡已写入当前项目（项目名已同步为「${starterCard.title.trim()}」）`
          : '7 行起点卡已写入当前项目，已标记本步完成'
      );
      setStarterCardOpen(false);
      onComplete?.();
    } catch (err) {
      message.error(`保存起点卡失败：${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setStarterSaving(false);
    }
  };

  // 完成校验：要求至少有 3 个创意方案或 500 字素材文本
  const handleComplete = () => {
    const sourceCards = project.ai_content?.source_cards || [];
    const inspirationCards = sourceCards.filter((c: SourceCardItem) => c.type === 'inspiration' || c.type === 'ai_ideation');
    const sourcesText = project.ai_content?.sources_text || '';

    const hasEnoughCards = inspirationCards.length >= 3;
    const hasEnoughText = sourcesText.length >= 500;

    if (!hasEnoughCards && !hasEnoughText) {
      // 注意：不能用 window.confirm——内嵌 WebView 会静默拦截导致「点了没反应」
      Modal.confirm({
        title: '当前素材较少，确定要完成吗？',
        content: (
          <div style={{ fontSize: 12.5, lineHeight: 1.8 }}>
            <div>创意方案 {inspirationCards.length}/3 个，素材文本 {sourcesText.length}/500 字。</div>
            <div>建议至少 3 个创意方案（我的灵感/AI构思）或 500 字以上素材文本，否则后续阶段可能因素材不足效果不佳。</div>
          </div>
        ),
        okText: '仍然完成',
        cancelText: '返回补充',
        onOk: () => onComplete?.(),
      });
      return;
    }
    onComplete?.();
  };

  return (
    <div style={{ padding: '4px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <Segmented
          value={workbenchMode}
          onChange={(v) => setWorkbenchMode(v as 'furnace' | 'ideation')}
          options={[
            { label: '① AI 自由发散 · 出选题', value: 'ideation' },
            { label: '② 百书熔炼 · 出完整方案', value: 'furnace' },
          ]}
        />
        {workbenchMode === 'ideation' && (
          <Button
            size="small"
            type="text"
            icon={<ThunderboltOutlined />}
            onClick={() => setStarterCardOpen(true)}
          >
            {isShort ? '7 行起点卡极速开篇' : '7 行起点卡极速开书'}
          </Button>
        )}
      </div>

      <div
        style={{ fontSize: 12.5, color: 'var(--ds-text-secondary)', margin: '0 0 10px', lineHeight: 1.7 }}
        data-testid="workbench-mode-hint"
      >
        {workbenchMode === 'ideation'
          ? (isShort
            ? '这是 AI 自由发散路径，不用选源书：抓今日短故事/盐言爆款或选几本对标短篇 → 一次出 3~30 个选题（16~25 字标题 + 开篇导语 + 前三节节奏），挑一个用。想选源书拆解熔炼，去 ②。'
            : '这是 AI 自由发散路径，不用选源书：抓今日爆款或选几本对标书 → 一次出 3~30 个选题（书名 + 简介 + 前三章节奏），挑一个用。想选源书拆解熔炼，去 ②。')
          : (isShort
            ? '这是百书熔炼路径：选 2~5 本参考短篇 → 和 AI 讨论着搭出整篇：标题导语、人设冲突、节拍反转、付费卡点，自动填进后面几步。'
            : '这是百书熔炼路径：选 2~5 本参考书 → 和 AI 讨论着搭出整本书：世界观、人物、冲突、剧情骨架、爽点节奏，自动填进后面几步。')}
      </div>

      {workbenchMode === 'furnace' ? (
        <Suspense fallback={<div style={{ padding: 40, textAlign: 'center' }}><Spin /></div>}>
          <FusionWorkspace
            embedded
            onGoIdeation={() => setWorkbenchMode('ideation')}
            initialSessionId={savedFusionSessionId}
            classificationContext={{
              storyLength: project.blueprint.story_length,
              channel: project.blueprint.channel,
              category: project.blueprint.category,
              genre: project.blueprint.genre,
              coreGenres: project.blueprint.core_genres ?? [],
              keyTags: project.blueprint.key_tags ?? [],
            }}
            onSessionChange={(sid) => {
              void updateProject(project.project_id, {
                ai_content: {
                  ...(project.ai_content ?? {}),
                  fusion_session_id: sid || undefined,
                } as typeof project.ai_content,
              });
            }}
            onGenerated={async (bp) => {
              try {
                await injectBlueprintToProject(project, bp, updateProject);
                await updateProject(project.project_id, {
                  source_selection_status: 'confirmed',
                  source_processing_status: {
                    ...(project.source_processing_status ?? {}),
                    inspiration_ideation: 'completed',
                  },
                  current_step: 'workspace',
                  status: project.status === 'not_started' ? 'in_progress' : project.status,
                });
                message.success('融合方案已注入当前孵化项目，可在后续阶段继续打磨');
              } catch (e: unknown) {
                message.error(e instanceof Error ? e.message : '融合方案写回失败');
              }
            }}
          />
        </Suspense>
      ) : (
        <>
          <div>
          <InspirationTab
            project={project}
            projectId={projectId}
            onComplete={onComplete ? handleComplete : undefined}
            onGoFullPlan={() => setWorkbenchMode('furnace')}
          />
          </div>
        </>
      )}

      <Modal
        title={isShort ? '7 行起点卡 · 极速开篇' : '7 行起点卡 · 极速开书'}
        open={starterCardOpen}
        onCancel={() => setStarterCardOpen(false)}
        onOk={() => void handleSaveStarterCard()}
        okText="写入起点卡并进入下一步"
        cancelText="取消"
        confirmLoading={starterSaving}
        width={560}
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 12 }}>
          {isShort ? '不用先憋完整节拍表，填清下面 7 个最小锚点就能直接开写第一节（可只填你已想好的项）：' : '不用先憋几万字大纲，填清下面 7 个最小锚点就能直接开写第一章（可只填你已想好的项）：'}
        </div>
        <Space direction="vertical" style={{ width: '100%' }} size={8}>
          <Input placeholder={isShort ? '1. 暂定标题（16~25 字，可留空）' : '1. 暂定书名（可留空）'} value={starterCard.title} onChange={(e) => setStarterCard((s) => ({ ...s, title: e.target.value }))} />
          <Input placeholder="2. 主角身份与当前处境" value={starterCard.protagonist} onChange={(e) => setStarterCard((s) => ({ ...s, protagonist: e.target.value }))} />
          <Input placeholder="3. 主角最想要什么 / 核心驱动力" value={starterCard.desire} onChange={(e) => setStarterCard((s) => ({ ...s, desire: e.target.value }))} />
          <Input placeholder={isShort ? '4. 底牌 / 证据（账本、录音、秘密等反转抓手）' : '4. 底牌 / 金手指（含触发条件与限制代价）'} value={starterCard.goldenFinger} onChange={(e) => setStarterCard((s) => ({ ...s, goldenFinger: e.target.value }))} />
          <Input placeholder="5. 核心爽点与一句话卖点" value={starterCard.hook} onChange={(e) => setStarterCard((s) => ({ ...s, hook: e.target.value }))} />
          <Input.TextArea rows={2} placeholder={isShort ? '6. 第一节从哪一幕直接开写（导语承接现场）' : '6. 第一章从哪一幕直接开写'} value={starterCard.openingScene} onChange={(e) => setStarterCard((s) => ({ ...s, openingScene: e.target.value }))} />
          <Input placeholder="7. 绝不碰的雷点/毒点（如：不虐主、不圣母、不注水）" value={starterCard.avoidPitfalls} onChange={(e) => setStarterCard((s) => ({ ...s, avoidPitfalls: e.target.value }))} />
        </Space>
      </Modal>

      <Modal
        title="选择灵感关联到当前孵化项目"
        open={linkInspOpen}
        onCancel={() => setLinkInspOpen(false)}
        footer={[
          <Button key="cancel" onClick={() => setLinkInspOpen(false)}>取消</Button>,
          <Button
            key="submit"
            type="primary"
            disabled={linkInspChecked.size === 0}
            onClick={() => void handleConfirmLinkInspirations()}
          >
            关联选中灵感
          </Button>,
        ]}
        width={560}
        destroyOnClose
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 8 }}>
          从全局灵感暂存箱选择一条或多条灵感建立引用，关联后自动进入创作来源上下文。
        </div>
        {boxInspirations.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 24, color: 'var(--ds-text-tertiary)' }}>
            {boxLoading && <Spin spinning />}
            <div style={{ marginTop: 8, fontSize: 12 }}>
              {boxLoading ? '正在加载灵感箱…' : '暂无灵感卡片，请先去灵感箱收藏'}
            </div>
          </div>
        ) : (
          <div style={{ maxHeight: 320, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
            {boxInspirations.slice(0, 20).map((it: any) => (
              <label
                key={it.id}
                style={{
                  display: 'flex',
                  gap: 8,
                  padding: '8px 10px',
                  border: `1px solid ${linkInspChecked.has(it.id) ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                  borderRadius: 8,
                  background: linkInspChecked.has(it.id) ? 'var(--ds-surface-selected)' : 'var(--ds-surface)',
                  cursor: 'pointer',
                }}
              >
                <Checkbox
                  checked={linkInspChecked.has(it.id)}
                  onChange={(e) => {
                    const next = new Set(linkInspChecked);
                    if (e.target.checked) next.add(it.id);
                    else next.delete(it.id);
                    setLinkInspChecked(next);
                  }}
                />
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ display: 'block', fontSize: 13, fontWeight: 500, color: 'var(--ds-text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {it.title || '未命名灵感'}
                  </span>
                  <span style={{ display: 'block', fontSize: 11, color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {(it.user_note || '').slice(0, 60) || '—'}
                  </span>
                </span>
                <Tag style={{ fontSize: 10, margin: 0 }}>{it.source_type || '灵感'}</Tag>
              </label>
            ))}
          </div>
        )}
        <div style={{ marginTop: 8, fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
          已选 {linkInspChecked.size} 条
        </div>
      </Modal>
    </div>
  );
};

export default InspirationIdeationWorkbench;