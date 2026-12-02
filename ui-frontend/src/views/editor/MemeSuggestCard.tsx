/**
 * MemeSuggestCard.tsx
 * 推荐卡片组件 —— 右下角弹出轻量提示
 *
 * 职责：
 * 1. 显示检测到的剧情类型
 * 2. 推荐 2-3 个梗，每个有[采纳]按钮
 * 3. [换一批] [忽略此类] [频率设置]
 * 4. 5 秒自动收起
 */
import { useState, useEffect, useCallback, useRef } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  Card,
  Button,
  Space,
  Typography,
  Tag,
  Tooltip,
  Slider,
  Popover,
} from 'antd';
import {
  CloseOutlined,
  ReloadOutlined,
  SettingOutlined,
  CheckOutlined,
  BulbOutlined,
  EyeInvisibleOutlined,
} from '@ant-design/icons';
import { memeApi, type Meme, type MemeSuggestion } from '../../api/meme';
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
export interface MemeSuggestCardProps {
  /** 主题配色 */
  theme: ThemeColors;
  /** 是否暗黑模式 */
  isDark: boolean;
  /** 当前编辑器内容 */
  editorContent: string;
  /** 当前小说题材 */
  genre?: string;
  /** 采纳梗的回调 */
  onAcceptMeme?: (meme: Meme, adapted?: string) => void;
  /** 关闭回调 */
  onClose?: () => void;
  /** 是否可见（由父组件控制） */
  visible: boolean;
}

/* ========== 推荐频率设置 ========== */
interface FrequencySetting {
  /** 触发间隔（字数） */
  interval: number;
  /** 是否启用推荐 */
  enabled: boolean;
  /** 忽略的剧情类型 */
  ignoredContexts: string[];
}

