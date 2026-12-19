import HunkDiffReviewCard from './components/HunkDiffReviewCard';
import { ThinkingBlock } from '@/components/ai/chat-renderer';
import { memo, useState, useEffect } from 'react';
import { Space, Typography, message } from 'antd';
import { LoadingOutlined, LockOutlined, UnlockOutlined } from '@ant-design/icons';
import { Icon } from '../../design-system/icons';
import { DS_Z } from '../../design-system/tokens/layers';
import type { ThemeColors, InlineAIPopupState, InlineAIResultState } from './editorTypes';
import { INLINE_AI_ACTIONS } from './editorTypes';
import type { HighlightEntity } from './extensions/EntityHighlighter';
import { createInspiration } from '../../api/inspirationBox';
import { zhErr } from '../../api/client';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

/** P1-3：ChapterEditor 的 editor.esc 分层派发用此事件关选区浮层（浮层状态在 useInlineAI 内，外部无 setter） */
export const INLINE_POPUP_CLOSE_EVENT = 'editor:inline-popup-close';

const { Text } = Typography;

/* 选中文字可创建的设定类型 */
const CREATE_ENTITY_ACTIONS: { type: HighlightEntity['type']; label: string; icon: 'user' | 'flag' | 'globe' | 'link' }[] = [
  { type: 'character', label: '角色', icon: 'user' },
  { type: 'foreshadow', label: '伏笔', icon: 'flag' },
  { type: 'causality', label: '因果', icon: 'link' },
  { type: 'world', label: '世界观', icon: 'globe' },
];

interface InlineAIPopupProps {
  editor: any;
  theme: ThemeColors;
  isDark?: boolean;
  popup: InlineAIPopupState;
  result: InlineAIResultState;
  setResult: (v: InlineAIResultState) => void;
  handleInlineAI: (action: any) => Promise<void>;
  onStop?: () => void;
  applyInlineResult: (overrideContent?: string) => void;
  /** 选中文字一键创建设定（角色/伏笔/世界观） */
  onCreateEntity?: (type: HighlightEntity['type']) => Promise<void>;
  /** 打开即时设定沉淀器 (Lore Sinker) */
  onOpenLoreSinker?: (text: string, type?: HighlightEntity['type']) => void;
  /** 打开避讳词沉淀器 (Blacklist Sinker) */
  onOpenTabooSinker?: (text: string) => void;
  /** 查看已匹配到的实体设定 (Quick Peek) */
  matchedEntity?: HighlightEntity | null;
  onPeekEntity?: (entity: HighlightEntity) => void;
  /** 选中文字一键收藏为灵感（T1 原文定位；带当前作品/章节上下文） */
  onSaveToInspiration?: (text: string) => Promise<void>;
  /**
   * 双流派融合①：选中文字一键送进右侧 AI 助手对话流（带章节出处的引用块）。
   * 不弹再生结果、不写正文，只把「这段 + 出处」交给对话，由作者自己问。
   */
  onSendToChat?: (text: string) => void;
  /** 锁定选中文本，AI操作始终使用该文本而非当前选区 */
  lockedText?: string;
  onToggleLock?: () => void;
  /** P0-2 标注数据：点动作前就明示本轮会带什么（逻辑口径在 useInlineAI） */
  contextNote?: string;
  /** 侧边栏展开时额外右移偏移量（防止浮层被左侧溢出裁剪） */
  sidebarOffset?: number;
}

