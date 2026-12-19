/* ========================================
 * CommandPalette — 顶栏原位搜索下拉面板与全站检索核心（Ctrl+Shift+P）
 *
 * - 顶栏 <CommandCenter /> 自身就是输入与锚点，点击或按 Ctrl+Shift+P 原位聚焦输入，
 *   正下方紧贴展开 <CommandPaletteDropdown />（无全屏灰黑遮罩、不出现第二个输入框）。
 * - 覆盖 6 大搜索范围：页面与功能 / 我的作品 / 孵化项目 / 章节全文 / 角色·伏笔·世界观设定 / 快捷指令。
 * - 支持分类筛选（Tab 键切换）、前缀快滤（> 指令 / # 章节 / @ 设定）、最近访问历史。
 * ======================================== */
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { Input } from 'antd';
import { ACTIVITY_ITEMS } from '@/workspace/activityRegistry';
import { NAV_GROUPS, navigationItems } from '@/navigation/navigationRegistry';
import { HighlightMatch } from '@/design-system/primitives/HighlightMatch';
import { rankPaletteEntries, type MatchField, type RankedMatch } from '@/utils/commandRanking';
import { DS_Z } from '@/design-system/tokens/layers';
import { useNovelStore } from '@/stores/useNovelStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import { projectDisplayName } from '@/components/incubation/projectDelete';
import { Icon } from '@/design-system/icons';
import client, { unwrapData } from '@/api/client';
import { openMicroPluginCommand } from '@/components/plugins/MicroPluginCommandHost';

/** 打开顶栏搜索下拉的窗口事件名：快捷键与外部调用都发它 */
export const OPEN_COMMAND_PALETTE_EVENT = 'ds:open-command-palette';
/** C-23：AI 面板打开时先收起命令面板，两浮层互斥不叠压 */
export const CLOSE_COMMAND_PALETTE_EVENT = 'ds:close-command-palette';

export function openCommandPalette(): void {
  window.dispatchEvent(new CustomEvent(OPEN_COMMAND_PALETTE_EVENT));
}

export function closeCommandPalette(): void {
  window.dispatchEvent(new CustomEvent(CLOSE_COMMAND_PALETTE_EVENT));
}

export type PaletteScope = 'all' | 'pages' | 'novels' | 'chapters' | 'entities' | 'commands';

export const PALETTE_SCOPES: ReadonlyArray<{ key: PaletteScope; label: string; prefix?: string }> = [
  { key: 'all', label: '全部' },
  { key: 'pages', label: '页面' },
  { key: 'novels', label: '作品' },
  { key: 'chapters', label: '章节', prefix: '#' },
  { key: 'entities', label: '设定', prefix: '@' },
  { key: 'commands', label: '指令', prefix: '>' },
];

export interface PaletteEntry {
  key: string;
  title: string;
  path: string;
  /** 次级说明：分组名 + 入口说明，用来分辨同名页面 */
  hint: string;
  /** 条目类别（展示角标用） */
  badge?: string;
  /** 快捷指令动作（存在时优先执行动作而非跳转） */
  action?: () => void;
}

export interface DisplayRow {
  item: PaletteEntry;
  field?: MatchField;
  ranges?: RankedMatch<PaletteEntry>['ranges'];
}

const RECENT_STORAGE_KEY = 'lzh_command_palette_recent_v1';
const MAX_RECENT = 5;

export interface RecentItem {
  key: string;
  title: string;
  path: string;
  hint: string;
  badge?: string;
}

function readRecent(): RecentItem[] {
  try {
    const raw = localStorage.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((x) => x && typeof x.path === 'string' && typeof x.title === 'string').slice(0, MAX_RECENT);
  } catch {
    return [];
  }
}

function pushRecent(item: RecentItem): RecentItem[] {
  const prev = readRecent().filter((x) => x.path !== item.path);
  const next = [item, ...prev].slice(0, MAX_RECENT);
  try {
    localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // 忽略隐私模式存储限制
  }
  return next;
}

const GROUP_LABEL = new Map(NAV_GROUPS.map((g) => [g.key, g.label]));

