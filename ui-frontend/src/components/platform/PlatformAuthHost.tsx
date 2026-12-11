/**
 * 全局平台账号连接宿主：任何页面 dispatch `platform-auth:open` 即可拉起弹窗。
 * 放在路由之外，避免每个页面各自复制一份登录弹窗。
 */
import { useEffect, useState } from 'react';
import PlatformAuthModal, {
  PLATFORM_AUTH_OPEN_EVENT,
  type PlatformAuthOpenDetail,
} from './PlatformAuthModal';

export default function PlatformAuthHost() {
  const [state, setState] = useState<{ platform: string; reason?: string } | null>(null);

  useEffect(() => {
    const handler = (e: Event) => {
      const detail = (e as CustomEvent<PlatformAuthOpenDetail>).detail;
      const platform = String(detail?.platform || '').trim();
      if (!platform) return;
      setState({ platform, reason: detail?.reason });
    };
    window.addEventListener(PLATFORM_AUTH_OPEN_EVENT, handler);
    return () => window.removeEventListener(PLATFORM_AUTH_OPEN_EVENT, handler);
  }, []);

  if (!state) return null;
  return (
    <PlatformAuthModal
      platform={state.platform}
      open
      reason={state.reason}
      onClose={() => setState(null)}
    />
  );
}
