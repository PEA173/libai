/**
 * ExternalChangeBanner — T-475：正在编辑的内容被外部改过时的中性提示（域C D1-6）。
 *
 * 纪律（用户要求，优先于"如实告知"）：**不许静默覆盖**。外部改了服务端正文时，
 * 本组件只亮一条提示 + 一个「重新载入」按钮；编辑器里的字一个都不动，
 * 要不要换由用户自己点。文案是中性的"改过"，不是"冲突/失败/覆盖"。
 *
 * 判定方式不看磁盘路径（我们的章节正文在库里，没有"文件路径"可对）——
 * 拿服务端正文与编辑器当前正文比：不一致就是被外部改过。自己保存的路径走 store
 * 的 updateChapter，正文立刻一致，所以不会自己提示自己。
 */
import { useCallback, useEffect, useRef } from 'react';
import { Button, theme } from 'antd';
import { useNovelStore } from '@/stores/useNovelStore';
import { fsWatch } from '@/api/fsWatch';
import { FS_EXTERNAL_CHANGED, FS_EXTERNAL_RELOAD } from '@/design-system/copy/plainCopy';

/** 两次比对之间的最小间隔：事件风暴时别把单章详情接口打成筛子 */
const COMPARE_MIN_INTERVAL_MS = 1000;

export interface ExternalChangeBannerProps {
  /** 当前打开的章节 id（没有打开任何章节时传 null） */
  chapterId: string | null;
  /** 取编辑器当前正文（纯文本）。只在事件到达/点击重新载入时调用。 */
  getCurrentText: () => string;
  /** 用户点「重新载入」——由宿主决定怎么换（本组件不碰编辑器） */
  onReload: () => void;
}

export default function ExternalChangeBanner({
  chapterId,
  getCurrentText,
  onReload,
}: ExternalChangeBannerProps) {
  const { token } = theme.useToken();
  const externalChange = useNovelStore((s) => s.externalChange);
  const autoRefresh = useNovelStore((s) => s.autoRefresh);
  const startAutoRefresh = useNovelStore((s) => s.startAutoRefresh);
  const detectExternalChange = useNovelStore((s) => s.detectExternalChange);
  const ackExternalChange = useNovelStore((s) => s.ackExternalChange);
  const lastCompareAt = useRef(0);

  // 章节列表的自动刷新订阅也在这里落一次（幂等）：编辑器开着就一定有人听推送。
  // 故意**不返回**退订函数：store 里那份订阅是全应用一份，这里卸载时退掉会把
  // 开关/别处仍在用的订阅一起清掉（下一次没人再 start 就静默丢事件）。
  useEffect(() => {
    startAutoRefresh();
  }, [startAutoRefresh]);

  const compare = useCallback(() => {
    if (!chapterId) return;
    const now = Date.now();
    if (now - lastCompareAt.current < COMPARE_MIN_INTERVAL_MS) return;
    lastCompareAt.current = now;
    void detectExternalChange(chapterId, getCurrentText());
  }, [chapterId, detectExternalChange, getCurrentText]);

  useEffect(() => {
    if (!chapterId) return;
    return fsWatch.subscribe(() => {
      // 关掉自动刷新 ⇒ 不再主动比对（手动刷新按钮/切章仍照常）
      if (!useNovelStore.getState().autoRefresh) return;
      compare();
    });
  }, [chapterId, compare]);

  const visible = Boolean(externalChange && chapterId && externalChange.chapterId === String(chapterId));
  if (!visible) return null;

  return (
    <div
      role="status"
      aria-live="polite"
      data-fs-external-change="1"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        margin: '8px 0',
        padding: '6px 10px',
        fontSize: 12,
        borderRadius: token.borderRadiusSM,
        color: token.colorTextSecondary,
        background: token.colorFillQuaternary,
        border: `1px solid ${token.colorBorderSecondary}`,
      }}
    >
      <span>{FS_EXTERNAL_CHANGED}</span>
      <Button
        size="small"
        type="link"
        data-fs-external-reload="1"
        onClick={() => {
          ackExternalChange();
          onReload();
        }}
      >
        {FS_EXTERNAL_RELOAD}
      </Button>
      <span style={{ flex: 1 }} />
      {!autoRefresh && <span data-fs-auto-refresh="off">{'自动刷新已关'}</span>}
    </div>
  );
}
