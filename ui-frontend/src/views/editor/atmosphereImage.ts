/** 氛围背景自定义图：作品级后端存储（/api/novel/{id}/atmosphere-image，
 * 文件落 uploads/atmosphere_{id}.jpg + novels.atmosphere_image_url 配置列）。
 * 上传/拖拽/粘贴走 multipart，AI 生成图走 adopt（只认站内 uploads）。
 * 本地只留 URL 缓存与「上一张」URL；旧版 localStorage dataURL 首次读取时自动迁移上传。 */
export const ATMOSPHERE_IMG_EVENT = 'lzh-atmosphere-img-change';
export const ATMOSPHERE_IMAGE_MAX_BYTES = 8 * 1024 * 1024;
export const ATMOSPHERE_IMAGE_TYPES = ['image/jpeg', 'image/png', 'image/webp'];

const cache = new Map<string, string | null>();
const PREV = (id: string) => `lzh_atmosphere_img_prev_${id}`;
const LEGACY_CUR = (id: string) => `lzh_atmosphere_img_${id}`;

function emit() { if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(ATMOSPHERE_IMG_EVENT)); }

export function readAtmosphereImage(novelId?: string | null): string | null {
  if (!novelId) return null;
  return cache.get(String(novelId)) ?? null;
}

export function hasPrevAtmosphereImage(novelId?: string | null): boolean {
  if (!novelId) return false;
  try { return Boolean(localStorage.getItem(PREV(String(novelId)))); } catch { return false; }
}

async function api(path: string, init?: RequestInit): Promise<any> {
  const resp = await fetch(path, init);
  const body = await resp.json().catch(() => null);
  if (!resp.ok || body?.code !== 0) {
    throw new Error(body?.detail || body?.message || `请求失败（${resp.status}）`);
  }
  return body.data;
}

function rememberPrev(novelId: string) {
  const cur = cache.get(novelId);
  if (cur) { try { localStorage.setItem(PREV(novelId), cur); } catch { /* ignore */ } }
}

function setCache(novelId: string, url: string | null) {
  cache.set(novelId, url);
  emit();
}

/** 拉作品级氛围图配置；无后端记录时尝试迁移旧 localStorage dataURL。 */
export async function fetchAtmosphereImage(novelId?: string | null): Promise<string | null> {
  if (!novelId) return null;
  const id = String(novelId);
  try {
    const data = await api(`/api/novel/${encodeURIComponent(id)}/atmosphere`);
    const url = data?.imageUrl || null;
    if (url) { setCache(id, url); return url; }
  } catch {
    // 后端不可达：保留缓存，不假装无图
    return cache.get(id) ?? null;
  }
  // 旧版地存储迁移：dataURL 上传后端后清本地大图
  try {
    const legacy = localStorage.getItem(LEGACY_CUR(id));
    if (legacy?.startsWith('data:image/')) {
      const url = await saveAtmosphereImage(id, legacy);
      localStorage.removeItem(LEGACY_CUR(id));
      return url;
    }
  } catch { /* 迁移失败保留旧图，下次再试 */ }
  setCache(id, null);
  return null;
}

export function validateAtmosphereImageFile(file: File): string {
  if (!ATMOSPHERE_IMAGE_TYPES.includes(file.type)) return '仅支持 JPG/PNG/WEBP 图片';
  if (file.size > ATMOSPHERE_IMAGE_MAX_BYTES) return '图片大小不能超过 8MB';
  if (file.size === 0) return '图片文件为空';
  return '';
}

export async function uploadAtmosphereFile(novelId: string, file: File): Promise<string> {
  const err = validateAtmosphereImageFile(file);
  if (err) throw new Error(err);
  rememberPrev(novelId);
  const form = new FormData();
  form.append('file', file);
  const data = await api(`/api/novel/${encodeURIComponent(novelId)}/atmosphere-image`, {
    method: 'POST', body: form,
  });
  const url = data?.imageUrl || '';
  if (!url) throw new Error('上传未返回图片地址');
  setCache(novelId, url);
  return url;
}

/** 统一入口：dataURL / 站内生成图 URL / 外部 URL（AI 生图同源）都落后端作品级存储。 */
export async function saveAtmosphereImage(novelId: string, src: string): Promise<string> {
  rememberPrev(novelId);
  let url = '';
  const uploadsPath = src.startsWith('/api/uploads/')
    ? src
    : src.startsWith(window.location.origin + '/api/uploads/')
      ? src.slice(window.location.origin.length)
      : '';
  if (uploadsPath) {
    const data = await api(`/api/novel/${encodeURIComponent(novelId)}/atmosphere-image/adopt`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_url: uploadsPath }),
    });
    url = data?.imageUrl || '';
  } else {
    const blob = await (await fetch(src)).blob();
    const ext = blob.type === 'image/png' ? 'png' : blob.type === 'image/webp' ? 'webp' : 'jpg';
    const file = new File([blob], `atmosphere.${ext}`, { type: blob.type || 'image/jpeg' });
    return uploadAtmosphereFile(novelId, file);
  }
  if (!url) throw new Error('保存未返回图片地址');
  setCache(novelId, url);
  return url;
}

export async function deleteAtmosphereImage(novelId: string): Promise<void> {
  rememberPrev(novelId);
  await api(`/api/novel/${encodeURIComponent(novelId)}/atmosphere-image/delete`, { method: 'POST' });
  setCache(novelId, null);
}

export async function restorePrevAtmosphereImage(novelId: string): Promise<boolean> {
  let prev: string | null = null;
  try { prev = localStorage.getItem(PREV(novelId)); } catch { /* ignore */ }
  if (!prev) return false;
  await saveAtmosphereImage(novelId, prev);
  return true;
}

export function fileToDataUrl(file: File): Promise<string> {
  const err = validateAtmosphereImageFile(file);
  if (err) return Promise.reject(new Error(err));
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result));
    r.onerror = () => rej(new Error('读取失败'));
    r.readAsDataURL(file);
  });
}