function InlineAIPopup({
  theme,
  isDark = false,
  popup,
  result,
  setResult,
  handleInlineAI,
  onStop,
  applyInlineResult,
  onCreateEntity,
  onOpenLoreSinker,
  onOpenTabooSinker,
  matchedEntity,
  onPeekEntity,
  onSaveToInspiration,
  onSendToChat,
  lockedText,
  onToggleLock,
  contextNote,
  sidebarOffset = 0,
}: InlineAIPopupProps) {
  // 对比原有文本生成改写时，默认展示精细化 Hunk 差异采纳审查卡
  const [showHunkReview, setShowHunkReview] = useState(true);
  /* 创建设定子菜单开关（浮层隐藏时自动收起） */
  const [createMenuOpen, setCreateMenuOpen] = useState(false);
  const [savingInspiration, setSavingInspiration] = useState(false);
  /* P1-1 分组收敛：改写类一行常显，收藏/设定类收进「更多」 */
  const [moreOpen, setMoreOpen] = useState(false);
  /* P1-1/P1-3 本地收起：Esc（editor.esc 事件）或 AI 面板打开时与浮层互斥关闭；
     新选区（位置/文本变化）自动恢复显示，不残留旧收起态。 */
  const [dismissed, setDismissed] = useState(false);
  const assistantOpen = useGlobalAIAssistantStore((st) => st.isOpen);
  useEffect(() => {
    if (!popup.visible) {
      setCreateMenuOpen(false);
      setMoreOpen(false);
    }
  }, [popup.visible]);
  useEffect(() => {
    setDismissed(false);
  }, [popup.x, popup.y, popup.text]);
  useEffect(() => {
    const onClose = () => setDismissed(true);
    window.addEventListener(INLINE_POPUP_CLOSE_EVENT, onClose);
    return () => window.removeEventListener(INLINE_POPUP_CLOSE_EVENT, onClose);
  }, []);
  useEffect(() => {
    if (assistantOpen && popup.visible) setDismissed(true);
  }, [assistantOpen, popup.visible]);

  const handleSaveToInspiration = async () => {
    if (!onSaveToInspiration || !popup.text?.trim()) {
      message.info('请先选中一段文字');
      return;
    }
    setSavingInspiration(true);
    try {
      const selected = popup.text.trim();
      const title = selected.slice(0, 20) + (selected.length > 20 ? '…' : '');
      const res = await createInspiration({
        title: `灵感：${title}`,
        source_type: 'manual',
        evidence: [{ raw_text: selected }],
      });
      message.success(`已收藏进灵感箱（${res.id.slice(-6)}），AI 理解后台进行中`);
    } catch (e) {
      message.error(`收藏失败：${zhErr(e)}`);
    } finally {
      setSavingInspiration(false);
    }
  };

  return (
    <>
      {/* ===== 内联AI操作浮层 ===== */}
      {popup.visible && !dismissed && (
        <div
          className="selection-popup"
          data-testid="inline-ai-popup"
          style={{
            position: 'absolute',
            left: Math.max(280, Math.min(typeof window !== 'undefined' ? window.innerWidth - 360 : 760, popup.x + sidebarOffset)),
            top: popup.y,
            zIndex: DS_Z.antdPopupBase,
            background: theme.cardBg,
            border: `1px solid ${theme.border}`,
            borderRadius: 10,
            boxShadow: 'var(--ds-shadow-card)',
            padding: '4px 6px',
            display: 'flex',
            flexDirection: 'column',
            maxWidth: 'min(540px, calc(100% - 24px))',
            gap: 2,
            transform: 'translate(-50%, -100%)',
            marginTop: -8,
            animation: 'inlineAIFadeIn 0.15s ease-out',
          }}
        >
          {/* 第一行：改写类（高频）+ 问 AI + 更多 */}
          <div data-testid="inline-ai-row-rewrite" style={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center' }}>
          {INLINE_AI_ACTIONS.map((action) => (
            <button
              key={action.label}
              onClick={() => handleInlineAI(action)}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 4,
                padding: '6px 10px',
                border: 'none',
                background: 'transparent',
                color: theme.textPrimary,
                fontSize: 12,
                borderRadius: 8,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
                transition: 'background 0.1s',
              }}
              onMouseEnter={(e) => {
                (e.target as HTMLElement).style.background = theme.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.target as HTMLElement).style.background = 'transparent';
              }}
            >
              <span>{action.icon}</span>
              <span>{action.label}</span>
            </button>
          ))}

          {/* ===== 双流派融合①：发给 AI 助手对话（带出处引用） ===== */}
          {onSendToChat && (
            <button
              data-testid="inline-ai-send-to-chat"
              title="把这段原文引用到 AI 对话输入框（只预填，不自动发送，你补一句问题再发）"
              onClick={() => {
                const t = (popup.text || '').trim();
                if (!t) return;
                onSendToChat(t);
              }}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 4,
                padding: '6px 10px',
                border: 'none',
                background: 'transparent',
                color: theme.accent,
                fontSize: 12,
                borderRadius: 8,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
                transition: 'background 0.1s',
              }}
              onMouseEnter={(e) => {
                (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLElement).style.background = 'transparent';
              }}
            >
              <span>
                <Icon name="send" size={13} tone="accent" />
              </span>
              <span>引用到对话</span>
            </button>
          )}

          <button
            data-testid="inline-ai-more-toggle"
            aria-expanded={moreOpen}
            onClick={() => setMoreOpen((v) => !v)}
            style={{
              display: 'flex', alignItems: 'center', gap: 4, padding: '6px 10px',
              border: 'none', background: moreOpen ? theme.hoverBg : 'transparent',
              color: theme.textSecondary, fontSize: 12, borderRadius: 8,
              cursor: 'pointer', whiteSpace: 'nowrap',
            }}
          >
            <span>{moreOpen ? '收起' : '更多'}</span>
          </button>
          </div>
          {/* 第二行：收藏/设定类（低频，默认收起） */}
          {moreOpen && (
          <div data-testid="inline-ai-row-more" style={{ display: 'flex', flexWrap: 'wrap', gap: 2, alignItems: 'center', borderTop: `1px solid ${theme.border}`, paddingTop: 2 }}>
          {/* ===== 收藏为灵感（T1 原文定位） ===== */}
          {onSaveToInspiration && (
            <button
              onClick={() => void handleSaveToInspiration()}
              disabled={savingInspiration}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 4,
                padding: '6px 10px',
                border: 'none',
                background: 'transparent',
                color: theme.textPrimary,
                fontSize: 12,
                borderRadius: 8,
                cursor: savingInspiration ? 'default' : 'pointer',
                whiteSpace: 'nowrap',
                transition: 'background 0.1s',
              }}
              onMouseEnter={(e) => {
                (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLElement).style.background = 'transparent';
              }}
            >
              <span>{savingInspiration ? <LoadingOutlined /> : <Icon name="lightbulb" size={13} tone="warning" />}</span>
              <span>收藏为灵感</span>
            </button>
          )}

          {/* ===== 设为避讳词 (Blacklist Sinker) ===== */}
          {onOpenTabooSinker && (
            <button
              data-testid="inline-ai-taboo-sinker"
              title="将选中文本加入个人避讳/敏感词库并实时高亮警示"
              onClick={() => onOpenTabooSinker(popup.text || '')}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 4,
                padding: '6px 10px',
                border: 'none',
                background: 'transparent',
                color: theme.textPrimary,
                fontSize: 12,
                borderRadius: 8,
                cursor: 'pointer',
                whiteSpace: 'nowrap',
                transition: 'background 0.1s',
              }}
              onMouseEnter={(e) => {
                (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
              }}
              onMouseLeave={(e) => {
                (e.currentTarget as HTMLElement).style.background = 'transparent';
              }}
            >
              <span><Icon name="shield" size={13} tone="danger" /></span>
              <span>设为禁用词</span>
            </button>
          )}

          {/* ===== 锁定选中文本 ===== */}
          {onToggleLock && (
            <>
              <div style={{ width: 1, alignSelf: 'stretch', margin: '4px 2px', background: theme.border }} />
              <button
                onClick={onToggleLock}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '6px 10px',
                  border: 'none',
                  background: lockedText ? theme.accent + '22' : 'transparent',
                  color: lockedText ? theme.accent : theme.textPrimary,
                  fontSize: 12,
                  borderRadius: 8,
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                  transition: 'background 0.1s',
                }}
                onMouseEnter={(e) => {
                  (e.target as HTMLElement).style.background = theme.hoverBg;
                }}
                onMouseLeave={(e) => {
                  (e.target as HTMLElement).style.background = lockedText ? theme.accent + '22' : 'transparent';
                }}
              >
                <span>{lockedText ? <LockOutlined style={{ fontSize: 11 }} /> : <UnlockOutlined style={{ fontSize: 11 }} />}</span>
                <span>{lockedText ? '已锁定' : '锁定文本'}{lockedText ? ` (${lockedText.length}字)` : ''}</span>
              </button>
            </>
          )}

          {/* ===== 已匹配设定速览 (Quick Peek) ===== */}
          {matchedEntity && onPeekEntity && (
            <>
              <div style={{ width: 1, alignSelf: 'stretch', margin: '4px 2px', background: theme.border }} />
              <button
                data-testid="inline-ai-peek-entity"
                title={`查看设定「${matchedEntity.name}」`}
                onClick={() => onPeekEntity(matchedEntity)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '6px 10px',
                  border: 'none',
                  background: theme.hoverBg,
                  color: theme.accent,
                  fontSize: 12,
                  fontWeight: 500,
                  borderRadius: 8,
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                  transition: 'background 0.1s',
                }}
              >
                <span><Icon name="search" size={13} tone="default" /></span>
                <span>查看设定</span>
              </button>
            </>
          )}

          {/* ===== 即时设定沉淀器 (Lore Sinker) / 创建设定 ===== */}
          {onOpenLoreSinker ? (
            <>
              <div style={{ width: 1, alignSelf: 'stretch', margin: '4px 2px', background: theme.border }} />
              <button
                data-testid="inline-ai-lore-sinker"
                title="将划词一键沉淀为角色/世界观/伏笔设定并高亮"
                onClick={() => onOpenLoreSinker(popup.text || '')}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '6px 10px',
                  border: 'none',
                  background: 'transparent',
                  color: theme.textPrimary,
                  fontSize: 12,
                  borderRadius: 8,
                  cursor: 'pointer',
                  whiteSpace: 'nowrap',
                  transition: 'background 0.1s',
                }}
                onMouseEnter={(e) => {
                  (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
                }}
                onMouseLeave={(e) => {
                  (e.currentTarget as HTMLElement).style.background = 'transparent';
                }}
              >
                <span><Icon name="book-marked" size={13} tone="accent" /></span>
                <span>存进设定库</span>
              </button>
            </>
          ) : onCreateEntity ? (
            <>
              <div style={{ width: 1, alignSelf: 'stretch', margin: '4px 2px', background: theme.border }} />
              <div style={{ position: 'relative' }}>
                <button
                  onClick={() => setCreateMenuOpen((v) => !v)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 4,
                    padding: '6px 10px',
                    border: 'none',
                    background: createMenuOpen ? theme.hoverBg : 'transparent',
                    color: theme.textPrimary,
                    fontSize: 12,
                    borderRadius: 8,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                    transition: 'background 0.1s',
                  }}
                >
                  <span><Icon name="circle-dot" size={13} tone="accent" /></span>
                  <span>创建设定</span>
                </button>
                {createMenuOpen && (
                  <div
                    style={{
                      position: 'absolute',
                      top: '100%',
                      right: 0,
                      marginTop: 6,
                      background: theme.cardBg,
                      border: `1px solid ${theme.border}`,
                      borderRadius: 10,
                      boxShadow: 'var(--ds-shadow-card)',
                      padding: 4,
                      display: 'flex',
                      flexDirection: 'column',
                      minWidth: 110,
                    }}
                  >
                    {CREATE_ENTITY_ACTIONS.map((item) => (
                      <button
                        key={item.type}
                        onClick={() => {
                          setCreateMenuOpen(false);
                          onCreateEntity(item.type);
                        }}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: 6,
                          padding: '6px 10px',
                          border: 'none',
                          background: 'transparent',
                          color: theme.textPrimary,
                          fontSize: 12,
                          borderRadius: 6,
                          cursor: 'pointer',
                          whiteSpace: 'nowrap',
                          textAlign: 'left',
                          transition: 'background 0.1s',
                        }}
                        onMouseEnter={(e) => {
                          (e.currentTarget as HTMLElement).style.background = theme.hoverBg;
                        }}
                        onMouseLeave={(e) => {
                          (e.currentTarget as HTMLElement).style.background = 'transparent';
                        }}
                      >
                        <span style={{ display: 'inline-flex' }}>
                          <Icon name={item.icon} size={13} tone="tertiary" />
                        </span>
                        <span>创建为{item.label}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            </>
          ) : null}
          </div>
          )}
        </div>
      )}

      {/* 内联AI结果浮层 */}
      {/* P0-2：划词浮层先明示带什么，再点动作（contextNote 由 ChapterEditor 按开关算） */}
      {popup.visible && contextNote ? (
        <div
          data-testid="inline-ai-popup-context-note"
          style={{
            position: 'absolute',
            left: popup.x + sidebarOffset,
            top: popup.y,
            zIndex: DS_Z.antdPopupBase,
            transform: 'translate(-50%, 6px)',
            fontSize: 11,
            color: theme.textSecondary,
            background: theme.cardBg,
            border: `1px solid ${theme.border}`,
            borderRadius: 8,
            padding: '2px 8px',
            whiteSpace: 'nowrap',
            pointerEvents: 'none',
          }}
        >
          {contextNote}
        </div>
      ) : null}
      {result.visible && (
        <div
          style={{
            position: 'absolute',
            left: Math.max(16, Math.min(typeof window !== 'undefined' ? window.innerWidth - 420 : 800, result.x + sidebarOffset)),
            top: Math.max(16, result.y),
            zIndex: DS_Z.antdPopupBase,
            background: theme.cardBg,
            border: `1px solid ${theme.border}`,
            borderRadius: 12,
            boxShadow: 'var(--ds-shadow-card)',
            width: 400,
            maxHeight: 300,
            overflow: 'auto',
            animation: 'inlineAIFadeIn 0.2s ease-out',
          }}
        >
          <div style={{
            padding: '12px 14px 8px',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            borderBottom: `1px solid ${theme.border}`,
          }}>
            <Text style={{ fontSize: 13, fontWeight: 600, color: theme.textPrimary }}>
              {result.title}
            </Text>
            <div style={{ display: 'flex', gap: 4 }}>
              {Boolean(result.content && !result.loading && result.originalText) && (
                <button
                  onClick={() => setShowHunkReview((v) => !v)}
                  style={{
                    padding: '3px 8px',
                    border: `1px solid ${theme.border}`,
                    background: showHunkReview ? theme.activeBg : 'transparent',
                    color: theme.textPrimary,
                    borderRadius: 6,
                    fontSize: 11,
                    cursor: 'pointer',
                  }}
                  title="逐块对比与差异选择性采纳"
                >
                  {showHunkReview ? '普通视图' : '块级审查'}
                </button>
              )}
              {result.loading && onStop ? (
                <button
                  onClick={onStop}
                  style={{
                    padding: '3px 10px',
                    border: '1px solid var(--ds-error-500)',
                    background: 'var(--ds-error-bg)',
                    color: 'var(--ds-error-500)',
                    borderRadius: 6,
                    fontSize: 11,
                    cursor: 'pointer',
                    fontWeight: 600,
                  }}
                  title="停止当前AI生成"
                >
                  停止
                </button>
              ) : null}
              <button
                disabled={result.loading}
                onClick={() => applyInlineResult()}
                style={{
                  padding: '3px 10px',
                  border: 'none',
                  background: result.loading ? theme.border : theme.accent,
                  color: 'var(--ds-neutral-0)',
                  borderRadius: 6,
                  fontSize: 11,
                  cursor: result.loading ? 'not-allowed' : 'pointer',
                }}
              >
                采纳
              </button>
              <button
                onClick={() => {
                  if (result.loading && onStop) {
                    onStop();
                  }
                  setResult({ visible: false, x: 0, y: 0, title: '', content: '', originalText: '', loading: false });
                }}
                style={{
                  padding: '3px 10px',
                  border: `1px solid ${theme.border}`,
                  background: 'transparent',
                  color: theme.textSecondary,
                  borderRadius: 6,
                  fontSize: 11,
                  cursor: 'pointer',
                }}
              >
                关闭
              </button>
            </div>
          </div>
          {result.contextNote ? (
            <div data-testid="inline-ai-context-note" style={{ padding: '6px 14px 0', fontSize: 11, color: theme.textSecondary }}>
              {result.contextNote}
            </div>
          ) : null}
          {showHunkReview && result.content && result.originalText ? (
            <div style={{ padding: 8 }}>
              <HunkDiffReviewCard
                originalText={result.originalText}
                revisedText={result.content}
                isDark={Boolean(isDark)}
                title="选区改写差异审查"
                onApply={(finalText) => {
                  applyInlineResult(finalText);
                  setShowHunkReview(false);
                }}
                onCancel={() => setShowHunkReview(false)}
              />
            </div>
          ) : (
          <div style={{ padding: '12px 14px', fontSize: 13, lineHeight: 1.7, color: theme.textPrimary, whiteSpace: 'pre-wrap' }}>
            {Boolean(result.thinking) && (
              <div style={{ marginBottom: 10 }}>
                <ThinkingBlock
                  thinking={result.thinking!}
                  isDark={Boolean(isDark)}
                  isStreaming={result.loading}
                />
              </div>
            )}
            {result.content ? (
              <div>
                <span>{result.content}</span>
                {result.loading && (
                  <span style={{ display: 'inline-block', width: 6, height: 14, background: theme.accent, marginLeft: 3, verticalAlign: 'middle', opacity: 0.8 }} />
                )}
              </div>
            ) : result.loading ? (
              <Space><LoadingOutlined /> <Text type="secondary">AI 正在深度思考并构思中...</Text></Space>
            ) : result.error ? (
              <Text type="danger">{result.error}</Text>
            ) : null}
          </div>
          )}
        </div>
      )}
    </>
  );
}

export default memo(InlineAIPopup);
