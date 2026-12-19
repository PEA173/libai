/**
 * 手机访问与实时同屏 API 客户端
 *
 * 规则：
 * - client baseURL 已是 /api，禁止加 /api 前缀
 * - 拦截器自动在 camelCase 与 snake_case 之间转换
 */
import client from './client';
import { unwrapPayload } from './unwrap';

export interface NetworkIpInfo {
  name: string;
  ip: string;
  isLan: boolean;
  isRecommended: boolean;
  type: 'wifi' | 'ethernet' | 'other';
}

export interface ConnectedDeviceInfo {
  id: string;
  type: 'pc' | 'mobile';
  name: string;
  connectedAt: string;
  latencyMs?: number;
}

export interface TunnelStatus {
  installed: boolean;
  binaryPath: string;
  running: boolean;
  url: string;
  pin: string;
  pinSet?: boolean;
  phase?: string;
  notice?: string;
  error?: string;
}

export interface MobileNetworkData {
  ips: NetworkIpInfo[];
  primaryIp: string;
  preferredIp?: string;
  lanPort?: number;
  lanRemoteEnabled: boolean;
  lanListening: boolean;
  staticHostEnabled?: boolean;
  frontendPort: number;
  backendPort: number;
  /** 用户自建穿透域名（与临时隧道地址分开，隧道状态不覆盖它） */
  customPublicUrl: string;
  publicUrl: string;
  tunnelUrl?: string;
  autoStartTunnel?: boolean;
  syncEnabled: boolean;
  screenMirrorEnabled: boolean;
  allowRemoteControl: boolean;
  roomId: string;
  connectedDevices: ConnectedDeviceInfo[];
  deviceCount: number;
  tunnel?: TunnelStatus;
}

export interface TestUrlResult {
  reachable: boolean;
  statusCode?: number;
  latencyMs: number;
  msg: string;
}

/** 获取本机局域网 IP、推荐 IP、端口与公网连接配置 */
export async function getMobileNetworkInfo(): Promise<MobileNetworkData> {
  const res: any = await client.get('/settings/mobile/network');
  const d = unwrapPayload(res);
  return {
    ips: Array.isArray(d?.ips) ? d.ips : [],
    primaryIp: d?.primaryIp || d?.primary_ip || '127.0.0.1',
    preferredIp: d?.preferredIp || d?.preferred_ip || '',
    lanPort: d?.lanPort || d?.lan_port || undefined,
    lanRemoteEnabled: !!(d?.lanRemoteEnabled ?? d?.lan_remote_enabled),
    lanListening: !!(d?.lanListening ?? d?.lan_listening),
    staticHostEnabled: !!(d?.staticHostEnabled ?? d?.static_host_enabled),
    frontendPort: d?.frontendPort || d?.frontend_port || 5200,
    backendPort: d?.backendPort || d?.backend_port || 8000,
    customPublicUrl: d?.customPublicUrl ?? d?.custom_public_url ?? '',
    publicUrl: d?.publicUrl || d?.public_url || '',
    tunnelUrl: d?.tunnelUrl ?? d?.tunnel_url ?? '',
    autoStartTunnel: !!(d?.autoStartTunnel ?? d?.auto_start_tunnel),
    syncEnabled: d?.syncEnabled === true,
    screenMirrorEnabled: d?.screenMirrorEnabled === true,
    allowRemoteControl: d?.allowRemoteControl === true,
    roomId: d?.roomId || d?.room_id || 'default_room',
    connectedDevices: Array.isArray(d?.connectedDevices) ? d.connectedDevices : [],
    deviceCount: typeof d?.deviceCount === 'number' ? d.deviceCount : 0,
    tunnel: d?.tunnel,
  };
}

/** 保存或更新用户填写的公网访问/隧道 URL */
export async function saveMobilePublicUrl(publicUrl: string): Promise<string> {
  const res: any = await client.post('/settings/mobile/public-url', { public_url: publicUrl, publicUrl });
  if (res && res.success === false) {
    throw new Error(res.msg || '保存未成功');
  }
  const d = unwrapPayload(res);
  return d?.customPublicUrl ?? d?.custom_public_url ?? d?.publicUrl ?? d?.public_url ?? publicUrl;
}

