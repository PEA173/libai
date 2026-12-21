/**
 * EditorAppearancePopover — 编辑器「外观 Aa」浮层。
 *
 * 2026-12-20 菜单合并线A 瘦身：只留字号 / 行宽 / 纸面背景三件写作时真调的；
 * 字体选择与下载、氛围背景开关、界面密度移设置页（浮层底部一行直达），
 * 氛围图自定义全套（上传/粘贴/AI生成/模糊暗化裁切缩放）下线——氛围渲染本身
 * 保留，已开启的用户在设置页关，封面/渐变来源按既有偏好继续生效。
 * 真源不变：字号/纸面 readingPrefs，行宽 lineWidthPrefs。
 */
import { useState } from 'react';
import { Button, Popover, Segmented } from 'antd';
import { useNavigate } from 'react-router-dom';
import { useReadingPrefs, type ReadingThemeMode } from '../../reader/readingPrefs';
import { EDITOR_LINE_WIDTH_OPTIONS, useEditorLineWidth, type EditorLineWidthKey } from '../lineWidthPrefs';

export interface EditorAppearancePopoverProps {
  /** @deprecated 氛围图下线后不再用；保留 prop 兼容调用方 */
  hasCover?: boolean;
  /** @deprecated 同上 */
  coverUrl?: string;
  /** toolbar=工具栏 Aa 按钮；zen=专注胶囊文字按钮 */
  variant?: 'toolbar' | 'zen';
  textColor?: string;
  showLabel?: boolean;
  /** @deprecated 氛围图下线后不再用；保留 prop 兼容调用方 */
  novelId?: string;
  /** @deprecated 同上 */
  novelTitle?: string;
}

const PAPER_OPTIONS: Array<{ label: string; value: ReadingThemeMode }> = [
  { label: '跟随主题', value: 'follow' },
  { label: '明亮', value: 'light' },
  { label: '护眼', value: 'eye' },
  { label: '深色', value: 'dark' },
];

const LINE_WIDTH_SHORT: Record<EditorLineWidthKey, string> = {
  narrow: '窄',
  standard: '标准',
  wide: '宽',
  full: '不限宽',
};

function Row({ label, hint, stack, children }: { label: string; hint?: string; stack?: boolean; children: React.ReactNode }) {
  if (stack) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, padding: '2px 0' }}>
        <span style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
          {label}
          {hint ? <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginLeft: 6 }}>{hint}</span> : null}
        </span>
        {children}
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, minHeight: 32 }}>
      <span style={{ fontSize: 13, color: 'var(--ds-text-primary)', flexShrink: 0 }}>
        {label}
        {hint ? <span style={{ display: 'block', fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{hint}</span> : null}
      </span>
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>{children}</span>
    </div>
  );
}

export default function EditorAppearancePopover({
  variant = 'toolbar',
  textColor,
  showLabel = true,
}: EditorAppearancePopoverProps) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [readingPrefs, updateReadingPrefs] = useReadingPrefs();
  const [lineWidthKey, setLineWidthKey] = useEditorLineWidth();

  const content = (
    <div data-testid="editor-appearance-popover" style={{ width: 'min(300px, calc(100vw - 24px))', display: 'flex', flexDirection: 'column', gap: 6, padding: '2px 2px 4px' }}>
      <Row label="字号" hint="正文与阅读预览共用">
        <Button size="small" type="text" aria-label="减小字号"
          disabled={readingPrefs.fontSize <= 14}
          onClick={() => updateReadingPrefs({ fontSize: Math.max(14, readingPrefs.fontSize - 1) })}>A-</Button>
        <span data-testid="appearance-font-size" style={{ fontSize: 13, minWidth: 28, textAlign: 'center' }}>{readingPrefs.fontSize}</span>
        <Button size="small" type="text" aria-label="增大字号"
          disabled={readingPrefs.fontSize >= 28}
          onClick={() => updateReadingPrefs({ fontSize: Math.min(28, readingPrefs.fontSize + 1) })}>A+</Button>
      </Row>
      <Row label="行宽">
        <Segmented
          size="small"
          value={lineWidthKey}
          onChange={(v) => setLineWidthKey(v as EditorLineWidthKey)}
          options={EDITOR_LINE_WIDTH_OPTIONS.map((o) => ({ label: LINE_WIDTH_SHORT[o.key], value: o.key }))}
        />
      </Row>
      <Row label="纸面背景" hint="纸面与阅读预览共用" stack>
        <Segmented
          size="small"
          block
          value={readingPrefs.themeMode}
          onChange={(v) => updateReadingPrefs({ themeMode: v as ReadingThemeMode })}
          options={PAPER_OPTIONS}
        />
      </Row>
      <div style={{ borderTop: '1px solid var(--ds-border)', paddingTop: 6, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>字体 / 氛围背景 / 界面密度</span>
        <Button size="small" type="link" style={{ padding: 0, fontSize: 12 }}
          onClick={() => { setOpen(false); navigate('/settings'); }}>
          在设置里调 →
        </Button>
      </div>
    </div>
  );

  const trigger = variant === 'zen' ? (
    <Button size="small" type="text" aria-label="外观设置" data-testid="appearance-trigger"
      style={{ fontSize: 12, color: textColor, padding: '0 6px' }}>
      外观
    </Button>
  ) : (
    <Button type="text" size="small" aria-label="外观设置" data-testid="appearance-trigger"
      style={{ color: textColor, flexShrink: 0, fontWeight: 600, padding: '0 6px', gap: 4 }}>
      <span style={{ fontSize: 13 }}>Aa</span>
      {showLabel && <span style={{ fontSize: 13 }}>外观</span>}
    </Button>
  );

  return (
    <Popover trigger="click" placement="bottomRight" open={open} onOpenChange={setOpen} content={content}>
      {/* D线：Tooltip 与 Popover 双浮层重叠，按钮文案「Aa 外观」自明 */}{trigger}
    </Popover>
  );
}
