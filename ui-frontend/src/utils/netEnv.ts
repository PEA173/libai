/**
 * netEnv.ts — 网络环境判定（远程/弱网自适应的基础设施）
 *
 * 远程访问场景：局域网 IP、cloudflared 等隧道域名、公网域名。
 * 与本机 (localhost/127.0.0.1) 相比，远程链路延迟高、首包易丢，因此：
 * - 轮询降频（本地心跳 / 显存水位等后台轮询）
 * - 页面后台时暂停轮询（手机切走、标签页最小化）
 * - 幂等 GET 超时自动重试一次（隧道冷启动丢首个请求很常见，重试通常即成功）
 */

/** 是否非本机来源（远程访问）。可传 hostname 便于测试注入。 */
export function isRemoteAccess(hostname?: string): boolean {
  let h = hostname;
  if (h === undefined) {
    try {
      h = window.location.hostname;
    } catch {
      // 非 DOM 环境（理论上不会走到）：按本机处理
      return false;
    }
  }
  if (!h) return false;
  const lower = String(h).trim().toLowerCase();
  return (
    lower !== 'localhost' &&
    lower !== '127.0.0.1' &&
    lower !== '::1' &&
    lower !== '[::1]' &&
    lower !== '0.0.0.0'
  );
}

/** 页面是否处于后台（手机切走 / 标签页最小化）——后台期间暂停轮询，省流量也省后端子进程 */
export function isPageHidden(): boolean {
  try {
    return typeof document !== 'undefined' && document.hidden === true;
  } catch {
    return false;
  }
}
