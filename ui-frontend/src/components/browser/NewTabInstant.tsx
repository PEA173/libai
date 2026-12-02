/**
 * NewTabInstant.tsx — 对标 Edge / Chrome 的现代化新标签页 (起始页)
 *
 * 1. 0ms 本地秒开，不依赖 Chromium 首帧往返延迟
 * 2. 搜索引擎**可配置**（增 / 删 / 改 / 排序 / 设为默认，落本地），出厂给必应/百度/谷歌/GitHub/知乎
 * 3. 常用网站磁贴（支持一键添加捷径、删除磁贴）
 * 4. 最近浏览快捷启动（可单条删除、可清空、同一网址只留一条）
 * 5. 创作者灵感箴言卡片
 *
 * T-448 的两处根因都在这个文件里，改法写在这里免得再长回去：
 *   · 搜索原来是「引擎前缀 + 按引擎 if 分支」，引擎一多就不生效；现在只有一条
 *     URL 模板（见 searchEngines.ts），搜索 = 把关键词 encodeURIComponent 后塞进 %s；
 *   · 最近浏览原来只能看不能删，且同一网址超过 1 小时会记两条，于是出现重复胶囊。
 */

import { useEffect, useState, type CSSProperties } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { Button, Input, Modal, Tooltip, message } from 'antd';
import {
  PlusOutlined,
  SearchOutlined,
  CloseOutlined,
  HistoryOutlined,
  BulbOutlined,
  SettingOutlined,
} from '@ant-design/icons';
import {
  BROWSER_ENGINE_FALLBACK_NOTICE,
  BROWSER_ENGINE_MANAGE,
  BROWSER_START_PAGE_NAME,
  BROWSER_START_RECENT,
  BROWSER_START_RECENT_CLEAR,
  BROWSER_START_RECENT_CLEAR_CANCEL,
  BROWSER_START_RECENT_CLEAR_CONFIRM,
  BROWSER_START_RECENT_DELETE,
  BROWSER_START_SEARCH_PLACEHOLDER,
  BROWSER_START_SHORTCUTS,
} from '@/design-system/copy/plainCopy';
import {
  BROWSER_SHORTCUTS_CHANGED_EVENT,
  BROWSER_HISTORY_CHANGED_EVENT,
  clearHistory,
  dedupeHistoryByUrl,
  readShortcuts,
  readHistory,
  removeHistoryUrl,
  writeShortcuts,
  dispatchShortcutsChanged,
  shortcutGlyph,
  shortcutColorFor,
  normalizeShortcutUrl,
  type BrowserShortcut,
  type BrowserHistoryItem,
} from './browserEvents';
import {
  BROWSER_SEARCH_ENGINES_CHANGED_EVENT,
  FALLBACK_SEARCH_ENGINE,
  readDefaultEngineId,
  readSearchEngines,
  resolveActiveEngine,
  resolveNavigationInput,
  writeDefaultEngineId,
  writeSearchEngines,
  type SearchEngine,
} from './searchEngines';
import SearchEngineManager from './SearchEngineManager';

const FONT =
  '"Microsoft YaHei", "PingFang SC", "Segoe UI", system-ui, -apple-system, sans-serif';

/** 起始页「最近浏览」只显示前 5 条（T-341）：数据仍来自真实历史，没有就不渲染这一块 */
const RECENT_LIMIT = 5;

export interface NewTabInstantProps {
  /** 搜索框回车：与地址栏同一套解析（父级用同一份引擎配置构造搜索网址） */
  onSearch: (text: string) => void;
  /** 点击磁贴或历史：直接导航到该网址 */
  onOpen: (url: string) => void;
}

const WRITING_SPARKS = [
  '笔耕不辍，字字生花；灵感常在，篇篇锦绣。',
  '真正的故事往往诞生于一个意料之外的抉择。',
  '每个角色的动机，都源自其内心最渴望与最恐惧之物。',
  '让伏笔如草蛇灰线，延宕千里而终有回响。',
  '高潮的情绪张力，来自于前期层层铺垫的因果必然。',
];

