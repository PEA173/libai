import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  Drawer,
  Tabs,
  Input,
  Button,
  Tag,
  Space,
  Typography,
  Popconfirm,
  Empty,
  Spin,
  Select,
  Tooltip,
  App as AntdApp,
} from 'antd';
import {
  ThunderboltOutlined,
  PlusOutlined,
  UserOutlined,
  EnvironmentOutlined,
  FileTextOutlined,
  SendOutlined,
  EditOutlined,
  DeleteOutlined,
} from '@ant-design/icons';
import { DS_Z } from '../../../design-system/tokens/layers';
import { Icon } from '../../../design-system/icons';
import { novelApi } from '@/api/novel';
import { characterGraph3DApi, storySandboxApi } from '@/api/creative';
import { useNovelStore } from '@/stores/useNovelStore';
import { zhErr } from '@/api/client';
import type { ThemeColors } from '../editorTypes';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

const TIMELINE_DRAWER_WIDTH_KEY = 'lizui_timeline_drawer_width_v1';
const DEFAULT_TIMELINE_WIDTH = 660;

export interface WorldTimelineDrawerProps {
  open: boolean;
  onClose: () => void;
  novelId: string;
  theme: ThemeColors;
  /** 当前编辑器所在章节号（1-based），用于自动绑定与一键 AI 提取 */
  currentChapterNo?: number;
  /** 当前编辑器章节实时正文（支持 HTML 或纯文本） */
  chapterContent?: string;
  onSendToChat?: (text: string) => void;
  onOpenFullMap?: () => void;
  /** 点击事件上的章节标签时直接跳转该章 */
  onJumpToChapter?: (chapterNo: number) => void;
}

interface TimelineItem {
  id: number;
  novelId: string;
  title: string;
  era: string;
  timeLabel: string;
  description: string;
  linkedEntities: string[];
  sortOrder: number;
  autoExtracted: boolean;
}

const ERA_PRESETS = ['主线', '回忆线', '暗线', '天元历', '星海纪元', '现代线'];

const CHAR_PREFIX = '角色:';
const LOC_PREFIX = '地点:';
const CHAP_PREFIX = '章节:';

