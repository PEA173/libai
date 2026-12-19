/**
 * MobileCompanionView.tsx — 远程访问与移动伴侣标准视图
 *
 * 现代化三模竖屏标准排布：
 * ① 🤖 灵感速记 (Memo)：速记真同步到电脑备忘（手机审批无发送方，不做假审批卡）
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
  EditOutlined,
  ReadOutlined,
  RobotOutlined,
  TagOutlined,
  VerticalAlignTopOutlined,
  VerticalAlignBottomOutlined,
} from '@ant-design/icons';
import { useMobileSyncStore } from '@/stores/useMobileSyncStore';
import client from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';

const { TextArea } = Input;

// 常用灵感快捷标签
const INSPIRATION_TAGS = ['【伏笔】', '【转折】', '【对白】', '【人设】', '【细节】'];

// 会话消息数据接口
export interface MobileChatMessage {
  id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  timestamp: number;
}

export default function MobileCompanionView() {
  const navigate = useNavigate();

  // 三模核心状态: 'chat' (灵感速记) | 'editor' (码字与审阅) | 'mirror' (实时同屏)
  const [activeMode, setActiveMode] = useState<'chat' | 'editor' | 'mirror'>('editor');

  // 侧滑目录抽屉
  const [drawerOpen, setDrawerOpen] = useState(false);

  // 移动码字与审阅状态
  const [editorSubMode, setEditorSubMode] = useState<'read' | 'edit'>('read');
  const [localContent, setLocalContent] = useState('');
  const [fontSize, setFontSize] = useState(17);
  const [readerTheme, setReaderTheme] = useState<'light' | 'green' | 'dark'>('light');

  // 速记说明流状态
  const chatMessages: MobileChatMessage[] = [
    {
      id: 'init_welcome',
      role: 'assistant',
      content: '手机伴侣：可以审阅电脑端章节、录入灵感速记（发送即同步到电脑备忘）、遥控电脑端翻页滚动。',
      timestamp: Date.now(),
    },
  ];

  // 底部输入坞状态
  const [inputText, setInputText] = useState('');
  const [sendingInput, setSendingInput] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);

  const readerContainerRef = useRef<HTMLDivElement>(null);
  const mirrorImgRef = useRef<HTMLImageElement>(null);
  // 双缓冲：新帧解码成功才上屏，坏帧/解码间隙保留上一张好帧，不闪纯色空白
  const [displayedFrame, setDisplayedFrame] = useState<string | null>(null);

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
  } = useMobileSyncStore();

  /** 遥控回执制：电脑真执行并回 ok 才报成功，未接通/超时如实报错 */
  const remote = useCallback(async (action: string, payload?: any) => {
    try {
      const r = await sendRemoteAction(action, payload);
      message.success(r.message || '电脑已执行');
      return true;
    } catch (e: any) {
      message.error(e?.message || '电脑端未执行');
      return false;
    }
  }, [sendRemoteAction]);

  // 初始化以移动端身份连接
  useEffect(() => {
    sessionStorage.setItem('lizuihaoshi_mobile_mode', 'active');
    const token = new URLSearchParams(window.location.search).get('pin') || new URLSearchParams(window.location.search).get('token');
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
  }, [connect]);

  useEffect(() => {
    if (!latestScreenFrame) return;
    let cancelled = false;
    const img = new Image();
    img.onload = () => { if (!cancelled) setDisplayedFrame(latestScreenFrame); };
    img.onerror = () => { /* 坏帧丢弃，保留上一张好帧 */ };
    img.src = latestScreenFrame;
    return () => { cancelled = true; };
  }, [latestScreenFrame]);

  // 同步正文内容到本地编辑器
  useEffect(() => {
    if (contentSnippet !== undefined) {
      setLocalContent(contentSnippet);
    }
  }, [contentSnippet]);

  // 跟随 PC 滚动
  useEffect(() => {
    if (!readerContainerRef.current) return;
    const el = readerContainerRef.current;
    const maxScroll = el.scrollHeight - el.clientHeight;
    if (maxScroll > 0 && typeof scrollRatio === 'number') {
      el.scrollTop = maxScroll * scrollRatio;
    }
  }, [scrollRatio]);

  // 发送灵感速记
  const handleSend = () => {
    const text = inputText.trim();
    if (!text) {
      message.warning('请输入速记内容');
      return;
    }

    setSendingInput(true);
    {
      // 灵感速记真同步到电脑备忘（不是插入光标处，也不是发给 AI）
      void (async () => {
        try {
          const res: any = await client.post('/settings/mobile/memo/sync', {
            memos: [{
              memo_id: `memo_${Date.now()}`,
              title: text.slice(0, 40),
              content: text,
              category: 'inspiration',
              tags: [],
            }],
          });
          if (res?.code === 0 || res?.data?.code === 0) message.success('已同步到电脑备忘');
          else message.error('同步失败，未存入电脑备忘');
        } catch {
          message.error('无法连接电脑，灵感未同步');
        }
      })();
    }
    setTimeout(() => {
      setSendingInput(false);
      setInputText('');
    }, 120);
  };

  // 快捷排版工具条操作
  const handleFormatAction = (action: 'indent' | 'dash' | 'ellipsis' | 'quotes' | 'save') => {
    if (action === 'save') {
      void remote('save');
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
      message.info('已在本机预览缩进（未同步回电脑正文）');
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
      void remote('MOUSE_CLICK', { ratioX, ratioY });
    },
    [remote],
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
              <span>{connected ? (latencyMs > 0 ? `已连接 · ${latencyMs}ms` : '已连接') : connecting ? '连线中' : '未连接'}</span>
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
                  <RobotOutlined /> 灵感速记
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
        {/* ========== 模式 ①：灵感速记 (Memo) ========== */}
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
            <div style={{ fontSize: 12, opacity: 0.75 }}>
              在下方输入灵感速记，发送即同步到电脑备忘；审批请在电脑端处理。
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
                    电脑端当前未打开章节或正文为空
                  </div>
                )}

                {/* 翻页栏 */}
                <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 32, gap: 12 }}>
                  <Button
                    size="large"
                    icon={<LeftOutlined />}
                    onClick={() => { void remote('prev_chapter'); }}
                    style={{ flex: 1, height: 42, borderRadius: 8 }}
                  >
                    上一章
                  </Button>
                  <Button
                    size="large"
                    onClick={() => { void remote('next_chapter'); }}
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
                  onChange={(e) => setLocalContent(e.target.value)}
                  placeholder="在此查看/轻量修改（本机预览，暂不会同步回电脑正文）..."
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
            {displayedFrame ? (
              <img
                ref={mirrorImgRef}
                src={displayedFrame}
                alt="电脑屏幕画面"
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
                  onClick={() => connect('mobile', '重新连接')}
                >
                  重新连接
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
                  void remote('NAVIGATE', { path: '/' });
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
                  void remote('NAVIGATE', { path: '/browser' });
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
                  void remote('scroll_top');
                }}
                icon={<VerticalAlignTopOutlined />}
                style={{ color: 'inherit', fontSize: 12 }}
              />
              <Button
                type="text"
                size="small"
                onClick={() => {
                  void remote('scroll_bottom');
                }}
                icon={<VerticalAlignBottomOutlined />}
                style={{ color: 'inherit', fontSize: 12 }}
              />
              <Button
                type="text"
                size="small"
                onClick={() => connect('mobile', '重新连接')}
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
              placeholder='写下灵感，发送后同步到电脑备忘'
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
                  connect('mobile', '重新连接');
                  message.info('正在重新连接电脑…');
                }}
              >
                重新连接电脑
              </Button>
            </Space>
          </div>
        </div>
      </Modal>
    </div>
  );
}