export default function NewTabInstant({ onSearch, onOpen }: NewTabInstantProps) {
  const [q, setQ] = useState('');
  const [engineList, setEngineList] = useState<SearchEngine[]>(() => readSearchEngines());
  const [defaultEngineId, setDefaultEngineId] = useState<string>(() => readDefaultEngineId());
  const [engineManagerOpen, setEngineManagerOpen] = useState(false);
  const [hoverTile, setHoverTile] = useState<string | null>(null);
  const [hoverRecent, setHoverRecent] = useState<string | null>(null);
  const [confirmClearRecent, setConfirmClearRecent] = useState(false);
  const [tiles, setTiles] = useState<BrowserShortcut[]>(() => readShortcuts());
  const [recentHistory, setRecentHistory] = useState<BrowserHistoryItem[]>(() =>
    dedupeHistoryByUrl(readHistory()).slice(0, RECENT_LIMIT),
  );

  // 添加捷径弹窗
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [newUrl, setNewUrl] = useState('');

  // 灵感微词
  const [sparkIndex] = useState(() => Math.floor(Math.random() * WRITING_SPARKS.length));

  const activeEngine = resolveActiveEngine(engineList, defaultEngineId);
  /** 引擎表为空时界面仍要有一个能点的胶囊：兜底必应，并明说这是兜底 */
  const shownEngines = engineList.length > 0 ? engineList : [FALLBACK_SEARCH_ENGINE];

  useEffect(() => {
    const refreshTiles = () => setTiles(readShortcuts());
    const refreshHistory = () =>
      setRecentHistory(dedupeHistoryByUrl(readHistory()).slice(0, RECENT_LIMIT));
    const refreshEngines = () => {
      setEngineList(readSearchEngines());
      setDefaultEngineId(readDefaultEngineId());
    };

    window.addEventListener(BROWSER_SHORTCUTS_CHANGED_EVENT, refreshTiles);
    window.addEventListener(BROWSER_HISTORY_CHANGED_EVENT, refreshHistory);
    window.addEventListener(BROWSER_SEARCH_ENGINES_CHANGED_EVENT, refreshEngines);
    window.addEventListener('storage', refreshTiles);
    window.addEventListener('storage', refreshHistory);
    window.addEventListener('storage', refreshEngines);

    return () => {
      window.removeEventListener(BROWSER_SHORTCUTS_CHANGED_EVENT, refreshTiles);
      window.removeEventListener(BROWSER_HISTORY_CHANGED_EVENT, refreshHistory);
      window.removeEventListener(BROWSER_SEARCH_ENGINES_CHANGED_EVENT, refreshEngines);
      window.removeEventListener('storage', refreshTiles);
      window.removeEventListener('storage', refreshHistory);
      window.removeEventListener('storage', refreshEngines);
    };
  }, []);

  /** 选引擎 = 选默认引擎并**立刻落库**：地址栏和新标签页读的是同一份配置 */
  const selectEngine = (id: string) => {
    setDefaultEngineId(id);
    writeDefaultEngineId(id);
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const text = q.trim();
    if (!text) return;

    // 统一解析（与地址栏、桌面壳同一个函数）：像网址就开，否则用当前引擎搜
    const outcome = resolveNavigationInput(text, engineList, defaultEngineId);
    if (outcome.kind === 'url') {
      onOpen(outcome.target);
      return;
    }
    if (outcome.kind === 'search') {
      // 交给父级用同一份引擎配置构造搜索网址（地址栏走的也是这条）
      onSearch(text);
    }
  };

  const handleSaveEngines = (next: SearchEngine[], nextDefaultId: string) => {
    if (!writeSearchEngines(next)) {
      message.error('保存失败，请稍后再试');
      return;
    }
    writeDefaultEngineId(nextDefaultId);
    setEngineList(next);
    setDefaultEngineId(nextDefaultId);
    setEngineManagerOpen(false);
    message.success('搜索引擎已更新');
  };

  const handleDeleteRecent = (url: string) => {
    removeHistoryUrl(url);
    setRecentHistory((cur) => cur.filter((item) => item.url !== url));
    message.success('已移除这条记录');
  };

  const handleClearRecent = () => {
    clearHistory();
    setRecentHistory([]);
    setConfirmClearRecent(false);
    message.success('已清空最近浏览');
  };

  const handleAddShortcut = () => {
    const title = newName.trim();
    const raw = newUrl.trim();
    if (!raw) {
      message.warning('请输入网址');
      return;
    }
    const cleanUrl = normalizeShortcutUrl(raw);
    if (!cleanUrl) {
      message.error('无效的网址格式，请输入完整的域名（例如 baidu.com）');
      return;
    }

    const next: BrowserShortcut[] = [
      ...tiles.filter((t) => t.url !== cleanUrl),
      {
        name: title || cleanUrl.replace(/^https?:\/\//, '').split('/')[0],
        url: cleanUrl,
        color: shortcutColorFor(cleanUrl),
      },
    ];

    if (writeShortcuts(next)) {
      setTiles(next);
      dispatchShortcutsChanged();
      setAddModalOpen(false);
      setNewName('');
      setNewUrl('');
      message.success('已添加快捷网站');
    } else {
      message.error('保存失败');
    }
  };

  const handleDeleteShortcut = (url: string) => {
    const next = tiles.filter((t) => t.url !== url);
    if (writeShortcuts(next)) {
      setTiles(next);
      dispatchShortcutsChanged();
      message.success('已移除快捷方式');
    }
  };

  const tileStyle = (url: string): CSSProperties => ({
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: 8,
    padding: '10px 4px',
    borderRadius: 12,
    textDecoration: 'none',
    color: 'inherit',
    position: 'relative',
    background: hoverTile === url ? 'var(--ds-surface-hover)' : 'var(--ds-field-bg)',
    border: '1px solid var(--ds-border)',
    transition: 'all 0.2s',
  });

  return (
    <div
      data-testid="browser-start-page"
      data-start-page="1"
      role="region"
      aria-label={BROWSER_START_PAGE_NAME}
      style={{
        position: 'absolute',
        inset: 0,
        zIndex: DS_Z.base,
        background: 'var(--ds-canvas)',
        color: 'var(--ds-text-primary)',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        // 手机矮视口下内容超高时，justify-content:center 会把溢出顶边裁掉且滚不到；
        // 改用 main 的 margin:auto 居中——有空间时居中，没空间时自然从顶部排布可滚动
        fontFamily: FONT,
        WebkitFontSmoothing: 'antialiased',
        overflowY: 'auto',
        padding: '40px 16px',
      }}
    >
      <main style={{ width: 'min(720px, 90%)', textAlign: 'center', margin: 'auto', padding: '24px 0' }}>
        {/* 顶部标题与时钟问候 */}
        <div style={{ marginBottom: 28 }}>
          <div
            style={{
              fontSize: 26,
              fontWeight: 700,
              letterSpacing: '-0.5px',
              color: 'var(--ds-text-primary)',
              marginBottom: 6,
            }}
          >
            探索与创作
          </div>
          <div
            style={{
              fontSize: 13,
              color: 'var(--ds-text-tertiary)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 6,
            }}
          >
            <BulbOutlined style={{ color: 'var(--ds-warning)' }} />
            <span>{WRITING_SPARKS[sparkIndex]}</span>
          </div>
        </div>

        {/* 搜索引擎药丸栏 + 管理入口（T-448：引擎可增删，不再是写死的五个） */}
        <div
          data-testid="browser-start-engines"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            padding: '3px 4px',
            background: 'var(--ds-canvas-secondary)',
            borderRadius: 20,
            marginBottom: 16,
          }}
        >
          {shownEngines.map((eng) => (
            <button
              key={eng.id}
              type="button"
              data-testid="browser-start-engine"
              data-engine-id={eng.id}
              data-engine-active={activeEngine.id === eng.id ? '1' : '0'}
              onClick={() => selectEngine(eng.id)}
              style={{
                border: 0,
                outline: 0,
                cursor: 'pointer',
                padding: '4px 14px',
                borderRadius: 16,
                fontSize: 12,
                fontWeight: activeEngine.id === eng.id ? 600 : 400,
                background: activeEngine.id === eng.id ? 'var(--ds-surface)' : 'transparent',
                color:
                  activeEngine.id === eng.id
                    ? 'var(--ds-primary)'
                    : 'var(--ds-text-secondary)',
                boxShadow: activeEngine.id === eng.id ? 'var(--ds-shadow-subtle)' : 'none',
                transition: 'all 0.15s',
              }}
            >
              {eng.label}
            </button>
          ))}

          <Tooltip title={BROWSER_ENGINE_MANAGE}>
            <button
              type="button"
              data-testid="browser-start-engine-manage"
              aria-label={BROWSER_ENGINE_MANAGE}
              title={BROWSER_ENGINE_MANAGE}
              onClick={() => setEngineManagerOpen(true)}
              style={{
                border: 0,
                outline: 0,
                cursor: 'pointer',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 26,
                height: 22,
                borderRadius: 12,
                padding: 0,
                background: 'transparent',
                color: 'var(--ds-text-tertiary)',
              }}
            >
              <SettingOutlined style={{ fontSize: 12 }} />
            </button>
          </Tooltip>
        </div>

        {engineList.length === 0 && (
          <div
            data-testid="browser-start-engine-fallback"
            style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 12 }}
          >
            {BROWSER_ENGINE_FALLBACK_NOTICE}
          </div>
        )}

        {/* 主搜索框 (对标 Chrome / Edge 统一输入) */}
        <form
          onSubmit={handleSearchSubmit}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 12,
            height: 52,
            padding: '0 20px',
            background: 'var(--ds-surface)',
            border: '1px solid var(--ds-border)',
            borderRadius: 999,
            boxShadow: 'var(--ds-shadow-card)',
            transition: 'box-shadow 0.2s, border-color 0.2s',
          }}
        >
          <SearchOutlined style={{ fontSize: 18, color: 'var(--ds-text-tertiary)' }} />
          <input
            data-testid="browser-start-search"
            aria-label={BROWSER_START_SEARCH_PLACEHOLDER}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={BROWSER_START_SEARCH_PLACEHOLDER}
            autoComplete="off"
            style={{
              flex: 1,
              minWidth: 0,
              height: '100%',
              border: 0,
              outline: 0,
              background: 'transparent',
              fontSize: 15,
              color: 'var(--ds-text-primary, inherit)',
            }}
          />
          {q && (
            <Button
              type="text"
              size="small"
              icon={<CloseOutlined style={{ fontSize: 11 }} />}
              onClick={() => setQ('')}
              style={{ width: 24, height: 24, padding: 0 }}
            />
          )}
          <Button
            type="primary"
            shape="round"
            size="small"
            onClick={handleSearchSubmit}
            style={{ padding: '0 16px', height: 32 }}
          >
            搜索
          </Button>
        </form>

        {/* 常用网站磁贴网格 */}
        <nav
          data-testid="browser-start-shortcuts"
          aria-label={BROWSER_START_SHORTCUTS}
          style={{
            marginTop: 36,
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(96px, 1fr))',
            gap: '16px 12px',
          }}
        >
          {tiles.map((t) => (
            <div
              key={t.url}
              onMouseEnter={() => setHoverTile(t.url)}
              onMouseLeave={() => setHoverTile(null)}
              style={{ position: 'relative' }}
            >
              <a
                data-testid="browser-start-tile"
                data-tile-url={t.url}
                href={t.url}
                onClick={(e) => {
                  e.preventDefault();
                  onOpen(t.url);
                }}
                style={tileStyle(t.url)}
              >
                <span
                  style={{
                    width: 44,
                    height: 44,
                    borderRadius: '50%',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    fontSize: 18,
                    fontWeight: 600,
                    color: 'var(--ds-text-inverse)',
                    background: t.color,
                    boxShadow: 'var(--ds-shadow-card)',
                  }}
                >
                  {shortcutGlyph(t.name)}
                </span>
                <span
                  style={{
                    fontSize: 12,
                    color: 'var(--ds-text-secondary)',
                    maxWidth: 88,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={t.name}
                >
                  {t.name}
                </span>
              </a>

              {/* 悬停删除快捷按钮 */}
              {hoverTile === t.url && (
                <Tooltip title="移除此快捷方式">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleDeleteShortcut(t.url);
                    }}
                    style={{
                      position: 'absolute',
                      top: 4,
                      right: 4,
                      border: 0,
                      outline: 0,
                      background: 'var(--ds-scrim)',
                      color: 'var(--ds-text-inverse)',
                      width: 18,
                      height: 18,
                      borderRadius: '50%',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      padding: 0,
                    }}
                  >
                    <CloseOutlined style={{ fontSize: 9 }} />
                  </button>
                </Tooltip>
              )}
            </div>
          ))}

          {/* 添加快捷方式卡片 */}
          <div
            onClick={() => setAddModalOpen(true)}
            style={{
              ...tileStyle('__add__'),
              cursor: 'pointer',
              borderStyle: 'dashed',
            }}
          >
            <span
              style={{
                width: 44,
                height: 44,
                borderRadius: '50%',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                fontSize: 18,
                color: 'var(--ds-text-tertiary)',
                background: 'var(--ds-field-bg)',
              }}
            >
              <PlusOutlined />
            </span>
            <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>添加捷径</span>
          </div>
        </nav>

        {/* 最近浏览快捷小胶囊（T-448：每条可删、可清空、同一网址只留一条） */}
        {recentHistory.length > 0 && (
          <div data-testid="browser-start-recent" style={{ marginTop: 32, textAlign: 'left' }}>
            <div
              style={{
                fontSize: 12,
                fontWeight: 600,
                color: 'var(--ds-text-tertiary)',
                marginBottom: 10,
                display: 'flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              <HistoryOutlined />
              <span>{BROWSER_START_RECENT}</span>
              <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 }}>
                {confirmClearRecent ? (
                  <>
                    <Button
                      size="small"
                      danger
                      type="text"
                      data-testid="browser-start-recent-clear-confirm"
                      onClick={handleClearRecent}
                    >
                      {BROWSER_START_RECENT_CLEAR_CONFIRM}
                    </Button>
                    <Button
                      size="small"
                      type="text"
                      data-testid="browser-start-recent-clear-cancel"
                      onClick={() => setConfirmClearRecent(false)}
                    >
                      {BROWSER_START_RECENT_CLEAR_CANCEL}
                    </Button>
                  </>
                ) : (
                  <Button
                    size="small"
                    type="text"
                    data-testid="browser-start-recent-clear"
                    onClick={() => setConfirmClearRecent(true)}
                  >
                    {BROWSER_START_RECENT_CLEAR}
                  </Button>
                )}
              </span>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {recentHistory.map((item) => (
                <div
                  key={item.url}
                  data-testid="browser-start-recent-item"
                  data-recent-url={item.url}
                  onMouseEnter={() => setHoverRecent(item.url)}
                  onMouseLeave={() => setHoverRecent(null)}
                  style={{ position: 'relative', display: 'inline-flex' }}
                >
                  <button
                    type="button"
                    onClick={() => onOpen(item.url)}
                    style={{
                      border: '1px solid var(--ds-border)',
                      outline: 0,
                      background: 'var(--ds-surface)',
                      color: 'var(--ds-text-secondary)',
                      padding: hoverRecent === item.url ? '4px 24px 4px 10px' : '4px 10px',
                      borderRadius: 14,
                      fontSize: 12,
                      cursor: 'pointer',
                      maxWidth: 220,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      transition: 'all 0.15s',
                    }}
                    title={`${item.title}\n${item.url}`}
                  >
                    {item.title || item.url.replace(/^https?:\/\//, '')}
                  </button>

                  {/* 悬停出现 ✕：删掉后立刻从列表消失并落库（刷新也还在不回来） */}
                  {hoverRecent === item.url && (
                    <Tooltip title={BROWSER_START_RECENT_DELETE}>
                      <button
                        type="button"
                        data-testid="browser-start-recent-delete"
                        aria-label={BROWSER_START_RECENT_DELETE}
                        title={BROWSER_START_RECENT_DELETE}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDeleteRecent(item.url);
                        }}
                        style={{
                          position: 'absolute',
                          top: '50%',
                          right: 6,
                          transform: 'translateY(-50%)',
                          border: 0,
                          outline: 0,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          width: 14,
                          height: 14,
                          padding: 0,
                          borderRadius: 7,
                          background: 'transparent',
                          color: 'var(--ds-text-tertiary)',
                        }}
                      >
                        <CloseOutlined style={{ fontSize: 9 }} />
                      </button>
                    </Tooltip>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </main>

      {/* 添加快捷方式弹窗 */}
      <Modal
        open={addModalOpen}
        onCancel={() => setAddModalOpen(false)}
        onOk={handleAddShortcut}
        title="添加快捷网站"
        okText="添加"
        cancelText="取消"
        width={420}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '12px 0' }}>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4, fontWeight: 500 }}>网站名称</div>
            <Input
              placeholder="例如：百度、起点中文"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              maxLength={24}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, marginBottom: 4, fontWeight: 500 }}>网站地址 (URL)</div>
            <Input
              placeholder="例如：www.baidu.com 或 https://..."
              value={newUrl}
              onChange={(e) => setNewUrl(e.target.value)}
              onPressEnter={handleAddShortcut}
            />
          </div>
        </div>
      </Modal>

      {/* 搜索引擎管理弹层（增 / 删 / 改 / 排序 / 设为默认） */}
      <SearchEngineManager
        open={engineManagerOpen}
        engines={engineList}
        defaultEngineId={activeEngine.id}
        onClose={() => setEngineManagerOpen(false)}
        onSave={handleSaveEngines}
      />
    </div>
  );
}
