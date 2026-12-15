/**
 * MobileCompanionView.tsx — 远程访问与移动伴侣标准视图
 *
 * 现代化三模竖屏标准排布：
 * ① 🤖 审批与指令流 (Chat & Approval)：协同对话流与工具/写入权限审批卡片
 * ② ✍️ 移动码字与审阅 (Mobile Editor & Outline)：双向实时同步、键盘排版快捷条与小说舒适排版
 * ③ 🖥️ PC 实时同屏 (Live Screen Mirror)：触控坐标远程映射、悬浮快捷控制与画面投影
 *
 * 紧凑双排头栏 + 侧滑目录大纲抽屉 + 防放大 16px 底部输入坞
 */

import { useState, useEffect, useRef, useMemo, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Modal,
  Button,
  Input,
  Space,
  Tag,
  Badge,
  Segmented,
  message,
} from 'antd';
import {
  MenuOutlined,
  DesktopOutlined,
  SendOutlined,
  SaveOutlined,
  LeftOutlined,
  RightOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  GlobalOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  ExclamationCircleOutlined,
  EditOutlined,
  ReadOutlined,
  RobotOutlined,
  TagOutlined,
  ThunderboltOutlined,
  VerticalAlignTopOutlined,
  VerticalAlignBottomOutlined,
} from '@ant-design/icons';
import { useMobileSyncStore } from '@/stores/useMobileSyncStore';
import { DS_Z } from '@/design-system/tokens/layers';

const { TextArea } = Input;

// 常用灵感快捷标签
const INSPIRATION_TAGS = ['【伏笔】', '【转折】', '【对白】', '【人设】', '【细节】'];

// 审批卡片数据接口
export interface ApprovalItem {
  id: string;
  actionTitle: string;
  toolName?: string;
  details?: string;
  status: 'pending' | 'allowed' | 'always_allowed' | 'denied';
  createdAt: number;
}

// 会话消息数据接口
export interface MobileChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: number;
  approval?: ApprovalItem;
}