function buildEntries(): PaletteEntry[] {
  const seen = new Set<string>();
  const out: PaletteEntry[] = [];
  const push = (entry: PaletteEntry) => {
    if (seen.has(entry.path)) return;
    seen.add(entry.path);
    out.push(entry);
  };
  for (const item of ACTIVITY_ITEMS) {
    if (!item.defaultPath) continue;
    push({
      key: `activity:${item.id}`,
      title: item.title,
      path: item.defaultPath,
      hint: '导航',
    });
  }
  for (const item of navigationItems) {
    if (!item.path) continue;
    push({
      key: `nav:${item.id}`,
      title: item.title,
      path: item.path,
      hint: [GROUP_LABEL.get(item.group) ?? '', item.description ?? ''].filter(Boolean).join(' · '),
    });
  }
  return out;
}

/** 导出给测试：渲染顺序必须等于 rankPaletteEntries(COMMAND_PALETTE_ENTRIES, q) 的顺序（T-474） */
export const COMMAND_PALETTE_ENTRIES = buildEntries();

interface GlobalSearchPayload {
  novels?: Array<{ id: string; title: string; genre?: string; description?: string }>;
  chapters?: Array<{
    id: string;
    novelId?: string;
    novel_id?: string;
    novelTitle?: string;
    novel_title?: string;
    title: string;
    chapterNumber?: number;
    chapter_number?: number;
    snippet?: string;
  }>;
  characters?: Array<{
    id: string;
    novelId?: string;
    novel_id?: string;
    novelTitle?: string;
    novel_title?: string;
    name: string;
    role?: string;
    snippet?: string;
  }>;
  foreshadowings?: Array<{
    id: string;
    novelId?: string;
    novel_id?: string;
    novelTitle?: string;
    novel_title?: string;
    title: string;
    snippet?: string;
  }>;
  worldSettings?: Array<{
    id: string;
    novelId?: string;
    novel_id?: string;
    novelTitle?: string;
    novel_title?: string;
    title: string;
    category?: string;
    snippet?: string;
  }>;
  world_settings?: Array<{
    id: string;
    novelId?: string;
    novel_id?: string;
    novelTitle?: string;
    novel_title?: string;
    title: string;
    category?: string;
    snippet?: string;
  }>;
}

