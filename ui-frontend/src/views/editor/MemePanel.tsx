/**
 * MemePanel.tsx
 * 侧边栏「热点」Tab 组件
 *
 * 职责：
 * 1. 显示今日 TOP 热门梗列表
 * 2. 按题材分类筛选
 * 3. 收藏/采纳按钮
 * 4. 搜索框
 * 5. 抓取全网热点按钮（手动触发采集）
 * 6. 频率设置面板
 */
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Input,
  List,
  Tag,
  Button,
  Space,
  Typography,
  Empty,
  Spin,
  Tooltip,
  Segmented,
  Badge,
  Popover,
  Slider,
  Switch,
  Divider,
} from 'antd';
import {
  SearchOutlined,
  FireOutlined,
  StarOutlined,
  StarFilled,
  PlusOutlined,
  RiseOutlined,
  TagOutlined,
  CloudSyncOutlined,
  SettingOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { memeApi, type Meme } from '../../api/meme';
import { message } from 'antd';
import { MEME_FREQUENCY_SETTINGS } from '@/design-system/copy/plainCopy';

const { Text } = Typography;

/* ========== 主题配色类型 ========== */
export interface ThemeColors {
  bg: string;
  cardBg: string;
  border: string;
  textPrimary: string;
  textSecondary: string;
  textTertiary: string;
  accent: string;
  hoverBg: string;
  activeBg: string;
}

/* ========== 组件 Props ========== */
export interface MemePanelProps {
  /** 主题配色 */
  theme: ThemeColors;
  /** 是否暗黑模式 */
  isDark: boolean;
  /** 当前小说题材分类（用于默认筛选） */
  defaultGenre?: string;
  /** 采纳梗的回调 */
  onAcceptMeme?: (meme: Meme, adapted?: string) => void;
  /** 当前编辑器内容（用于智能推荐上下文） */
  editorContent?: string;
}

/* ========== 推荐频率设置 ========== */
interface FrequencySetting {
  /** 触发间隔（字数） */
  interval: number;
  /** 是否启用推荐 */
  enabled: boolean;
  /** 每章最多推荐数 */
  maxPerChapter: number;
}

/* ========== 题材分类选项 ========== */
const GENRE_OPTIONS = [
  { label: '全部', value: 'all' },
  { label: '都市', value: 'urban' },
  { label: '玄幻', value: 'fantasy' },
  { label: '仙侠', value: 'xianxia' },
  { label: '科幻', value: 'scifi' },
  { label: '历史', value: 'history' },
  { label: '悬疑', value: 'suspense' },
  { label: '言情', value: 'romance' },
  { label: '游戏', value: 'game' },
];

/* ========== 主组件 ========== */
export default function MemePanel({
  theme: THEME,
  isDark: _isDark,
  defaultGenre = 'all',
  onAcceptMeme,
  editorContent,
}: MemePanelProps) {
  /* ---- 状态 ---- */
  const [activeGenre, setActiveGenre] = useState(defaultGenre);
  const [searchQuery, setSearchQuery] = useState('');
  const [hotMemes, setHotMemes] = useState<Meme[]>([]);
  const [favorites, setFavorites] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [adoptedMemes, setAdoptedMemes] = useState<Set<string>>(new Set());
  const [frequency, setFrequency] = useState<FrequencySetting>({
    interval: 300,
    enabled: true,
    maxPerChapter: 3,
  });
  const [settingsOpen, setSettingsOpen] = useState(false);

  /* ---- 加载热榜数据 ---- */
  const loadHotMemes = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await memeApi.getHotMemes();
      const items = res?.data;
      if (Array.isArray(items) && items.length > 0) {
        setHotMemes(items as Meme[]);
      } else {
        // 数据库为空时显示提示
        setHotMemes([]);
      }
    } catch {
      setHotMemes([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHotMemes();
  }, [loadHotMemes]);

  /* ---- 抓取全网热点 ---- */
  const handleCollect = useCallback(async () => {
    setCollecting(true);
    message.loading({ content: '正在抓取全网热点...', key: 'collect', duration: 0 });
    try {
      // 强制触发采集
      const res: any = await memeApi.collectMemes();
      const items = res?.data;
      if (Array.isArray(items) && items.length > 0) {
        setHotMemes(items as Meme[]);
        message.success({ content: `热点抓取完成！共 ${items.length} 条`, key: 'collect' });
      } else {
        setHotMemes([]);
        message.warning({ content: '数据源暂无更新，请稍后重试', key: 'collect' });
      }
    } catch (err: any) {
      if (err?.code === 'ECONNABORTED' || err?.message?.includes('timeout')) {
        message.error({ content: '抓取超时，部分数据源响应较慢，请稍后重试', key: 'collect' });
      } else {
        message.error({ content: '热点抓取失败，请稍后重试', key: 'collect' });
      }
    } finally {
      setCollecting(false);
    }
  }, []);

  /* ---- 搜索梗 ---- */
  const handleSearch = useCallback(
    async (value: string) => {
      setSearchQuery(value);
      if (!value.trim()) {
        loadHotMemes();
        return;
      }

      setSearchLoading(true);
      try {
        const res: any = await memeApi.searchMemes(value.trim(), activeGenre === 'all' ? undefined : activeGenre);
        const items = res?.data;
        if (Array.isArray(items) && items.length > 0) {
          setHotMemes(items as Meme[]);
        } else {
          setHotMemes([]);
        }
      } catch {
        setHotMemes([]);
      } finally {
        setSearchLoading(false);
      }
    },
    [activeGenre, loadHotMemes]
  );

  /* ---- 筛选后的列表 ---- */
  const filteredMemes = useMemo(() => {
    if (activeGenre === 'all') return hotMemes;
    return hotMemes.filter((m) => m.genre === activeGenre);
  }, [hotMemes, activeGenre]);

  /* ---- 收藏切换 ---- */
  const handleToggleFavorite = useCallback(
    async (meme: Meme, e: React.MouseEvent) => {
      e.stopPropagation();
      const newFavorites = new Set(favorites);
      const isFav = newFavorites.has(meme.id);
      if (isFav) {
        newFavorites.delete(meme.id);
      } else {
        newFavorites.add(meme.id);
      }
      setFavorites(newFavorites);

      try {
        await memeApi.toggleFavorite(meme.id, !isFav);
      } catch {
        // 静默失败
      }
    },
    [favorites]
  );

  /* ---- 采纳梗 ---- */
  const handleAccept = useCallback(
    (meme: Meme) => {
      setAdoptedMemes((prev) => new Set(prev).add(meme.id));
      onAcceptMeme?.(meme, meme.content);
      message.success(`已采纳梗「${meme.title}」`);

      try {
        memeApi.acceptMeme(meme.id, editorContent || '', meme.content);
      } catch {
        // 静默失败
      }
    },
    [onAcceptMeme, editorContent]
  );

  /* ---- 热度颜色 ---- */
  const getHeatColor = (score: number) => {
    if (score >= 9500) return 'var(--ds-error)';
    if (score >= 9000) return 'var(--ds-warning-500)';
    if (score >= 8000) return 'var(--ds-success)';
    return THEME.textTertiary;
  };

  /* ---- 热度排名图标 ---- */
  const getRankBadge = (index: number) => {
    if (index === 0) return <Badge count={1} style={{ backgroundColor: 'var(--ds-error)' }} />;
    if (index === 1) return <Badge count={2} style={{ backgroundColor: 'var(--ds-warning-500)' }} />;
    if (index === 2) return <Badge count={3} style={{ backgroundColor: 'var(--ds-success)' }} />;
    return <span style={{ color: THEME.textTertiary, fontSize: 12, width: 20, textAlign: 'center', display: 'inline-block' }}>{index + 1}</span>;
  };

  /* ---- 频率设置内容 ---- */
  const settingsContent = (
    <div style={{ width: 260, padding: '4px 0' }}>
      <Text style={{ color: THEME.textPrimary, fontSize: 13, fontWeight: 500, display: 'block', marginBottom: 12 }}>
        {MEME_FREQUENCY_SETTINGS}
      </Text>

      <div style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <Text style={{ color: THEME.textSecondary, fontSize: 12 }}>启用智能推荐</Text>
          <Switch
            size="small"
            checked={frequency.enabled}
            onChange={(checked) => setFrequency(prev => ({ ...prev, enabled: checked }))}
          />
        </div>
      </div>

      <div style={{ marginBottom: 16 }}>
        <Text style={{ color: THEME.textSecondary, fontSize: 12, display: 'block', marginBottom: 8 }}>
          触发间隔：每 {frequency.interval} 字
        </Text>
        <Slider
          min={100}
          max={1000}
          step={100}
          value={frequency.interval}
          onChange={(val) => setFrequency(prev => ({ ...prev, interval: val }))}
          style={{ margin: '0 4px' }}
        />
      </div>

      <div style={{ marginBottom: 16 }}>
        <Text style={{ color: THEME.textSecondary, fontSize: 12, display: 'block', marginBottom: 8 }}>
          每章最多推荐：{frequency.maxPerChapter} 个
        </Text>
        <Slider
          min={1}
          max={10}
          step={1}
          value={frequency.maxPerChapter}
          onChange={(val) => setFrequency(prev => ({ ...prev, maxPerChapter: val }))}
          style={{ margin: '0 4px' }}
        />
      </div>

      <Divider style={{ margin: '12px 0' }} />

      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Text style={{ color: THEME.textTertiary, fontSize: 11 }}>
          设置将自动保存
        </Text>
        <Button
          type="link"
          size="small"
          onClick={() => setSettingsOpen(false)}
          style={{ fontSize: 11, padding: 0 }}
        >
          完成
        </Button>
      </div>
    </div>
  );

  return (
    <div
      style={{
        flex: 1,
        overflow: 'auto',
        display: 'flex',
        flexDirection: 'column',
        background: THEME.bg,
      }}
    >
      {/* --- 搜索框 --- */}
      <div style={{ padding: '12px 12px 8px' }}>
        <Input
          prefix={<SearchOutlined style={{ color: THEME.textTertiary }} />}
          placeholder="搜索热梗..."
          allowClear
          value={searchQuery}
          onChange={(e) => handleSearch(e.target.value)}
          style={{
            background: THEME.cardBg,
            borderColor: THEME.border,
            color: THEME.textPrimary,
            borderRadius: 8,
          }}
        />
      </div>

      {/* --- 题材分类筛选 --- */}
      <div style={{ padding: '0 12px 8px' }}>
        <Segmented
          value={activeGenre}
          onChange={(val) => setActiveGenre(val as string)}
          options={GENRE_OPTIONS}
          size="small"
          style={{
            background: THEME.cardBg,
          }}
        />
      </div>

      {/* --- 操作栏：抓取全网热点 + 频率设置 --- */}
      <div style={{ padding: '0 12px 8px', display: 'flex', gap: 8 }}>
        <Button
          type="primary"
          icon={<CloudSyncOutlined />}
          onClick={handleCollect}
          loading={collecting}
          size="small"
          style={{
            flex: 1,
            background: collecting ? undefined : 'var(--ds-error)',
            borderColor: collecting ? undefined : 'var(--ds-error)',
          }}
        >
          {collecting ? '抓取中...' : '抓取全网热点'}
        </Button>
        <Popover
          content={settingsContent}
          trigger="click"
          open={settingsOpen}
          onOpenChange={setSettingsOpen}
          placement="bottomRight"
        >
          {/* tooltip 与弹层标题共用一份常量（T-224）：同一弹层不许两个名字 */}
          <Tooltip title={MEME_FREQUENCY_SETTINGS}>
            <Button
              icon={<SettingOutlined />}
              size="small"
              style={{
                borderColor: THEME.border,
                color: THEME.textSecondary,
              }}
            />
          </Tooltip>
        </Popover>
      </div>

      {/* --- 列表标题 --- */}
      <div
        style={{
          padding: '8px 12px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          borderBottom: `1px solid ${THEME.border}`,
        }}
      >
        <Space size={4} align="center">
          <FireOutlined style={{ color: 'var(--ds-error)', fontSize: 14 }} />
          <Text style={{ color: THEME.textPrimary, fontSize: 13, fontWeight: 500 }}>
            今日热榜
          </Text>
        </Space>
        <Space size={8}>
          <Text style={{ color: THEME.textTertiary, fontSize: 11 }}>
            共 {filteredMemes.length} 个
          </Text>
          <Tooltip title="刷新">
            <Button
              type="text"
              size="small"
              icon={<ReloadOutlined style={{ fontSize: 12 }} />}
              onClick={loadHotMemes}
              loading={loading}
              style={{ width: 20, height: 20, minWidth: 20 }}
            />
          </Tooltip>
        </Space>
      </div>

      {/* --- 热梗列表 --- */}
      <div style={{ flex: 1, overflow: 'auto', padding: '0 8px' }}>
        {loading || searchLoading ? (
          <div style={{ textAlign: 'center', padding: '40px 0' }}>
            <Spin size="small" />
            <Text style={{ color: THEME.textTertiary, fontSize: 12, display: 'block', marginTop: 8 }}>
              {collecting ? '正在抓取全网热点...' : '加载中...'}
            </Text>
          </div>
        ) : filteredMemes.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '40px 20px' }}>
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                <span style={{ color: THEME.textTertiary }}>
                  暂无热梗数据
                </span>
              }
            />
            <Button
              type="primary"
              icon={<CloudSyncOutlined />}
              onClick={handleCollect}
              loading={collecting}
              size="small"
              style={{ marginTop: 12, background: 'var(--ds-error)', borderColor: 'var(--ds-error)' }}
            >
              立即抓取全网热点
            </Button>
          </div>
        ) : (
          <List
            dataSource={filteredMemes}
            renderItem={(meme, index) => (
              <List.Item
                key={meme.id}
                style={{
                  padding: '10px 8px',
                  borderBottom: `1px solid ${THEME.border}`,
                  cursor: 'pointer',
                  transition: 'all 0.2s',
                  borderRadius: 6,
                  marginBottom: 4,
                }}
                onMouseEnter={(e) => {
                  (e.currentTarget as HTMLElement).style.background = THEME.hoverBg;
                }}
                onMouseLeave={(e) => {
                  (e.currentTarget as HTMLElement).style.background = 'transparent';
                }}
                actions={[
                  <Tooltip title={favorites.has(meme.id) ? '取消收藏' : '收藏'}>
                    <Button
                      type="text"
                      size="small"
                      icon={
                        favorites.has(meme.id) ? (
                          <StarFilled style={{ color: 'var(--ds-warning-500)', fontSize: 14 }} />
                        ) : (
                          <StarOutlined style={{ color: THEME.textTertiary, fontSize: 14 }} />
                        )
                      }
                      onClick={(e) => handleToggleFavorite(meme, e)}
                      style={{ width: 28, height: 28, minWidth: 28 }}
                    />
                  </Tooltip>,
                  <Tooltip title="采纳">
                    <Button
                      type="text"
                      size="small"
                      icon={<PlusOutlined style={{ color: adoptedMemes.has(meme.id) ? 'var(--ds-success)' : THEME.accent, fontSize: 14 }} />}
                      onClick={() => handleAccept(meme)}
                      disabled={adoptedMemes.has(meme.id)}
                      style={{ width: 28, height: 28, minWidth: 28 }}
                    />
                  </Tooltip>,
                ]}
              >
                <List.Item.Meta
                  avatar={
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', width: 24 }}>
                      {getRankBadge(index)}
                    </div>
                  }
                  title={
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                      <Text
                        style={{
                          color: THEME.textPrimary,
                          fontSize: 13,
                          fontWeight: 500,
                        }}
                      >
                        {meme.title}
                      </Text>
                      <Space size={2}>
                        {meme.tags?.map((tag) => (
                          <Tag
                            key={tag}
                            color="transparent"
                            style={{
                              color: THEME.accent,
                              borderColor: 'var(--ds-brand-200)',
                              fontSize: 10,
                              borderRadius: 8,
                              padding: '0 4px',
                              margin: 0,
                            }}
                          >
                            {tag}
                          </Tag>
                        ))}
                      </Space>
                    </div>
                  }
                  description={
                    <div>
                      <Text
                        style={{
                          color: THEME.textSecondary,
                          fontSize: 12,
                          lineHeight: 1.5,
                          display: 'block',
                          marginBottom: 4,
                        }}
                      >
                        {meme.content}
                      </Text>
                      <Space size={12}>
                        <span style={{ color: getHeatColor(meme.heatScore), fontSize: 11 }}>
                          <RiseOutlined style={{ fontSize: 10, marginRight: 2 }} />
                          {meme.heatScore?.toLocaleString()}
                        </span>
                        <span style={{ color: THEME.textTertiary, fontSize: 11 }}>
                          <TagOutlined style={{ fontSize: 10, marginRight: 2 }} />
                          {GENRE_OPTIONS.find((g) => g.value === meme.genre)?.label || meme.genre}
                        </span>
                        <span style={{ color: THEME.textTertiary, fontSize: 11 }}>
                          来源：{meme.source}
                        </span>
                      </Space>
                    </div>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </div>

      {/* --- 底部提示 --- */}
      <div
        style={{
          padding: '8px 12px',
          borderTop: `1px solid ${THEME.border}`,
          background: THEME.cardBg,
        }}
      >
        <Text style={{ color: THEME.textTertiary, fontSize: 11, lineHeight: 1.5 }}>
          <FireOutlined style={{ color: 'var(--ds-error)', marginRight: 4 }} />
          点击「抓取全网热点」获取最新热搜，点击「+」可将梗插入编辑器
        </Text>
      </div>
    </div>
  );
}
