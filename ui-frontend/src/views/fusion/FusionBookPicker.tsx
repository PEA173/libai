import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Button, Empty, Input, Modal, Select, Space, Spin, Tag, Tooltip, Typography, message } from 'antd';
import { ArrowLeftOutlined, BookOutlined, CheckCircleFilled, PlusOutlined, SearchOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { getPlatforms, getRanking, type Book, type PlatformInfo } from '@/services/rankingApi';
import { searchFanqieBooks } from '@/api/fanqieSiteSearch';
import {
  FUSION_SEARCH_NO_RESULT,
  FUSION_SEARCH_RETRY,
  FUSION_SEARCH_SCOPE_HINT,
  FUSION_SEARCH_UNAVAILABLE,
} from '@/design-system/copy/plainCopy';
import { useNovelStore } from '@/stores/useNovelStore';
import { useFusionStore } from '@/stores/useFusionStore';
import { skillApi, type BackendSkill } from '@/api/skill';
import type { FusionAssetPayload } from '@/api/fusion';
import { splitBookText, type BookSegment } from './splitBookText';

const { Text, Title } = Typography;

type PickerBook = {
  id: string;
  title: string;
  author: string;
  category: string;
  description: string;
  cover?: string;
  source: 'ranking' | 'mine' | 'local';
  /** 全站搜索结果才有：章节数（番茄没给就是 null，界面不编） */
  chapterCount?: number | null;
  /** 全站搜索结果才有：完本 / 连载中；未知就是空串 */
  statusText?: string;
  text?: string;
  segments?: BookSegment[];
};

// 跨孵化项目/组件重挂载保留当前选书；只有用户点“清空已选”才重置。
let _pickerSelectionMemory: { selected: string[]; data: Record<string, PickerBook> } = {
  selected: [],
  data: {},
};

const DEFAULT_PLATFORMS: PlatformInfo[] = [
  { id: 'fanqie', name: '番茄小说', rankTypes: ['阅读榜', '新书榜'] },
  { id: 'qidian', name: '起点中文网', rankTypes: ['畅销榜', '月票榜', '推荐榜'] },
  { id: 'jjwxc', name: '晋江文学城', rankTypes: ['总分榜', '季榜', '新晋作者榜'] },
  { id: 'qimao', name: '七猫中文网', rankTypes: ['大热榜', '新书榜', '完结榜'] },
  { id: 'faloo', name: '飞卢小说', rankTypes: ['鲜花榜', '月票榜', '新书榜'] },
];

const RANK_TABS = [
  { key: 'male-read', label: '男频阅读榜', rankType: '阅读榜', gender: 'male' },
  { key: 'male-new', label: '男频新书榜', rankType: '新书榜', gender: 'male' },
  { key: 'female-read', label: '女频阅读榜', rankType: '阅读榜', gender: 'female' },
  { key: 'female-new', label: '女频新书榜', rankType: '新书榜', gender: 'female' },
] as const;

export interface FusionStartMeta {
  books: Array<{ id: string; title: string; author: string; category?: string }>;
  skillId?: string;
  skillTitle?: string;
  prompt: string;
}

export default function FusionBookPicker({
  open,
  defaultChannel,
  onClose,
  onCreated,
}: {
  open: boolean;
  defaultChannel?: '' | 'male' | 'female';
  onClose: () => void;
  /** 内嵌在孵化项目时只打开当前会话，不跳独立 /fusion 路由。 */
  onCreated?: (sessionId: string, meta?: FusionStartMeta) => void;
}) {
  const navigate = useNavigate();
  const createSession = useFusionStore((s) => s.createSession);
  const novels = useNovelStore((s) => s.novels);
  const loadNovels = useNovelStore((s) => s.loadNovels);
  const [step, setStep] = useState<0 | 1>(0);
  const [tab, setTab] = useState<'ranking' | 'mine'>('ranking');
  const [platforms, setPlatforms] = useState<PlatformInfo[]>(DEFAULT_PLATFORMS);
  const [platform, setPlatform] = useState<string>('fanqie');
  const [rankTab, setRankTab] = useState<(typeof RANK_TABS)[number]['key']>(
    defaultChannel === 'female' ? 'female-read' : 'male-read'
  );
  const [otherRankType, setOtherRankType] = useState<string>('');
  const [category, setCategory] = useState('');
  const [query, setQuery] = useState('');
  const [books, setBooks] = useState<PickerBook[]>([]);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<string[]>(_pickerSelectionMemory.selected);
  const [selectedData, setSelectedData] = useState<Record<string, PickerBook>>(_pickerSelectionMemory.data);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [localBooks, setLocalBooks] = useState<PickerBook[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // ===== T-421 全站搜索状态：关键词一有内容就切到「番茄全站搜索」，清空则回榜单浏览 =====
  const [searchItems, setSearchItems] = useState<PickerBook[]>([]);
  const [searchHasMore, setSearchHasMore] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState('');
  const searchPageRef = useRef(0);
  const searchAbortRef = useRef<AbortController | null>(null);
  const searchKeywordRef = useRef('');

  const activeRank = RANK_TABS.find((x) => x.key === rankTab) ?? RANK_TABS[0];
  const activePlatformInfo = useMemo(
    () => platforms.find((p) => p.id === platform) ?? platforms[0],
    [platforms, platform],
  );
  const activePlatformRankTypes = useMemo(
    () => (Array.isArray(activePlatformInfo?.rankTypes) && activePlatformInfo.rankTypes.length > 0 ? activePlatformInfo.rankTypes : ['热榜']),
    [activePlatformInfo],
  );
  const effectiveOtherRankType = activePlatformRankTypes.includes(otherRankType)
    ? otherRankType
    : activePlatformRankTypes[0];

  useEffect(() => {
    if (!open) return;
    let alive = true;
    void getPlatforms()
      .then((list) => {
        if (!alive || !Array.isArray(list) || list.length === 0) return;
        // 后端 PLATFORMS 含兼容别名（如 faloo/feilu、zhihu_yanyan/yanyue），按展示名去重避免重名按钮
        const seenNames = new Set<string>();
        const deduped = list.filter((p) => {
          const label = String(p?.name || p?.id || '').trim();
          if (!label || seenNames.has(label)) return false;
          seenNames.add(label);
          return true;
        });
        if (deduped.length > 0) setPlatforms(deduped);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [open]);

  const loadRanking = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res =
        platform === 'fanqie'
          ? await getRanking('fanqie', activeRank.rankType, undefined, activeRank.gender, undefined, 200, 0)
          : await getRanking(platform, effectiveOtherRankType, undefined, undefined, undefined, 200, 0);
      const list: PickerBook[] = (res?.books ?? []).map((b: Book) => ({
        id: b.bookId || b.id,
        title: b.name,
        author: b.author || '未知作者',
        category: b.category || '',
        description: b.description || '',
        cover: b.coverUrl,
        source: 'ranking',
      }));
      setBooks(list);
    } catch (e: any) {
      setError(e?.message || '榜单加载失败');
      setBooks([]);
    } finally {
      setLoading(false);
    }
  }, [platform, activeRank.gender, activeRank.rankType, effectiveOtherRankType]);

  useEffect(() => {
    _pickerSelectionMemory = { selected, data: selectedData };
  }, [selected, selectedData]);

  useEffect(() => {
    if (!open) return;
    if (defaultChannel === 'female' && rankTab.startsWith('male-')) {
      setRankTab('female-read');
      setCategory('');
    } else if (defaultChannel === 'male' && rankTab.startsWith('female-')) {
      setRankTab('male-read');
      setCategory('');
    }
  }, [open, defaultChannel]);

  useEffect(() => {
    if (!open) return;
    if (tab === 'ranking') void loadRanking();
    else if (novels.length === 0) void loadNovels();
  }, [open, tab, loadRanking, loadNovels, novels.length]);

  /** 关键词非空 = 全站搜索模式（榜单浏览只在关键词为空时出现） */
  const searching = tab === 'ranking' && query.trim().length > 0;

  const runSearch = useCallback(async (keyword: string, page: number, append: boolean) => {
    const kw = keyword.trim();
    if (!kw) return;
    searchAbortRef.current?.abort();
    const ac = new AbortController();
    searchAbortRef.current = ac;
    setSearchLoading(true);
    setSearchError('');
    try {
      const res = await searchFanqieBooks({ keyword: kw, page, signal: ac.signal });
      if (ac.signal.aborted) return;
      if (!res.ok) {
        // 抓不到 ≠ 没有这本书：按"搜索暂时不可用"上报，绝不写成"没有匹配"
        if (!append) setSearchItems([]);
        setSearchHasMore(false);
        setSearchError(FUSION_SEARCH_UNAVAILABLE);
        return;
      }
      const mapped: PickerBook[] = res.items.map((b) => ({
        id: b.bookId,
        title: b.title || '未命名书籍',
        author: b.author || '未知作者',
        category: b.category || '',
        description: b.description || '',
        cover: b.coverUrl,
        chapterCount: b.chapterCount,
        statusText: b.status,
        source: 'ranking' as const,
      }));
      setSearchItems((prev) => {
        if (!append) return mapped;
        const seen = new Set(prev.map((x) => x.id));
        return [...prev, ...mapped.filter((x) => !seen.has(x.id))];
      });
      searchPageRef.current = res.page;
      setSearchHasMore(res.hasMore);
    } catch (e: any) {
      if (ac.signal.aborted || e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError') return;
      if (!append) setSearchItems([]);
      setSearchHasMore(false);
      setSearchError(FUSION_SEARCH_UNAVAILABLE);
    } finally {
      if (!ac.signal.aborted) setSearchLoading(false);
    }
  }, []);

  const loadMoreResults = useCallback(() => {
    if (searchLoading || !searchHasMore) return;
    const kw = searchKeywordRef.current;
    if (!kw) return;
    void runSearch(kw, searchPageRef.current + 1, true);
  }, [runSearch, searchHasMore, searchLoading]);

  const retrySearch = useCallback(() => {
    const kw = searchKeywordRef.current;
    if (!kw) return;
    void runSearch(kw, 0, false);
  }, [runSearch]);

  // 关键词变化 → 防抖后搜第一页；清空 → 回到榜单浏览（清掉搜索态）
  useEffect(() => {
    if (!open || tab !== 'ranking') return;
    const kw = query.trim();
    searchKeywordRef.current = kw;
    if (!kw) {
      searchAbortRef.current?.abort();
      searchPageRef.current = 0;
      setSearchItems([]);
      setSearchHasMore(false);
      setSearchError('');
      setSearchLoading(false);
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(kw, 0, false);
    }, 350);
    return () => clearTimeout(timer);
  }, [open, tab, query, runSearch]);

  const mineBooks = useMemo<PickerBook[]>(() => [...localBooks, ...novels.map((n: any) => ({
    id: String(n.id),
    title: n.title || '未命名作品',
    author: n.author || '我的作品',
    category: n.genre || n.category || '',
    description: n.description || n.summary || '',
    cover: n.coverUrl || n.cover_url || '',
    source: 'mine' as const,
  }))], [localBooks, novels]);

  const sourceBooks = tab === 'ranking' ? books : mineBooks;
  const categories = useMemo(() => {
    const set = new Set<string>();
    sourceBooks.forEach((b) => b.category && set.add(b.category));
    return Array.from(set).slice(0, 14);
  }, [sourceBooks]);
  // 搜索模式直接用全站搜索的结果（番茄已经匹配过，别再拿本地榜单过滤一遍）
  const visible = useMemo(() => {
    if (searching) return searchItems;
    return sourceBooks.filter((b) => {
      if (category && b.category !== category) return false;
      const q = query.trim().toLowerCase();
      return !q || [b.title, b.author, b.category, b.description].some((x) => String(x).toLowerCase().includes(q));
    });
  }, [searching, searchItems, sourceBooks, category, query]);

  const importLocalTxt = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    setError('');
    const added: PickerBook[] = [];
    for (const file of Array.from(files).slice(0, 8)) {
      if (!/\.txt$/i.test(file.name)) continue;
      try {
        const raw = await file.text();
        const text = raw.replace(/^\uFEFF/, '');
        if (!text.trim()) continue;
        const segments = splitBookText(text);
        const title = file.name.replace(/\.txt$/i, '').trim() || '本地书籍';
        added.push({
          id: `local:${title}:${file.size}`,
          title,
          author: '本地导入',
          category: '本地书籍',
          description: text.replace(/\s+/g, ' ').slice(0, 220),
          source: 'local',
          text,
          segments,
        });
      } catch (e: any) {
        setError(`读取 ${file.name} 失败：${e?.message || '未知错误'}`);
      }
    }
    if (added.length) {
      setLocalBooks((prev) => {
        const seen = new Set(prev.map((x) => x.id));
        return [...added.filter((x) => !seen.has(x.id)), ...prev];
      });
      setTab('mine');
      message.success(`已导入 ${added.length} 本本地书籍（已按章节分段）`);
    }
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const toggle = (book: PickerBook) => {
    if (selected.includes(book.id)) {
      setSelected((prev) => prev.filter((x) => x !== book.id));
      setSelectedData((prev) => {
        const next = { ...prev };
        delete next[book.id];
        return next;
      });
      return;
    }
    if (selected.length >= 5) return;
    setSelected((prev) => [...prev, book.id]);
    setSelectedData((prev) => ({ ...prev, [book.id]: book }));
  };

  // 保存书籍对象，而不是只保存 id：切榜单后原列表不在了，已选书也不能丢。
  const selectedBooks = useMemo(
    () => selected.map((id) => selectedData[id]).filter(Boolean),
    [selected, selectedData]
  );

  const [skills, setSkills] = useState<BackendSkill[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [selectedSkillId, setSelectedSkillId] = useState<string | undefined>(undefined);
  const [customPrompt, setCustomPrompt] = useState('');

  useEffect(() => {
    if (!open || step !== 1 || skills.length > 0) return;
    let cancelled = false;
    setSkillsLoading(true);
    void skillApi
      .list()
      .then((res) => {
        if (cancelled) return;
        const isInternalSystemSkill = (s: BackendSkill) =>
          s.origin !== 'mine' &&
          s.type !== 'curator' &&
          /cover|封面|知识库|关系网络|关系数据|归纳|抽取|评审|终审|校验|检测|audit|detection|contradiction|cognition|系统提示词|agent_system|helper_system|tool_planner|identity|watermark/i.test(
            `${s.id} ${s.name} ${s.display_name || ''} ${s.description || ''}`,
          );
        const isCreationSkill = (s: BackendSkill) =>
          s.origin === 'mine' ||
          s.type === 'curator' ||
          /fusion|熔|构思|孵化|大纲|设定|世界观|题材|卖点|文风|拆书|仿写|创作|开篇|人物|人设|爽点|金手指|情节|剧情|outline|world|style|writing|character|decon|story/i.test(
            `${s.id} ${s.name} ${s.display_name || ''} ${s.description || ''} ${(s.keywords || []).join(' ')}`,
          );
        const list = (res?.data?.skills ?? []).filter(
          (s) => !s.archived && s.active && !isInternalSystemSkill(s) && isCreationSkill(s),
        );
        setSkills(list);
        const preferred = list.find((s) => /fusion|熔|构思|孵化|大纲|拆书/i.test(`${s.id} ${s.name} ${s.display_name || ''} ${s.description || ''}`));
        if (preferred) setSelectedSkillId((cur) => cur ?? preferred.id);
      })
      .catch((err) => {
        console.warn('[FusionBookPicker] load skills failed:', err);
      })
      .finally(() => {
        if (!cancelled) setSkillsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, step, skills.length]);

  const create = async () => {
    if (selectedBooks.length < 2) return;
    setCreating(true);
    setError('');
    try {
      const assets: FusionAssetPayload[] = selectedBooks.flatMap((b) => {
        if (b.segments?.length) {
          return b.segments.map((seg, idx) => ({
            source_type: 'book' as const,
            source_work_id: b.id,
            source_work_title: b.title,
            asset_type: 'overall_work' as const,
            title: `《${b.title}》· ${seg.title || `第 ${idx + 1} 段`}`,
            content: seg.text,
            source_excerpt: seg.text.slice(0, 120),
            selected: true,
          }));
        }
        return [{
          source_type: b.source === 'ranking' ? 'ranking' as const : 'book' as const,
          source_work_id: b.id,
          source_work_title: b.title,
          asset_type: 'overall_work' as const,
          title: `《${b.title}》整本样本`,
          content: b.text || [b.description, b.category ? `分类：${b.category}` : '', `作者：${b.author}`].filter(Boolean).join('\n\n'),
          source_excerpt: b.description.slice(0, 200),
          selected: true,
        }];
      });
      const session = await createSession(`百书熔炼 · ${selectedBooks.slice(0, 2).map((b) => b.title).join(' + ')}`, assets);
      if (!session) throw new Error('开始熔炼失败');
      const pickedSkill = skills.find((s) => s.id === selectedSkillId);
      const meta: FusionStartMeta = {
        books: selectedBooks.map((b) => ({
          id: b.id,
          title: b.title,
          author: b.author,
          category: b.category,
        })),
        skillId: pickedSkill?.id,
        skillTitle: pickedSkill ? (pickedSkill.display_name || pickedSkill.name) : undefined,
        prompt: customPrompt.trim(),
      };
      onClose();
      if (onCreated) {
        onCreated(session.id, meta);
      } else {
        navigate(`/fusion/${session.id}`);
        let skillContent = '';
        if (meta.skillId) {
          try {
            const detailRes = await skillApi.builtinDetail(meta.skillId);
            skillContent = detailRes?.data?.content || '';
          } catch (err) {
            console.warn('[FusionBookPicker] load skill detail failed:', err);
          }
        }
        window.dispatchEvent(
          new CustomEvent('global-ai:start-fusion-smelt', {
            detail: {
              sessionId: session.id,
              mode: 'smelt',
              books: meta.books,
              skillId: meta.skillId,
              skillTitle: meta.skillTitle,
              skillContent,
              prompt: meta.prompt,
            },
          }),
        );
      }
    } catch (e: any) {
      setError(e?.message || '开始熔炼失败');
    } finally {
      setCreating(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width="min(980px, 92vw)"
      destroyOnClose
      style={{ maxWidth: '94vw', paddingBottom: 0 }}
      styles={{
        body: {
          padding: 0,
          maxHeight: 'calc(100vh - 150px)',
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
        },
      }}
      title={null}
    >
      <div style={{ padding: '16px 20px 12px', borderBottom: '1px solid var(--ds-border)' }}>
        <Space align="center" style={{ width: '100%' }}>
          <Button type="text" icon={<ArrowLeftOutlined />} onClick={step === 1 ? () => setStep(0) : onClose} />
          <Title level={4} style={{ margin: 0 }}>选择融合源作品</Title>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {searching ? FUSION_SEARCH_SCOPE_HINT : '榜单作品信息由智能体实时采集自网络公开信息'}
          </Text>
          <div style={{ flex: 1 }} />
          <Text type="secondary" style={{ fontSize: 12 }}>第 {step + 1}/2 步</Text>
        </Space>
      </div>

      {error && <Alert type="error" showIcon message={error} style={{ margin: '10px 20px 0' }} />}

      {step === 0 ? (
        <div style={{ display: 'flex', flex: 1, minHeight: 0, height: 'min(540px, calc(100vh - 300px))' }}>
          <div style={{ width: 170, flexShrink: 0, borderRight: '1px solid var(--ds-border)', padding: '12px 10px', overflowY: 'auto' }}>
            {[
              { key: 'ranking' as const, label: '榜单选书' },
              { key: 'mine' as const, label: `我的书籍 ${(novels.length + localBooks.length) || ''}` },
            ].map((x) => (
              <Button
                key={x.key}
                block
                type={tab === x.key ? 'primary' : 'text'}
                onClick={() => { setTab(x.key); setSelected([]); }}
                style={{ justifyContent: 'flex-start', marginBottom: 6 }}
              >
                {x.label}
              </Button>
            ))}
            <Button type="dashed" block icon={<PlusOutlined />} style={{ marginTop: 14 }} onClick={() => fileInputRef.current?.click()}>
              导入本地书籍
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".txt,text/plain"
              multiple
              style={{ display: 'none' }}
              onChange={(e) => void importLocalTxt(e.target.files)}
            />
            <Text type="secondary" style={{ display: 'block', fontSize: 11, marginTop: 8 }}>
              支持 .txt，可多选；导入后归入「我的书籍」，参与融合。
            </Text>
          </div>

          <div style={{ flex: 1, minWidth: 0, padding: '10px 14px', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
            {/* 榜单/分类是"逛"用的控件，全站搜索时不适用（搜的是番茄全站，不按榜单分类收窄） */}
            {tab === 'ranking' && !searching && (
              <>
                <Space wrap style={{ marginBottom: 8 }}>
                  {platforms.map((p) => (
                    <Button
                      key={p.id}
                      size="small"
                      type={platform === p.id ? 'primary' : 'default'}
                      onClick={() => {
                        setPlatform(p.id);
                        setCategory('');
                        if (p.id !== 'fanqie' && Array.isArray(p.rankTypes) && p.rankTypes.length > 0) {
                          setOtherRankType(p.rankTypes[0]);
                        }
                      }}
                    >
                      {p.name}
                    </Button>
                  ))}
                </Space>
                <Space wrap style={{ marginBottom: 8 }}>
                  {platform === 'fanqie'
                    ? RANK_TABS.map((x) => (
                        <Button
                          key={x.key}
                          size="small"
                          type={rankTab === x.key ? 'primary' : 'default'}
                          onClick={() => {
                            setRankTab(x.key);
                            setCategory('');
                          }}
                        >
                          {x.label}
                        </Button>
                      ))
                    : activePlatformRankTypes.map((rt) => (
                        <Button
                          key={rt}
                          size="small"
                          type={effectiveOtherRankType === rt ? 'primary' : 'default'}
                          onClick={() => {
                            setOtherRankType(rt);
                            setCategory('');
                          }}
                        >
                          {rt}
                        </Button>
                      ))}
                </Space>
                <Space wrap style={{ marginBottom: 10 }}>
                  <Button size="small" type={!category ? 'primary' : 'default'} onClick={() => setCategory('')}>全部分类</Button>
                  {categories.map((c) => (
                    <Button key={c} size="small" type={category === c ? 'primary' : 'default'} onClick={() => setCategory(c)}>{c}</Button>
                  ))}
                </Space>
              </>
            )}
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="书名 / 作者 / 标签 / 简介"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ marginBottom: 12 }}
            />

            {/* 详情页翻页失败时留下的提示：有结果就只提示，不清空已经搜到的东西 */}
            {searching && searchError && searchItems.length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 10 }}
                message={searchError}
                action={<Button size="small" onClick={retrySearch}>{FUSION_SEARCH_RETRY}</Button>}
              />
            )}

            {loading || (searching && searchLoading && searchItems.length === 0) ? (
              <div style={{ padding: 60, textAlign: 'center' }}><Spin /></div>
            ) : searching && searchError && searchItems.length === 0 ? (
              // 搜索失败：中性提示 + 重试，绝不写"没有匹配"（那是把故障说成没结果）
              <div style={{ padding: '40px 12px', textAlign: 'center' }}>
                <Empty description={searchError} />
                <Button size="small" onClick={retrySearch}>{FUSION_SEARCH_RETRY}</Button>
              </div>
            ) : visible.length === 0 ? (
              <Empty
                description={
                  searching
                    ? FUSION_SEARCH_NO_RESULT
                    : tab === 'mine'
                      ? '还没有我的作品'
                      : '没有匹配的榜单书籍'
                }
              />
            ) : (
              <div
                data-testid="fusion-book-grid"
                onScroll={(e) => {
                  if (!searching) return;
                  const el = e.currentTarget;
                  // 滚到底部自动续下一页（不加新控件，弹窗布局不变）
                  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 80) loadMoreResults();
                }}
                style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10, flex: 1, minHeight: 0, overflowY: 'auto', paddingRight: 4 }}
              >
                {visible.slice(0, searching ? visible.length : 80).map((b) => {
                  const checked = selected.includes(b.id);
                  const num = selected.indexOf(b.id) + 1;
                  return (
                    <button
                      key={b.id}
                      type="button"
                      onClick={() => toggle(b)}
                      style={{
                        display: 'flex', gap: 10, textAlign: 'left', cursor: 'pointer',
                        padding: 10, borderRadius: 10, background: 'var(--ds-bg-container)', color: 'var(--ds-text-primary)',
                        border: checked ? '2px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                        position: 'relative',
                      }}
                    >
                      <div style={{ width: 58, height: 78, borderRadius: 6, overflow: 'hidden', flexShrink: 0, background: 'var(--ds-bg-subtle)' }}>
                        {b.cover ? <img src={b.cover} alt="" style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : null}
                      </div>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                          <Text strong ellipsis style={{ maxWidth: 210, color: 'var(--ds-text-primary)' }}>{b.title}</Text>
                          {checked && <CheckCircleFilled style={{ color: 'var(--ds-primary)' }} />}
                        </div>
                        <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>
                          {b.author} · {b.category || '未分类'}
                          {b.chapterCount ? ` · ${b.chapterCount} 章` : ''}
                          {b.statusText ? ` · ${b.statusText}` : ''}
                          {b.source === 'local' ? ` · 本地${b.segments?.length ? ` · ${b.segments.length} 段` : ''}` : ''}
                        </Text>
                        <div style={{ fontSize: 11.5, color: 'var(--ds-text-secondary)', marginTop: 4, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
                          {b.description || '暂无简介'}
                        </div>
                      </div>
                      {checked && <span style={{ position: 'absolute', right: 8, bottom: 8, width: 20, height: 20, borderRadius: 10, background: 'var(--ds-primary)', color: 'var(--ds-text-inverse)', fontSize: 11, display: 'grid', placeItems: 'center' }}>{num}</span>}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      ) : (
        <div style={{ padding: '16px 24px 8px', flex: 1, minHeight: 0, overflowY: 'auto' }}>
          <Text type="secondary">已选 {selectedBooks.length} 本源作品，可挂载梨白 Skill 并补充要求；点击「开始熔炼」将直接调用右侧统一 AI 助手执行。</Text>
          <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {selectedBooks.map((b, i) => (
              <div key={b.id} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', border: '1px solid var(--ds-border)', borderRadius: 8 }}>
                <Tag color="blue" style={{ margin: 0 }}>{i + 1}</Tag>
                <Text strong>{b.title}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>{b.author} · {b.category || '未分类'}</Text>
                <div style={{ flex: 1 }} />
                <Button size="small" type="text" danger onClick={() => { setSelected((prev) => prev.filter((x) => x !== b.id)); setSelectedData((prev) => { const next = { ...prev }; delete next[b.id]; return next; }); }}>移除</Button>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 14 }}>
            <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
              挂载创作 Skill（可选{skills.length > 0 ? ` · 已筛选 ${skills.length} 个创作技能` : ''}）
            </Text>
            <Select
              allowClear
              showSearch
              loading={skillsLoading}
              value={selectedSkillId}
              onChange={(v) => setSelectedSkillId(v)}
              placeholder="选择要挂载的梨白 Skill（不选则按默认熔炉规范执行）"
              filterOption={(input, option) => {
                const q = input.trim().toLowerCase();
                if (!q) return true;
                const s = skills.find((it) => it.id === option?.value);
                const hay = `${option?.label || ''} ${s?.description || ''} ${(s?.keywords || []).join(' ')}`.toLowerCase();
                return hay.includes(q);
              }}
              style={{ width: '100%' }}
              options={skills.map((s) => ({
                value: s.id,
                label: s.display_name || s.name,
              }))}
            />
          </div>
          <div style={{ marginTop: 12 }}>
            <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>补充要求（可选）</Text>
            <Input.TextArea
              rows={2}
              value={customPrompt}
              onChange={(e) => setCustomPrompt(e.target.value)}
              placeholder="例如：主角冷静果断、开篇三章节奏更快、融合第一本的设定氛围与第二本的爽点推进..."
            />
          </div>
          <Alert style={{ marginTop: 12 }} type="info" showIcon description="点击「开始熔炼」后，将自动创建融合会话并由右侧统一 AI 助手接管执行（支持主动向您提问、随时打断或消息排队）。" />
        </div>
      )}

      <div style={{ borderTop: '1px solid var(--ds-border)', padding: '10px 20px', display: 'flex', alignItems: 'center', gap: 12, minHeight: 64 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {step === 0 ? `点选 2–5 本作为融合源（已选 ${selected.length} 本）` : `已选 ${selectedBooks.length} 本`}
          </Text>
          {selected.length > 0 && (
            <Button
              type="link"
              size="small"
              style={{ padding: 0, fontSize: 12 }}
              onClick={() => { setSelected([]); setSelectedData({}); _pickerSelectionMemory = { selected: [], data: {} }; }}
            >
              清空已选
            </Button>
          )}
        </div>

        {/* 已选书籍封面缩略图 */}
        {selectedBooks.length > 0 && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, overflowX: 'auto', padding: '2px 4px' }}>
            {selectedBooks.map((b, idx) => (
              <Tooltip
                key={b.id}
                title={
                  <div>
                    <div style={{ fontWeight: 600 }}>{b.title}</div>
                    <div style={{ fontSize: 11, opacity: 0.85 }}>{b.author} · {b.category || '未分类'}</div>
                    <div style={{ fontSize: 11, color: 'var(--ds-status-error-fg)', marginTop: 2 }}>点击移除</div>
                  </div>
                }
              >
                <div
                  onClick={() => toggle(b)}
                  role="button"
                  tabIndex={0}
                  style={{
                    position: 'relative',
                    width: 32,
                    height: 44,
                    borderRadius: 4,
                    overflow: 'hidden',
                    cursor: 'pointer',
                    border: '1px solid var(--ds-border-default)',
                    boxShadow: 'var(--ds-shadow-sm)',
                    flexShrink: 0,
                    background: 'var(--ds-bg-canvas-secondary)',
                    transition: 'transform 0.15s ease',
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.transform = 'translateY(-2px)';
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.transform = 'translateY(0)';
                  }}
                >
                  <div
                    style={{
                      position: 'absolute',
                      inset: 0,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      padding: 2,
                      color: 'var(--ds-text-secondary)',
                      fontSize: 10,
                      textAlign: 'center',
                      lineHeight: 1.1,
                      background: 'var(--ds-bg-canvas-secondary)',
                    }}
                  >
                    <BookOutlined style={{ fontSize: 13, marginBottom: 2 }} />
                    <span
                      style={{
                        transform: 'scale(0.8)',
                        transformOrigin: 'center',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        maxWidth: '100%',
                        display: 'block',
                      }}
                    >
                      {b.title.slice(0, 3)}
                    </span>
                  </div>
                  {b.cover ? (
                    <img
                      src={b.cover}
                      alt={b.title}
                      style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover' }}
                      onError={(e) => {
                        e.currentTarget.style.display = 'none';
                      }}
                    />
                  ) : null}

                  {/* 序号角标 (左上角) */}
                  <span
                    style={{
                      position: 'absolute',
                      top: 0,
                      left: 0,
                      width: 14,
                      height: 14,
                      borderBottomRightRadius: 4,
                      background: 'var(--ds-interactive-bg)',
                      color: 'var(--ds-text-on-brand)',
                      fontSize: 10,
                      fontWeight: 600,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      lineHeight: 1,
                    }}
                  >
                    {idx + 1}
                  </span>

                  {/* 移除角标 (右上角) */}
                  <span
                    title="移除"
                    style={{
                      position: 'absolute',
                      top: 0,
                      right: 0,
                      width: 14,
                      height: 14,
                      borderBottomLeftRadius: 4,
                      background: 'var(--ds-bg-scrim)',
                      color: 'var(--ds-text-on-brand)',
                      fontSize: 9,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      lineHeight: 1,
                    }}
                  >
                    ×
                  </span>
                </div>
              </Tooltip>
            ))}
          </div>
        )}
        <div style={{ flex: 1 }} />
        {step === 0 ? (
          <Button type="primary" size="large" disabled={selected.length < 2 || selected.length > 5} onClick={() => setStep(1)}>
            下一步：确认融合源
          </Button>
        ) : (
          <Button type="primary" size="large" loading={creating} onClick={() => void create()}>
            开始熔炼
          </Button>
        )}
      </div>
    </Modal>
  );
}
