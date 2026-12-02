/**
 * SelectionLorebookBar.tsx — 网页划词即入设定库浮动操作条
 *
 * 作者在内置浏览器查阅资料时，划选文字即可在光标旁快捷呼出：
 * [+ 存入世界观设定]、[+ 设为人物素材]、[提炼文风金句]、[让 AI 按此段扩写]
 */

import { useEffect, useRef, useState } from 'react';
import { Button, message, Tooltip } from 'antd';
import {
  GlobalOutlined,
  UserOutlined,
  HighlightOutlined,
  RobotOutlined,
  TranslationOutlined,
  CopyOutlined,
  CloseOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import { webBrowserApi } from '@/api/webBrowser';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';

export interface SelectionLorebookBarProps {
  open: boolean;
  text: string;
  position: { x: number; y: number };
  pageUrl?: string;
  pageTitle?: string;
  onClose: () => void;
}

export default function SelectionLorebookBar({
  open,
  text,
  position,
  pageUrl = '',
  pageTitle = '',
  onClose,
}: SelectionLorebookBarProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [translating, setTranslating] = useState(false);
  const [translatedText, setTranslatedText] = useState('');

  useEffect(() => {
    setTranslatedText('');
    setTranslating(false);
  }, [text, open]);

  // 点击外部自动关闭
  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        onClose();
      }
    };
    window.addEventListener('mousedown', handlePointerDown);
    return () => window.removeEventListener('mousedown', handlePointerDown);
  }, [open, onClose]);

  if (!open || !text.trim()) return null;

  const cleanText = text.trim();
  const titleSnippet = cleanText.length > 14 ? `${cleanText.slice(0, 14)}…` : cleanText;

  // 1. 存入世界观设定
  const handleSaveWorld = async () => {
    try {
      await useInspirationBoxStore.getState().createObject({
        title: `【世界观】${titleSnippet}`,
        user_note: cleanText,
        source_type: 'world_setting',
        evidence: [{ raw_text: cleanText, source_work_id: pageTitle || pageUrl }],
      });
      message.success('已存入灵感箱（世界观设定）');
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: {} }));
      }
      onClose();
    } catch (err) {
      message.error('保存失败，请稍后再试');
    }
  };

  // 2. 设为人物素材
  const handleSaveCharacter = async () => {
    try {
      await useInspirationBoxStore.getState().createObject({
        title: `【人物素材】${titleSnippet}`,
        user_note: cleanText,
        source_type: 'character_lore',
        evidence: [{ raw_text: cleanText, source_work_id: pageTitle || pageUrl }],
      });
      message.success('已存为人物素材');
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('novel-entities-changed', { detail: {} }));
      }
      onClose();
    } catch (err) {
      message.error('保存失败，请稍后再试');
    }
  };

  // 3. 提炼文风金句
  const handleSaveStyleQuote = async () => {
    try {
      await useInspirationBoxStore.getState().createObject({
        title: `【文风金句】${titleSnippet}`,
        user_note: cleanText,
        source_type: 'style_quote',
        evidence: [{ raw_text: cleanText, source_work_id: pageTitle || pageUrl }],
      });
      message.success('已提炼至文风金句');
      onClose();
    } catch (err) {
      message.error('保存失败，请稍后再试');
    }
  };

  // 4. 让 AI 按此段扩写
  const handleAIExpand = () => {
    try {
      const prompt = `请参考以下段落进行剧情扩写与文风润色：\n\n"${cleanText}"`;
      useGlobalAIAssistantStore.getState().setPendingPrompt(prompt);
      useGlobalAIAssistantStore.getState().setOpen(true);
      if (typeof navigator !== 'undefined' && navigator.clipboard) {
        navigator.clipboard.writeText(prompt).catch(() => {});
      }
      message.success('已唤起 AI 助手并填入参考段落');
      onClose();
    } catch (err) {
      message.error('唤起 AI 助手失败，请稍后再试');
    }
  };

  // 5. 划词即刻翻译
  const handleTranslateSelection = async () => {
    if (translating) return;
    setTranslating(true);
    try {
      const res: any = await webBrowserApi.translate([cleanText]);
      const list: string[] = res?.data?.data?.translations ?? res?.data?.translations ?? [];
      const out = (list[0] || '').trim();
      if (out) {
        setTranslatedText(out);
      } else {
        message.warning('未获取到译文，请稍后再试');
      }
    } catch (err: any) {
      console.warn('selection translate failed:', err);
      if (!err?.response?.data?.detail) {
        message.error('翻译失败，请稍后再试');
      }
    } finally {
      setTranslating(false);
    }
  };

  // 避免超出视口边界
  const winW = typeof window !== 'undefined' ? window.innerWidth : 1200;
  const winH = typeof window !== 'undefined' ? window.innerHeight : 800;
  const safeLeft = Math.max(12, Math.min(position.x - 215, winW - 450));
  const safeTop = Math.max(12, Math.min(position.y - 48, winH - 120));

  return (
    <div
      ref={containerRef}
      role="toolbar"
      aria-label="划词快捷操作"
      style={{
        position: 'fixed',
        left: safeLeft,
        top: safeTop,
        zIndex: DS_Z.panel,
        display: 'inline-flex',
        flexDirection: 'column',
        gap: 6,
        padding: translatedText ? '6px 8px 8px' : '3px 6px',
        background: 'var(--ds-surface-elevated)',
        border: '1px solid var(--ds-border-hover)',
        borderRadius: translatedText ? 14 : 20,
        boxShadow: 'var(--ds-shadow-modal)',
        backdropFilter: 'blur(8px)',
        userSelect: 'none',
        maxWidth: 440,
      }}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
        <Tooltip title="翻译选中文本">
          <Button
            size="small"
            type={translatedText ? 'primary' : 'text'}
            loading={translating}
            icon={<TranslationOutlined style={{ color: translatedText ? undefined : 'var(--ds-brand-pear)' }} />}
            onClick={handleTranslateSelection}
            style={{ fontSize: 12, padding: '0 8px', borderRadius: 14 }}
          >
            翻译
          </Button>
        </Tooltip>

        <Tooltip title="存入灵感箱世界观设定">
          <Button
            size="small"
            type="text"
            icon={<GlobalOutlined style={{ color: 'var(--ds-primary)' }} />}
            onClick={handleSaveWorld}
            style={{ fontSize: 12, padding: '0 8px', borderRadius: 14 }}
          >
            + 世界观
          </Button>
        </Tooltip>

        <Tooltip title="存入人物素材库">
          <Button
            size="small"
            type="text"
            icon={<UserOutlined style={{ color: 'var(--ds-success)' }} />}
            onClick={handleSaveCharacter}
            style={{ fontSize: 12, padding: '0 8px', borderRadius: 14 }}
          >
            + 人物素材
          </Button>
        </Tooltip>

        <Tooltip title="存为文风金句">
          <Button
            size="small"
            type="text"
            icon={<HighlightOutlined style={{ color: 'var(--ds-warning)' }} />}
            onClick={handleSaveStyleQuote}
            style={{ fontSize: 12, padding: '0 8px', borderRadius: 14 }}
          >
            提炼金句
          </Button>
        </Tooltip>

        <Tooltip title="唤起 AI 助手参考扩写">
          <Button
            size="small"
            type="primary"
            ghost
            icon={<RobotOutlined />}
            onClick={handleAIExpand}
            style={{ fontSize: 12, padding: '0 8px', borderRadius: 14 }}
          >
            AI 扩写
          </Button>
        </Tooltip>

        <Button
          size="small"
          type="text"
          icon={<CloseOutlined style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }} />}
          onClick={onClose}
          style={{ width: 22, height: 22, padding: 0, borderRadius: 11 }}
          aria-label="关闭操作条"
        />
      </div>

      {translatedText && (
        <div
          style={{
            padding: '8px 10px',
            borderRadius: 10,
            background: 'var(--ds-canvas-secondary)',
            border: '1px solid var(--ds-border)',
            fontSize: 12.5,
            lineHeight: 1.55,
            color: 'var(--ds-text-primary)',
            userSelect: 'text',
            maxHeight: 160,
            overflowY: 'auto',
          }}
        >
          <div style={{ wordBreak: 'break-word' }}>{translatedText}</div>
          <div
            style={{
              display: 'flex',
              justifyContent: 'flex-end',
              gap: 6,
              marginTop: 6,
            }}
          >
            <Button
              size="small"
              type="text"
              icon={<CopyOutlined />}
              onClick={() => {
                if (typeof navigator !== 'undefined' && navigator.clipboard) {
                  navigator.clipboard
                    .writeText(translatedText)
                    .then(() => message.success('已复制译文'))
                    .catch((err) => console.warn('copy translation failed:', err));
                }
              }}
              style={{ fontSize: 11.5 }}
            >
              复制译文
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