/* ========== 主组件 ========== */
export default function MemeSuggestCard({
  theme: THEME,
  isDark: _isDark,
  editorContent,
  genre = 'fantasy',
  onAcceptMeme,
  onClose,
  visible,
}: MemeSuggestCardProps) {
  /* ---- 状态 ---- */
  const [suggestion, setSuggestion] = useState<MemeSuggestion | null>(null);
  const [loading, setLoading] = useState(false);
  const [adoptedIds, setAdoptedIds] = useState<Set<string>>(new Set());
  const [dismissedContexts, setDismissedContexts] = useState<Set<string>>(new Set());
  const [frequency, setFrequency] = useState<FrequencySetting>({
    interval: 300,
    enabled: true,
    ignoredContexts: [],
  });
  const [settingsOpen, setSettingsOpen] = useState(false);

  /* ---- 自动收起定时器 ---- */
  const autoHideTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  /* ---- 加载推荐 ---- */
  const loadSuggestion = useCallback(async () => {
    if (!editorContent || editorContent.length < 50) return;
    if (!frequency.enabled) return;

    setLoading(true);
    try {
      const recentUsed = Array.from(adoptedIds);
      const res: any = await memeApi.suggestMemes(editorContent.slice(-500), genre, recentUsed);
      // axios 拦截器已返回 response.data，即 API 响应体 { success, data: MemeItem[], total }
      const items = res?.data;
      let memes: Meme[] = [];
      if (Array.isArray(items) && items.length > 0) {
        memes = items as Meme[];
      }

      if (memes.length > 0) {
        const detectedContext = genre || '通用';
        if (!dismissedContexts.has(detectedContext)) {
          setSuggestion({
            detectedContext,
            memes,
            reason: `AI 根据当前写作上下文推荐以下热梗`,
          });
          startAutoHideTimer();
        }
      } else {
        // 数据库为空时不显示推荐
      }
    } catch {
      // API 失败时不显示推荐
    } finally {
      setLoading(false);
    }
  }, [editorContent, genre, adoptedIds, dismissedContexts, frequency.enabled]);

  /* ---- 启动自动收起定时器 ---- */
  const startAutoHideTimer = useCallback(() => {
    if (autoHideTimerRef.current) {
      clearTimeout(autoHideTimerRef.current);
    }
    autoHideTimerRef.current = setTimeout(() => {
      onClose?.();
    }, 5000);
  }, [onClose]);

  /* ---- 清除定时器 ---- */
  const clearAutoHideTimer = useCallback(() => {
    if (autoHideTimerRef.current) {
      clearTimeout(autoHideTimerRef.current);
      autoHideTimerRef.current = null;
    }
  }, []);

  /* ---- 组件挂载时加载推荐 ---- */
  useEffect(() => {
    if (visible && !suggestion) {
      loadSuggestion();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  /* ---- 组件卸载时清除定时器 ---- */
  useEffect(() => {
    return () => {
      if (autoHideTimerRef.current) {
        clearTimeout(autoHideTimerRef.current);
      }
    };
  }, []);

  /* ---- 鼠标进入时暂停自动收起 ---- */
  const handleMouseEnter = useCallback(() => {
    clearAutoHideTimer();
  }, [clearAutoHideTimer]);

  /* ---- 鼠标离开时恢复自动收起 ---- */
  const handleMouseLeave = useCallback(() => {
    if (visible) {
      startAutoHideTimer();
    }
  }, [visible, startAutoHideTimer]);

  /* ---- 采纳梗 ---- */
  const handleAccept = useCallback(
    (meme: Meme) => {
      setAdoptedIds((prev) => new Set(prev).add(meme.id));
      onAcceptMeme?.(meme, meme.adaptation || meme.content);
      message.success(`已采纳「${meme.title}」`);

      // 调用 API 记录采纳
      try {
        memeApi.acceptMeme(meme.id, editorContent, meme.adaptation || meme.content);
      } catch {
        // 静默失败
      }
    },
    [onAcceptMeme, editorContent]
  );

  /* ---- 换一批 ---- */
  const handleRefresh = useCallback(() => {
    setSuggestion(null);
    loadSuggestion();
  }, [loadSuggestion]);

  /* ---- 忽略此类剧情 ---- */
  const handleDismissContext = useCallback(() => {
    if (suggestion) {
      setDismissedContexts((prev) => new Set(prev).add(suggestion.detectedContext));
      // 调用 API 记录忽略
      try {
        suggestion.memes.forEach((meme) => {
          memeApi.dismissMeme(meme.id, `忽略剧情类型：${suggestion.detectedContext}`);
        });
      } catch {
        // 静默失败
      }
    }
    onClose?.();
    message.info('已忽略此类剧情推荐');
  }, [suggestion, onClose]);

  /* ---- 关闭卡片 ---- */
  const handleClose = useCallback(() => {
    clearAutoHideTimer();
    onClose?.();
  }, [onClose, clearAutoHideTimer]);

  /* ---- 频率设置内容 ---- */
  const settingsContent = (
    <div style={{ width: 220, padding: '4px 0' }}>
      <Text style={{ color: THEME.textPrimary, fontSize: 13, fontWeight: 500, display: 'block', marginBottom: 12 }}>
        {MEME_FREQUENCY_SETTINGS}
      </Text>
      <div style={{ marginBottom: 12 }}>
        <Text style={{ color: THEME.textSecondary, fontSize: 12, display: 'block', marginBottom: 8 }}>
          触发间隔：每 {frequency.interval} 字
        </Text>
        <Slider
          min={100}
          max={1000}
          step={100}
          value={frequency.interval}
          onChange={(val) => setFrequency((prev) => ({ ...prev, interval: val }))}
          style={{ margin: '0 4px' }}
        />
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <Text style={{ color: THEME.textSecondary, fontSize: 12 }}>启用智能推荐</Text>
        <Button
          type={frequency.enabled ? 'primary' : 'default'}
          size="small"
          onClick={() => setFrequency((prev) => ({ ...prev, enabled: !prev.enabled }))}
          style={{
            background: frequency.enabled ? THEME.accent : undefined,
            borderColor: frequency.enabled ? THEME.accent : THEME.border,
          }}
        >
          {frequency.enabled ? '已启用' : '已禁用'}
        </Button>
      </div>
    </div>
  );

  /* ---- 不显示时返回 null ---- */
  if (!visible || !suggestion) {
    return null;
  }

  return (
    <div
      style={{
        position: 'fixed',
        right: 380,
        bottom: 120,
        zIndex: DS_Z.fab,
        width: 340,
        animation: 'memeSuggestSlideIn 0.3s ease-out',
      }}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
    >
      {/* 动画样式 */}
      <style>{`
        @keyframes memeSuggestSlideIn {
          from {
            transform: translateX(20px);
            opacity: 0;
          }
          to {
            transform: translateX(0);
            opacity: 1;
          }
        }
      `}</style>

      <Card
        size="small"
        style={{
          background: THEME.cardBg,
          borderColor: THEME.border,
          borderRadius: 12,
          boxShadow: 'var(--ds-shadow-dropdown)',
        }}
        title={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Space size={6} align="center">
              <BulbOutlined style={{ color: THEME.accent, fontSize: 14 }} />
              <Text style={{ color: THEME.textPrimary, fontSize: 13, fontWeight: 500 }}>
                AI 热梗推荐
              </Text>
              <Tag
                color="transparent"
                style={{
                  color: THEME.accent,
                  borderColor: 'var(--ds-primary-border)',
                  fontSize: 10,
                  borderRadius: 8,
                  padding: '0 6px',
                  margin: 0,
                }}
              >
                {suggestion.detectedContext}
              </Tag>
            </Space>
            <Space size={2}>
              <Tooltip title="换一批">
                <Button
                  type="text"
                  size="small"
                  icon={<ReloadOutlined style={{ color: THEME.textTertiary, fontSize: 12 }} />}
                  onClick={handleRefresh}
                  loading={loading}
                  style={{ width: 24, height: 24, minWidth: 24 }}
                />
              </Tooltip>
              <Popover
                content={settingsContent}
                trigger="click"
                open={settingsOpen}
                onOpenChange={setSettingsOpen}
                placement="topRight"
              >
                <Tooltip title={MEME_FREQUENCY_SETTINGS}>
                  <Button
                    type="text"
                    size="small"
                    icon={<SettingOutlined style={{ color: THEME.textTertiary, fontSize: 12 }} />}
                    style={{ width: 24, height: 24, minWidth: 24 }}
                  />
                </Tooltip>
              </Popover>
              <Tooltip title="忽略此类">
                <Button
                  type="text"
                  size="small"
                  icon={<EyeInvisibleOutlined style={{ color: THEME.textTertiary, fontSize: 12 }} />}
                  onClick={handleDismissContext}
                  style={{ width: 24, height: 24, minWidth: 24 }}
                />
              </Tooltip>
              <Tooltip title="关闭">
                <Button
                  type="text"
                  size="small"
                  icon={<CloseOutlined style={{ color: THEME.textTertiary, fontSize: 12 }} />}
                  onClick={handleClose}
                  style={{ width: 24, height: 24, minWidth: 24 }}
                />
              </Tooltip>
            </Space>
          </div>
        }
      >
        {/* 推荐原因 */}
        <Text
          style={{
            color: THEME.textTertiary,
            fontSize: 11,
            lineHeight: 1.5,
            display: 'block',
            marginBottom: 10,
          }}
        >
          {suggestion.reason}
        </Text>

        {/* 推荐梗列表 */}
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          {suggestion.memes.map((meme) => (
            <div
              key={meme.id}
              style={{
                padding: '10px 12px',
                borderRadius: 8,
                border: `1px solid ${THEME.border}`,
                background: 'var(--ds-surface-secondary)',
                transition: 'all 0.2s',
                cursor: 'pointer',
              }}
              onMouseEnter={(e) => {
                (e.currentTarget as HTMLElement).style.borderColor = 'var(--ds-primary-border)';
                (e.currentTarget as HTMLElement).style.background = THEME.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLElement).style.borderColor = THEME.border;
                (e.currentTarget as HTMLElement).style.background = 'var(--ds-surface-secondary)';
              }}
            >
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'flex-start',
                  marginBottom: 6,
                }}
              >
                <div style={{ flex: 1, minWidth: 0 }}>
                  <Text
                    style={{
                      color: THEME.textPrimary,
                      fontSize: 13,
                      fontWeight: 500,
                      display: 'block',
                      marginBottom: 4,
                    }}
                  >
                    {meme.title}
                  </Text>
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
                  {meme.adaptation && (
                    <Text
                      style={{
                        color: THEME.textTertiary,
                        fontSize: 11,
                        lineHeight: 1.4,
                        display: 'block',
                      }}
                    >
                      适配：{meme.adaptation}
                    </Text>
                  )}
                </div>
                <Button
                  type="primary"
                  size="small"
                  icon={<CheckOutlined style={{ fontSize: 11 }} />}
                  onClick={() => handleAccept(meme)}
                  disabled={adoptedIds.has(meme.id)}
                  style={{
                    marginLeft: 8,
                    flexShrink: 0,
                    background: adoptedIds.has(meme.id) ? 'var(--ds-success)' : THEME.accent,
                    borderColor: adoptedIds.has(meme.id) ? 'var(--ds-success)' : THEME.accent,
                    fontSize: 11,
                    height: 26,
                    padding: '0 10px',
                  }}
                >
                  {adoptedIds.has(meme.id) ? '已采纳' : '采纳'}
                </Button>
              </div>
              <Space size={8}>
                {meme.tags?.map((tag) => (
                  <Tag
                    key={tag}
                    color="transparent"
                    style={{
                      color: THEME.accent,
                      borderColor: 'var(--ds-primary-border)',
                      fontSize: 10,
                      borderRadius: 8,
                      padding: '0 6px',
                      margin: 0,
                    }}
                  >
                    {tag}
                  </Tag>
                ))}
                <Text style={{ color: THEME.textTertiary, fontSize: 10 }}>
                  热度：{meme.heatScore?.toLocaleString()}
                </Text>
              </Space>
            </div>
          ))}
        </Space>

        {/* 底部提示 */}
        <div
          style={{
            marginTop: 10,
            paddingTop: 8,
            borderTop: `1px solid ${THEME.border}`,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <Text style={{ color: THEME.textTertiary, fontSize: 10 }}>
            5秒后自动收起，鼠标悬停可暂停
          </Text>
          <Button
            type="link"
            size="small"
            onClick={handleClose}
            style={{ fontSize: 11, padding: 0, height: 20 }}
          >
            立即关闭
          </Button>
        </div>
      </Card>
    </div>
  );
}

/* ========== 导出频率设置类型 ========== */
export type { FrequencySetting };
