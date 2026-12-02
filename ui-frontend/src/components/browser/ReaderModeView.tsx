/**
 * ReaderModeView.tsx — 对标 Edge 沉浸式阅读器 (Immersive Reader)
 *
 * 剥离网页广告与干扰元素，以排版优美的排版格式呈现正文与大纲，
 * 适合小说作者查阅资料、拆解剧情、阅读范文。
 */

import { useEffect, useState } from 'react';
import { Button, Spin, Tooltip, message } from 'antd';
import {
  CloseOutlined,
  CopyOutlined,
  FontSizeOutlined,
  BgColorsOutlined,
  BookOutlined,
} from '@ant-design/icons';
import { webBrowserApi } from '@/api/webBrowser';
import { DS_Z } from '@/design-system/tokens/layers';

export interface ReaderModeViewProps {
  sessionId: string;
  url: string;
  title: string;
  onClose: () => void;
}

type ReaderTheme = 'light' | 'sepia' | 'dark';

export default function ReaderModeView({ sessionId, url, title, onClose }: ReaderModeViewProps) {
  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<{
    title: string;
    url: string;
    headings: string[];
    content: string;
    total_chars?: number;
    error?: string;
  } | null>(null);

  const [fontSize, setFontSize] = useState<number>(16);
  const [theme, setTheme] = useState<ReaderTheme>('sepia');

  useEffect(() => {
    let active = true;
    setLoading(true);
    webBrowserApi
      .getTextContent(sessionId, 20000)
      .then((res: any) => {
        if (!active) return;
        const body = res?.data ?? res;
        setData(body);
      })
      .catch((err) => {
        if (!active) return;
        message.warning('提取正文失败，可能页面未完全加载');
        setData({
          title,
          url,
          headings: [],
          content: '无法提取网页正文，请确保网页已完成加载后重试。',
          error: String(err),
        });
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [sessionId, title, url]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  const copyContent = () => {
    if (!data?.content) return;
    navigator.clipboard
      .writeText(`${data.title || title}\n\n${data.content}`)
      .then(() => message.success('已复制阅读器正文'))
      .catch(() => message.error('复制失败'));
  };

  const cycleTheme = () => {
    const themes: ReaderTheme[] = ['sepia', 'light', 'dark'];
    const next = themes[(themes.indexOf(theme) + 1) % themes.length];
    setTheme(next);
  };

  const themeStyles: Record<
    ReaderTheme,
    { bg: string; text: string; headerBg: string; border: string; subText: string }
  > = {
    light: {
      bg: 'var(--ds-bg-surface)',
      text: 'var(--ds-text-primary)',
      headerBg: 'var(--ds-bg-canvas-secondary)',
      border: 'var(--ds-border-default)',
      subText: 'var(--ds-text-secondary)',
    },
    sepia: {
      bg: 'var(--ds-sepia-bg, var(--ds-surface-subtle))',
      text: 'var(--ds-sepia-text, var(--ds-text-primary))',
      headerBg: 'var(--ds-sepia-header, var(--ds-bg-canvas-secondary))',
      border: 'var(--ds-sepia-border, var(--ds-border-default))',
      subText: 'var(--ds-sepia-subtext, var(--ds-text-secondary))',
    },
    dark: {
      bg: 'var(--ds-bg-canvas, var(--ds-neutral-900))',
      text: 'var(--ds-text-primary, var(--ds-neutral-100))',
      headerBg: 'var(--ds-surface, var(--ds-neutral-800))',
      border: 'var(--ds-border-default, var(--ds-neutral-700))',
      subText: 'var(--ds-text-secondary, var(--ds-neutral-400))',
    },
  };

  const currentTheme = themeStyles[theme];

  return (
    <div
      style={{
        position: 'absolute',
        inset: 0,
        zIndex: DS_Z.drawer,
        background: currentTheme.bg,
        color: currentTheme.text,
        display: 'flex',
        flexDirection: 'column',
        fontFamily:
          '"Noto Serif SC", "Source Han Serif SC", "Songti SC", "SimSun", Georgia, serif',
        overflow: 'hidden',
      }}
    >
      {/* 顶部工具栏 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '8px 24px',
          background: currentTheme.headerBg,
          borderBottom: `1px solid ${currentTheme.border}`,
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 600 }}>
          <BookOutlined style={{ color: 'var(--ds-accent)' }} />
          <span>沉浸式阅读器</span>
          {data?.total_chars ? (
            <span style={{ fontSize: 11, color: currentTheme.subText, fontWeight: 'normal' }}>
              ({data.total_chars} 字)
            </span>
          ) : null}
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Tooltip title={`字号: ${fontSize}px`}>
            <Button
              type="text"
              size="small"
              icon={<FontSizeOutlined />}
              onClick={() => setFontSize((s) => (s >= 22 ? 14 : s + 2))}
              style={{ color: currentTheme.text }}
            >
              {fontSize}px
            </Button>
          </Tooltip>

          <Tooltip title="切换阅读主题 (羊皮纸 / 纯白 / 暗夜)">
            <Button
              type="text"
              size="small"
              icon={<BgColorsOutlined />}
              onClick={cycleTheme}
              style={{ color: currentTheme.text }}
            >
              {theme === 'sepia' ? '羊皮纸' : theme === 'light' ? '纯白' : '暗夜'}
            </Button>
          </Tooltip>

          <Tooltip title="复制正文文本">
            <Button
              type="text"
              size="small"
              icon={<CopyOutlined />}
              onClick={copyContent}
              disabled={!data?.content}
              style={{ color: currentTheme.text }}
            >
              复制
            </Button>
          </Tooltip>

          <div style={{ width: 1, height: 16, background: currentTheme.border }} />

          <Tooltip title="退出阅读器 (Esc)">
            <Button
              type="text"
              size="small"
              icon={<CloseOutlined />}
              onClick={onClose}
              style={{ color: currentTheme.text }}
            />
          </Tooltip>
        </div>
      </div>

      {/* 正文滚动区域 */}
      <div
        style={{
          flex: 1,
          overflowY: 'auto',
          padding: '36px 24px',
          display: 'flex',
          justifyContent: 'center',
        }}
      >
        {loading ? (
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 16,
              height: '100%',
              minHeight: 280,
            }}
          >
            <Spin size="large" />
            <span style={{ color: currentTheme.subText, fontSize: 13 }}>正在提取网页正文排版…</span>
          </div>
        ) : (
          <article
            style={{
              width: 'min(760px, 100%)',
              lineHeight: 1.85,
              fontSize,
            }}
          >
            <h1
              style={{
                fontSize: fontSize + 10,
                fontWeight: 700,
                marginBottom: 12,
                color: currentTheme.text,
                lineHeight: 1.35,
              }}
            >
              {data?.title || title || '无标题文档'}
            </h1>

            <div
              style={{
                fontSize: 12,
                color: currentTheme.subText,
                marginBottom: 28,
                paddingBottom: 16,
                borderBottom: `1px solid ${currentTheme.border}`,
                wordBreak: 'break-all',
              }}
            >
              来源：{data?.url || url}
            </div>

            {data?.headings && data.headings.length > 0 ? (
              <div
                style={{
                  background: 'var(--ds-surface-subtle)',
                  padding: '12px 16px',
                  borderRadius: 8,
                  marginBottom: 24,
                  fontSize: fontSize - 2,
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: 6, color: currentTheme.subText }}>
                  目录纲要
                </div>
                <ul style={{ margin: 0, paddingLeft: 20 }}>
                  {data.headings.map((h, i) => (
                    <li key={i} style={{ marginBottom: 4 }}>
                      {h}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div
              style={{
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                textAlign: 'justify',
              }}
            >
              {data?.content || '暂无正文内容'}
            </div>
          </article>
        )}
      </div>
    </div>
  );
}
