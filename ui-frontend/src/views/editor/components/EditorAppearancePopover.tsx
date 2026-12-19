/**
 * EditorAppearancePopover — 编辑器「外观 Aa」浮层（B3）。
 *
 * 把散在设置页 / 阅读预览 / 管理菜单 / 专注胶囊的外观能力收一处，
 * 全部接已有真源、不新建持久化键：
 * - 字号 / 纸面背景：readingPrefs（与阅读预览、阅读器共用，B57 单一真源）
 * - 字体：/settings/fonts/* + beautyFont（下载/删除仍只在设置页）
 * - 行宽：lineWidthPrefs；氛围：atmospherePrefs（封面/内置渐变+强度）；密度：useSettingsStore
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Popover, Segmented, Select, Slider, Switch, Tooltip, message } from 'antd';
import { useNavigate } from 'react-router-dom';
import client from '@/api/client';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  loadBeautyFont, applyEditorFontFamily, beautyFontByFamily,
  editorFontFamilyStack, EDITOR_FONT_SAFE_STACK,
  getLastFontAbnormal, noteFontAbnormal, clearLastFontAbnormal,
} from '@/utils/beautyFont';
import { useReadingPrefs, type ReadingThemeMode } from '../../reader/readingPrefs';
import { EDITOR_LINE_WIDTH_OPTIONS, useEditorLineWidth, type EditorLineWidthKey } from '../lineWidthPrefs';
import {
  ATMOSPHERE_OPTIONS, atmosphereOpacity, atmosphereOption, effectiveAtmosphereSource,
  useAtmospherePrefs, type AtmosphereSource,
} from '../atmospherePrefs';
import { readAtmosphereImage, hasPrevAtmosphereImage, saveAtmosphereImage, uploadAtmosphereFile, fetchAtmosphereImage, deleteAtmosphereImage, restorePrevAtmosphereImage, ATMOSPHERE_IMG_EVENT } from '../atmosphereImage';

interface BeautyFont {
  id: string;
  name: string;
  family: string;
  installed: boolean;
  active: boolean;
}

export interface EditorAppearancePopoverProps {
  /** 当前作品是否有封面；无封面时氛围改走内置渐变，开关不灰死 */
  hasCover?: boolean;
  /** 作品封面图（氛围预览用） */
  coverUrl?: string;
  /** toolbar=工具栏 Aa 按钮；zen=专注胶囊文字按钮 */
  variant?: 'toolbar' | 'zen';
  textColor?: string;
  showLabel?: boolean;
  /** 当前作品 id：自定义氛围图作品级存储 */
  novelId?: string;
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
  hasCover,
  coverUrl,
  variant = 'toolbar',
  textColor,
  showLabel = true,
  novelId,
  novelTitle,
}: EditorAppearancePopoverProps) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [readingPrefs, updateReadingPrefs] = useReadingPrefs();
  const [lineWidthKey, setLineWidthKey] = useEditorLineWidth();
  const editorFontFamily = useSettingsStore((s) => s.editorFontFamily);
  const setEditorFontFamily = useSettingsStore((s) => s.setEditorFontFamily);
  const isDark = useSettingsStore((s) => s.theme) === 'dark';
  const atmosphere = useAtmospherePrefs();
  const effectiveAtmosphere = effectiveAtmosphereSource(atmosphere.source, Boolean(hasCover), Boolean(readAtmosphereImage(novelId)));
  const worldBackdropEnabled = useSettingsStore((s) => s.worldBackdropEnabled);
  const setWorldBackdropEnabled = useSettingsStore((s) => s.setWorldBackdropEnabled);
  const uiDensity = useSettingsStore((s) => s.uiDensity);
  const setUiDensity = useSettingsStore((s) => s.setUiDensity);
  const [customImg, setCustomImg] = useState<string | null>(() => readAtmosphereImage(novelId));
  const [hasPrev, setHasPrev] = useState(() => hasPrevAtmosphereImage(novelId));
  const [aiBusy, setAiBusy] = useState(false);
  const [aiPrompt, setAiPrompt] = useState('');
  const fileRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const sync = () => { setCustomImg(readAtmosphereImage(novelId)); setHasPrev(hasPrevAtmosphereImage(novelId)); };
    sync();
    void fetchAtmosphereImage(novelId).then(sync).catch(() => {});
    window.addEventListener(ATMOSPHERE_IMG_EVENT, sync);
    return () => window.removeEventListener(ATMOSPHERE_IMG_EVENT, sync);
  }, [novelId]);
  const applyImageSrc = useCallback(async (src: string) => {
    if (!novelId) { message.warning('未关联作品，无法保存氛围图'); return; }
    try { await saveAtmosphereImage(String(novelId), src); atmosphere.setSource('custom'); message.success('氛围图已应用（本作品）'); }
    catch (e: any) { message.error(e?.message || '氛围图保存失败'); }
  }, [novelId, atmosphere]);
  const applyFile = useCallback(async (f?: File | null) => {
    if (!f) return;
    if (!novelId) { message.warning('未关联作品，无法保存氛围图'); return; }
    try {
      await uploadAtmosphereFile(String(novelId), f);
      atmosphere.setSource('custom');
      message.success('氛围图已应用（本作品）');
    } catch (e: any) { message.error(e?.message || '氛围图上传失败'); }
  }, [novelId, atmosphere]);
  const pasteFromClipboard = useCallback(async () => {
    try {
      const items = await navigator.clipboard.read();
      for (const item of items) {
        const type = item.types.find((t) => t.startsWith('image/'));
        if (type) {
          const blob = await item.getType(type);
          await applyFile(new File([blob], 'pasted.png', { type }));
          return;
        }
      }
      message.warning('剪贴板里没有图片');
    } catch {
      message.warning('无法读取剪贴板，请点下方区域后按 Ctrl+V 粘贴');
    }
  }, [applyFile]);
  const aiGenerate = useCallback(async () => {
    if (!novelId || aiBusy) return;
    setAiBusy(true);
    try {
      const prompt = aiPrompt.trim() || `atmospheric background scenery for novel "${novelTitle || ''}", soft light, no text, no people close-up, wide composition`;
      const res: any = await client.post('/cover/generate', { engine: 'text2img', prompt, width: 1440, height: 1080, novel_id: String(novelId) });
      const url = res?.data?.image_url || res?.image_url;
      if (!url) throw new Error(res?.message || '生图未返回图片：请先在模型设置里配置生图模型，或用上传/内置渐变');
      await applyImageSrc(url.startsWith('http') || url.startsWith('data:') ? url : `${window.location.origin}${url.startsWith('/') ? '' : '/'}${url}`);
    } catch (e: any) { message.error(e?.response?.data?.detail || e?.message || 'AI 生成失败'); }
    finally { setAiBusy(false); }
  }, [novelId, aiBusy, aiPrompt, novelTitle, applyImageSrc]);
  const [fonts, setFonts] = useState<BeautyFont[]>([]);
  const [fontsLoaded, setFontsLoaded] = useState(false);
  const [applyingFont, setApplyingFont] = useState(false);
  // 当前字体异常（未知/未下载/文件损坏/记录不一致）：已自动回退默认，浮层醒目明示
  const [fontAbnormal, setFontAbnormal] = useState<{ name: string; reason: string } | null>(() => getLastFontAbnormal());

  const clearFontToDefault = useCallback(async (abnormal?: { name: string; reason: string }) => {
    applyEditorFontFamily('');
    setEditorFontFamily('');
    if (abnormal) { noteFontAbnormal(abnormal.name, abnormal.reason); setFontAbnormal(abnormal); }
    try { await client.post('/settings/fonts/reset', {}); } catch { /* 本地已回退，后端下次启动再清 */ }
  }, [setEditorFontFamily]);

  const loadFonts = useCallback(async () => {
    try {
      const [listRes, activeRes]: any[] = await Promise.all([
        client.get('/settings/fonts/list'),
        client.get('/settings/fonts/active').catch(() => null),
      ]);
      const data = listRes?.data ?? listRes;
      const list: BeautyFont[] = Array.isArray(data) ? data : data?.data ?? [];
      // 浮层只列已下载的；下载/删除仍在设置页，不复制那套逻辑
      setFonts(list.filter((f) => f.installed));
      // 与后端 active 对账：坏字体自动清除回退默认并明示，记录不一致以 active 为真源
      const active = activeRes?.data ?? null;
      const storeFamily = useSettingsStore.getState().editorFontFamily;
      if (active?.id && (active.invalid || active.installed === false || !beautyFontByFamily(active.family || ''))) {
        await clearFontToDefault({ name: active.name || active.id, reason: active.reason || '字体文件缺失或已损坏' });
      } else if (active?.id && active.family) {
        if (storeFamily !== active.family) setEditorFontFamily(active.family);
        const ok = await loadBeautyFont(active.id, active.family);
        if (ok) applyEditorFontFamily(active.family);
        else await clearFontToDefault({ name: active.name || active.id, reason: '字体文件加载失败' });
      } else if (storeFamily) {
        const meta = beautyFontByFamily(storeFamily);
        const installed = meta ? list.some((f) => f.id === meta.id && f.installed) : false;
        await clearFontToDefault({
          name: meta?.name || storeFamily,
          reason: !meta ? '未知字体记录' : !installed ? '字体未下载或文件已损坏' : '字体记录与后端不一致',
        });
      }
    } catch {
      setFonts([]);
    } finally {
      setFontsLoaded(true);
    }
  }, [clearFontToDefault, setEditorFontFamily]);

  const handleOpenChange = (next: boolean) => {
    setOpen(next);
    // 每次打开都对账：字体文件可能在别处被删/损坏，只查一次会漏报异常
    if (next) { setFontAbnormal(getLastFontAbnormal()); void loadFonts(); }
  };

  const handleFontChange = async (value: string) => {
    if (applyingFont) return;
    setApplyingFont(true);
    try {
      if (!value) {
        await client.post('/settings/fonts/reset', {});
        setEditorFontFamily('');
        applyEditorFontFamily('');
        clearLastFontAbnormal(); setFontAbnormal(null);
        message.success('已恢复默认字体');
        return;
      }
      const font = fonts.find((f) => f.family === value);
      if (!font) return;
      // 先真加载再落后端 active：旧顺序加载失败时后端已切换、界面却报「未应用」，
      // 三处记录分叉，下次启动又把坏字体恢复回来。
      const loadedOk = await loadBeautyFont(font.id, font.family);
      if (!loadedOk) {
        message.error(`「${font.name}」加载失败，未应用（文件可能损坏，请到设置页重新下载）`);
        return;
      }
      const res: any = await client.post('/settings/fonts/apply', { font_id: font.id });
      if (res?.code !== 0) {
        message.warning(res?.message || '字体应用失败，未切换');
        return;
      }
      setEditorFontFamily(font.family);
      applyEditorFontFamily(font.family);
      clearLastFontAbnormal(); setFontAbnormal(null);
      message.success(`已应用字体「${font.name}」`);
    } catch {
      message.error('字体应用失败，未切换');
    } finally {
      setApplyingFont(false);
    }
  };

  const currentFontMeta = beautyFontByFamily(editorFontFamily);
  const currentFontName = currentFontMeta?.name || '默认字体';
  const isDefaultFont = !editorFontFamily && !fontAbnormal;

  const content = (
    <div data-testid="editor-appearance-popover" style={{ width: 'min(300px, calc(100vw - 24px))', maxHeight: 'calc(100vh - 90px)', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 6, padding: '2px 2px 4px' }}>
      <Row label="字号" hint="正文与阅读预览共用">
        <Button size="small" type="text" aria-label="减小字号"
          disabled={readingPrefs.fontSize <= 14}
          onClick={() => updateReadingPrefs({ fontSize: Math.max(14, readingPrefs.fontSize - 1) })}>A-</Button>
        <span data-testid="appearance-font-size" style={{ fontSize: 13, minWidth: 28, textAlign: 'center' }}>{readingPrefs.fontSize}</span>
        <Button size="small" type="text" aria-label="增大字号"
          disabled={readingPrefs.fontSize >= 28}
          onClick={() => updateReadingPrefs({ fontSize: Math.min(28, readingPrefs.fontSize + 1) })}>A+</Button>
      </Row>
      <Row label="字体">
        <Select
          size="small"
          style={{ width: 168 }}
          value={editorFontFamily || ''}
          loading={applyingFont || (open && !fontsLoaded)}
          onChange={(v) => void handleFontChange(v)}
          aria-label="正文字体"
          options={[
            { value: '', label: '默认字体' },
            ...fonts.map((f) => ({ value: f.family, label: f.name })),
          ]}
        />
      </Row>
      {fontAbnormal && (
        <div role="alert" data-testid="appearance-font-abnormal"
          style={{
            border: '1px solid var(--ds-warning, #d48806)', background: 'var(--ds-warning-bg, rgba(250,173,20,0.12))',
            color: 'var(--ds-text-primary)', borderRadius: 8, padding: '8px 10px', fontSize: 12, lineHeight: 1.6,
          }}>
          正文字体异常：「{fontAbnormal.name}」{fontAbnormal.reason}，已自动恢复默认字体，正文可正常阅读。
          如需继续使用，请到设置页重新下载该字体。
        </div>
      )}
      <div data-testid="appearance-font-current" style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
        当前字体：<span style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>{currentFontName}</span>
      </div>
      <div data-testid="appearance-font-preview"
        style={{
          border: '1px solid var(--ds-border)', borderRadius: 8, padding: '8px 10px',
          fontSize: 16, lineHeight: 1.7, fontWeight: 400, color: 'var(--ds-text-primary)',
          fontFamily: currentFontMeta ? editorFontFamilyStack(currentFontMeta.family) : EDITOR_FONT_SAFE_STACK,
        }}>
        山外青山楼外楼，西湖歌舞几时休呢？
      </div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: -2 }}>
        <Button size="small" data-testid="appearance-font-reset" disabled={isDefaultFont || applyingFont}
          onClick={() => void handleFontChange('')}>
          {isDefaultFont ? '已是默认字体' : '一键恢复默认字体'}
        </Button>
        <Button size="small" type="link" style={{ padding: 0, fontSize: 12 }}
          onClick={() => { setOpen(false); navigate('/settings'); }}>
          下载更多字体 →
        </Button>
      </div>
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
      <Row label="氛围背景" hint={hasCover ? '垫在编辑器底层，纸面保持实底' : '无封面可用内置渐变，或去做封面'}>
        <Switch size="small" checked={worldBackdropEnabled}
          onChange={setWorldBackdropEnabled} aria-label="氛围背景开关" />
      </Row>
      {worldBackdropEnabled && (
        <>
          <Row label="氛围来源" stack>
            {[ATMOSPHERE_OPTIONS.slice(0, 4), ATMOSPHERE_OPTIONS.slice(4)].map((group, gi) => (
              <Segmented
                key={gi}
                size="small"
                block
                value={group.some((o) => o.key === atmosphere.source) ? atmosphere.source : ''}
                onChange={(v) => atmosphere.setSource(v as AtmosphereSource)}
                options={group.map((o) => ({
                  label: o.label,
                  value: o.key,
                  disabled: o.key === 'cover' && !hasCover,
                }))}
              />
            ))}
          </Row>
          {atmosphere.source === 'cover' && !hasCover && (
            <div data-testid="appearance-atmosphere-fallback" style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              当前作品没有封面，已用「雾蓝」渐变代替。
              <Button size="small" type="link" style={{ padding: '0 2px', fontSize: 12 }}
                onClick={() => { setOpen(false); navigate('/cover'); }}>
                去做封面 →
              </Button>
            </div>
          )}
          <div data-testid="appearance-atmosphere-preview"
            style={{
              position: 'relative', height: 56, borderRadius: 8, overflow: 'hidden',
              border: '1px solid var(--ds-border)',
              background: effectiveAtmosphere === 'cover' && coverUrl
                ? `center/cover no-repeat url("${coverUrl.replace(/"/g, '%22')}")`
                : effectiveAtmosphere === 'custom' && customImg
                  ? `${atmosphere.frame.posX}% ${atmosphere.frame.posY}%/${atmosphere.frame.scale}% auto no-repeat url("${customImg}")`
                  : atmosphereOption(effectiveAtmosphere).gradient || undefined,
              opacity: 1,
            }}>
            <div style={{
              position: 'absolute', inset: 0,
              background: 'var(--ds-canvas-secondary)',
              opacity: 1 - Math.max(atmosphereOpacity(effectiveAtmosphere, atmosphere.intensity, isDark), 0.75),
            }} />
            <div style={{
              position: 'absolute', left: '50%', top: '50%', transform: 'translate(-50%,-50%)',
              background: 'var(--ds-surface)', color: 'var(--ds-text-primary)',
              border: '1px solid var(--ds-border)', borderRadius: 6, padding: '2px 12px', fontSize: 13,
            }}>
              正文纸面实底预览
            </div>
          </div>
          <div data-testid="appearance-atmosphere-custom"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); void applyFile(e.dataTransfer.files?.[0]); }}
            onPaste={(e) => { const f = Array.from(e.clipboardData.files)[0]; if (f) { e.preventDefault(); void applyFile(f); } }}
            tabIndex={0}
            style={{ border: '1px dashed var(--ds-border)', borderRadius: 8, padding: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
            <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>自定义图（本作品，后端存储）：上传 / 拖拽到此或编辑器 / 粘贴 / AI 生成（JPG/PNG/WEBP，≤8MB）</span>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <Button size="small" onClick={() => fileRef.current?.click()}>上传图片</Button>
              <Button size="small" onClick={() => void pasteFromClipboard()}>粘贴图片</Button>
              <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" aria-label="上传氛围图" style={{ display: 'none' }}
                onChange={(e) => { void applyFile(e.target.files?.[0]); e.target.value = ''; }} />
              <Button size="small" loading={aiBusy} onClick={() => void aiGenerate()}>AI 生成</Button>
              {customImg && <Button size="small" danger onClick={() => { if (novelId) void deleteAtmosphereImage(String(novelId)).then(() => message.success('已删除自定义图，恢复默认（可恢复上一张）')).catch((e: any) => message.error(e?.message || '删除失败')); }}>删除恢复默认</Button>}
              {hasPrev && <Button size="small" onClick={() => { if (novelId) void restorePrevAtmosphereImage(String(novelId)).then((ok) => { if (ok) { atmosphere.setSource('custom'); message.success('已恢复上一张'); } }).catch((e: any) => message.error(e?.message || '恢复失败')); }}>恢复上一张</Button>}
            </div>
            <input aria-label="AI氛围图描述" placeholder="AI 描述（留空按书名自动）" value={aiPrompt}
              onChange={(e) => setAiPrompt(e.target.value)}
              style={{ fontSize: 12, padding: '4px 8px', borderRadius: 6, border: '1px solid var(--ds-border)', background: 'var(--ds-surface)', color: 'var(--ds-text-primary)' }} />
          </div>
          {(effectiveAtmosphere === 'cover' || effectiveAtmosphere === 'custom') && (<>
            <Row label="模糊" hint="柔焦强度">
              <Slider style={{ width: 110, margin: 0 }} min={0} max={60} step={2} value={atmosphere.frame.blur}
                onChange={(v) => atmosphere.setFrame({ blur: v })} aria-label="氛围模糊" />
              <span style={{ fontSize: 12, minWidth: 32, textAlign: 'right' }}>{atmosphere.frame.blur}px</span>
            </Row>
            <Row label="暗化" hint="压暗底图护对比">
              <Slider style={{ width: 110, margin: 0 }} min={0} max={70} step={5} value={atmosphere.frame.darken}
                onChange={(v) => atmosphere.setFrame({ darken: v })} aria-label="氛围暗化" />
              <span style={{ fontSize: 12, minWidth: 32, textAlign: 'right' }}>{atmosphere.frame.darken}%</span>
            </Row>
            <Row label="裁切位置" hint="横 / 纵 %">
              <Slider style={{ width: 62, margin: 0 }} min={0} max={100} value={atmosphere.frame.posX}
                onChange={(v) => atmosphere.setFrame({ posX: v })} aria-label="氛围横向位置" />
              <Slider style={{ width: 62, margin: 0 }} min={0} max={100} value={atmosphere.frame.posY}
                onChange={(v) => atmosphere.setFrame({ posY: v })} aria-label="氛围纵向位置" />
            </Row>
            <Row label="缩放" hint="裁切放大">
              <Slider style={{ width: 110, margin: 0 }} min={100} max={250} step={5} value={atmosphere.frame.scale}
                onChange={(v) => atmosphere.setFrame({ scale: v })} aria-label="氛围缩放" />
              <span style={{ fontSize: 12, minWidth: 32, textAlign: 'right' }}>{atmosphere.frame.scale}%</span>
            </Row>
          </>)}
          <Row label="氛围强度" hint="封顶守卫，不伤正文对比">
            <Slider
              style={{ width: 110, margin: 0 }}
              min={0} max={100} step={10}
              value={atmosphere.intensity}
              onChange={(v) => atmosphere.setIntensity(v)}
              aria-label="氛围强度"
            />
            <span style={{ fontSize: 12, minWidth: 32, textAlign: 'right' }}>{atmosphere.intensity}%</span>
          </Row>
        </>
      )}
      <Row label="界面密度">
        <Segmented
          size="small"
          value={uiDensity}
          onChange={(v) => setUiDensity(v as typeof uiDensity)}
          options={[
            { label: '紧凑', value: 'compact' },
            { label: '标准', value: 'comfortable' },
            { label: '宽松', value: 'relaxed' },
          ]}
        />
      </Row>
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
    <Popover trigger="click" placement="bottomRight" open={open} onOpenChange={handleOpenChange} content={content}>
      <Tooltip title="外观：字号 / 字体 / 行宽 / 纸面背景 / 氛围">{trigger}</Tooltip>
    </Popover>
  );
}