export default function MobileCompanionView() {
  const navigate = useNavigate();

  // 三模核心状态: 'chat' (审批与指令) | 'editor' (码字与审阅) | 'mirror' (实时同屏)
  const [activeMode, setActiveMode] = useState<'chat' | 'editor' | 'mirror'>('editor');

  // 侧滑目录抽屉
  const [drawerOpen, setDrawerOpen] = useState(false);

  // 移动码字与审阅状态
  const [editorSubMode, setEditorSubMode] = useState<'read' | 'edit'>('read');
  const [localContent, setLocalContent] = useState('');
  const [fontSize, setFontSize] = useState(17);
  const [readerTheme, setReaderTheme] = useState<'light' | 'green' | 'dark'>('light');
  const [followPcScroll] = useState(true);

  // 审批与对话流状态
  const [chatMessages, setChatMessages] = useState<MobileChatMessage[]>([
    {
      id: 'init_welcome',
      role: 'assistant',
      content: '已连接至电脑端创作工作台。你可以在此随时审阅章节、录入灵感、审批工具操作或观察实时同屏。',
      timestamp: Date.now(),
    },
  ]);
  const [activeApproval, setActiveApproval] = useState<ApprovalItem | null>(null);

  // 底部输入坞状态
  const [inputText, setInputText] = useState('');
  const [sendingInput, setSendingInput] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const readerContainerRef = useRef<HTMLDivElement>(null);
  const mirrorImgRef = useRef<HTMLImageElement>(null);

  const {
    connected,
    connecting,
    latencyMs,
    connect,
    chapterTitle,
    contentSnippet,
    scrollRatio,
    latestScreenFrame,
    sendRemoteAction,
    currentPath,
    connectedDevices,
    addActionListener,
  } = useMobileSyncStore();

  // 初始化以移动端身份连接
  useEffect(() => {
    sessionStorage.setItem('lizuihaoshi_mobile_mode', 'active');
    const token = new URLSearchParams(window.location.search).get('token');
    if (token) {
      sessionStorage.setItem('lizuihaoshi_mobile_token', token);
    }
    const isPad =
      navigator.userAgent.includes('iPad') ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const devType = isPad
      ? 'iPad'
      : navigator.userAgent.includes('iPhone')
      ? 'iPhone'
      : window.innerWidth >= 768
      ? '平板端'
      : '手机端';
    connect('mobile', devType);
    localStorage.setItem('lizuihaoshi_mobile_mode_pref', 'companion');
  }, [connect]);

  // 同步正文内容到本地编辑器
  useEffect(() => {
    if (contentSnippet !== undefined) {
      setLocalContent(contentSnippet);
    }
  }, [contentSnippet]);

  // 监听远端信令（审批申请等）
  useEffect(() => {
    const unsub = addActionListener((action: string, payload: any) => {
      if (action === 'APPROVAL_REQUEST' || action === 'CONFIRMATION_REQUIRED') {
        const item: ApprovalItem = {
          id: payload?.id || `app_${Date.now()}`,
          actionTitle: payload?.title || '执行写操作 / 工具调用',
          toolName: payload?.tool_name || payload?.toolName || 'creative_tool',
          details: payload?.details || (payload?.arguments ? JSON.stringify(payload.arguments, null, 2) : ''),
          status: 'pending',
          createdAt: Date.now(),
        };
        setActiveApproval(item);
        setChatMessages((prev) => [
          ...prev,
          {
            id: `msg_app_${item.id}`,
            role: 'assistant',
            content: `请求授权执行操作：${item.actionTitle}`,
            timestamp: Date.now(),
            approval: item,
          },
        ]);
      } else if (action === 'CHAT_MESSAGE') {
        const content = payload?.content || payload?.text || '';
        if (content) {
          setChatMessages((prev) => [
            ...prev,
            {
              id: `msg_in_${Date.now()}`,
              role: 'assistant',
              content,
              timestamp: Date.now(),
            },
          ]);
        }
      }
    });
    return unsub;
  }, [addActionListener]);

  // 跟随 PC 滚动
  useEffect(() => {
    if (!followPcScroll || !readerContainerRef.current) return;
    const el = readerContainerRef.current;
    const maxScroll = el.scrollHeight - el.clientHeight;
    if (maxScroll > 0 && typeof scrollRatio === 'number') {
      el.scrollTop = maxScroll * scrollRatio;
    }
  }, [scrollRatio, followPcScroll]);

  // 审批决策处理
  const handleApproveDecision = (decision: 'allow' | 'always_allow' | 'deny') => {
    if (!activeApproval) return;
    const updated: ApprovalItem = {
      ...activeApproval,
      status: decision === 'allow' ? 'allowed' : decision === 'always_allow' ? 'always_allowed' : 'denied',
    };
    setActiveApproval(null);
    sendRemoteAction('APPROVAL_RESPONSE', {
      approval_id: updated.id,
      decision,
    });
    const decisionText =
      decision === 'allow' ? '已允许执行一次' : decision === 'always_allow' ? '已开启本轮自动允许' : '已拒绝执行该操作';
    setChatMessages((prev) => [
      ...prev,
      {
        id: `msg_dec_${Date.now()}`,
        role: 'user',
        content: `【审批处理】${decisionText}`,
        timestamp: Date.now(),
      },
    ]);
    message.success(decisionText);
  };

  // 发送指令或灵感速记
  const handleSend = () => {
    const text = inputText.trim();
    if (!text) {
      message.warning('请输入内容或指令');
      return;
    }

    setSendingInput(true);
    if (activeMode === 'chat') {
      sendRemoteAction('SEND_CHAT', { message: text });
      setChatMessages((prev) => [
        ...prev,
        {
          id: `msg_out_${Date.now()}`,
          role: 'user',
          content: text,
          timestamp: Date.now(),
        },
      ]);
    } else {
      sendRemoteAction('insert_note', { text });
      message.success('已同步插入至电脑光标处！');
    }

    setTimeout(() => {
      setSendingInput(false);
      setInputText('');
    }, 120);
  };

  // 快捷排版工具条操作
  const handleFormatAction = (action: 'indent' | 'dash' | 'ellipsis' | 'quotes' | 'save') => {
    if (action === 'save') {
      sendRemoteAction('save');
      message.success('已发送保存指令到电脑');
      return;
    }

    if (action === 'indent') {
      const formatted = localContent
        .split('\n')
        .map((line) => {
          const trimmed = line.trim();
          return trimmed ? `　　${trimmed}` : '';
        })
        .join('\n');
      setLocalContent(formatted);
      sendRemoteAction('UPDATE_CONTENT', { text: formatted });
      message.success('已应用首行两字缩进');
      return;
    }

    let symbol = '';
    if (action === 'dash') symbol = '——';
    else if (action === 'ellipsis') symbol = '……';
    else if (action === 'quotes') symbol = '“”';

    setInputText((prev) => `${prev}${symbol}`);
  };

  // 点击快捷标签
  const handleAddTag = (tag: string) => {
    setInputText((prev) => (prev ? `${tag} ${prev}` : `${tag} `));
  };

  // 远程同屏触控坐标映射
  const handleMirrorClick = useCallback(
    (e: React.MouseEvent<HTMLImageElement>) => {
      if (!mirrorImgRef.current) return;
      const rect = mirrorImgRef.current.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const ratioX = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const ratioY = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
      sendRemoteAction('MOUSE_CLICK', { ratioX, ratioY });
      message.info(`已下发触控点击 (${Math.round(ratioX * 100)}%, ${Math.round(ratioY * 100)}%)`);
    },
    [sendRemoteAction],
  );

  // 全屏切换
  const toggleFullscreen = () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen().then(() => setIsFullscreen(true)).catch(() => {});
    } else {
      document.exitFullscreen().then(() => setIsFullscreen(false)).catch(() => {});
    }
  };

  // 阅读背景主题样式表
  const readerThemeStyles: Record<string, React.CSSProperties> = {
    light: {
      background: 'var(--ds-canvas)',
      color: 'var(--ds-text-primary)',
    },
    green: {
      background: 'var(--ds-surface-secondary, var(--ds-canvas))',
      color: 'var(--ds-text-primary)',
    },
    dark: {
      background: 'var(--ds-surface, var(--ds-canvas))',
      color: 'var(--ds-text-primary)',
    },
  };

  // 段落切分排版
  const formattedParagraphs = useMemo(() => {
    if (!contentSnippet || !contentSnippet.trim()) return [];
    return contentSnippet
      .split('\n')
      .map((p) => p.trim())
      .filter((p) => p.length > 0);
  }, [contentSnippet]);

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100dvh',
        width: '100vw',
        background: 'var(--ds-canvas)',
        color: 'var(--ds-text-primary)',
        overflow: 'hidden',
        fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", sans-serif',
      }}
    >
      {/* ==================== 顶部紧凑双排头栏 ==================== */}
      <header
        style={{
          background: 'var(--ds-surface)',
          borderBottom: '1px solid var(--ds-border)',
          padding: '4px 10px 6px',
          paddingTop: 'calc(4px + env(safe-area-inset-top, 0px))',
          flexShrink: 0,
          zIndex: DS_Z.fab,
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
        }}
      >
        {/* 第一排：抽屉呼出 + 章节标题 + 连接状态胶囊 + 全屏 */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', minHeight: 34 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
            <Button
              type="text"
              size="small"
              icon={<MenuOutlined />}
              onClick={() => setDrawerOpen(true)}
              style={{ width: 32, height: 32, padding: 0, borderRadius: 6 }}
              aria-label="打开章节与大纲目录"
            />
            <div
              style={{
                fontSize: 14,
                fontWeight: 600,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                cursor: 'pointer',
              }}
              onClick={() => setDrawerOpen(true)}
              title={chapterTitle || '未命名章节'}
            >
              {chapterTitle || '未命名章节'}
            </div>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
            {/* 连线与延迟指示 */}
            <div
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '2px 8px',
                borderRadius: 12,
                background: 'var(--ds-surface-secondary, transparent)',
                fontSize: 11,
                color: connected ? 'var(--ds-success, inherit)' : 'var(--ds-text-secondary)',
                fontWeight: 500,
              }}
            >
              <Badge status={connected ? 'success' : connecting ? 'processing' : 'default'} />
              <span>{connected ? `${latencyMs}ms` : '连线中'}</span>
            </div>

            <Button
              type="text"
              size="small"
              icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
              onClick={toggleFullscreen}
              style={{ width: 30, height: 30, padding: 0 }}
              aria-label="切换全屏"
            />
          </div>
        </div>

        {/* 第二排：横向滑动三模切换 */}
        <Segmented
          block
          value={activeMode}
          onChange={(val) => setActiveMode(val as 'chat' | 'editor' | 'mirror')}
          options={[
            {
              label: (
                <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <RobotOutlined /> 审批与指令
                </span>
              ),
              value: 'chat',
            },
            {
              label: (
                <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <EditOutlined /> 码字与审阅
                </span>
              ),
              value: 'editor',
            },
            {
              label: (
                <span style={{ fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <DesktopOutlined /> 实时同屏
                </span>
              ),
              value: 'mirror',
            },
          ]}
          style={{
            background: 'var(--ds-surface-secondary, transparent)',
            borderRadius: 8,
          }}
        />
      </header>

      {/* ==================== 中央舞台区（三模无缝切换） ==================== */}
      <main
        style={{
          flex: 1,
          minHeight: 0,
          position: 'relative',
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {/* ========== 模式 ①：审批与指令流 (Chat & Approval) ========== */}
        {activeMode === 'chat' && (
          <div
            style={{
              flex: 1,
              overflowY: 'auto',
              WebkitOverflowScrolling: 'touch',
              padding: '12px 14px 16px',
              display: 'flex',
              flexDirection: 'column',
              gap: 12,
            }}
          >
            {/* 待确认审批卡片 (如果存在待审批操作) */}
            {activeApproval && activeApproval.status === 'pending' && (
              <div
                style={{
                  background: 'var(--ds-surface)',
                  border: '1px solid var(--ds-warning, var(--ds-border))',
                  borderRadius: 12,
                  padding: '12px 14px',
                  boxShadow: '0 4px 16px var(--ds-card-shadow, transparent)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--ds-warning, inherit)', fontWeight: 600 }}>
                  <ExclamationCircleOutlined />
                  <span>等待审批：{activeApproval.actionTitle}</span>
                </div>
                {activeApproval.details && (
                  <pre
                    style={{
                      margin: 0,
                      padding: '6px 8px',
                      background: 'var(--ds-surface-secondary, transparent)',
                      borderRadius: 6,
                      fontSize: 11,
                      maxHeight: 120,
                      overflow: 'auto',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-all',
                    }}
                  >
                    {activeApproval.details}
                  </pre>
                )}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, marginTop: 4 }}>
                  <Button
                    type="primary"
                    size="small"
                    icon={<CheckCircleOutlined />}
                    onClick={() => handleApproveDecision('allow')}
                    style={{ height: 34, borderRadius: 6 }}
                  >
                    允许执行
                  </Button>
                  <Button
                    size="small"
                    onClick={() => handleApproveDecision('always_allow')}
                    style={{ height: 34, borderRadius: 6, fontSize: 11 }}
                  >
                    本轮自动允许
                  </Button>
                  <Button
                    danger
                    size="small"
                    icon={<CloseCircleOutlined />}
                    onClick={() => handleApproveDecision('deny')}
                    style={{ height: 34, borderRadius: 6 }}
                  >
                    拒绝
                  </Button>
                </div>
              </div>
            )}

            {/* 快捷指令气泡 */}
            <div style={{ display: 'flex', gap: 6, overflowX: 'auto', paddingBottom: 4 }}>
              {[
                '生成本章大纲',
                '续写本段剧情',
                '检查前后矛盾',
                '提炼下章伏笔',
              ].map((cmd) => (
                <Tag
                  key={cmd}
                  onClick={() => {
                    setInputText(cmd);
                  }}
                  style={{
                    cursor: 'pointer',
                    borderRadius: 12,
                    padding: '3px 10px',
                    fontSize: 12,
                    background: 'var(--ds-surface-secondary, transparent)',
                    border: '1px solid var(--ds-border)',
                    whiteSpace: 'nowrap',
                  }}
                >
                  <ThunderboltOutlined style={{ color: 'var(--ds-primary, inherit)' }} /> {cmd}
                </Tag>
              ))}
            </div>

            {/* 消息历史流 */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {chatMessages.map((msg) => {
                const isUser = msg.role === 'user';
                return (
                  <div
                    key={msg.id}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: isUser ? 'flex-end' : 'flex-start',
                    }}
                  >
                    <div
                      style={{
                        maxWidth: '85%',
                        padding: '8px 12px',
                        borderRadius: 12,
                        background: isUser ? 'var(--ds-primary, inherit)' : 'var(--ds-surface-secondary, transparent)',
                        color: isUser ? 'var(--ds-text-inverse, inherit)' : 'var(--ds-text-primary)',
                        border: isUser ? 'none' : '1px solid var(--ds-border)',
                        fontSize: 14,
                        lineHeight: 1.6,
                        wordBreak: 'break-word',
                        whiteSpace: 'pre-wrap',
                      }}
                    >
                      {msg.content}
                    </div>
                    <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', marginTop: 2, padding: '0 4px' }}>
                      {new Date(msg.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* ========== 模式 ②：移动码字与审阅 (Mobile Editor & Outline) ========== */}
        {activeMode === 'editor' && (
          <div
            style={{
              flex: 1,
              display: 'flex',
              flexDirection: 'column',
              minHeight: 0,
              position: 'relative',
            }}
          >
            {/* 子模式切换与排版工具条 */}
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                padding: '6px 12px',
                borderBottom: '1px solid var(--ds-separator)',
                background: 'var(--ds-surface)',
                flexShrink: 0,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <Button
                  size="small"
                  type={editorSubMode === 'read' ? 'primary' : 'default'}
                  icon={<ReadOutlined />}
                  onClick={() => setEditorSubMode('read')}
                  style={{ borderRadius: 6, fontSize: 12 }}
                >
                  审阅排版
                </Button>
                <Button
                  size="small"
                  type={editorSubMode === 'edit' ? 'primary' : 'default'}
                  icon={<EditOutlined />}
                  onClick={() => setEditorSubMode('edit')}
                  style={{ borderRadius: 6, fontSize: 12 }}
                >
                  快速编辑
                </Button>
              </div>

              {editorSubMode === 'read' ? (
                /* 字号与护眼主题切换 */
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                    <button
                      type="button"
                      onClick={() => setFontSize((s) => Math.max(13, s - 1))}
                      style={{ border: 'none', background: 'transparent', cursor: 'pointer', fontSize: 12, padding: '2px 6px', color: 'inherit' }}
                    >
                      A-
                    </button>
                    <span style={{ fontSize: 12 }}>{fontSize}px</span>
                    <button
                      type="button"
                      onClick={() => setFontSize((s) => Math.min(26, s + 1))}
                      style={{ border: 'none', background: 'transparent', cursor: 'pointer', fontSize: 12, padding: '2px 6px', color: 'inherit' }}
                    >
                      A+
                    </button>
                  </div>
                  <div style={{ display: 'flex', gap: 4 }}>
                    {(['light', 'green', 'dark'] as const).map((t) => (
                      <button
                        key={t}
                        type="button"
                        onClick={() => setReaderTheme(t)}
                        style={{
                          width: 18,
                          height: 18,
                          borderRadius: '50%',
                          border: readerTheme === t ? '2px solid var(--ds-primary)' : '1px solid var(--ds-border)',
                          background: t === 'light' ? 'var(--ds-canvas)' : t === 'green' ? 'var(--ds-surface-secondary)' : 'var(--ds-surface)',
                          cursor: 'pointer',
                          padding: 0,
                        }}
                      />
                    ))}
                  </div>
                </div>
              ) : (
                /* 常用排版快速条 */
                <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                  <Button size="small" onClick={() => handleFormatAction('indent')} style={{ fontSize: 11, padding: '0 6px' }}>
                    缩进
                  </Button>
                  <Button size="small" onClick={() => handleFormatAction('dash')} style={{ fontSize: 11, padding: '0 6px' }}>
                    ——
                  </Button>
                  <Button size="small" onClick={() => handleFormatAction('ellipsis')} style={{ fontSize: 11, padding: '0 6px' }}>
                    ……
                  </Button>
                  <Button size="small" onClick={() => handleFormatAction('quotes')} style={{ fontSize: 11, padding: '0 6px' }}>
                    “”
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    icon={<SaveOutlined />}
                    onClick={() => handleFormatAction('save')}
                    style={{ fontSize: 11, padding: '0 6px' }}
                  >
                    存电脑
                  </Button>
                </div>
              )}
            </div>

            {/* 编辑或审阅容器 */}
            {editorSubMode === 'read' ? (
              <div
                ref={readerContainerRef}
                style={{
                  flex: 1,
                  overflowY: 'auto',
                  WebkitOverflowScrolling: 'touch',
                  padding: '16px 20px 80px',
                  ...readerThemeStyles[readerTheme],
                }}
              >
                <h1 style={{ fontSize: 20, fontWeight: 700, margin: '0 0 16px', lineHeight: 1.4 }}>
                  {chapterTitle || '未命名章节'}
                </h1>
                {formattedParagraphs.length > 0 ? (
                  formattedParagraphs.map((para, idx) => (
                    <p
                      key={idx}
                      style={{
                        fontSize: `${fontSize}px`,
                        lineHeight: 1.85,
                        textIndent: '2em',
                        margin: '0 0 1.2em 0',
                        textAlign: 'justify',
                        wordBreak: 'break-word',
                      }}
                    >
                      {para}
                    </p>
                  ))
                ) : (
                  <div style={{ textAlign: 'center', padding: '40px 0', opacity: 0.6 }}>
                    电脑端当前未打开章节或正文为空，开始输入将自动随动同步
                  </div>
                )}

                {/* 翻页栏 */}
                <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 32, gap: 12 }}>
                  <Button
                    size="large"
                    icon={<LeftOutlined />}
                    onClick={() => {
                      sendRemoteAction('prev_chapter');
                      message.info('已通知电脑切换上一章');
                    }}
                    style={{ flex: 1, height: 42, borderRadius: 8 }}
                  >
                    上一章
                  </Button>
                  <Button
                    size="large"
                    onClick={() => {
                      sendRemoteAction('next_chapter');
                      message.info('已通知电脑切换下一章');
                    }}
                    style={{ flex: 1, height: 42, borderRadius: 8 }}
                  >
                    下一章 <RightOutlined />
                  </Button>
                </div>
              </div>
            ) : (
              <div style={{ flex: 1, display: 'flex', flexDirection: 'column', padding: 12 }}>
                <TextArea
                  value={localContent}
                  onChange={(e) => {
                    setLocalContent(e.target.value);
                    sendRemoteAction('UPDATE_CONTENT', { text: e.target.value });
                  }}
                  placeholder="在此直接轻量修改章节正文，修改将毫秒级双向同步至电脑端..."
                  style={{
                    flex: 1,
                    resize: 'none',
                    fontSize: 16,
                    lineHeight: 1.7,
                    borderRadius: 8,
                    padding: 12,
                    background: 'var(--ds-surface)',
                  }}
                />
              </div>
            )}
          </div>
        )}

        {/* ========== 模式 ③：实时同屏 (Live Screen Mirror) ========== */}
        {activeMode === 'mirror' && (
          <div
            style={{
              flex: 1,
              position: 'relative',
              background: 'var(--ds-surface-secondary, var(--ds-canvas))',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              overflow: 'hidden',
            }}
          >
            {latestScreenFrame ? (
              <img
                ref={mirrorImgRef}
                src={latestScreenFrame}
                alt="PC 屏幕实时同屏流"
                onClick={handleMirrorClick}
                style={{
                  maxWidth: '100%',
                  maxHeight: '100%',
                  objectFit: 'contain',
                  cursor: 'crosshair',
                  userSelect: 'none',
                }}
              />
            ) : (
              <div style={{ textAlign: 'center', color: 'inherit', padding: 20 }}>
                <DesktopOutlined style={{ fontSize: 48, marginBottom: 16, opacity: 0.7 }} />
                <div style={{ fontSize: 15, fontWeight: 500, marginBottom: 8 }}>暂未收到电脑端屏幕画面</div>
                <div style={{ fontSize: 12, opacity: 0.6, marginBottom: 16 }}>
                  请确认电脑端「设置 → 远程访问」中的【实时屏幕推流】已开启
                </div>
                <Button
                  type="primary"
                  ghost
                  icon={<ReloadOutlined />}
                  onClick={() => connect('mobile', '刷新连线')}
                >
                  刷新同屏
                </Button>
              </div>
            )}

            {/* 同屏悬浮快捷控制条 */}
            <div
              style={{
                position: 'absolute',
                bottom: 'calc(12px + env(safe-area-inset-bottom, 0px))',
                left: '50%',
                transform: 'translateX(-50%)',
                background: 'var(--ds-glass-bg, var(--ds-surface))',
                backdropFilter: 'blur(10px)',
                borderRadius: 24,
                padding: '4px 10px',
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                zIndex: DS_Z.fab,
                boxShadow: '0 4px 16px var(--ds-card-shadow, transparent)',
              }}
            >
              <Button
                type="text"
                size="small"
                onClick={() => {
                  sendRemoteAction('NAVIGATE', { path: '/' });
                  message.info('已通知电脑切回主界面');
                }}
                style={{ color: 'inherit', fontSize: 12 }}
              >
                切主界面
              </Button>
              <Button
                type="text"
                size="small"
                onClick={() => {
                  sendRemoteAction('NAVIGATE', { path: '/browser' });
                  message.info('已通知电脑打开浏览器');
                }}
                style={{ color: 'inherit', fontSize: 12 }}
              >
                开浏览器
              </Button>
              <Button
                type="text"
                size="small"
                onClick={() => {
                  sendRemoteAction('scroll_top');
                }}
                icon={<VerticalAlignTopOutlined />}
                style={{ color: 'inherit', fontSize: 12 }}
              />
              <Button
                type="text"
                size="small"
                onClick={() => {
                  sendRemoteAction('scroll_bottom');
                }}
                icon={<VerticalAlignBottomOutlined />}
                style={{ color: 'inherit', fontSize: 12 }}
              />
              <Button
                type="text"
                size="small"
                onClick={() => connect('mobile', '刷新画面')}
                icon={<ReloadOutlined />}
                style={{ color: 'inherit', fontSize: 12 }}
              />
            </div>
          </div>
        )}
      </main>

      {/* ==================== 底部防放大双行输入坞 ==================== */}
      {activeMode !== 'mirror' && (
        <footer
          style={{
            background: 'var(--ds-surface)',
            borderTop: '1px solid var(--ds-border)',
            padding: '8px 10px',
            paddingBottom: 'calc(8px + env(safe-area-inset-bottom, 0px))',
            flexShrink: 0,
            zIndex: DS_Z.fab,
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
          }}
        >
          {/* 上行快捷标签 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, overflowX: 'auto', paddingBottom: 2 }}>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', whiteSpace: 'nowrap' }}>
              <TagOutlined /> 标签:
            </span>
            {INSPIRATION_TAGS.map((t) => (
              <Tag
                key={t}
                onClick={() => handleAddTag(t)}
                style={{
                  cursor: 'pointer',
                  margin: 0,
                  fontSize: 11,
                  padding: '1px 6px',
                  borderRadius: 6,
                  background: 'var(--ds-surface-secondary, transparent)',
                  border: '1px solid var(--ds-border)',
                }}
              >
                {t}
              </Tag>
            ))}
          </div>

          {/* 下行输入与发送（输入框 font-size 强约束为 16px，杜绝 iOS Safari 聚焦放大） */}
          <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8 }}>
            <TextArea
              rows={1}
              autoSize={{ minRows: 1, maxRows: 3 }}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              onPressEnter={(e) => {
                if (!e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
              placeholder={activeMode === 'chat' ? '输入指令协同写作，Enter 发送...' : '录入灵感直插电脑光标，Enter 发送...'}
              style={{
                fontSize: 16,
                borderRadius: 8,
                padding: '6px 10px',
                background: 'var(--ds-surface-secondary, transparent)',
                border: '1px solid var(--ds-border)',
                lineHeight: 1.4,
              }}
            />
            <Button
              type="primary"
              icon={<SendOutlined />}
              loading={sendingInput}
              onClick={handleSend}
              style={{
                height: 36,
                minWidth: 54,
                borderRadius: 8,
                fontWeight: 600,
              }}
            >
              发送
            </Button>
          </div>
        </footer>
      )}

      {/* ==================== 目录与会话弹窗 ==================== */}
      <Modal
        open={drawerOpen}
        onCancel={() => setDrawerOpen(false)}
        footer={null}
        centered
        width={480}
        title="章节目录与协作设备"
        zIndex={DS_Z.modal}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
          {/* 当前作品与随动路径 */}
          <div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginBottom: 4 }}>当前随动路径</div>
            <Tag color="blue" style={{ fontSize: 12, padding: '2px 8px' }}>
              {currentPath || '/'}
            </Tag>
          </div>

          {/* 协同设备列表 */}
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>已连接设备 ({connectedDevices.length})</div>
            {connectedDevices.length === 0 ? (
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>暂无其他在线设备</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {connectedDevices.map((dev) => (
                  <div
                    key={dev.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '8px 10px',
                      background: 'var(--ds-surface-secondary, transparent)',
                      border: '1px solid var(--ds-border)',
                      borderRadius: 8,
                      fontSize: 12,
                    }}
                  >
                    <span>{dev.name || dev.id}</span>
                    <Tag color={dev.type === 'pc' ? 'blue' : 'green'}>{dev.type === 'pc' ? '电脑端' : '移动端'}</Tag>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 快捷页面跳转 */}
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>快捷操作</div>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Button
                block
                icon={<GlobalOutlined />}
                onClick={() => {
                  setDrawerOpen(false);
                  sessionStorage.setItem('lizuihaoshi_mobile_welcomed', '1');
                  sessionStorage.setItem('lizuihaoshi_mobile_mode', 'active');
                  navigate('/?from=mobile');
                }}
              >
                切换至完整工作台
              </Button>
              <Button
                block
                icon={<ReloadOutlined />}
                onClick={() => {
                  setDrawerOpen(false);
                  connect('mobile', '重新连线');
                  message.info('正在重新连接信令中枢...');
                }}
              >
                重连信令中枢
              </Button>
            </Space>
          </div>
        </div>
      </Modal>
    </div>
  );
}
