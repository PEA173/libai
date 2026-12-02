import { useEffect, useRef } from 'react';
import { webBrowserApi } from '@/api/webBrowser';
import { isElectronShell } from './shellBridge';

/**
 * 启动时把屏幕像素密度（window.devicePixelRatio）静默上报给后端。
 *
 * 为什么必须上报：DPR 只有前端窗口知道，后端跑在无头 Chromium 里量不到宿主屏幕。
 * 后端拿到 DPR 就把 screencast 密度定成**它本身** —— 这是唯一能同时做到「超清」和
 * 「不浪费帧率」的取值：
 *   · 密度 < DPR → 位图比屏幕可显示的像素少 → 放大发虚；
 *   · 密度 > DPR → 位图比屏幕像素多 → 白渲染一遍再被降采样，又慢又糊（本机实测：
 *     DPR 1.25 的屏上跑 2x，2546×1280 被压回 1592×800 显示，帧率还从 59 掉到 28）；
 *   · 密度 = DPR → 位图与屏幕像素 1:1，最清晰且每帧最省。
 *
 * 2026-10-07 起这里**不再弹任何确认框**：画质设置已从设置页删除，密度全自动，
 * 用户没有任何开关要按（换密度仍需重启内核 —— 没有标签页时后端静默重启，
 * 有标签页时挂起，等标签关完下次启动自然落地）。
 *
 * 渲染 null：它只是启动副作用，没有 UI。
 */
export default function BrowserScreenReporter() {
  const done = useRef(false);

  useEffect(() => {
    // 严格模式下 effect 会跑两次；上报幂等，但只发一次
    if (done.current) return;
    done.current = true;
    // 桌面壳走原生 <webview>，无需向后端上报 DPR 触发无头 Chromium 重启
    if (isElectronShell()) return;

    const dpr = typeof window !== 'undefined' ? window.devicePixelRatio || 1 : 1;
    webBrowserApi.reportScreen(dpr).catch(() => {
      // 上报失败不打扰用户：后端按默认密度出图，下次启动再试
    });
  }, []);

  return null;
}