/** 共用搜索状态与逻辑：供顶栏原位搜索框与独立 CommandPalette 测试共用 */
export function useCommandSearchState(open: boolean, onClose: () => void) {
  const navigate = useNavigate();
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<PaletteScope>('all');
  const [activeIndex, setActiveIndex] = useState(0);
  const [remoteData, setRemoteData] = useState<GlobalSearchPayload | null>(null);
  const [remoteLoading, setRemoteLoading] = useState(false);
  const [pluginCommands, setPluginCommands] = useState<
    Array<{ slug: string; name: string; description?: string }>
  >([]);
  const [recentItems, setRecentItems] = useState<RecentItem[]>([]);
  const listRef = useRef<HTMLDivElement | null>(null);

  const novels = useNovelStore((s) => s.novels);
  const projects = useIncubationStore((s) => s.projects);
  const theme = useSettingsStore((s) => s.theme);
  const toggleTheme = useSettingsStore((s) => s.toggleTheme);
  const isDark = theme === 'dark';
  const toggleAiPanel = useGlobalAIAssistantStore((s) => s.toggleOpen);

  const { effectiveScope, effectiveQuery } = useMemo(() => {
    const trimmed = query.trimStart();
    if (trimmed.startsWith('>')) {
      return { effectiveScope: 'commands' as PaletteScope, effectiveQuery: trimmed.slice(1).trim() };
    }
    if (trimmed.startsWith('#')) {
      return { effectiveScope: 'chapters' as PaletteScope, effectiveQuery: trimmed.slice(1).trim() };
    }
    if (trimmed.startsWith('@')) {
      return { effectiveScope: 'entities' as PaletteScope, effectiveQuery: trimmed.slice(1).trim() };
    }
    return { effectiveScope: scope, effectiveQuery: query.trim() };
  }, [query, scope]);

  useEffect(() => {
    if (open) {
      setQuery('');
      setScope('all');
      setActiveIndex(0);
      setRemoteData(null);
      setRecentItems(readRecent());
    }
  }, [open]);

  // 微插件 command 槽位：打开面板时拉一次，安装/启停后靠事件刷新
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    const loadPluginCommands = () => {
      client
        .get('/plugins/workbench/installed', { params: { slot: 'command' } })
        .then((resp: any) => {
          if (!alive) return;
          const raw = unwrapData(resp);
          setPluginCommands(Array.isArray(raw) ? raw : []);
        })
        .catch(() => {
          if (alive) setPluginCommands([]);
        });
    };
    loadPluginCommands();
    window.addEventListener('libai:micro-plugins-changed', loadPluginCommands);
    return () => {
      alive = false;
      window.removeEventListener('libai:micro-plugins-changed', loadPluginCommands);
    };
  }, [open]);

  // 远程全站搜索（章节正文 / 角色 / 伏笔 / 世界观），防抖 220ms
  useEffect(() => {
    if (!open) return undefined;
    const needRemote =
      effectiveQuery.length >= 2 &&
      (effectiveScope === 'all' ||
        effectiveScope === 'novels' ||
        effectiveScope === 'chapters' ||
        effectiveScope === 'entities');
    if (!needRemote) {
      setRemoteData(null);
      setRemoteLoading(false);
      return undefined;
    }
    let alive = true;
    setRemoteLoading(true);
    /* C-27：远程检索超过 5 秒还没回来就撤掉「正在检索」——本地结果早已出齐，
       指示器常驻只会让人以为没搜完。请求本身不取消，回来照常填充。 */
    const loadingGuard = setTimeout(() => {
      if (alive) setRemoteLoading(false);
    }, 5000);
    const timer = setTimeout(() => {
      client
        .get('/novel/global-search', { params: { q: effectiveQuery, limit: 8 } })
        .then((res) => {
          if (!alive) return;
          const payload = (res?.data?.data ?? res?.data ?? null) as GlobalSearchPayload | null;
          setRemoteData(payload);
        })
        .catch(() => {
          if (alive) setRemoteData(null);
        })
        .finally(() => {
          if (alive) setRemoteLoading(false);
        });
    }, 220);
    return () => {
      alive = false;
      clearTimeout(timer);
      clearTimeout(loadingGuard);
    };
  }, [open, effectiveQuery, effectiveScope]);

  const commandEntries = useMemo<PaletteEntry[]>(
    () => [
      {
        key: 'cmd:toggle-theme',
        title: isDark ? '切换为亮色主题' : '切换为深色主题',
        path: '#cmd-theme',
        hint: '外观 · 立即切换全局明暗主题',
        badge: '指令',
        action: () => toggleTheme(),
      },
      {
        key: 'cmd:toggle-ai',
        title: '打开 / 收起 AI 助手',
        path: '#cmd-ai',
        hint: '快捷键 Ctrl+K · 唤起右侧 AI 助手面板',
        badge: '指令',
        action: () => toggleAiPanel(),
      },
      {
        key: 'cmd:settings-export',
        title: '打开下载与导出路径设置',
        path: '/settings?tab=download',
        hint: '配置默认导出目录与「另存为」弹窗开关',
        badge: '指令',
      },
      {
        key: 'cmd:settings-models',
        title: '打开模型管理与 API 配置',
        path: '/settings?tab=models',
        hint: '管理云端/本地模型与备用模型顺序',
        badge: '指令',
      },
      {
        key: 'cmd:settings-plugins',
        title: '打开插件与外部服务连接',
        path: '/settings?tab=plugins',
        hint: '管理外部服务与已安装插件',
        badge: '指令',
      },
      {
        key: 'cmd:inspirations',
        title: '打开灵感暂存箱',
        path: '/inspirations',
        hint: '查看与整理收集的创作灵感',
        badge: '指令',
      },
      {
        key: 'cmd:skills',
        title: '打开技能管理',
        path: '/ai/skills',
        hint: '查看与管理写作方法卡与 AI 技能',
        badge: '指令',
      },
      ...pluginCommands.map((p) => ({
        key: `cmd:micro-plugin:${p.slug}`,
        title: p.name,
        path: `#micro-plugin-command:${p.slug}`,
        hint: p.description ? `微插件 · ${p.description}` : '微插件 · 点击弹窗运行',
        badge: '插件',
        action: () => openMicroPluginCommand(p.slug),
      })),
    ],
    [isDark, toggleTheme, toggleAiPanel, pluginCommands],
  );

  const localWorkEntries = useMemo<PaletteEntry[]>(() => {
    const list: PaletteEntry[] = [];
    if (Array.isArray(novels)) {
      for (const n of novels) {
        if (!n?.id || !n?.title) continue;
        list.push({
          key: `novel:${n.id}`,
          title: n.title,
          path: `/chapters/${n.id}`,
          hint:
            [n.genre, n.description ? String(n.description).slice(0, 48) : ''].filter(Boolean).join(' · ') ||
            '打开作品章节编辑器',
          badge: '作品',
        });
      }
    }
    if (Array.isArray(projects)) {
      for (const p of projects) {
        if (!p?.project_id) continue;
        const name = projectDisplayName(p);
        if (!name) continue;
        list.push({
          key: `project:${p.project_id}`,
          title: name,
          path: `/incubate/${p.project_id}`,
          hint: '孵化项目 · 打开孵化工作台',
          badge: '孵化',
        });
      }
    }
    return list;
  }, [novels, projects]);

  const { remoteNovelEntries, remoteChapterEntries, remoteEntityEntries } = useMemo(() => {
    const rNovels: PaletteEntry[] = [];
    const rChapters: PaletteEntry[] = [];
    const rEntities: PaletteEntry[] = [];
    if (!remoteData) {
      return { remoteNovelEntries: rNovels, remoteChapterEntries: rChapters, remoteEntityEntries: rEntities };
    }

    const localNovelIds = new Set(Array.isArray(novels) ? novels.map((n) => String(n.id)) : []);
    for (const n of remoteData.novels || []) {
      if (!n?.id || localNovelIds.has(String(n.id))) continue;
      rNovels.push({
        key: `r-novel:${n.id}`,
        title: n.title || '未命名作品',
        path: `/chapters/${n.id}`,
        hint: [n.genre, n.description].filter(Boolean).join(' · ') || '作品',
        badge: '作品',
      });
    }

    for (const c of remoteData.chapters || []) {
      const nid = c.novelId || c.novel_id || '';
      const nTitle = c.novelTitle || c.novel_title || '';
      if (!nid) continue;
      rChapters.push({
        key: `chapter:${nid}:${c.id}`,
        title: c.title || `第${c.chapterNumber ?? c.chapter_number ?? ''}章`,
        path: `/chapters/${nid}?chapterId=${c.id}`,
        hint: [nTitle ? `《${nTitle}》` : '', c.snippet || ''].filter(Boolean).join(' · '),
        badge: '章节',
      });
    }

    for (const ch of remoteData.characters || []) {
      const nid = ch.novelId || ch.novel_id || '';
      const nTitle = ch.novelTitle || ch.novel_title || '';
      if (!nid) continue;
      rEntities.push({
        key: `char:${nid}:${ch.id}`,
        title: ch.name || '未命名角色',
        path: `/characters/${nid}`,
        hint: [nTitle ? `《${nTitle}》` : '', ch.role, ch.snippet].filter(Boolean).join(' · '),
        badge: '角色',
      });
    }

    for (const f of remoteData.foreshadowings || []) {
      const nid = f.novelId || f.novel_id || '';
      const nTitle = f.novelTitle || f.novel_title || '';
      if (!nid) continue;
      rEntities.push({
        key: `fore:${nid}:${f.id}`,
        title: f.title || '未命名伏笔',
        path: `/foreshadowing/${nid}`,
        hint: [nTitle ? `《${nTitle}》` : '', f.snippet].filter(Boolean).join(' · '),
        badge: '伏笔',
      });
    }

    const worlds = remoteData.worldSettings || remoteData.world_settings || [];
    for (const w of worlds) {
      const nid = w.novelId || w.novel_id || '';
      const nTitle = w.novelTitle || w.novel_title || '';
      if (!nid) continue;
      rEntities.push({
        key: `world:${nid}:${w.id}`,
        title: w.title || '世界观条目',
        path: `/world/${nid}`,
        hint: [nTitle ? `《${nTitle}》` : '', w.category, w.snippet].filter(Boolean).join(' · '),
        badge: '世界观',
      });
    }

    return { remoteNovelEntries: rNovels, remoteChapterEntries: rChapters, remoteEntityEntries: rEntities };
  }, [remoteData, novels]);

  const results = useMemo<DisplayRow[]>(() => {
    if (effectiveScope === 'pages') {
      return rankPaletteEntries(COMMAND_PALETTE_ENTRIES, effectiveQuery);
    }
    if (effectiveScope === 'novels') {
      return rankPaletteEntries([...localWorkEntries, ...remoteNovelEntries], effectiveQuery);
    }
    if (effectiveScope === 'chapters') {
      return remoteChapterEntries.map((item) => ({ item }));
    }
    if (effectiveScope === 'entities') {
      return remoteEntityEntries.map((item) => ({ item }));
    }
    if (effectiveScope === 'commands') {
      return rankPaletteEntries(commandEntries, effectiveQuery);
    }

    const pageMatches: DisplayRow[] = rankPaletteEntries(COMMAND_PALETTE_ENTRIES, effectiveQuery);
    if (!effectiveQuery) {
      /* C-25：空查询不再把左栏 7 项原样复制一遍——最近访问在上方胶囊，
         列表给作品与常用指令；页面靠输入或「页面」范围找。 */
      const workRows: DisplayRow[] = localWorkEntries.slice(0, 6).map((item) => ({ item }));
      const cmdRows: DisplayRow[] = commandEntries.map((item) => ({ item }));
      return [...workRows, ...cmdRows];
    }

    const workMatches: DisplayRow[] = rankPaletteEntries([...localWorkEntries, ...remoteNovelEntries], effectiveQuery);
    const chapterRows: DisplayRow[] = remoteChapterEntries.map((item) => ({ item }));
    const entityRows: DisplayRow[] = remoteEntityEntries.map((item) => ({ item }));
    const pluginCmdMatches: DisplayRow[] = rankPaletteEntries(
      commandEntries.filter((e) => e.key.startsWith('cmd:micro-plugin:')),
      effectiveQuery,
    );
    return [...pageMatches, ...pluginCmdMatches, ...workMatches, ...chapterRows, ...entityRows];
  }, [
    effectiveScope,
    effectiveQuery,
    localWorkEntries,
    remoteNovelEntries,
    remoteChapterEntries,
    remoteEntityEntries,
    commandEntries,
  ]);

  useEffect(() => {
    setActiveIndex(0);
  }, [effectiveQuery, effectiveScope]);

  useEffect(() => {
    const node = listRef.current?.querySelector<HTMLElement>('[data-active="true"]');
    if (node && typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
  }, [activeIndex, effectiveQuery, effectiveScope]);

  const choose = useCallback(
    (entry: PaletteEntry | undefined) => {
      if (!entry) return;
      onClose();
      if (entry.action) {
        entry.action();
        return;
      }
      setRecentItems(
        pushRecent({
          key: entry.key,
          title: entry.title,
          path: entry.path,
          hint: entry.hint,
          badge: entry.badge,
        }),
      );
      navigate(entry.path);
    },
    [navigate, onClose],
  );

  const clearRecent = useCallback(() => {
    setRecentItems([]);
    try {
      localStorage.removeItem(RECENT_STORAGE_KEY);
    } catch {
      // 忽略
    }
  }, []);

  const onKeyDown = useCallback(
    (e: ReactKeyboardEvent) => {
      if (e.nativeEvent.isComposing || (e as any).isComposing) return;
      if (e.key === 'Tab') {
        e.preventDefault();
        const idx = PALETTE_SCOPES.findIndex((s) => s.key === scope);
        const next = PALETTE_SCOPES[(idx + (e.shiftKey ? -1 : 1) + PALETTE_SCOPES.length) % PALETTE_SCOPES.length];
        setScope(next.key);
        return;
      }
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActiveIndex((i) => (results.length ? (i + 1) % results.length : 0));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActiveIndex((i) => (results.length ? (i - 1 + results.length) % results.length : 0));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        choose(results[activeIndex]?.item);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    },
    [scope, results, activeIndex, choose, onClose],
  );

  return {
    query,
    setQuery,
    scope,
    setScope,
    effectiveScope,
    effectiveQuery,
    activeIndex,
    setActiveIndex,
    remoteLoading,
    recentItems,
    clearRecent,
    results,
    choose,
    onKeyDown,
    listRef,
  };
}

