/**
 * WorkMaterialsTree.tsx — 左栏「作品资料」树。
 *
 * 2026-12-20 菜单合并线B：8 节点收至 5 节点——
 * - 01 大纲 = 一行入口（条数常显，点行跳右栏唯一管理页；箭头展开三层细纲卷）
 * - 02 设定 = world_settings（按 category 分组）+ 物品
 * - 03 人物 = 详档+速查合并一节点（叶子进大纲面板人物页签，行内「速览/定位」）
 * - 04 当前状态 = 一账一行（物理增量+故事状态账合并计数，点开状态账抽屉）
 * - 05 伏笔 = 伏笔唯一住所（状态账行不再重复未回收数）
 * 已下线：剧情日志（时间线只留时间线抽屉）、正文节点（与章节目录重复）、人物速查独立节点。
 * 搜索框下方常驻三图直达（人物图谱/世界观地图/时间线），不展开节点即可见、点击直达对应图；
 * 人物节点底部旧「人物关系图」小字链接已删，人物图谱只留这一处入口。
 *
 * 数据纪律：懒加载（切到资料分段/展开节点/首次搜索才拉，首屏不抢跑）；
 * 未加载计数徽标显示「—」不显示假 0；单路失败只坏该节点（可重试），不拖垮整树；
 * 空态明示真空，不造假数据；切书整表失效；监听 novel-entities-changed 广播失效。
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Input, Spin } from 'antd';
import {
  BranchesOutlined,
  ClockCircleOutlined,
  EnvironmentOutlined,
  PlusOutlined,
  RightOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import client from '@/api/client';
import {
  charactersApi,
  creativeApi,
  foreshadowingsApi,
  outlinesApi,
  worldApi,
} from '@/api/creative';
import { storyLedgerApi, type StoryOverview } from '@/api/storyLedger';
import type { ThemeColors } from './editorTypes';
import type { HighlightEntity } from './extensions/EntityHighlighter';
import {
  classifyWorldTab,
  extractList,
  extractObject,
  isForeshadowResolved,
  leafMatches,
  normalizeCharacterLeaf,
  normalizeForeshadowLeaf,
  normalizeItemLeaf,
  normalizeOutlineLeaf,
  normalizeThreeTierVolumes,
  normalizeWorldLeaf,
  type MaterialLeaf,
  type MaterialNodeKey,
  type OutlinePanelTab,
} from './workMaterials';

export interface WorkMaterialsTreeProps {
  novelId: string;
  /** 是否为当前可见分段（不可见时不拉数据；组件保持挂载保展开态） */
  active: boolean;
  theme: ThemeColors;
  currentChapterId?: string;
  currentChapterIndex: number;
  /** 打开大纲管理面板并切到指定 Tab（受控 tab）；create=true 时同时打开新增弹窗 */
  onOpenOutlinePanel: (
    tab: OutlinePanelTab,
    opts?: { create?: boolean; viewMode?: 'card' | 'markdown' | 'canvas' },
  ) => void;
  /** 打开世界观地图/时间线抽屉并落到指定页签（搜索框下方常驻直达入口） */
  onOpenWorldTimeline: (tab: 'map' | 'timeline') => void;
  onOpenThreeTier: () => void;
  onOpenStateDelta: () => void;
  onPeekEntity: (entity: HighlightEntity) => void;
  /** 沉淀模式新建实体（伏笔新建走这里，预选类型） */
  onCreateEntitySink: (type: HighlightEntity['type']) => void;
  onJumpToOccurrence?: (keyword: string) => void;
}

type SourceKey =
  | 'outlines'
  | 'threeTier'
  | 'world'
  | 'items'
  | 'characters'
  | 'foreshadow'
  | 'lifecycle'
  | 'physical'
  | 'ledger';

type LoadState = 'idle' | 'loading' | 'ready' | 'error';

interface SourceData {
  state: LoadState;
  leaves: MaterialLeaf[];
  /** threeTier 卷 / lifecycle 健康 / physical 快照 / ledger 总览等非叶子负载 */
  payload?: any;
}

const idleSource = (): SourceData => ({ state: 'idle', leaves: [] });

const NODE_DEFS: Array<{ key: MaterialNodeKey; code: string; title: string }> = [
  { key: 'outline', code: '01', title: '大纲' },
  { key: 'world', code: '02', title: '设定' },
  { key: 'characters', code: '03', title: '人物' },
  { key: 'state', code: '04', title: '当前状态' },
  { key: 'foreshadow', code: '05', title: '伏笔' },
];

/** 节点展开时需要加载的数据源（04 状态两源、01 三层单独懒加载） */
const NODE_SOURCES: Record<MaterialNodeKey, SourceKey[]> = {
  outline: ['outlines'],
  world: ['world', 'items'],
  characters: ['characters'],
  state: ['physical', 'ledger'],
  foreshadow: ['foreshadow', 'lifecycle'],
};

