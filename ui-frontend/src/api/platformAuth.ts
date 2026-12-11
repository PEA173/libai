/** 多平台登录态 / 会员身份检测客户端。 */
import client from './client';

export interface PlatformAuthSpec {
  label: string;
  login_url: string;
  cookie_domains: string[];
  vip_hint: string;
}

export interface PlatformIdentity {
  platform: string;
  label?: string;
  loggedIn: boolean;
  nickname?: string;
  vip?: boolean | null;
  vipKnown?: boolean;
  matchedCookies?: string[];
  reason?: string;
  checkedAt?: string;
}

export const platformAuthApi = {
  specs: () =>
    client.get<any, { platforms: Record<string, PlatformAuthSpec> }>('/platform-auth/specs', {
      headers: { 'X-Silent-Error': '1' },
    }),

  status: (platform: string, probe = true) =>
    client.get<any, { success: boolean; identity: PlatformIdentity | null }>(
      `/platform-auth/${encodeURIComponent(platform)}/status`,
      { params: { probe }, headers: { 'X-Silent-Error': '1' } },
    ),

  saveCookie: (platform: string, cookie: string) =>
    client.post<any, { success: boolean; identity: PlatformIdentity; message?: string }>(
      `/platform-auth/${encodeURIComponent(platform)}/cookie`,
      { cookie },
      { headers: { 'X-Silent-Error': '1' } },
    ),

  clearCookie: (platform: string) =>
    client.delete<any, { success: boolean; cleared: boolean }>(
      `/platform-auth/${encodeURIComponent(platform)}/cookie`,
      { headers: { 'X-Silent-Error': '1' } },
    ),
};