/** 紧贴顶栏搜索框正下方展开的下拉列表（无全屏灰黑遮罩、无第二个输入框） */
export function CommandPaletteDropdown({
  open,
  anchorRef,
  dropdownRef,
  state,
  onFocusInput,
}: {
  open: boolean;
  anchorRef: RefObject<HTMLElement | null>;
  dropdownRef: RefObject<HTMLDivElement | null>;
  state: ReturnType<typeof useCommandSearchState>;
  onFocusInput?: () => void;
}) {
  const [pos, setPos] = useState<{ top: number; left: number; width: number }>({ top: 40, left: 0, width: 580 });

  useEffect(() => {
    if (!open) return undefined;
    const syncPos = () => {
      const el = anchorRef.current;
      const vw = typeof window !== 'undefined' ? window.innerWidth : 1280;
      if (!el) {
        const w = Math.min(580, vw - 24);
        setPos({ top: 40, left: Math.max(12, (vw - w) / 2), width: w });
        return;
      }
      const rect = el.getBoundingClientRect();
      const width = Math.min(Math.max(rect.width, 460), vw - 24);
      const centerLeft = rect.left + (rect.width - width) / 2;
      const clampedLeft = Math.max(12, Math.min(centerLeft, vw - width - 12));
      setPos({ top: Math.max(36, rect.bottom + 6), left: clampedLeft, width });
    };
    syncPos();
    window.addEventListener('resize', syncPos);
    return () => window.removeEventListener('resize', syncPos);
  }, [open, anchorRef]);

  if (!open) return null;

  const {
    effectiveScope,
    effectiveQuery,
    setScope,
    remoteLoading,
    recentItems,
    clearRecent,
    results,
    activeIndex,
    setActiveIndex,
    choose,
    listRef,
  } = state;

  const showRecent = !effectiveQuery && effectiveScope === 'all' && recentItems.length > 0;

  const node = (
    <div
      ref={dropdownRef}
      data-testid="command-palette-dropdown"
      style={{
        position: 'fixed',
        top: pos.top,
        left: pos.left,
        width: pos.width,
        zIndex: DS_Z.modal,
        background: 'var(--ds-bg-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 'var(--ds-radius-lg, 12px)',
        boxShadow: 'var(--ds-shadow-floating)',
        overflow: 'hidden',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      {/* 分类筛选胶囊 */}
      <div
        style={{
          padding: '8px 10px',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          gap: 4,
          flexWrap: 'wrap',
        }}
      >
        {PALETTE_SCOPES.map((s) => {
          const selected = effectiveScope === s.key;
          return (
            <button
              key={s.key}
              type="button"
              onMouseDown={(e) => {
                // 防止点击胶囊导致顶栏 input 失焦收起下拉
                e.preventDefault();
                setScope(s.key);
                onFocusInput?.();
              }}
              style={{
                padding: '2px 9px',
                borderRadius: 'var(--ds-radius-pill, 999px)',
                border: '1px solid ' + (selected ? 'var(--ds-accent)' : 'var(--ds-border)'),
                background: selected ? 'var(--ds-accent-soft)' : 'transparent',
                color: selected ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
                fontSize: 12,
                fontWeight: selected ? 600 : 400,
                cursor: 'pointer',
                lineHeight: '19px',
              }}
            >
              {s.label}
              {s.prefix ? <span style={{ opacity: 0.65, marginLeft: 3, fontSize: 11 }}>{s.prefix}</span> : null}
            </button>
          );
        })}
        {remoteLoading && (
          <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--ds-text-tertiary)' }}>正在检索正文…</span>
        )}
      </div>

      {/* 最近访问 */}
      {showRecent && (
        <div
          style={{
            padding: '6px 10px',
            borderBottom: '1px solid var(--ds-border)',
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            flexWrap: 'wrap',
          }}
        >
          <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>最近：</span>
          {recentItems.map((item) => (
            <button
              key={`recent:${item.path}`}
              type="button"
              onMouseDown={(e) => {
                e.preventDefault();
                choose(item);
              }}
              style={{
                padding: '2px 8px',
                borderRadius: 'var(--ds-radius-control, 6px)',
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-bg-canvas)',
                color: 'var(--ds-text-secondary)',
                fontSize: 11.5,
                cursor: 'pointer',
              }}
            >
              {item.title}
            </button>
          ))}
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              clearRecent();
            }}
            style={{
              marginLeft: 'auto',
              border: 'none',
              background: 'transparent',
              color: 'var(--ds-text-tertiary)',
              fontSize: 11,
              cursor: 'pointer',
            }}
          >
            清空
          </button>
        </div>
      )}

      {/* 结果列表 */}
      <div
        ref={listRef}
        role="listbox"
        aria-label="跳转目标"
        style={{ maxHeight: 'min(380px, 56vh)', overflowY: 'auto', padding: 6 }}
      >
        {results.length === 0 ? (
          <div style={{ padding: '20px 12px', fontSize: 13, color: 'var(--ds-text-tertiary)', textAlign: 'center' }}>
            {effectiveScope === 'chapters' || effectiveScope === 'entities'
              ? effectiveQuery.length < 2
                ? '请输入至少 2 个字开始检索章节正文或设定'
                : remoteLoading
                  ? '正在检索…'
                  : '没有匹配的章节或设定'
              : '没有匹配的结果'}
          </div>
        ) : (
          results.map((row, index) => {
            const entry = row.item;
            const active = index === activeIndex;
            return (
              <div
                key={entry.key}
                role="option"
                aria-selected={active}
                data-active={active ? 'true' : 'false'}
                onMouseEnter={() => setActiveIndex(index)}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(entry);
                }}
                onClick={() => choose(entry)}
                style={{
                  display: 'flex',
                  alignItems: 'baseline',
                  gap: 8,
                  padding: '7px 10px',
                  borderRadius: 'var(--ds-radius-control, 6px)',
                  cursor: 'pointer',
                  background: active ? 'var(--ds-bg-surface-hover)' : 'transparent',
                }}
              >
                <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--ds-text-primary)', flexShrink: 0 }}>
                  <HighlightMatch text={entry.title} ranges={row.field === 'name' ? row.ranges : undefined} />
                </span>
                <span
                  style={{
                    fontSize: 11.5,
                    color: 'var(--ds-text-tertiary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    flex: 1,
                    minWidth: 0,
                  }}
                >
                  <HighlightMatch text={entry.hint} ranges={row.field === 'alias' ? row.ranges : undefined} />
                </span>
                {entry.badge && (
                  <span
                    style={{
                      fontSize: 10.5,
                      padding: '1px 6px',
                      borderRadius: 'var(--ds-radius-pill, 999px)',
                      background: 'var(--ds-accent-soft)',
                      color: 'var(--ds-accent)',
                      flexShrink: 0,
                    }}
                  >
                    {entry.badge}
                  </span>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* 底部快捷键提示 */}
      <div
        style={{
          padding: '6px 10px',
          borderTop: '1px solid var(--ds-border)',
          background: 'var(--ds-bg-canvas)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          fontSize: 11,
          color: 'var(--ds-text-tertiary)',
          gap: 12,
        }}
      >
        <span>↑↓ 选择 · Enter 打开 · Tab 切换范围 · Esc 关闭</span>
      </div>
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(node, document.body) : node;
}

/** 独立模式导出（保留给单测直接渲染 <CommandPalette open onClose={...} /> 使用） */
export default function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const anchorRef = useRef<HTMLDivElement | null>(null);
  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const state = useCommandSearchState(open, onClose);

  if (!open) return null;

  return (
    <div ref={anchorRef} style={{ position: 'relative', width: 560, maxWidth: '100%' }}>
      <Input
        autoFocus
        size="large"
        value={state.query}
        onChange={(e) => state.setQuery(e.target.value)}
        onKeyDown={state.onKeyDown}
        placeholder="全站搜索：作品/章节/设定，> 指令"
        aria-label="搜索页面或功能"
        prefix={<Icon name="search" size={14} tone="secondary" />}
        allowClear
      />
      <CommandPaletteDropdown
        open={open}
        anchorRef={anchorRef}
        dropdownRef={dropdownRef}
        state={state}
      />
    </div>
  );
}