/** 显式开启/关闭局域网远程（开启才监听局域网，关闭轮换 PIN） */
export async function setLanRemote(enabled: boolean): Promise<{
  lanRemoteEnabled: boolean;
  lanListening: boolean;
  lanPort?: number;
  pin?: string;
}> {
  const res: any = await client.post('/settings/mobile/lan-remote', { enabled });
  if (res && res.success === false) {
    throw new Error(res.msg || '局域网远程操作未成功');
  }
  const d = unwrapPayload(res) || {};
  return {
    lanRemoteEnabled: !!(d.lanRemoteEnabled ?? d.lan_remote_enabled),
    lanListening: !!(d.lanListening ?? d.lan_listening),
    lanPort: d.lanPort ?? d.lan_port,
    pin: d.pin || undefined,
  };
}

/** 保存用户偏好的局域网 IP，免除每次手动点选 */
export async function savePreferredIp(ip: string): Promise<string> {
  const res: any = await client.post('/settings/mobile/preferred-ip', { ip });
  const d = unwrapPayload(res);
  return d?.preferredIp || d?.preferred_ip || ip;
}

/** 测试指定 URL 连通性 */
export async function testMobileUrlConnectivity(url: string): Promise<TestUrlResult> {
  const res: any = await client.post('/settings/mobile/test-url', { url, target_url: url });
  const d = unwrapPayload(res);
  return {
    reachable: !!d?.reachable,
    statusCode: d?.statusCode || d?.status_code,
    latencyMs: d?.latencyMs || d?.latency_ms || 0,
    msg: d?.msg || '',
  };
}

/** 获取 Cloudflare 快速隧道运行状态与安全 PIN */
export async function getTunnelStatus(): Promise<TunnelStatus> {
  const res: any = await client.get('/settings/mobile/tunnel/status');
  const d = unwrapPayload(res);
  return d;
}

/** 开启 Cloudflare 快速隧道 */
export async function startTunnel(frontendPort: number = 5200): Promise<{ success: boolean; url?: string; pin?: string; msg?: string }> {
  const res: any = await client.post('/settings/mobile/tunnel/start', { frontend_port: frontendPort, frontendPort });
  const d = unwrapPayload(res);
  return d;
}

/** 停止 Cloudflare 快速隧道 */
export async function stopTunnel(): Promise<{ success: boolean; msg: string }> {
  const res: any = await client.post('/settings/mobile/tunnel/stop');
  const d = unwrapPayload(res);
  return d;
}

/** 更新或重置安全 PIN */
export async function updateTunnelPin(pin?: string): Promise<{ success: boolean; pin: string }> {
  const res: any = await client.post('/settings/mobile/tunnel/pin', { pin });
  const d = unwrapPayload(res);
  return d;
}

/** 设置是否随服务自动启动公网隧道 */
export async function setTunnelAutoStart(autoStart: boolean): Promise<boolean> {
  const res: any = await client.post('/settings/mobile/tunnel/auto-start', { auto_start: autoStart, autoStart });
  const d = unwrapPayload(res);
  return !!(d?.autoStartTunnel ?? d?.auto_start_tunnel ?? autoStart);
}

/** 更新移动同步与控制三大开关 */
export interface MobileSyncFeatures {
  syncEnabled: boolean;
  screenMirrorEnabled: boolean;
  allowRemoteControl: boolean;
}

export async function updateMobileSyncFeatures(features: Partial<MobileSyncFeatures>): Promise<MobileSyncFeatures> {
  const res: any = await client.post('/settings/mobile/features', features);
  const d = unwrapPayload(res) || {};
  return {
    syncEnabled: d.syncEnabled === true,
    screenMirrorEnabled: d.screenMirrorEnabled === true,
    allowRemoteControl: d.allowRemoteControl === true,
  };
}