function stripHtml(raw: string): string {
  if (!raw) return '';
  if (!/<[a-z][\s\S]*>/i.test(raw)) return raw;
  return raw
    .replace(/<\/p>|<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function parseLinkedEntities(
  rawList: string[],
  knownChars: Set<string>,
  knownLocs: Set<string>,
): { characters: string[]; locations: string[]; chapterNos: number[]; others: string[] } {
  const characters: string[] = [];
  const locations: string[] = [];
  const chapterNos: number[] = [];
  const others: string[] = [];

  for (const item of rawList || []) {
    const s = String(item || '').trim();
    if (!s) continue;
    if (s.startsWith(CHAR_PREFIX)) {
      const v = s.slice(CHAR_PREFIX.length).trim();
      if (v && !characters.includes(v)) characters.push(v);
    } else if (s.startsWith(LOC_PREFIX)) {
      const v = s.slice(LOC_PREFIX.length).trim();
      if (v && !locations.includes(v)) locations.push(v);
    } else if (s.startsWith(CHAP_PREFIX)) {
      const m = s.match(/(\d+)/);
      if (m) {
        const n = Number(m[1]);
        if (n > 0 && !chapterNos.includes(n)) chapterNos.push(n);
      }
    } else if (/^第\s*(\d+)\s*章/.test(s)) {
      const m = s.match(/^第\s*(\d+)\s*章/);
      if (m) {
        const n = Number(m[1]);
        if (n > 0 && !chapterNos.includes(n)) chapterNos.push(n);
      }
    } else if (knownChars.has(s)) {
      if (!characters.includes(s)) characters.push(s);
    } else if (knownLocs.has(s)) {
      if (!locations.includes(s)) locations.push(s);
    } else {
      if (!others.includes(s)) others.push(s);
    }
  }
  return { characters, locations, chapterNos, others };
}

function buildLinkedEntities(
  characters: string[],
  locations: string[],
  chapterNos: number[],
  others: string[] = [],
): string[] {
  const out: string[] = [];
  for (const c of characters) {
    const v = c.trim();
    if (v) out.push(`${CHAR_PREFIX}${v}`);
  }
  for (const loc of locations) {
    const v = loc.trim();
    if (v) out.push(`${LOC_PREFIX}${v}`);
  }
  for (const ch of chapterNos) {
    if (Number.isFinite(ch) && ch > 0) out.push(`${CHAP_PREFIX}第${ch}章`);
  }
  for (const o of others) {
    const v = o.trim();
    if (v) out.push(v);
  }
  return Array.from(new Set(out));
}

export const WorldTimelineDrawer: React.FC<WorldTimelineDrawerProps> = ({
  open,
  onClose,
  novelId,
  theme,
  currentChapterNo = 1,
  chapterContent = '',
  onSendToChat,
  onOpenFullMap,
  onJumpToChapter,
}) => {
  const { message } = AntdApp.useApp();
  const chapters = useNovelStore((s) => s.chapters);
  const novelChapters = useMemo(
    () => chapters.filter((c) => String(c.novelId) === String(novelId)),
    [chapters, novelId],
  );
  const currentChapObj = useMemo(
    () => novelChapters[Math.max(0, (currentChapterNo || 1) - 1)],
    [novelChapters, currentChapterNo],
  );

  // 可拖拽调宽（默认 660px，持久化）
  const [drawerWidth, setDrawerWidth] = useState<number>(() => {
    if (typeof window === 'undefined') return DEFAULT_TIMELINE_WIDTH;
    try {
      const n = Number(localStorage.getItem(TIMELINE_DRAWER_WIDTH_KEY));
      if (Number.isFinite(n) && n >= 500 && n <= 1500) return Math.round(n);
    } catch {
      // ignore storage error
    }
    return DEFAULT_TIMELINE_WIDTH;
  });
  const [resizing, setResizing] = useState(false);
  const dragRef = useRef({ startX: 0, startW: DEFAULT_TIMELINE_WIDTH });

  useEffect(() => {
    if (!resizing) return;
    const prevCursor = document.body.style.cursor;
    const prevSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    const onMove = (e: MouseEvent) => {
      const maxW = Math.max(540, Math.floor(window.innerWidth * 0.92));
      const next = Math.max(500, Math.min(maxW, Math.round(dragRef.current.startW + (dragRef.current.startX - e.clientX))));
      setDrawerWidth(next);
    };
    const onUp = () => setResizing(false);
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    return () => {
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevSelect;
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
  }, [resizing]);

  useEffect(() => {
    if (resizing) return;
    try {
      localStorage.setItem(TIMELINE_DRAWER_WIDTH_KEY, String(drawerWidth));
    } catch {
      // ignore storage error
    }
  }, [drawerWidth, resizing]);

  const isElectronShell =
    typeof document !== 'undefined' && document.documentElement.getAttribute('data-electron-shell') === 'true';

  const [activeTab, setActiveTab] = useState<'timeline' | 'map'>('timeline');
  const [eraFilter, setEraFilter] = useState<string>('ALL');
  const [formOpen, setFormOpen] = useState(false);

  // 时间线列表 & 表单状态
  const [events, setEvents] = useState<TimelineItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [eraDraft, setEraDraft] = useState('主线');
  const [timeLabelDraft, setTimeLabelDraft] = useState('');
  const [titleDraft, setTitleDraft] = useState('');
  const [descDraft, setDescDraft] = useState('');
  const [selectedChars, setSelectedChars] = useState<string[]>([]);
  const [selectedLocs, setSelectedLocs] = useState<string[]>([]);
  const [selectedChapters, setSelectedChapters] = useState<number[]>(() =>
    currentChapterNo ? [currentChapterNo] : [],
  );
  const [submitting, setSubmitting] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);

  // 本作真实角色与地理节点库（供自动绑定 + 下拉多选）
  const [knownCharNames, setKnownCharNames] = useState<string[]>([]);
  const [mapLoading, setMapLoading] = useState(false);
  const [mapNodes, setMapNodes] = useState<Array<{ id: number; name: string; entityType: string; description?: string }>>([]);
  const [spatialGaps, setSpatialGaps] = useState<Array<{ title?: string; message?: string; description?: string; severity?: string }>>([]);

  const knownLocNames = useMemo(
    () => Array.from(new Set(mapNodes.map((n) => (n.name || '').trim()).filter(Boolean))),
    [mapNodes],
  );
  const knownCharSet = useMemo(() => new Set(knownCharNames), [knownCharNames]);
  const knownLocSet = useMemo(() => new Set(knownLocNames), [knownLocNames]);

  const loadTimeline = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const list = await novelApi.listTimelineEvents(novelId);
      setEvents(Array.isArray(list) ? list : []);
    } catch (err) {
      console.error('[WorldTimelineDrawer] 加载时间线失败:', err);
      message.error(`加载时间线失败：${zhErr(err)}`);
    } finally {
      setLoading(false);
    }
  }, [novelId, message]);

  const loadMapOverview = useCallback(async () => {
    if (!novelId) return;
    setMapLoading(true);
    try {
      const overview = await novelApi.getWorldMapOverview(novelId);
      setMapNodes(Array.isArray(overview.nodes) ? overview.nodes : []);
      setSpatialGaps(Array.isArray(overview.spatialGaps) ? overview.spatialGaps : []);
    } catch (err) {
      console.error('[WorldTimelineDrawer] 加载地理概览失败:', err);
      setMapNodes([]);
      setSpatialGaps([]);
    } finally {
      setMapLoading(false);
    }
  }, [novelId]);

  const loadKnownCharacters = useCallback(async () => {
    if (!novelId) return;
    try {
      const res: any = await characterGraph3DApi.getGraph(novelId);
      const data = res?.data ?? res ?? {};
      const nodes: any[] = Array.isArray(data?.nodes)
        ? data.nodes
        : Array.isArray(data?.entities)
          ? data.entities
          : [];
      const names = Array.from(
        new Set(
          nodes
            .map((n) => String(n?.name || n?.label || '').trim())
            .filter(Boolean),
        ),
      );
      setKnownCharNames(names);
    } catch {
      setKnownCharNames([]);
    }
  }, [novelId]);

  useEffect(() => {
    if (!open || !novelId) return;
    void loadTimeline();
    void loadMapOverview();
    void loadKnownCharacters();
  }, [open, novelId, loadTimeline, loadMapOverview, loadKnownCharacters]);

  // 切章时自动把新建表单默认章节号更新为当前章
  useEffect(() => {
    if (editingId === null && currentChapterNo > 0) {
      setSelectedChapters([currentChapterNo]);
    }
  }, [currentChapterNo, editingId]);

  const allEras = useMemo(() => {
    const s = new Set<string>();
    for (const ev of events) s.add((ev.era || '').trim() || '主线');
    return Array.from(s);
  }, [events]);

  const groupedByEra = useMemo(() => {
    const map = new Map<string, TimelineItem[]>();
    for (const ev of events) {
      const key = (ev.era || '').trim() || '主线';
      if (eraFilter !== 'ALL' && key !== eraFilter) continue;
      const arr = map.get(key) || [];
      arr.push(ev);
      map.set(key, arr);
    }
    return Array.from(map.entries());
  }, [events, eraFilter]);

  /** 根据输入的标题+描述自动识别本作已有角色与地点，减少手动勾选 */
  const autoMatchFromText = useCallback(
    (text: string) => {
      if (!text.trim()) return { chars: [] as string[], locs: [] as string[] };
      const chars = knownCharNames.filter((name) => name.length >= 2 && text.includes(name));
      const locs = knownLocNames.filter((loc) => loc.length >= 2 && text.includes(loc));
      return { chars, locs };
    },
    [knownCharNames, knownLocNames],
  );

  const resetForm = () => {
    setEditingId(null);
    setTimeLabelDraft('');
    setTitleDraft('');
    setDescDraft('');
    setSelectedChars([]);
    setSelectedLocs([]);
    setSelectedChapters(currentChapterNo > 0 ? [currentChapterNo] : []);
  };

  /** 一键从当前章节 AI 自动提取时间线事件并直接入库（自动绑定角色/地点/章节号） */
  const handleAutoExtractCurrentChapter = async () => {
    const plain = stripHtml(chapterContent);
    if (plain.length < 30) {
      message.warning('当前章节正文少于 30 字，请先写一段正文再提取');
      return;
    }
    setExtracting(true);
    try {
      const res = await storySandboxApi.extractTimeline({
        novel_id: String(novelId),
        chapter_no: currentChapterNo || 1,
        chapter_title: currentChapObj?.title || '',
        chapter_content: plain,
        known_characters: knownCharNames,
        known_locations: knownLocNames,
      });
      const extracted = res.events || [];
      if (extracted.length === 0) {
        message.info('本章暂未识别出需要记录的新时间线事件');
        return;
      }
      let added = 0;
      const existingTitles = new Set(events.map((e) => e.title.trim()));
      for (const ev of extracted) {
        if (existingTitles.has(ev.title.trim())) continue;
        const chNo = Number(ev.chapterNo ?? ev.chapter_no ?? currentChapterNo ?? 1);
        const linked = buildLinkedEntities(
          ev.characters || [],
          ev.locations || [],
          chNo > 0 ? [chNo] : [],
        );
        await novelApi.createTimelineEvent(novelId, {
          title: ev.title,
          era: ev.era || '主线',
          timeLabel: ev.timeLabel || ev.time_label || `第${chNo}章`,
          description: ev.description || '',
          linkedEntities: linked,
        });
        added += 1;
      }
      await loadTimeline();
      if (added > 0) {
        message.success(`已从第 ${currentChapterNo} 章自动提取并入库 ${added} 条时间线事件`);
      } else {
        message.info('识别出的事件已存在于时间线中，未重复添加');
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || err?.message || '自动提取失败，请检查模型连接');
    } finally {
      setExtracting(false);
    }
  };

  const handleSubmit = async () => {
    const title = titleDraft.trim();
    if (!title) {
      message.warning('请填写事件标题');
      return;
    }
    // 保存前顺手自动补全文本中提及的本作角色与地点（零操作成本）
    const autoHit = autoMatchFromText(`${title} ${descDraft}`);
    const finalChars = Array.from(new Set([...selectedChars, ...autoHit.chars]));
    const finalLocs = Array.from(new Set([...selectedLocs, ...autoHit.locs]));
    const finalChaps = selectedChapters.length > 0
      ? selectedChapters
      : currentChapterNo > 0
        ? [currentChapterNo]
        : [];
    const linked = buildLinkedEntities(finalChars, finalLocs, finalChaps);

    setSubmitting(true);
    try {
      const payload = {
        title,
        era: eraDraft.trim() || '主线',
        timeLabel: timeLabelDraft.trim() || (finalChaps[0] ? `第${finalChaps[0]}章` : ''),
        description: descDraft.trim(),
        linkedEntities: linked,
      };
      if (editingId !== null) {
        await novelApi.updateTimelineEvent(novelId, editingId, payload);
        message.success('已更新时间线事件');
      } else {
        await novelApi.createTimelineEvent(novelId, payload);
        message.success('已新增时间线事件');
      }
      resetForm();
      setFormOpen(false);
      await loadTimeline();
    } catch (err) {
      console.error('[WorldTimelineDrawer] 保存时间线失败:', err);
      message.error(`保存失败：${zhErr(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      await novelApi.deleteTimelineEvent(novelId, id);
      message.success('已删除事件');
      if (editingId === id) resetForm();
      await loadTimeline();
    } catch (err) {
      console.error('[WorldTimelineDrawer] 删除时间线失败:', err);
      message.error(`删除失败：${zhErr(err)}`);
    }
  };

  const handleStartEdit = (ev: TimelineItem) => {
    const parsed = parseLinkedEntities(ev.linkedEntities || [], knownCharSet, knownLocSet);
    setEditingId(ev.id);
    setEraDraft(ev.era || '主线');
    setTimeLabelDraft(ev.timeLabel || '');
    setTitleDraft(ev.title || '');
    setDescDraft(ev.description || '');
    setSelectedChars(parsed.characters);
    setSelectedLocs(parsed.locations);
    setSelectedChapters(parsed.chapterNos);
    setFormOpen(true);
  };

  const chapterOptions = useMemo(() => {
    const opts = novelChapters.map((c, idx) => {
      const num = idx + 1;
      return { value: num, label: `第${num}章${c.title ? ` · ${c.title.slice(0, 14)}` : ''}` };
    });
    if (opts.length === 0 && currentChapterNo > 0) {
      opts.push({ value: currentChapterNo, label: `第${currentChapterNo}章` });
    }
    return opts;
  }, [novelChapters, currentChapterNo]);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      size="large"
      zIndex={DS_Z.drawer}
      styles={{
        wrapper: {
          width: drawerWidth,
          maxWidth: '92vw',
          ...(isElectronShell ? { top: 35, height: 'calc(100vh - 35px)' } : {}),
        },
        body: { position: 'relative', padding: '12px 18px', overflowY: 'auto' },
      }}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Icon name="clock" size={16} tone="accent" />
          <span style={{ fontWeight: 600, color: theme.textPrimary }}>故事时间线与地理格局</span>
        </div>
      }
      extra={
        <Space size={6}>
          <Tooltip title="自动读取当前章节正文，提取时间线事件并绑定本作角色、地点与章号">
            <Button
              type="primary"
              size="small"
              icon={<ThunderboltOutlined />}
              loading={extracting}
              onClick={handleAutoExtractCurrentChapter}
            >
              AI 提取本章
            </Button>
          </Tooltip>
          <Button
            size="small"
            icon={<PlusOutlined />}
            onClick={() => {
              if (formOpen && editingId !== null) resetForm();
              setFormOpen((v) => !v);
            }}
          >
            {formOpen ? '收起表单' : '手动记一条'}
          </Button>
        </Space>
      }
    >
      {/* 左边缘拖拽调宽手柄 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="拖拽调整时间线面板宽度"
        title="左右拖拽调整面板宽度（双击恢复默认）"
        onMouseDown={(e) => {
          e.preventDefault();
          dragRef.current = { startX: e.clientX, startW: drawerWidth };
          setResizing(true);
        }}
        onDoubleClick={() => setDrawerWidth(DEFAULT_TIMELINE_WIDTH)}
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          bottom: 0,
          width: 6,
          cursor: 'col-resize',
          zIndex: DS_Z.panel,
          background: resizing ? 'var(--ds-accent)' : 'transparent',
          transition: 'background 0.15s ease',
        }}
        onMouseEnter={(e) => {
          if (!resizing) e.currentTarget.style.background = 'var(--ds-accent-soft)';
        }}
        onMouseLeave={(e) => {
          if (!resizing) e.currentTarget.style.background = 'transparent';
        }}
      />

      <Tabs
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as 'timeline' | 'map')}
        items={[
          {
            key: 'timeline',
            label: `故事时间线 (${events.length})`,
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                {/* 可折叠新建/编辑表单（默认自动绑定当前章 + 角色/地点下拉多选 + 保存自动识别） */}
                {formOpen && (
                  <div
                    style={{
                      padding: 12,
                      borderRadius: 10,
                      border: '1px solid var(--ds-border)',
                      background: 'var(--ds-surface-elevated)',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                      <Text strong style={{ fontSize: 12.5 }}>
                        {editingId !== null ? '编辑时间线事件' : `新增事件（默认关联第 ${currentChapterNo} 章，保存自动识别文中角色/地点）`}
                      </Text>
                      {editingId !== null && (
                        <Button size="small" type="link" onClick={() => { resetForm(); setFormOpen(false); }}>
                          取消编辑
                        </Button>
                      )}
                    </div>

                    <div style={{ display: 'grid', gridTemplateColumns: '120px 1fr', gap: 8 }}>
                      <Select
                        size="small"
                        value={eraDraft}
                        onChange={setEraDraft}
                        options={Array.from(new Set([...ERA_PRESETS, ...allEras])).map((e) => ({ value: e, label: e }))}
                        showSearch
                        placeholder="轨道/纪元"
                      />
                      <Input
                        size="small"
                        value={timeLabelDraft}
                        onChange={(e) => setTimeLabelDraft(e.target.value)}
                        placeholder={`时间刻度（留空默认「第${currentChapterNo}章」，如：天元历三年冬）`}
                      />
                    </div>

                    <Input
                      size="small"
                      value={titleDraft}
                      onChange={(e) => setTitleDraft(e.target.value)}
                      placeholder="事件标题（如：陈然在鬼门关密室首次识破谎言）"
                    />

                    <TextArea
                      rows={2}
                      value={descDraft}
                      onChange={(e) => setDescDraft(e.target.value)}
                      placeholder="事件简述与后果（可选；提及的本作角色与地点在保存时会自动关联）"
                    />

                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <Select
                        mode="tags"
                        size="small"
                        value={selectedChars}
                        onChange={setSelectedChars}
                        placeholder="关联角色（下拉多选或输入）"
                        options={knownCharNames.map((n) => ({ value: n, label: n }))}
                        maxTagCount="responsive"
                      />
                      <Select
                        mode="tags"
                        size="small"
                        value={selectedLocs}
                        onChange={setSelectedLocs}
                        placeholder="关联地点（下拉多选或输入）"
                        options={knownLocNames.map((n) => ({ value: n, label: n }))}
                        maxTagCount="responsive"
                      />
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Select
                        mode="multiple"
                        size="small"
                        value={selectedChapters}
                        onChange={setSelectedChapters}
                        placeholder="关联章节号"
                        options={chapterOptions}
                        style={{ flex: 1 }}
                        maxTagCount="responsive"
                      />
                      <Button type="primary" size="small" loading={submitting} onClick={handleSubmit}>
                        {editingId !== null ? '保存修改' : '添加至时间线'}
                      </Button>
                    </div>
                  </div>
                )}

                {/* 纪元 / 轨道快速筛选胶囊 */}
                {allEras.length > 1 && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    {['ALL', ...allEras].map((era) => {
                      const active = eraFilter === era;
                      return (
                        <button
                          key={era}
                          type="button"
                          onClick={() => setEraFilter(era)}
                          style={{
                            border: `1px solid ${active ? 'var(--ds-accent)' : 'var(--ds-border)'}`,
                            background: active ? 'var(--ds-accent-soft)' : 'transparent',
                            color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                            borderRadius: 999,
                            padding: '1px 10px',
                            fontSize: 12,
                            fontWeight: active ? 600 : 400,
                            cursor: 'pointer',
                            lineHeight: '22px',
                          }}
                        >
                          {era === 'ALL' ? `全部轨道 (${events.length})` : era}
                        </button>
                      );
                    })}
                  </div>
                )}

                {/* 纪元分组垂直时间轴 */}
                {loading ? (
                  <div style={{ textAlign: 'center', padding: '40px 0' }}>
                    <Spin description="正在加载时间线…" />
                  </div>
                ) : groupedByEra.length === 0 ? (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description="暂无时间线事件——点击右上角「AI 提取本章」可一键自动生成并绑定角色/地点/章号"
                  />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                    {groupedByEra.map(([era, items]) => (
                      <div key={era} style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>{era}</Tag>
                          <Text type="secondary" style={{ fontSize: 11.5 }}>{items.length} 个事件</Text>
                        </div>

                        <div
                          style={{
                            borderLeft: '2px solid var(--ds-border)',
                            marginLeft: 8,
                            paddingLeft: 14,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 10,
                          }}
                        >
                          {items.map((ev) => {
                            const parsed = parseLinkedEntities(ev.linkedEntities || [], knownCharSet, knownLocSet);
                            return (
                              <div
                                key={ev.id}
                                style={{
                                  position: 'relative',
                                  padding: '10px 12px',
                                  borderRadius: 10,
                                  border: '1px solid var(--ds-border)',
                                  background: 'var(--ds-surface)',
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: 6,
                                }}
                              >
                                <span
                                  style={{
                                    position: 'absolute',
                                    left: -20,
                                    top: 15,
                                    width: 10,
                                    height: 10,
                                    borderRadius: '50%',
                                    background: 'var(--ds-accent)',
                                    border: '2px solid var(--ds-surface)',
                                  }}
                                />
                                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                                  <Space size={6} wrap>
                                    {ev.timeLabel && (
                                      <Tag style={{ margin: 0, fontSize: 11 }}>{ev.timeLabel}</Tag>
                                    )}
                                    <Text strong style={{ fontSize: 13.5 }}>{ev.title}</Text>
                                  </Space>
                                  <Space size={2}>
                                    {onSendToChat && (
                                      <Tooltip title="作为上下文发送给 AI 助手">
                                        <Button
                                          type="text"
                                          size="small"
                                          icon={<SendOutlined />}
                                          onClick={() =>
                                            onSendToChat(
                                              `【时间线参考】[${ev.era}${ev.timeLabel ? ` · ${ev.timeLabel}` : ''}] ${ev.title}：${ev.description || '（无详细描述）'}`,
                                            )
                                          }
                                        />
                                      </Tooltip>
                                    )}
                                    <Tooltip title="编辑">
                                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => handleStartEdit(ev)} />
                                    </Tooltip>
                                    <Popconfirm title="确定删除该时间线事件？" onConfirm={() => handleDelete(ev.id)}>
                                      <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                                    </Popconfirm>
                                  </Space>
                                </div>

                                {ev.description && (
                                  <Paragraph style={{ margin: 0, fontSize: 12.5, color: 'var(--ds-text-secondary)' }}>
                                    {ev.description}
                                  </Paragraph>
                                )}

                                {(parsed.characters.length > 0 || parsed.locations.length > 0 || parsed.chapterNos.length > 0 || parsed.others.length > 0) && (
                                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                                    {parsed.chapterNos.map((chNo) => (
                                      <Tag
                                        key={`ch-${chNo}`}
                                        color="orange"
                                        icon={<FileTextOutlined />}
                                        style={{ margin: 0, fontSize: 11, cursor: onJumpToChapter ? 'pointer' : 'default' }}
                                        onClick={() => onJumpToChapter?.(chNo)}
                                      >
                                        第{chNo}章
                                      </Tag>
                                    ))}
                                    {parsed.characters.map((c) => (
                                      <Tag key={`c-${c}`} color="geekblue" icon={<UserOutlined />} style={{ margin: 0, fontSize: 11 }}>
                                        {c}
                                      </Tag>
                                    ))}
                                    {parsed.locations.map((loc) => (
                                      <Tag key={`l-${loc}`} color="green" icon={<EnvironmentOutlined />} style={{ margin: 0, fontSize: 11 }}>
                                        {loc}
                                      </Tag>
                                    ))}
                                    {parsed.others.map((o) => (
                                      <Tag key={`o-${o}`} style={{ margin: 0, fontSize: 11 }}>
                                        {o}
                                      </Tag>
                                    ))}
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ),
          },
          {
            key: 'map',
            label: `地理格局 (${mapNodes.length})`,
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    本作已收录 {mapNodes.length} 个地理区域节点，新建/提取时间线事件时会自动关联
                  </Text>
                  {onOpenFullMap && (
                    <Button size="small" type="primary" onClick={onOpenFullMap}>
                      打开完整世界地图
                    </Button>
                  )}
                </div>
                {mapLoading ? (
                  <div style={{ textAlign: 'center', padding: '40px 0' }}><Spin /></div>
                ) : mapNodes.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无地理节点，可在大纲设定总览中补充世界地图" />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    {mapNodes.map((node) => (
                      <div
                        key={node.id}
                        style={{
                          padding: '10px 12px',
                          borderRadius: 8,
                          border: '1px solid var(--ds-border)',
                          background: 'var(--ds-surface)',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                          <Space size={6}>
                            <EnvironmentOutlined style={{ color: 'var(--ds-success)' }} />
                            <Text strong style={{ fontSize: 13 }}>{node.name}</Text>
                            <Tag style={{ margin: 0, fontSize: 11 }}>{node.entityType || '地点'}</Tag>
                          </Space>
                          {onSendToChat && (
                            <Button
                              size="small"
                              type="link"
                              onClick={() => onSendToChat(`【地点设定参考】${node.name}：${node.description || ''}`)}
                            >
                              发给 AI
                            </Button>
                          )}
                        </div>
                        {node.description && (
                          <Text type="secondary" style={{ fontSize: 12 }}>{node.description}</Text>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                {spatialGaps.length > 0 && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <Text strong style={{ fontSize: 12.5 }}>空间连贯性提醒 ({spatialGaps.length})</Text>
                    {spatialGaps.map((g, i) => (
                      <div
                        key={i}
                        style={{
                          padding: '8px 10px',
                          borderRadius: 6,
                          background: 'var(--ds-warning-soft)',
                          fontSize: 12,
                          color: 'var(--ds-text-primary)',
                        }}
                      >
                        {g.title || g.message || g.description}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ),
          },
        ]}
      />
    </Drawer>
  );
};

export default WorldTimelineDrawer;