/** 首次搜索时全量加载的各路（04 状态与三层不参与搜索，保持懒加载） */
const SEARCH_SOURCES: SourceKey[] = ['outlines', 'world', 'items', 'characters', 'foreshadow'];

const expandedStorageKey = (novelId: string) => `lzh_editor_materials_expanded_${novelId}`;

function readExpanded(novelId: string): MaterialNodeKey | null {
  try {
    const v = localStorage.getItem(expandedStorageKey(novelId));
    return NODE_DEFS.some((n) => n.key === v) ? (v as MaterialNodeKey) : null;
  } catch {
    return null;
  }
}

export default function WorkMaterialsTree(props: WorkMaterialsTreeProps) {
  const {
    novelId,
    active,
    theme,
    currentChapterId,
    currentChapterIndex,
    onOpenOutlinePanel,
    onOpenWorldTimeline,
    onOpenThreeTier,
    onOpenStateDelta,
    onPeekEntity,
    onCreateEntitySink,
    onJumpToOccurrence,
  } = props;

  const [sources, setSources] = useState<Record<SourceKey, SourceData>>(() => ({
    outlines: idleSource(),
    threeTier: idleSource(),
    world: idleSource(),
    items: idleSource(),
    characters: idleSource(),
    foreshadow: idleSource(),
    lifecycle: idleSource(),
    physical: idleSource(),
    ledger: idleSource(),
  }));
  const [expanded, setExpanded] = useState<MaterialNodeKey | null>(null);
  const [threeTierOpen, setThreeTierOpen] = useState(false);
  const [resolvedOpen, setResolvedOpen] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [hoverNode, setHoverNode] = useState<MaterialNodeKey | null>(null);

  // 每源请求序号：切书/失效后旧请求回来不许写进新书的树，也不许把状态卡在 loading
  const requestSeqRef = useRef<Record<SourceKey, number>>({
    outlines: 0, threeTier: 0, world: 0, items: 0,
    characters: 0, foreshadow: 0, lifecycle: 0, physical: 0, ledger: 0,
  });
  const sourcesRef = useRef(sources);
  const novelIdRef = useRef(novelId);
  novelIdRef.current = novelId;

  const patchSource = useCallback((key: SourceKey, patch: Partial<SourceData>) => {
    const next = { ...sourcesRef.current, [key]: { ...sourcesRef.current[key], ...patch } };
    sourcesRef.current = next;
    setSources(next);
  }, []);

  const loadSource = useCallback(
    async (key: SourceKey, force = false) => {
      const nid = novelIdRef.current;
      if (!nid) return;
      const cur = sourcesRef.current[key];
      if (!force && (cur.state === 'loading' || cur.state === 'ready')) return;
      const seq = ++requestSeqRef.current[key];
      patchSource(key, { state: 'loading' });
      const alive = () => requestSeqRef.current[key] === seq && novelIdRef.current === nid;
      try {
        let leaves: MaterialLeaf[] = [];
        let payload: any;
        switch (key) {
          case 'outlines': {
            const list = extractList(await outlinesApi.list(nid));
            if (!list) throw new Error('outlines shape');
            leaves = list.map((r) => normalizeOutlineLeaf(r, currentChapterId));
            break;
          }
          case 'threeTier': {
            const plan = extractObject(await client.get(`/creative/three-tier-outline/${nid}`));
            if (!plan) throw new Error('three-tier shape');
            payload = plan;
            leaves = normalizeThreeTierVolumes(plan);
            break;
          }
          case 'world': {
            const list = extractList(await worldApi.list(nid));
            if (!list) throw new Error('world shape');
            leaves = list.map(normalizeWorldLeaf);
            break;
          }
          case 'items': {
            const list = extractList(await creativeApi.listItems(nid));
            if (!list) throw new Error('items shape');
            leaves = list.map(normalizeItemLeaf);
            break;
          }
          case 'characters': {
            const list = extractList(await charactersApi.list(nid));
            if (!list) throw new Error('characters shape');
            leaves = list.map(normalizeCharacterLeaf);
            break;
          }
          case 'foreshadow': {
            const list = extractList(await foreshadowingsApi.list(nid));
            if (!list) throw new Error('foreshadow shape');
            leaves = list.map(normalizeForeshadowLeaf);
            break;
          }
          case 'lifecycle': {
            // 健康分是增强信息：失败降级为「无健康数据」，不让伏笔节点整体报错
            try {
              payload = extractObject(await foreshadowingsApi.checkLifecycle(nid));
            } catch {
              payload = null;
            }
            break;
          }
          case 'physical': {
            const chapterNo = Math.max(0, currentChapterIndex - 1);
            payload = extractObject(
              await client.get(`/creative/state-delta/accumulated/${nid}?chapter_no=${chapterNo}`),
            );
            if (!payload) throw new Error('state-delta shape');
            break;
          }
          case 'ledger': {
            payload = (await storyLedgerApi.overview(`novel:${nid}`)) as StoryOverview;
            if (!payload || typeof payload !== 'object') throw new Error('ledger shape');
            break;
          }
        }
        if (!alive()) return;
        patchSource(key, { state: 'ready', leaves, payload });
      } catch {
        if (!alive()) return;
        // 生命周期失败已在上面降级；其余单路失败只坏该源，保留旧叶子不清空冒充空态
        patchSource(key, { state: 'error' });
      }
    },
    [currentChapterId, currentChapterIndex, patchSource],
  );

  const loadNode = useCallback(
    (node: MaterialNodeKey) => {
      NODE_SOURCES[node].forEach((s) => void loadSource(s));
    },
    [loadSource],
  );

  /* 切书：整表失效 + 恢复该书上次展开节点（不串数据） */
  useEffect(() => {
    (Object.keys(requestSeqRef.current) as SourceKey[]).forEach((k) => {
      requestSeqRef.current[k] += 1;
    });
    const fresh: Record<SourceKey, SourceData> = {
        outlines: idleSource(),
      threeTier: idleSource(),
      world: idleSource(),
      items: idleSource(),
      characters: idleSource(),
      foreshadow: idleSource(),
      lifecycle: idleSource(),
      physical: idleSource(),
      ledger: idleSource(),
    };
    sourcesRef.current = fresh;
    setSources(fresh);
    setThreeTierOpen(false);
    setResolvedOpen(false);
    setKeyword('');
    setExpanded(novelId ? readExpanded(novelId) : null);
  }, [novelId]);

  /* 首次切到资料分段：只拉已展开节点的数据，不预拉全量刷计数 */
  useEffect(() => {
    if (active && expanded) loadNode(expanded);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, expanded, novelId]);

  /* 切章：状态物理快照依赖当前章号，失效重拉（仅当已展开/已加载过） */
  const prevChapterIndexRef = useRef(currentChapterIndex);
  useEffect(() => {
    if (prevChapterIndexRef.current === currentChapterIndex) return;
    prevChapterIndexRef.current = currentChapterIndex;
    if (sourcesRef.current.physical.state !== 'idle') {
      patchSource('physical', { state: 'idle' });
      if (active && expanded === 'state') void loadSource('physical', true);
    }
  }, [currentChapterIndex, active, expanded, loadSource, patchSource]);

  /* 大纲行条数常显：资料分段可见时拉一次大纲计数（点行跳右栏，不靠展开触发） */
  useEffect(() => {
    if (active && novelId) void loadSource('outlines');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, novelId]);

  /* 失效广播：面板/速览增删改后派发 novel-entities-changed（大纲增删排序亦派发） */
  useEffect(() => {
    const onChanged = (e: Event) => {
      const target = (e as CustomEvent)?.detail?.novelId;
      if (target && String(target) !== String(novelIdRef.current)) return;
      (['outlines', 'world', 'items', 'characters', 'foreshadow', 'lifecycle'] as SourceKey[])
        .forEach((s) => {
          requestSeqRef.current[s] += 1;
          if (sourcesRef.current[s].state !== 'idle') patchSource(s, { state: 'idle' });
        });
      if (active) {
        void loadSource('outlines', true);
        if (expanded && expanded !== 'outline') {
          NODE_SOURCES[expanded].forEach((s) => void loadSource(s, true));
        }
      }
    };
    window.addEventListener('novel-entities-changed', onChanged);
    window.addEventListener('character-graph:reload', onChanged);
    return () => {
      window.removeEventListener('novel-entities-changed', onChanged);
      window.removeEventListener('character-graph:reload', onChanged);
    };
  }, [active, expanded, loadSource, patchSource]);

  const toggleNode = (node: MaterialNodeKey) => {
    const next = expanded === node ? null : node;
    setExpanded(next);
    try {
      if (next) localStorage.setItem(expandedStorageKey(novelId), next);
      else localStorage.removeItem(expandedStorageKey(novelId));
    } catch {
      /* localStorage 不可用时展开态只活在内存 */
    }
    if (next) loadNode(next);
  };

  const searching = keyword.trim().length > 0;
  useEffect(() => {
    if (searching) SEARCH_SOURCES.forEach((s) => void loadSource(s));
  }, [searching, loadSource]);

  /* ---------- 派生数据 ---------- */

  const badgeFor = (node: MaterialNodeKey): string => {
    const s = sources;
    switch (node) {
      case 'outline':
        return s.outlines.state === 'ready' ? String(s.outlines.leaves.length) : '—';
      case 'world': {
        if (s.world.state !== 'ready' && s.items.state !== 'ready') return '—';
        const n =
          (s.world.state === 'ready' ? s.world.leaves.length : 0) +
          (s.items.state === 'ready' ? s.items.leaves.length : 0);
        return String(n);
      }
      case 'characters':
        return s.characters.state === 'ready' ? String(s.characters.leaves.length) : '—';
      case 'state': {
        const pending = s.ledger.state === 'ready' ? Number(s.ledger.payload?.pending_changes || 0) : 0;
        if (pending > 0) return `待确认 ${pending}`;
        return s.physical.state === 'ready' || s.ledger.state === 'ready' ? '' : '—';
      }
      case 'foreshadow': {
        if (s.foreshadow.state !== 'ready') return '—';
        const open = s.foreshadow.leaves.filter((l) => !isForeshadowResolved(l.raw)).length;
        return `未回收 ${open}`;
      }
      default:
        return '—';
    }
  };

  const nodeLoading = (node: MaterialNodeKey): boolean =>
    NODE_SOURCES[node].some((s) => sources[s].state === 'loading');

  /** 搜索时该节点是否有命中（04 状态/三层不参与搜索） */
  const searchHits = (node: MaterialNodeKey): MaterialLeaf[] | null => {
    if (!searching) return null;
    switch (node) {
      case 'outline':
        return sources.outlines.leaves.filter((l) => leafMatches(l, keyword));
      case 'world':
        return [...sources.world.leaves, ...sources.items.leaves].filter((l) =>
          leafMatches(l, keyword),
        );
      case 'characters':
        return sources.characters.leaves.filter((l) => leafMatches(l, keyword));
      case 'foreshadow':
        return sources.foreshadow.leaves.filter((l) => leafMatches(l, keyword));
      default:
        return null;
    }
  };


  /* ---------- 叶子点击（复用现有入口） ---------- */
  const peekCharacter = (leaf: MaterialLeaf) => {
    const raw = leaf.raw || {};
    onPeekEntity({
      id: leaf.id || leaf.label,
      name: leaf.label,
      type: 'character',
      role: raw.role || '',
      personality: raw.personality || '',
      description: leaf.detail,
    });
  };
  const peekForeshadow = (leaf: MaterialLeaf) => {
    const raw = leaf.raw || {};
    onPeekEntity({
      id: leaf.id || leaf.label,
      name: leaf.label,
      type: 'foreshadow',
      status: raw.status || '',
      importance: raw.importance || '',
      description: leaf.detail,
    });
  };

  const leafClick = (node: MaterialNodeKey, leaf: MaterialLeaf) => {
    switch (node) {
      case 'outline':
        onOpenOutlinePanel('outline');
        break;
      case 'world':
        onOpenOutlinePanel(leaf.id.startsWith('item-') ? 'world' : classifyWorldTab(leaf.raw));
        break;
      case 'characters':
        onOpenOutlinePanel('character');
        break;
      case 'foreshadow':
        peekForeshadow(leaf);
        break;
      default:
        break;
    }
  };

  /** 节点行悬停「+」新建（无新建语义的节点不显示） */
  const createAction = (node: MaterialNodeKey): (() => void) | null => {
    switch (node) {
      case 'world':
        return () => onOpenOutlinePanel('world', { create: true });
      case 'characters':
        return () => onOpenOutlinePanel('character', { create: true });
      case 'foreshadow':
        return () => onCreateEntitySink('foreshadow');
      default:
        return null; // 状态由抽取/结算产生，不在此新建
    }
  };

  /* ---------- 小渲染件 ---------- */
  const leafRow = (
    node: MaterialNodeKey,
    leaf: MaterialLeaf,
    opts?: { extra?: React.ReactNode; indent?: number },
  ) => (
    <div
      key={`${node}-${leaf.id}-${leaf.label}`}
      data-testid={`material-leaf-${node}`}
      role="button"
      tabIndex={0}
      title={leaf.detail ? `${leaf.label}\n${leaf.detail}` : leaf.label}
      onClick={() => leafClick(node, leaf)}
      onKeyDown={(e) => {
        if (e.key === 'Enter') leafClick(node, leaf);
      }}
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: 6,
        padding: `4px 10px 4px ${opts?.indent ?? 30}px`,
        cursor: 'pointer',
        borderRadius: 6,
        minWidth: 0,
      }}
      onMouseEnter={(e) => {
        (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
      }}
      onMouseLeave={(e) => {
        (e.currentTarget as HTMLElement).style.background = 'transparent';
      }}
    >
      <span
        style={{
          fontSize: 12.5,
          color: theme.textPrimary,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          minWidth: 0,
        }}
      >
        {leaf.label}
      </span>
      {leaf.meta && (
        <span
          style={{
            fontSize: 11,
            color: theme.textTertiary,
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            flexShrink: 1,
            minWidth: 0,
          }}
        >
          {leaf.meta}
        </span>
      )}
      {opts?.extra}
    </div>
  );

  const noteRow = (
    text: string,
    action?:
      | { label: string; onClick: () => void; disabled?: boolean }
      | Array<{ label: string; onClick: () => void; disabled?: boolean }>,
  ) => (
    <div
      style={{
        padding: '5px 10px 5px 30px',
        fontSize: 12,
        color: theme.textTertiary,
        lineHeight: 1.6,
      }}
    >
      {text}
      {(Array.isArray(action) ? action : action ? [action] : []).map((a) => (
        <button
          key={a.label}
          type="button"
          disabled={a.disabled}
          onClick={a.onClick}
          style={{
            marginLeft: 6,
            border: 'none',
            background: 'transparent',
            color: a.disabled ? theme.textTertiary : theme.accent,
            cursor: a.disabled ? 'default' : 'pointer',
            fontSize: 12,
            padding: 0,
          }}
        >
          {a.label}
        </button>
      ))}
    </div>
  );

  const groupRow = (label: string, open: boolean, onToggle: () => void, meta?: string) => (
    <div
      role="button"
      tabIndex={0}
      onClick={onToggle}
      onKeyDown={(e) => {
        if (e.key === 'Enter') onToggle();
      }}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        padding: '4px 10px 4px 18px',
        cursor: 'pointer',
        fontSize: 12,
        fontWeight: 600,
        color: theme.textSecondary,
      }}
    >
      <RightOutlined
        style={{
          fontSize: 9,
          transition: 'transform 0.15s',
          transform: open ? 'rotate(90deg)' : 'none',
        }}
      />
      <span>{label}</span>
      {meta && <span style={{ fontWeight: 400, color: theme.textTertiary, fontSize: 11 }}>{meta}</span>}
    </div>
  );

  const sourceErrorRow = (key: SourceKey, label: string) =>
    sources[key].state === 'error'
      ? noteRow(`${label}加载失败`, { label: '点击重试', onClick: () => void loadSource(key, true) })
      : null;

  const loadingRow = (node: MaterialNodeKey) =>
    nodeLoading(node) ? (
      <div style={{ padding: '6px 10px 6px 30px', fontSize: 12, color: theme.textTertiary }}>
        <Spin size="small" /> <span style={{ marginLeft: 6 }}>加载中…</span>
      </div>
    ) : null;

  /* ---------- 各节点主体 ---------- */
  const renderOutline = () => {
    /* 大纲唯一管理页在右栏（2026-12-21 合并）：左栏只留一行入口，
       点行跳右栏；展开区只剩三层细纲，搜索时仍列命中条目点跳右栏。
       空态三按钮（AI 生成/同步推演/新增）已删，AI 生成挪右栏空态，
       同步推演只留右栏面板头一个。 */
    if (searching) {
      const hits = searchHits('outline') ?? [];
      return (
        <>
          {loadingRow('outline')}
          {sourceErrorRow('outlines', '大纲条目')}
          {sources.outlines.state === 'ready' && hits.length === 0 &&
            noteRow('无匹配的大纲条目')}
          {hits.map((l) => leafRow('outline', l))}
        </>
      );
    }
    return (
      <>
            {groupRow('三层细纲（卷/块）', threeTierOpen, () => {
              const next = !threeTierOpen;
              setThreeTierOpen(next);
              if (next) void loadSource('threeTier');
            })}
            {threeTierOpen && (
              <>
                {sources.threeTier.state === 'loading' && (
                  <div style={{ padding: '6px 10px 6px 30px', fontSize: 12, color: theme.textTertiary }}>
                    <Spin size="small" /> <span style={{ marginLeft: 6 }}>加载中…</span>
                  </div>
                )}
                {sourceErrorRow('threeTier', '三层细纲')}
                {sources.threeTier.state === 'ready' && sources.threeTier.leaves.length === 0 &&
                  noteRow('三层细纲未生成')}
                {sources.threeTier.leaves.map((l) => (
                  <div
                    key={l.id}
                    role="button"
                    tabIndex={0}
                    title={l.detail || l.label}
                    onClick={onOpenThreeTier}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') onOpenThreeTier();
                    }}
                    style={{
                      display: 'flex', gap: 6, alignItems: 'baseline',
                      padding: '4px 10px 4px 30px', cursor: 'pointer', borderRadius: 6, minWidth: 0,
                    }}
                    onMouseEnter={(e) => {
                      (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
                    }}
                    onMouseLeave={(e) => {
                      (e.currentTarget as HTMLElement).style.background = 'transparent';
                    }}
                  >
                    <span style={{ fontSize: 12.5, color: theme.textPrimary, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {l.label}
                    </span>
                    <span style={{ fontSize: 11, color: theme.textTertiary, whiteSpace: 'nowrap' }}>{l.meta}</span>
                  </div>
                ))}
                {noteRow('在抽屉中编辑；尚无细纲时后端会生成模板蓝图')}
              </>
            )}
            <div
              role="button"
              tabIndex={0}
              onClick={onOpenThreeTier}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onOpenThreeTier();
              }}
              style={{ padding: '4px 10px 4px 30px', cursor: 'pointer', fontSize: 12.5, color: theme.accent, borderRadius: 6 }}
              onMouseEnter={(e) => {
                (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLElement).style.background = 'transparent';
              }}
            >
              章节细纲拆解（三层）· 大纲版本
            </div>
      </>
    );
  };

  const renderWorld = () => {
    const hits = searchHits('world');
    if (hits) {
      return (
        <>
          {loadingRow('world')}
          {hits.length === 0 && sources.world.state === 'ready' && noteRow('无匹配的设定')}
          {hits.map((l) => leafRow('world', l))}
        </>
      );
    }
    const groups = new Map<string, MaterialLeaf[]>();
    sources.world.leaves.forEach((l) => {
      const cat = l.meta || '未分类';
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat)!.push(l);
    });
    const empty =
      sources.world.state === 'ready' &&
      sources.items.state === 'ready' &&
      sources.world.leaves.length === 0 &&
      sources.items.leaves.length === 0;
    return (
      <>
        {loadingRow('world')}
        {sourceErrorRow('world', '设定')}
        {sourceErrorRow('items', '物品')}
        {empty &&
          noteRow('暂无设定', { label: '新增设定', onClick: () => onOpenOutlinePanel('world', { create: true }) })}
        {Array.from(groups.entries()).map(([cat, leaves]) => (
          <React.Fragment key={cat}>
            <div style={{ padding: '4px 10px 2px 18px', fontSize: 11, fontWeight: 600, color: theme.textTertiary }}>
              {cat}（{leaves.length}）
            </div>
            {/* 已按 category 分组，叶子 meta 再写一遍分类是重复，组内只留名称 */}
            {leaves.map((l) => leafRow('world', { ...l, meta: '' }))}
          </React.Fragment>
        ))}
        {sources.items.leaves.length > 0 && (
          <>
            <div style={{ padding: '4px 10px 2px 18px', fontSize: 11, fontWeight: 600, color: theme.textTertiary }}>
              物品（{sources.items.leaves.length}）
            </div>
            {sources.items.leaves.map((l) => leafRow('world', l))}
          </>
        )}
      </>
    );
  };

  const renderCharacters = () => {
    const hits = searchHits('characters');
    const leaves = hits ?? sources.characters.leaves;
    return (
      <>
        {loadingRow('characters')}
        {sourceErrorRow('characters', '人物档案')}
        {sources.characters.state === 'ready' && leaves.length === 0 &&
          noteRow(searching ? '无匹配的人物' : '暂无人物档案',
            searching ? undefined : { label: '新增人物', onClick: () => onOpenOutlinePanel('character', { create: true }) })}
        {leaves.map((l) => {
          const personality = String(l.raw?.personality || '').trim();
          const rowBtn = {
            border: 'none', background: 'transparent',
            color: theme.textTertiary, cursor: 'pointer', fontSize: 11, padding: '0 2px',
            flexShrink: 0,
          } as const;
          return leafRow('characters', { ...l, meta: [l.meta, personality].filter(Boolean).join('｜') }, {
            extra: (
              <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: 2, flexShrink: 0 }}>
                <button
                  type="button"
                  title="实体速览"
                  onClick={(e) => { e.stopPropagation(); peekCharacter(l); }}
                  style={rowBtn}
                >
                  速览
                </button>
                {onJumpToOccurrence && (
                  <button
                    type="button"
                    title="在本章定位出场"
                    onClick={(e) => { e.stopPropagation(); onJumpToOccurrence(l.label); }}
                    style={rowBtn}
                  >
                    定位
                  </button>
                )}
              </span>
            ),
          });
        })}
      </>
    );
  };

  const renderState = () => {
    const physical = sources.physical;
    const ledger = sources.ledger;
    const acc = physical.payload || {};
    const realms = acc.current_realms ? Object.keys(acc.current_realms).length : 0;
    const injuries = Array.isArray(acc.active_injuries) ? acc.active_injuries.length : 0;
    const inventory = acc.inventory_ledger ? Object.entries(acc.inventory_ledger) : [];
    const consumed = inventory.filter(([, v]: any) => v?.status === 'consumed').length;
    const physicalEmpty =
      physical.state === 'ready' && realms === 0 && injuries === 0 && inventory.length === 0;
    const ov: StoryOverview | undefined = ledger.payload;
    const ledgerEmpty =
      ledger.state === 'ready' &&
      !!ov &&
      !ov.entities && !ov.facts && !ov.events && !ov.foreshadows_open && !ov.pending_changes;

    const countRow = (label: string, onClick?: () => void, warn = false) => (
      <div
        key={label}
        role={onClick ? 'button' : undefined}
        tabIndex={onClick ? 0 : undefined}
        onClick={onClick}
        onKeyDown={(e) => {
          if (onClick && e.key === 'Enter') onClick();
        }}
        style={{
          padding: '4px 10px 4px 30px',
          fontSize: 12.5,
          color: warn ? 'var(--ds-status-warning-fg, var(--ds-warning))' : theme.textPrimary,
          cursor: onClick ? 'pointer' : 'default',
          borderRadius: 6,
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          textOverflow: 'ellipsis',
        }}
        onMouseEnter={(e) => {
          if (onClick) (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
        }}
        onMouseLeave={(e) => {
          (e.currentTarget as HTMLElement).style.background = 'transparent';
        }}
      >
        {label}
      </div>
    );

    return (
      <>
        {loadingRow('state')}
        {sourceErrorRow('physical', '物理状态')}
        {sourceErrorRow('ledger', '状态账')}
        {physicalEmpty && ledgerEmpty &&
          noteRow('暂无状态记录，写完一章后在状态账抽屉结算/抽取沉淀', { label: '打开状态账', onClick: onOpenStateDelta })}
        {/* 一账一行：物理增量（境界/伤势/道具）与故事状态账（实体/待确认）合并展示，
            整行点开状态账抽屉（结算+伤势物品两页签）；伏笔只在 05 节点，不在此重复计数 */}
        {(physical.state === 'ready' || ledger.state === 'ready') && !(physicalEmpty && ledgerEmpty) &&
          countRow(
            [
              '状态账',
              physical.state === 'ready' ? `境界 ${realms} · 伤势 ${injuries} · 道具 ${inventory.length}（已损毁 ${consumed}）` : null,
              ledger.state === 'ready' && ov ? `实体 ${ov.entities} · 待确认 ${ov.pending_changes}` : null,
            ].filter(Boolean).join(' · '),
            onOpenStateDelta,
            injuries > 0 || (ov?.pending_changes ?? 0) > 0,
          )}
      </>
    );
  };

  const renderForeshadow = () => {
    const hits = searchHits('foreshadow');
    const all = hits ?? sources.foreshadow.leaves;
    const open = all.filter((l) => !isForeshadowResolved(l.raw));
    const resolved = all.filter((l) => isForeshadowResolved(l.raw));
    const health = sources.lifecycle.state === 'ready' ? sources.lifecycle.payload : null;
    return (
      <>
        {loadingRow('foreshadow')}
        {sourceErrorRow('foreshadow', '伏笔')}
        {health && typeof health.score === 'number' &&
          noteRow(
            `伏笔健康 ${health.score} 分${health.dormant_count ? ` · 沉睡 ${health.dormant_count} 条` : ''}（创作库）`,
          )}
        {sources.foreshadow.state === 'ready' && all.length === 0 &&
          noteRow(searching ? '无匹配的伏笔' : '暂无伏笔（创作库）',
            searching ? undefined : { label: '新增伏笔', onClick: () => onCreateEntitySink('foreshadow') })}
        {open.map((l) => leafRow('foreshadow', l))}
        {resolved.length > 0 && (
          <>
            {groupRow(`已回收/已弃 ${resolved.length}`, resolvedOpen || searching, () =>
              setResolvedOpen((v) => !v),
            )}
            {(resolvedOpen || searching) && resolved.map((l) => leafRow('foreshadow', l))}
          </>
        )}
      </>
    );
  };

  const renderNodeBody = (node: MaterialNodeKey) => {
    switch (node) {
      case 'outline':
        return renderOutline();
      case 'world':
        return renderWorld();
      case 'characters':
        return renderCharacters();
      case 'state':
        return renderState();
      case 'foreshadow':
        return renderForeshadow();
      default:
        return null;
    }
  };

  /* 搜索时自动展开命中节点；无命中节点折叠并在展开区显示「无匹配」（04 状态不参与搜索） */
  const isNodeOpen = (node: MaterialNodeKey): boolean => {
    if (searching) {
      if (node === 'state') return false;
      const hits = searchHits(node);
      return !!hits && hits.length > 0;
    }
    return expanded === node;
  };

  return (
    <div data-testid="work-materials-tree" style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <div style={{ padding: '2px 10px 8px', flexShrink: 0 }}>
        <Input
          size="small"
          allowClear
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setKeyword('');
          }}
          placeholder="搜索资料（大纲/设定/人物/伏笔…）"
          prefix={<SearchOutlined style={{ color: theme.textTertiary, fontSize: 12 }} />}
          aria-label="搜索作品资料"
        />
      </div>
      {/* 三图常驻直达：不展开任何节点就能看见（此前人物图谱藏在人物节点
          展开后最底部、地图/时间线只在工具菜单里，用户两次找不到）。
          单一入口：人物节点底部旧小字链接已删，只留这一排。 */}
      <div
        data-testid="material-graph-entries"
        style={{ display: 'flex', gap: 6, padding: '0 10px 8px', flexShrink: 0 }}
      >
        {(
          [
            {
              testId: 'material-graph-characters',
              label: '人物图谱',
              icon: <BranchesOutlined style={{ fontSize: 15 }} />,
              onClick: () => onOpenOutlinePanel('character', { viewMode: 'canvas' }),
            },
            {
              testId: 'material-graph-map',
              label: '世界观地图',
              icon: <EnvironmentOutlined style={{ fontSize: 15 }} />,
              onClick: () => onOpenWorldTimeline('map'),
            },
            {
              testId: 'material-graph-timeline',
              label: '时间线',
              icon: <ClockCircleOutlined style={{ fontSize: 15 }} />,
              onClick: () => onOpenWorldTimeline('timeline'),
            },
          ] as const
        ).map((entry) => (
          <button
            key={entry.testId}
            type="button"
            data-testid={entry.testId}
            aria-label={entry.label}
            title={novelId ? entry.label : '未关联作品，暂无资料'}
            disabled={!novelId}
            onClick={entry.onClick}
            style={{
              flex: 1,
              minWidth: 0,
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              gap: 3,
              padding: '7px 2px 6px',
              border: `1px solid ${theme.border}`,
              borderRadius: 8,
              background: theme.cardBg,
              color: novelId ? theme.accent : theme.textTertiary,
              cursor: novelId ? 'pointer' : 'default',
              fontSize: 11.5,
              lineHeight: 1.2,
              whiteSpace: 'nowrap',
            }}
            onMouseEnter={(e) => {
              if (novelId) (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
            }}
            onMouseLeave={(e) => {
              (e.currentTarget as HTMLElement).style.background = theme.cardBg;
            }}
          >
            {entry.icon}
            <span style={{ color: novelId ? theme.textPrimary : theme.textTertiary }}>
              {entry.label}
            </span>
          </button>
        ))}
      </div>
      <div style={{ overflowY: 'auto', minHeight: 0, paddingBottom: 12 }}>
        {!novelId && noteRow('未关联作品，暂无资料')}
        {novelId &&
          NODE_DEFS.map(({ key, code, title }) => {
            const open = isNodeOpen(key);
            const create = createAction(key);
            const badge = badgeFor(key);
            const warnBadge = key === 'state' && badge.startsWith('待确认');
            return (
              <div key={key}>
                <div
                  data-testid={`material-node-${key}`}
                  role="button"
                  tabIndex={0}
                  aria-expanded={open}
                  onClick={() => {
                    if (searching) return;
                    // 大纲行是唯一入口：点行直达右栏管理页，不在左栏展开条目
                    if (key === 'outline') onOpenOutlinePanel('outline');
                    else toggleNode(key);
                  }}
                  onKeyDown={(e) => {
                    if (e.key !== 'Enter' || searching) return;
                    if (key === 'outline') onOpenOutlinePanel('outline');
                    else toggleNode(key);
                  }}
                  onMouseEnter={() => setHoverNode(key)}
                  onMouseLeave={() => setHoverNode(null)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 5,
                    padding: '6px 10px',
                    cursor: 'pointer',
                    borderRadius: 6,
                    background: open ? theme.activeBg : 'transparent',
                    minWidth: 0,
                  }}
                >
                  {key === 'outline' && !searching ? (
                    <button
                      type="button"
                      aria-label={open ? '收起三层细纲' : '展开三层细纲'}
                      title="三层细纲"
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleNode(key);
                      }}
                      style={{
                        border: 'none', background: 'transparent', cursor: 'pointer',
                        padding: '2px 3px', display: 'inline-flex', alignItems: 'center', flexShrink: 0,
                      }}
                    >
                      <RightOutlined
                        style={{
                          fontSize: 9,
                          color: theme.textTertiary,
                          transition: 'transform 0.15s',
                          transform: open ? 'rotate(90deg)' : 'none',
                        }}
                      />
                    </button>
                  ) : (
                    <RightOutlined
                      style={{
                        fontSize: 9,
                        color: theme.textTertiary,
                        transition: 'transform 0.15s',
                        transform: open ? 'rotate(90deg)' : 'none',
                        flexShrink: 0,
                      }}
                    />
                  )}
                  <span style={{ fontSize: 11, color: theme.textTertiary, fontVariantNumeric: 'tabular-nums' }}>
                    {code}
                  </span>
                  <span
                    style={{
                      fontSize: 13,
                      fontWeight: 600,
                      color: theme.textPrimary,
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {title}
                  </span>
                  {nodeLoading(key) && searching ? (
                    <Spin size="small" style={{ marginLeft: 'auto' }} />
                  ) : (
                    badge && (
                      <span
                        style={{
                          marginLeft: 'auto',
                          fontSize: 11,
                          color: warnBadge
                            ? 'var(--ds-status-warning-fg, var(--ds-warning))'
                            : theme.textTertiary,
                          whiteSpace: 'nowrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                        }}
                      >
                        {badge}
                      </span>
                    )
                  )}
                  {create && hoverNode === key && (
                    <button
                      type="button"
                      aria-label={`新建${title}`}
                      title={`新建${title}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        create();
                      }}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: theme.accent,
                        cursor: 'pointer',
                        padding: '0 2px',
                        display: 'inline-flex',
                        alignItems: 'center',
                        flexShrink: 0,
                      }}
                    >
                      <PlusOutlined style={{ fontSize: 12 }} />
                    </button>
                  )}
                </div>
                {open && <div style={{ paddingBottom: 4 }}>{renderNodeBody(key)}</div>}
                {searching && !open && key !== 'state' && (
                  <div style={{ padding: '0 10px 4px 30px', fontSize: 11, color: theme.textTertiary }}>
                    {nodeLoading(key) ? '加载中…' : '无匹配'}
                  </div>
                )}
              </div>
            );
          })}
      </div>
    </div>
  );
}
