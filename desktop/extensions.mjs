/**
 * extensions.mjs — 内置浏览器扩展管理（桌面壳主进程侧）
 *
 * 做什么：把 Chrome / Edge 商店或本地的扩展包下载/解压/校验后，加载进
 * 内置浏览器分区（persist:lizui-browser），并自己记一份清单（registry.json）
 * 管启用状态与来源——Electron 本身不记这些，重启靠清单重新加载。
 *
 * 本文件**不 import electron**：session、下载器、文件选择、开标签、弹窗窗口
 * 全部由 main.mjs 注入。这样解压校验、权限翻译、清单读写、启停逻辑都能在
 * 没有桌面壳的沙箱里用 node --test 真跑（见 tests/extensions.test.mjs）。
 * 真 loadExtension 只能真机验，沙箱验不了，报告里明说。
 *
 * 安全口径（方案 .work-browser-extensions/report.md）：
 * - 只从两个商店官方更新地址按 id 下载，或用户自己选的本地文件；
 * - 解压防路径穿越（../、绝对路径、符号链接一律拒），限文件数与总大小；
 * - 安装前先 preview 把权限翻译成人话给前端，用户确认（confirmInstall）才装；
 * - 兼容性分 ok / partial / unsupported：unsupported 直接拒绝安装并明说原因，
 *   partial 装得上但明说哪部分不生效，不假成功。
 */
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

/** 商店扩展 id：32 位、只用 a–p 字母（Chromium 规则） */
export const EXTENSION_ID_RE = /^[a-p]{32}$/;

const MAX_PACKAGE_BYTES = 100 * 1024 * 1024; // 下载包上限 100MB
const MAX_UNPACKED_BYTES = 200 * 1024 * 1024; // 解压后总大小上限
const MAX_SINGLE_FILE_BYTES = 100 * 1024 * 1024;
const MAX_ENTRIES = 10000;
const MAX_ICON_BYTES = 512 * 1024;
const PREVIEW_TTL_MS = 60 * 60 * 1000; // 预览临时区保留 1 小时

/* ------------------------------------------------------------------ */
/* 商店链接解析与官方下载地址                                          */
/* ------------------------------------------------------------------ */

/**
 * 解析 Chrome / Edge 商店详情页链接，认出商店与扩展 id。
 * 认不出返回 null（不猜）。
 * 支持形态：
 *   https://chromewebstore.google.com/detail/<名字>/<id>
 *   https://chrome.google.com/webstore/detail/<名字>/<id>
 *   https://microsoftedge.microsoft.com/addons/detail/<名字>/<id>
 */
export function parseStoreLink(rawUrl) {
  let url;
  try {
    url = new URL(String(rawUrl || '').trim());
  } catch {
    return null;
  }
  if (url.protocol !== 'https:') return null;
  const host = url.hostname.toLowerCase();
  const segments = url.pathname.split('/').filter(Boolean);
  const last = segments[segments.length - 1] || '';
  if (!EXTENSION_ID_RE.test(last)) return null;
  if (host === 'chromewebstore.google.com' && segments[0] === 'detail') {
    return { store: 'chrome', id: last };
  }
  if (host === 'chrome.google.com' && segments[0] === 'webstore' && segments[1] === 'detail') {
    return { store: 'chrome', id: last };
  }
  if (host === 'microsoftedge.microsoft.com' && segments[0] === 'addons' && segments[1] === 'detail') {
    return { store: 'edge', id: last };
  }
  return null;
}

/**
 * 两个商店自己的官方更新地址（浏览器更新扩展走的就是它，不是抓页面）。
 * prodversion 给一个足够新的 Chromium 版本号，避免商店按旧版本拒发新包。
 */
export function buildStoreDownloadUrl(store, id, prodVersion = '131.0.0.0') {
  if (!EXTENSION_ID_RE.test(String(id || ''))) {
    throw new Error('扩展编号不合法（应为 32 位 a–p 字母）');
  }
  if (store === 'chrome') {
    const x = encodeURIComponent(`id=${id}&uc`);
    return `https://clients2.google.com/service/update2/crx?response=redirect&prodversion=${prodVersion}&acceptformat=crx2,crx3&x=${x}`;
  }
  if (store === 'edge') {
    // Edge 的参数和 Chrome 不一样，写错就 HTTP 500（2026-12-21 实测：带
    // prodversion/acceptformat、x 里没有 installsource=ondemand 都 500）。
    // 正确形态是 prod=chromiumcrx&prodchannel=&x=id=…&installsource=ondemand&uc，
    // 不要自作聪明给它加 prodversion/acceptformat。
    const x = encodeURIComponent(`id=${id}&installsource=ondemand&uc`);
    return `https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect&prod=chromiumcrx&prodchannel=&x=${x}`;
  }
  throw new Error(`未知商店：${store}`);
}

/* ------------------------------------------------------------------ */
/* .crx 头剥离与 zip 解压（防路径穿越）                                */
/* ------------------------------------------------------------------ */

/**
 * .crx = 头 + zip。Electron 只能加载解压后的文件夹，所以先剥头拿到 zip。
 * CRX2：magic(4) version(4) 公钥长(4) 签名长(4) 公钥 签名 zip
 * CRX3：magic(4) version(4) 头长(4) 头 zip
 * 本来就是 zip（PK 开头）则原样返回；都不是则抛错明说。
 */
export function stripCrxHeader(buffer) {
  const buf = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer);
  if (buf.length >= 4 && buf[0] === 0x50 && buf[1] === 0x4b) return buf; // PK.. 已是 zip
  if (buf.length < 16 || buf.toString('ascii', 0, 4) !== 'Cr24') {
    throw new Error('不是有效的扩展包（既不是 .crx 也不是 .zip）');
  }
  const version = buf.readUInt32LE(4);
  let zipStart;
  if (version === 2) {
    const pubKeyLen = buf.readUInt32LE(8);
    const sigLen = buf.readUInt32LE(12);
    zipStart = 16 + pubKeyLen + sigLen;
  } else if (version === 3) {
    const headerLen = buf.readUInt32LE(8);
    zipStart = 12 + headerLen;
  } else {
    throw new Error(`不支持的 .crx 版本：${version}`);
  }
  if (zipStart >= buf.length || buf[zipStart] !== 0x50 || buf[zipStart + 1] !== 0x4b) {
    throw new Error('扩展包损坏（剥掉 .crx 头后不是 zip）');
  }
  return buf.subarray(zipStart);
}

function readVarint(buf, offset) {
  let value = 0n;
  let shift = 0n;
  let pos = offset;
  while (pos < buf.length && pos - offset < 10) {
    const byte = buf[pos];
    pos += 1;
    value |= BigInt(byte & 0x7f) << shift;
    if (!(byte & 0x80)) return { value: Number(value), next: pos };
    shift += 7n;
  }
  return null;
}

/** 遍历 protobuf 的 length-delimited 字段，回调 (fieldNo, bytes)；解析不了返回 false */
function walkProtoBytes(buf, visit) {
  let pos = 0;
  while (pos < buf.length) {
    const tag = readVarint(buf, pos);
    if (!tag) return false;
    pos = tag.next;
    const fieldNo = Math.floor(tag.value / 8);
    const wire = tag.value % 8;
    if (wire === 0) {
      const v = readVarint(buf, pos);
      if (!v) return false;
      pos = v.next;
    } else if (wire === 2) {
      const len = readVarint(buf, pos);
      if (!len || len.next + len.value > buf.length) return false;
      visit(fieldNo, buf.subarray(len.next, len.next + len.value));
      pos = len.next + len.value;
    } else if (wire === 1) pos += 8;
    else if (wire === 5) pos += 4;
    else return false;
    if (pos > buf.length) return false;
  }
  return true;
}

/**
 * 从 .crx 头里读出扩展自己的编号（不靠 manifest，manifest 里通常没写 id）：
 * CRX3 头的 signed_header_data（字段 10000）里藏着 16 字节 crx_id；
 * CRX2 用头里的公钥按 Chromium 算法派生。读不出返回 null（纯 zip 等）。
 * 用途：商店下载回来的包必须和用户要装的编号对得上，防重定向下错包。
 */
export function crxExtensionId(buffer) {
  const buf = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer || []);
  if (buf.length < 16 || buf.toString('ascii', 0, 4) !== 'Cr24') return null;
  const version = buf.readUInt32LE(4);
  try {
    if (version === 2) {
      const pubKeyLen = buf.readUInt32LE(8);
      if (16 + pubKeyLen > buf.length) return null;
      return extensionIdFromKey(buf.subarray(16, 16 + pubKeyLen).toString('base64'));
    }
    if (version === 3) {
      const headerLen = buf.readUInt32LE(8);
      if (12 + headerLen > buf.length) return null;
      let crxId = null;
      walkProtoBytes(buf.subarray(12, 12 + headerLen), (fieldNo, bytes) => {
        if (fieldNo !== 10000) return;
        walkProtoBytes(bytes, (innerField, inner) => {
          if (innerField === 1 && inner.length === 16) {
            crxId = [...inner].map((b) => String.fromCharCode(97 + (b >> 4)) + String.fromCharCode(97 + (b & 0x0f))).join('');
          }
        });
      });
      return crxId;
    }
  } catch { return null; }
  return null;
}

/** zip 内单个路径是否安全：拒绝绝对路径、盘符、../ 穿越、空段异常 */
export function isSafeZipEntryName(name) {
  if (!name || typeof name !== 'string') return false;
  if (name.includes('\0')) return false;
  const normalized = name.replace(/\\/g, '/');
  if (normalized.startsWith('/')) return false;
  if (/^[a-zA-Z]:/.test(normalized)) return false;
  const parts = normalized.split('/');
  return parts.every((p) => p !== '..');
}

/**
 * 解压 zip Buffer 到 destDir。只支持 store(0) 与 deflate(8) 两种压缩方式
 * （商店包就是这两种）；zip64、加密、其它算法明说不支持，不静默跳过文件。
 * 任何一条路径不安全（穿越/绝对/符号链接）整包拒绝——包里藏这种东西，
 * 不该装一半。
 */
const CRC_TABLE = (() => {
  const table = new Int32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c;
  }
  return table;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (const byte of buf) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export function unzipBuffer(buffer, destDir, limits = {}) {
  const maxEntries = limits.maxEntries ?? MAX_ENTRIES;
  const maxTotal = limits.maxTotalBytes ?? MAX_UNPACKED_BYTES;
  const maxSingle = limits.maxSingleBytes ?? MAX_SINGLE_FILE_BYTES;
  const buf = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer);

  // 找 End Of Central Directory（从尾部往前扫签名 PK\x05\x06）
  let eocd = -1;
  const scanFloor = Math.max(0, buf.length - 22 - 65536);
  for (let i = buf.length - 22; i >= scanFloor; i -= 1) {
    if (buf.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error('扩展包损坏（找不到 zip 目录）');
  const totalEntries = buf.readUInt16LE(eocd + 10);
  const cdOffset = buf.readUInt32LE(eocd + 16);
  if (totalEntries === 0xffff || cdOffset === 0xffffffff) {
    throw new Error('扩展包是 zip64 格式，暂不支持，请换普通 zip');
  }
  if (totalEntries > maxEntries) {
    throw new Error(`扩展包文件太多（${totalEntries} 个，上限 ${maxEntries}），已拒绝`);
  }

  // 先通读中央目录做全部校验，校验全过才落盘，避免装一半
  const entries = [];
  let totalUnpacked = 0;
  let pos = cdOffset;
  for (let n = 0; n < totalEntries; n += 1) {
    if (pos + 46 > buf.length || buf.readUInt32LE(pos) !== 0x02014b50) {
      throw new Error('扩展包损坏（zip 目录读不完整）');
    }
    const flags = buf.readUInt16LE(pos + 8);
    const method = buf.readUInt16LE(pos + 10);
    const crc = buf.readUInt32LE(pos + 16);
    const compressedSize = buf.readUInt32LE(pos + 20);
    const uncompressedSize = buf.readUInt32LE(pos + 24);
    const nameLen = buf.readUInt16LE(pos + 28);
    const extraLen = buf.readUInt16LE(pos + 30);
    const commentLen = buf.readUInt16LE(pos + 32);
    const externalAttrs = buf.readUInt32LE(pos + 38);
    const localOffset = buf.readUInt32LE(pos + 42);
    const name = buf.toString('utf8', pos + 46, pos + 46 + nameLen);
    pos += 46 + nameLen + extraLen + commentLen;

    if (flags & 0x1) throw new Error('扩展包被加密，无法解压安装');
    if (compressedSize === 0xffffffff || uncompressedSize === 0xffffffff || localOffset === 0xffffffff) {
      throw new Error('扩展包是 zip64 格式，暂不支持，请换普通 zip');
    }
    if (!isSafeZipEntryName(name)) {
      throw new Error(`扩展包里有不安全的路径「${name}」，已整包拒绝`);
    }
    // Unix 符号链接（文件类型 0o120000）能指到目录外，一律拒
    const unixMode = (externalAttrs >>> 16) & 0xffff;
    if ((unixMode & 0o170000) === 0o120000) {
      throw new Error(`扩展包里有符号链接「${name}」，已整包拒绝`);
    }
    const isDir = name.endsWith('/');
    if (!isDir) {
      if (method !== 0 && method !== 8) {
        throw new Error(`扩展包用了不支持的压缩方式（${method}），无法解压`);
      }
      if (uncompressedSize > maxSingle) {
        throw new Error(`扩展包里单个文件太大（${name}），已拒绝`);
      }
      totalUnpacked += uncompressedSize;
      if (totalUnpacked > maxTotal) {
        throw new Error('扩展包解压后总大小超限，已拒绝');
      }
    }
    entries.push({ name, method, compressedSize, uncompressedSize, localOffset, isDir, crc });
  }

  // 同名文件出现两次：后一份会盖掉前一份，预览看到的和装上的可能对不上，整包拒绝
  const seenNames = new Set();
  for (const entry of entries) {
    if (entry.isDir) continue;
    const key = entry.name.replace(/\\/g, '/');
    if (seenNames.has(key)) throw new Error(`扩展包里有重名文件「${entry.name}」，已整包拒绝`);
    seenNames.add(key);
  }

  fs.mkdirSync(destDir, { recursive: true });
  const destRoot = path.resolve(destDir);
  for (const entry of entries) {
    const target = path.resolve(destRoot, entry.name.replace(/\\/g, '/'));
    // 双保险：解析后仍须在目标目录内
    if (target !== destRoot && !target.startsWith(destRoot + path.sep)) {
      throw new Error(`扩展包里有不安全的路径「${entry.name}」，已整包拒绝`);
    }
    if (entry.isDir) {
      fs.mkdirSync(target, { recursive: true });
      continue;
    }
    // 本地文件头：签名(4) + 定长 26 + 文件名长(2@26) + 附加长(2@28)
    const lo = entry.localOffset;
    if (lo + 30 > buf.length || buf.readUInt32LE(lo) !== 0x04034b50) {
      throw new Error('扩展包损坏（文件头读不完整）');
    }
    const localNameLen = buf.readUInt16LE(lo + 26);
    const localExtraLen = buf.readUInt16LE(lo + 28);
    const dataStart = lo + 30 + localNameLen + localExtraLen;
    const dataEnd = dataStart + entry.compressedSize;
    if (dataEnd > buf.length) throw new Error('扩展包损坏（文件数据不完整）');
    const compressed = buf.subarray(dataStart, dataEnd);
    let content;
    if (entry.method === 0) {
      content = Buffer.from(compressed);
    } else {
      try {
        content = zlib.inflateRawSync(compressed, { maxOutputLength: entry.uncompressedSize + 1 });
      } catch {
        throw new Error(`扩展包损坏（${entry.name} 解压失败）`);
      }
    }
    if (content.length !== entry.uncompressedSize) {
      throw new Error(`扩展包损坏（${entry.name} 大小对不上）`);
    }
    if (crc32(content) !== entry.crc) {
      throw new Error(`扩展包损坏（${entry.name} 校验和对不上）`);
    }
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, content);
  }
  return { files: entries.filter((e) => !e.isDir).length, totalUnpacked };
}

/* ------------------------------------------------------------------ */
/* manifest 校验、本地化文案、图标                                     */
/* ------------------------------------------------------------------ */

/** manifest 基本合法性：返回错误文案数组，空数组 = 合法 */
export function validateManifest(manifest) {
  const errors = [];
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    return ['manifest.json 不是一个对象'];
  }
  if (manifest.manifest_version !== 2 && manifest.manifest_version !== 3) {
    errors.push(`manifest_version 是 ${JSON.stringify(manifest.manifest_version)}，只支持 2 或 3`);
  }
  if (typeof manifest.name !== 'string' || !manifest.name.trim()) {
    errors.push('manifest.json 缺少 name（扩展名）');
  }
  if (typeof manifest.version !== 'string' || !/^\d+(\.\d+){0,3}$/.test(manifest.version)) {
    errors.push(`manifest.json 的 version 不合法：${JSON.stringify(manifest.version)}`);
  }
  return errors;
}

/** 读扩展目录里的 manifest.json；没有/坏了抛中文错误 */
export function readManifest(extDir) {
  const manifestPath = path.join(extDir, 'manifest.json');
  if (!fs.existsSync(manifestPath)) {
    throw new Error('这个包里没有 manifest.json，不是浏览器扩展');
  }
  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8').replace(/^\uFEFF/, ''));
  } catch (e) {
    throw new Error(`manifest.json 解析失败：${e?.message ?? e}`);
  }
  const errors = validateManifest(manifest);
  if (errors.length) throw new Error(`扩展清单不合法：${errors.join('；')}`);
  return manifest;
}

/**
 * 找 manifest 所在目录：根目录有就用根目录；否则若只有一个子文件夹且
 * 里面有 manifest（很多 zip 是这种套一层结构），用那个子文件夹。
 */
export function findManifestRoot(dir) {
  if (fs.existsSync(path.join(dir, 'manifest.json'))) return dir;
  let children = [];
  try {
    children = fs.readdirSync(dir, { withFileTypes: true }).filter((d) => d.isDirectory());
  } catch { /* 目录读不了就按没有处理 */ }
  if (children.length === 1) {
    const sub = path.join(dir, children[0].name);
    if (fs.existsSync(path.join(sub, 'manifest.json'))) return sub;
  }
  return null;
}

/** 把 __MSG_xxx__ 换成 _locales 里的文案；找不到就原样留着，不编造 */
export function localizeManifestText(extDir, manifest, text) {
  if (typeof text !== 'string') return '';
  const match = /^__MSG_([A-Za-z0-9_@]+)__$/.exec(text.trim());
  if (!match) return text;
  const key = match[1];
  // default_locale 是包里写的东西，不许拿它拼路径跳出扩展目录（../../ 之类）
  const localesToTry = [manifest.default_locale, 'zh_CN', 'zh_TW', 'en']
    .filter((l) => typeof l === 'string' && /^[A-Za-z0-9_-]+$/.test(l));
  for (const locale of localesToTry) {
    try {
      const messages = JSON.parse(
        fs.readFileSync(path.join(extDir, '_locales', locale, 'messages.json'), 'utf8'),
      );
      const hit = messages[key] || messages[Object.keys(messages).find((k) => k.toLowerCase() === key.toLowerCase())];
      if (hit && typeof hit.message === 'string' && hit.message) return hit.message;
    } catch { /* 这个语言没有就试下一个 */ }
  }
  return text;
}

const ICON_MIME = {
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
};

/** 从扩展包里读图标转 dataURL；读不到返回 null（前端用占位图，不联网取） */
export function readIconDataUrl(extDir, manifest) {
  const candidates = [];
  const collect = (icons) => {
    if (typeof icons === 'string') candidates.push({ size: 0, file: icons });
    else if (icons && typeof icons === 'object') {
      for (const [size, file] of Object.entries(icons)) {
        if (typeof file === 'string') candidates.push({ size: Number(size) || 0, file });
      }
    }
  };
  collect(manifest.icons);
  collect(manifest.action?.default_icon);
  collect(manifest.browser_action?.default_icon);
  collect(manifest.page_action?.default_icon);
  // 优先 48–128 之间的最大图；没有就取最大的
  candidates.sort((a, b) => {
    const rank = (s) => (s >= 48 && s <= 128 ? 0 : 1);
    if (rank(a.size) !== rank(b.size)) return rank(a.size) - rank(b.size);
    return b.size - a.size;
  });
  const root = path.resolve(extDir);
  for (const { file } of candidates) {
    const target = path.resolve(root, file);
    if (!target.startsWith(root + path.sep)) continue; // 图标路径也不许跳出扩展目录
    const mime = ICON_MIME[path.extname(target).toLowerCase()];
    if (!mime) continue;
    try {
      // 符号链接能把图标路径指到扩展目录外，真实路径也必须在目录内
      const realRoot = fs.realpathSync(root);
      const realTarget = fs.realpathSync(target);
      if (!realTarget.startsWith(realRoot + path.sep)) continue;
      const stat = fs.statSync(realTarget);
      if (!stat.isFile() || stat.size > MAX_ICON_BYTES) continue;
      return `data:${mime};base64,${fs.readFileSync(realTarget).toString('base64')}`;
    } catch { /* 这张读不到试下一张 */ }
  }
  return null;
}

/** manifest.key（公钥 base64）→ Chromium 扩展 id 的算法；没有 key 返回 null */
export function extensionIdFromKey(keyBase64) {
  if (typeof keyBase64 !== 'string' || !keyBase64) return null;
  try {
    const der = Buffer.from(keyBase64, 'base64');
    if (!der.length) return null;
    const hash = crypto.createHash('sha256').update(der).digest();
    let id = '';
    for (let i = 0; i < 16; i += 1) {
      id += String.fromCharCode(97 + (hash[i] >> 4));
      id += String.fromCharCode(97 + (hash[i] & 0x0f));
    }
    return id;
  } catch {
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* 权限翻译成人话                                                      */
/* ------------------------------------------------------------------ */

/** 已知权限 → 人话。没收录的如实显示原名（见 translatePermissions） */
export const PERMISSION_TEXT = {
  activeTab: '能临时读取和修改你当前打开的标签页',
  alarms: '能定时在后台唤醒自己做事',
  background: '能在后台常驻运行',
  bookmarks: '能读取和修改你的书签',
  browsingData: '能清除浏览数据（历史、缓存、Cookie 等）',
  clipboardRead: '能读取剪贴板内容',
  clipboardWrite: '能往剪贴板里写内容',
  contentSettings: '能修改网站的内容设置（如是否允许弹窗、图片）',
  contextMenus: '能在右键菜单里加自己的菜单项（梨白暂不支持，不会生效）',
  cookies: '能读取和修改网站的 Cookie（包含登录状态）',
  debugger: '能调试网页（梨白暂不支持，不会生效）',
  declarativeContent: '能根据页面内容决定何时显示自己',
  declarativeNetRequest: '能按规则拦截或改写网络请求（梨白暂不支持，拦截规则不会生效）',
  declarativeNetRequestWithHostAccess: '能按规则拦截或改写网络请求（梨白暂不支持，拦截规则不会生效）',
  declarativeNetRequestFeedback: '能查看网络拦截规则的命中情况（梨白暂不支持）',
  desktopCapture: '能录制屏幕或窗口画面',
  downloads: '能管理下载（查看、暂停、取消你的下载）',
  'downloads.open': '能打开下载好的文件',
  'downloads.shelf': '能控制下载栏的显示',
  fontSettings: '能读取和修改浏览器字体设置',
  gcm: '能接收推送消息',
  geolocation: '能获取你的地理位置',
  history: '能读取和修改浏览历史',
  identity: '能用你的账号做登录授权（梨白暂不支持，相关登录功能用不了）',
  'identity.email': '能读取你的账号邮箱（梨白暂不支持）',
  idle: '能检测你是否空闲（离开电脑）',
  management: '能查看和管理其他扩展',
  nativeMessaging: '能和你电脑上安装的其他软件通信（梨白不支持，这类扩展装上也用不了）',
  notifications: '能弹系统通知（梨白暂不支持，不会弹出）',
  offscreen: '能在后台开隐藏页面处理任务',
  pageCapture: '能把整个网页保存下来',
  power: '能阻止电脑休眠',
  printerProvider: '能提供打印服务',
  privacy: '能修改浏览器的隐私设置',
  processes: '能查看浏览器进程信息',
  proxy: '能修改网络代理设置（梨白暂不支持，不会生效）',
  readingList: '能读取和修改阅读清单',
  runtime: '能使用扩展运行时的基本功能',
  scripting: '能往网页里注入脚本、修改页面内容',
  search: '能修改默认搜索引擎',
  sessions: '能读取最近关闭的标签页和窗口',
  sidePanel: '能在侧边栏显示自己的面板（梨白暂不支持）',
  storage: '能在本地保存自己的数据',
  system_cpu: '能读取 CPU 信息',
  'system.cpu': '能读取 CPU 信息',
  'system.display': '能读取显示器信息',
  'system.memory': '能读取内存信息',
  'system.storage': '能读取磁盘信息',
  tabGroups: '能管理标签页分组',
  tabs: '能查看你打开的标签页（网址、标题）',
  topSites: '能读取你最常访问的网站',
  tts: '能朗读文字',
  ttsEngine: '能提供语音合成引擎（梨白暂不支持）',
  unlimitedStorage: '能占用不限量的本地存储',
  vpnProvider: '能提供 VPN 服务（梨白暂不支持）',
  wallpaper: '能修改壁纸',
  webNavigation: '能监听你的页面跳转和加载',
  webRequest: '能监听和拦截网络请求',
  webRequestBlocking: '能拦截并改写网络请求（可能影响页面加载）',
  webRequestAuthProvider: '能替你应答网站的登录验证请求',
  commands: '能注册键盘快捷键（梨白暂不支持，不会生效）',
  tabCapture: '能捕获标签页的画面和声音（梨白暂不支持，靠它录屏/抓音频的功能用不了）',
  userScripts: '能运行用户自己写的脚本（梨白暂不支持，相关功能不会生效）',
  favicon: '能读取网站图标',
  certificateProvider: '能提供客户端证书（梨白暂不支持）',
  documentScan: '能调用扫描仪（梨白暂不支持）',
  fileBrowserHandler: '能在文件管理器里处理文件（梨白暂不支持）',
  fileSystemProvider: '能提供虚拟文件系统（梨白暂不支持）',
  hid: '能访问 USB 人机接口设备',
  serial: '能访问串口设备',
  usb: '能访问 USB 设备',
  bluetooth: '能访问蓝牙设备',
  syncFileSystem: '能使用同步文件存储',
  'enterprise.deviceAttributes': '能读取企业设备属性（梨白暂不支持）',
  'enterprise.hardwarePlatform': '能读取企业设备硬件信息（梨白暂不支持）',
  'enterprise.networkingAttributes': '能读取企业网络信息（梨白暂不支持）',
  'enterprise.platformKeys': '能使用企业平台密钥（梨白暂不支持）',
};

/** 像不像 host 权限模式（MV2 把网站权限混在 permissions 里） */
export function isHostPattern(value) {
  return typeof value === 'string'
    && (value === '<all_urls>' || /^[a-z*]+:\/\//i.test(value) || value.startsWith('file:'));
}

/** 一条网站权限 → 人话 */
export function translateHostPattern(pattern) {
  const raw = String(pattern || '');
  if (raw === '<all_urls>' || raw === '*://*/*' || raw === '*://*/') {
    return '能读取和修改你在所有网站上的数据';
  }
  if (raw.startsWith('file:')) {
    return '能读取你电脑上的本地文件（file:// 页面）';
  }
  const match = /^([a-z*]+):\/\/([^/]+)/i.exec(raw);
  if (!match) return `能访问网站：${raw}`;
  const host = match[2];
  if (host === '*' || host === '*.*') return '能读取和修改你在所有网站上的数据';
  if (host.startsWith('*.')) {
    return `能读取和修改你在 ${host.slice(2)} 及其子域名网站上的数据`;
  }
  return `能读取和修改你在 ${host} 上的数据`;
}

/**
 * manifest 的 permissions + host_permissions 逐项翻成人话。
 * 返回 [{raw, text}]；未知权限 text 如实显示原名并注明，不藏。
 */
export function translatePermissions(manifest) {
  const out = [];
  const seen = new Set();
  const push = (raw, text) => {
    if (seen.has(raw)) return;
    seen.add(raw);
    out.push({ raw, text });
  };
  const permissions = Array.isArray(manifest?.permissions) ? manifest.permissions : [];
  for (const perm of permissions) {
    if (typeof perm !== 'string') continue;
    if (isHostPattern(perm)) push(perm, translateHostPattern(perm));
    else if (PERMISSION_TEXT[perm]) push(perm, PERMISSION_TEXT[perm]);
    else push(perm, `权限：${perm}（暂无中文说明）`);
  }
  const hostPermissions = Array.isArray(manifest?.host_permissions) ? manifest.host_permissions : [];
  for (const pattern of hostPermissions) {
    if (typeof pattern !== 'string') continue;
    push(pattern, translateHostPattern(pattern));
  }
  // content_scripts 里声明的网站范围也是真能读改页面的权限，不能因为
  // 没写进 host_permissions 就在预览里藏起来
  const contentScripts = Array.isArray(manifest?.content_scripts) ? manifest.content_scripts : [];
  for (const cs of contentScripts) {
    const matches = Array.isArray(cs?.matches) ? cs.matches : [];
    for (const pattern of matches) {
      if (typeof pattern !== 'string') continue;
      push(pattern, translateHostPattern(pattern));
    }
  }
  // 可选权限：装的时候不会自动给，但要让用户知道它以后可能向你要
  const optional = Array.isArray(manifest?.optional_permissions) ? manifest.optional_permissions : [];
  for (const perm of optional) {
    if (typeof perm !== 'string') continue;
    const base = isHostPattern(perm)
      ? translateHostPattern(perm)
      : (PERMISSION_TEXT[perm] || `权限：${perm}（暂无中文说明）`);
    push(`optional:${perm}`, `可选权限（安装时不给，以后它可能向你要）：${base}`);
  }
  const optionalHosts = Array.isArray(manifest?.optional_host_permissions) ? manifest.optional_host_permissions : [];
  for (const pattern of optionalHosts) {
    if (typeof pattern !== 'string') continue;
    push(`optional:${pattern}`, `可选权限（安装时不给，以后它可能向你要）：${translateHostPattern(pattern)}`);
  }
  return out;
}

/** manifest 是否申请了本地文件访问（决定 loadExtension 的 allowFileAccess） */
export function wantsFileAccess(manifest) {
  const all = [
    ...(Array.isArray(manifest?.permissions) ? manifest.permissions : []),
    ...(Array.isArray(manifest?.host_permissions) ? manifest.host_permissions : []),
  ];
  return all.some((p) => typeof p === 'string' && p.startsWith('file:'));
}

/* ------------------------------------------------------------------ */
/* 兼容性判定                                                          */
/* ------------------------------------------------------------------ */

/**
 * 判定扩展在梨白（Electron）里能跑到什么程度：
 * - unsupported：核心能力没有，装上也用不了 → 拒绝安装并明说；
 * - partial：能装能跑一部分，但某些功能不生效 → 装前明示；
 * - ok：没发现不支持的能力（不保证百分百，文案上不吹）。
 */
export function assessCompatibility(manifest) {
  const reasons = [];
  let level = 'ok';
  const partial = (reason) => {
    reasons.push(reason);
    if (level === 'ok') level = 'partial';
  };
  const unsupported = (reason) => {
    reasons.push(reason);
    level = 'unsupported';
  };

  const permissions = new Set(
    (Array.isArray(manifest?.permissions) ? manifest.permissions : []).filter((p) => typeof p === 'string'),
  );

  if (permissions.has('nativeMessaging')) {
    unsupported('它需要和你电脑上安装的其他软件通信（nativeMessaging），梨白不支持，装上也用不了');
  }
  const optionalPermissions = new Set(
    (Array.isArray(manifest?.optional_permissions) ? manifest.optional_permissions : [])
      .filter((p) => typeof p === 'string'),
  );
  if (optionalPermissions.has('nativeMessaging')) {
    partial('它有一个可选的本地软件通信权限（nativeMessaging），梨白不支持；不授权时核心功能一般能用，靠本地软件的那部分用不了');
  }
  if (manifest?.manifest_version === 2) {
    partial('它是旧版 MV2 扩展，新版 Chromium 内核可能直接拒绝加载；装不上会自动回滚并明说，不会假装装好');
  }
  if (permissions.has('tabCapture')) {
    partial('它捕获标签页画面/声音（tabCapture）的功能在梨白里暂不支持');
  }
  if (permissions.has('userScripts')) {
    partial('它运行用户脚本（userScripts）的功能在梨白里暂不支持');
  }
  if (permissions.has('declarativeNetRequest') || permissions.has('declarativeNetRequestWithHostAccess')
    || manifest?.declarative_net_request) {
    partial('它的网络拦截规则（declarativeNetRequest）在梨白里不会生效，去广告/拦截效果会打折甚至没有');
  }
  if (permissions.has('identity') || permissions.has('identity.email')) {
    partial('它自带的账号登录授权（identity）在梨白里用不了，依赖登录的功能会失效');
  }
  if (permissions.has('proxy')) {
    partial('它修改代理设置（proxy）的功能在梨白里不会生效');
  }
  if (permissions.has('debugger')) {
    partial('它调试网页（debugger）的功能在梨白里不支持');
  }
  if (permissions.has('contextMenus') || manifest?.context_menus) {
    partial('它在右键菜单里加的菜单项（contextMenus）在梨白里不会出现');
  }
  if (permissions.has('notifications')) {
    partial('它发的系统通知（notifications）在梨白里不会弹出');
  }
  if (manifest?.commands && Object.keys(manifest.commands).length) {
    partial('它注册的键盘快捷键（commands）在梨白里不会生效');
  }
  if (manifest?.devtools_page) {
    partial('它给开发者工具加的面板（devtools_page）在梨白里不会出现');
  }
  if (manifest?.side_panel) {
    partial('它的侧边栏面板（side_panel）在梨白里没有对应位置，不会显示');
  }
  if (manifest?.chrome_url_overrides) {
    partial('它替换浏览器内置页面（如新标签页）的功能在梨白里不会生效');
  }
  if (manifest?.omnibox) {
    partial('它在地址栏注册的关键词（omnibox）在梨白里不会生效');
  }
  if (permissions.has('sidePanel')) {
    partial('它的侧边栏面板（sidePanel）在梨白里没有对应位置，不会显示');
  }
  if (permissions.has('vpnProvider') || permissions.has('ttsEngine')) {
    partial('它提供的系统级服务（VPN/语音引擎）在梨白里不支持');
  }

  return { level, reasons };
}

/** 扩展页面路径必须是包内的相对路径：不许绝对地址、不许 ../ 跳到别的扩展 */
export function isSafeExtensionPagePath(p) {
  if (typeof p !== 'string' || !p.trim()) return false;
  const raw = p.trim();
  if (/^[a-z][a-z0-9+.-]*:/i.test(raw) || raw.startsWith('//') || raw.includes('\\')) return false;
  const pathPart = raw.split(/[?#]/)[0];
  return pathPart.split('/').every((seg) => seg !== '..');
}

/** popup / options 页路径（manifest 里声明的相对路径），没有/不安全返回 null */
export function popupPathOf(manifest) {
  const p = manifest?.action?.default_popup
    || manifest?.browser_action?.default_popup
    || manifest?.page_action?.default_popup;
  return isSafeExtensionPagePath(p) ? p.trim().replace(/^\/+/, '') : null;
}

export function optionsPathOf(manifest) {
  const p = manifest?.options_ui?.page || manifest?.options_page;
  return isSafeExtensionPagePath(p) ? p.trim().replace(/^\/+/, '') : null;
}

/* ------------------------------------------------------------------ */
/* 清单（registry.json）读写                                           */
/* ------------------------------------------------------------------ */

export function registryPath(baseDir) {
  return path.join(baseDir, 'registry.json');
}

/** 读清单；文件不存在返回 []；坏了把坏文件改名留档、返回 []（不让启动崩） */
export function readRegistryFile(baseDir, log = () => {}) {
  const file = registryPath(baseDir);
  if (!fs.existsSync(file)) return [];
  try {
    const parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
    const list = Array.isArray(parsed?.extensions) ? parsed.extensions : [];
    // 清单是落盘文件，可能被改坏：id/dir 必须是本程序写下的形态（dir 就是 id
    // 本身），否则删除时按 dir 递归删文件能删到扩展目录外，一律丢弃这种条目
    return list.filter((e) => e
      && typeof e.id === 'string'
      && (/^[a-p]{32}$/.test(e.id) || /^local-[0-9a-f]{16}$/.test(e.id))
      && e.dir === e.id);
  } catch (e) {
    const backup = `${file}.corrupt-${Date.now()}`;
    try { fs.renameSync(file, backup); } catch { /* 改名失败也不挡启动 */ }
    log('[extensions] 清单损坏，已留档并从空清单开始:', backup, e?.message ?? e);
    return [];
  }
}

/** 写清单：先写临时文件再改名，写一半断电不毁原清单 */
export function writeRegistryFile(baseDir, entries) {
  fs.mkdirSync(baseDir, { recursive: true });
  const file = registryPath(baseDir);
  const tmp = `${file}.tmp-${process.pid}-${crypto.randomUUID().slice(0, 8)}`;
  try {
    fs.writeFileSync(tmp, JSON.stringify({ version: 1, extensions: entries }, null, 2), 'utf8');
    fs.renameSync(tmp, file);
  } catch (e) {
    try { fs.rmSync(tmp, { force: true }); } catch { /* 忽略 */ }
    throw e;
  }
}

/** 本地扩展没有商店 id：有 manifest.key 用真 id 算法，没有就按名字派生稳定 id */
export function deriveLocalId(manifest) {
  const fromKey = extensionIdFromKey(manifest?.key);
  if (fromKey) return fromKey;
  const seed = `${manifest?.name || ''}|${manifest?.author || ''}|${manifest?.homepage_url || ''}`;
  return `local-${crypto.createHash('sha256').update(seed).digest('hex').slice(0, 16)}`;
}

/**
 * 默认下载器：手动跟重定向，逐跳验地址。
 * - 起点必须是 https（商店官方地址）；
 * - 重定向原则上也必须是 https；唯一例外是 Edge 商店：它官方就把下载
 *   重定向到 http 的微软交付域名（*.dl.delivery.mp.microsoft.com，2026-12-21
 *   实测，https 升不上去），不放行 Edge 扩展就永远装不上。放行范围只限
 *   这个域名后缀，且下载回来的包还要核 crx 编号与要装的一致（previewStore）。
 *   残留风险：这段 http 传输本身没有加密，靠编号核对只能防下错包，
 *   防不了中间人换包——这是微软官方链路的现状，报告里明说。
 * - 边读边限大小，不等整包读进内存才发现超限。
 * fetchImpl 可注入，单测不联网也能验重定向规则。
 */
export async function defaultFetcher(url, fetchImpl = fetch) {
  let current = String(url || '');
  if (!current.startsWith('https://')) throw new Error('商店下载地址不是 https，已拒绝');
  let res = null;
  for (let hop = 0; hop <= 5; hop += 1) {
    try {
      res = await fetchImpl(current, {
        redirect: 'manual',
        signal: AbortSignal.timeout(60_000),
        headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36' },
      });
    } catch (e) {
      throw new Error(`商店下载失败（网络不通或超时）：${e?.message ?? e}`);
    }
    const location = res.headers?.get?.('location');
    if (![301, 302, 303, 307, 308].includes(res.status) || !location) break;
    if (hop === 5) throw new Error('商店下载重定向次数太多，已拒绝');
    let next;
    try { next = new URL(location, current); } catch { throw new Error('商店下载重定向地址不合法，已拒绝'); }
    const isEdgeDelivery = next.protocol === 'http:'
      && /(^|\.)dl\.delivery\.mp\.microsoft\.com$/i.test(next.hostname);
    if (next.protocol !== 'https:' && !isEdgeDelivery) {
      throw new Error('商店下载被重定向到非 https 地址，已拒绝');
    }
    current = next.toString();
  }
  if (!res.ok) throw new Error(`商店下载失败（HTTP ${res.status}），请确认扩展编号无误或稍后再试`);
  const declared = Number(res.headers?.get?.('content-length') || 0);
  if (declared > MAX_PACKAGE_BYTES) throw new Error('扩展包太大（超过 100MB），已拒绝下载');
  if (!res.body || typeof res.body.getReader !== 'function') {
    const buffer = Buffer.from(await res.arrayBuffer());
    if (buffer.length > MAX_PACKAGE_BYTES) throw new Error('扩展包太大（超过 100MB），已拒绝');
    return buffer;
  }
  const reader = res.body.getReader();
  const chunks = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.length;
    if (total > MAX_PACKAGE_BYTES) {
      try { await reader.cancel(); } catch { /* 忽略 */ }
      throw new Error('扩展包太大（超过 100MB），已拒绝');
    }
    chunks.push(Buffer.from(value));
  }
  return Buffer.concat(chunks);
}

async function normalizeFetched(result) {
  if (Buffer.isBuffer(result)) return result;
  if (result instanceof Uint8Array) return Buffer.from(result);
  if (result instanceof ArrayBuffer) return Buffer.from(result);
  if (result && typeof result.arrayBuffer === 'function') {
    if (result.ok === false) throw new Error(`商店下载失败（HTTP ${result.status}）`);
    return Buffer.from(await result.arrayBuffer());
  }
  throw new Error('下载结果不认识，无法安装');
}

/** 复制本地扩展文件夹到临时区：拒绝符号链接，限文件数与总大小 */
function copyFolderSafe(srcDir, destDir) {
  let files = 0;
  let total = 0;
  const walk = (src, dest) => {
    fs.mkdirSync(dest, { recursive: true });
    for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
      const from = path.join(src, entry.name);
      const to = path.join(dest, entry.name);
      if (entry.isSymbolicLink()) {
        throw new Error(`本地扩展文件夹里有符号链接「${entry.name}」，已拒绝（怕指向目录外）`);
      }
      if (entry.isDirectory()) walk(from, to);
      else if (entry.isFile()) {
        files += 1;
        if (files > MAX_ENTRIES) throw new Error('本地扩展文件太多，已拒绝');
        total += fs.statSync(from).size;
        if (total > MAX_UNPACKED_BYTES) throw new Error('本地扩展总大小超限，已拒绝');
        fs.copyFileSync(from, to);
      }
    }
  };
  walk(srcDir, destDir);
  return { files, total };
}

/* ------------------------------------------------------------------ */
/* 扩展管理器                                                          */
/* ------------------------------------------------------------------ */

/**
 * @param {object} deps
 * @param {string} deps.baseDir 扩展根目录（data/desktop-profile/extensions）
 * @param {object} deps.session Electron session（persist:lizui-browser 分区）；
 *   兼容新版 session.extensions.* 与旧版 session.loadExtension 两种形态
 * @param {(url:string)=>Promise<any>} [deps.fetcher] 下载器，测试注入假的
 * @param {()=>Promise<string|null>} [deps.pickLocalPath] 弹文件选择框（main 注入）
 * @param {(url:string)=>boolean|void} [deps.openUrlInTab] 旧通道：应用内新标签打开；
 *   返回 false 表示没打开成。注意 chrome-extension:// 地址进不了应用内标签
 *   （webview 只放行 http/https），options 页优先走 openOptionsWindow
 * @param {(opts:{url:string,title:string,iconDataUrl:string|null})=>void} [deps.createPopupWindow]
 * @param {(opts:{url:string,title:string,iconDataUrl:string|null})=>void} [deps.openOptionsWindow]
 *   options 页专用窗口（同分区），main 注入
 * @param {string} [deps.prodVersion] 本机 Chromium 版本，商店按它发兼容的包
 * @param {(records:object[])=>void} [deps.notify] 列表变化通知（main 广播给前端）
 * @param {(...args:any[])=>void} [deps.log]
 */
export function createExtensionManager(deps) {
  const baseDir = deps.baseDir;
  const stagingDir = path.join(baseDir, '.staging');
  const fetcher = deps.fetcher || defaultFetcher;
  const log = deps.log || (() => {});
  const notify = deps.notify || (() => {});

  const extApi = deps.session?.extensions || deps.session || {};
  const sessionLoad = typeof extApi.loadExtension === 'function'
    ? extApi.loadExtension.bind(extApi) : null;
  const sessionRemove = typeof extApi.removeExtension === 'function'
    ? extApi.removeExtension.bind(extApi) : null;
  const sessionGetAll = typeof extApi.getAllExtensions === 'function'
    ? extApi.getAllExtensions.bind(extApi) : null;

  /** @type {Array<object>} 清单条目（内存副本，落盘以它为准） */
  let entries = [];
  /** registry id → Electron 实际加载 id（popup/options/remove 用实际 id） */
  const loadedIds = new Map();
  /** registry id → 最近一次加载失败原因 */
  const loadErrors = new Map();
  /** token → 预览暂存 */
  const pending = new Map();

  const entryDir = (entry) => {
    const dir = path.resolve(baseDir, entry.dir);
    const root = path.resolve(baseDir);
    // 双保险：清单条目已被 readRegistryFile 校验过，这里再拦一次目录外路径，
    // 免得 remove 的递归删除删到扩展目录外
    if (dir !== root && !dir.startsWith(root + path.sep)) return path.join(root, entry.id);
    return dir;
  };
  // 改清单/文件的操作串行排队：双击确认、启停与删除同时来时不互相踩
  // （并发 confirm 同一 token 曾可能把刚装好的目录当旧版备份搬走）
  let mutationQueue = Promise.resolve();
  const withMutationLock = (fn) => {
    const run = mutationQueue.then(fn, fn);
    mutationQueue = run.then(() => {}, () => {});
    return run;
  };
  const findEntry = (id) => entries.find((e) => e.id === id) || null;

  function buildRecord({ id, source, enabled, extDir, manifest }) {
    return {
      id,
      name: localizeManifestText(extDir, manifest, manifest.name) || id,
      version: manifest.version,
      description: localizeManifestText(extDir, manifest, manifest.description || ''),
      source,
      enabled: Boolean(enabled),
      iconDataUrl: readIconDataUrl(extDir, manifest),
      permissions: translatePermissions(manifest),
      hasPopup: Boolean(popupPathOf(manifest)),
      hasOptions: Boolean(optionsPathOf(manifest)),
      compatibility: assessCompatibility(manifest),
      // 规格外附加字段：最近一次真加载失败原因（null=没失败），前端可显示
      loadError: loadErrors.get(id) || null,
    };
  }

  function recordForEntry(entry) {
    const dir = entryDir(entry);
    try {
      const manifest = readManifest(dir);
      return buildRecord({
        id: entry.id, source: entry.source, enabled: entry.enabled, extDir: dir, manifest,
      });
    } catch (e) {
      // 文件丢了/坏了也如实列出来给用户删，不静默消失
      return {
        id: entry.id,
        name: entry.name || entry.id,
        version: entry.version || '',
        description: '',
        source: entry.source,
        enabled: Boolean(entry.enabled),
        iconDataUrl: null,
        permissions: [],
        hasPopup: false,
        hasOptions: false,
        compatibility: { level: 'unsupported', reasons: [`扩展文件损坏或丢失：${e?.message ?? e}`] },
        loadError: loadErrors.get(entry.id) || String(e?.message ?? e),
      };
    }
  }

  function listRecords() {
    return entries.map(recordForEntry);
  }

  function emitChanged() {
    try { notify(listRecords()); } catch (e) { log('[extensions] 通知前端失败:', e?.message ?? e); }
  }

  function persist() {
    writeRegistryFile(baseDir, entries);
  }

  async function loadIntoSession(entry) {
    if (!sessionLoad) throw new Error('当前 Electron 不支持加载扩展（session.loadExtension 不存在）');
    const dir = entryDir(entry);
    const manifest = readManifest(dir);
    // 已加载过（比如重启后 session 里还在）就别重复 load
    if (sessionGetAll) {
      try {
        const existing = sessionGetAll().find(
          (ext) => ext?.path && path.resolve(ext.path) === path.resolve(dir),
        );
        if (existing?.id) {
          loadedIds.set(entry.id, existing.id);
          loadErrors.delete(entry.id);
          return existing.id;
        }
      } catch { /* 查不到就正常走 load */ }
    }
    const loaded = await sessionLoad(dir, { allowFileAccess: wantsFileAccess(manifest) });
    const loadedId = loaded?.id || entry.id;
    loadedIds.set(entry.id, loadedId);
    loadErrors.delete(entry.id);
    return loadedId;
  }

  function unloadFromSession(entry) {
    const loadedId = loadedIds.get(entry.id);
    if (!loadedId) return;
    if (!sessionRemove) throw new Error('当前 Electron 不支持卸载扩展（session.removeExtension 不存在）');
    sessionRemove(loadedId);
    loadedIds.delete(entry.id);
  }

  /* ---------------- 启动 ---------------- */

  async function init({ loadEnabled = true } = {}) {
    fs.mkdirSync(baseDir, { recursive: true });
    // 上次没走完的预览临时区清掉，不留垃圾
    try { fs.rmSync(stagingDir, { recursive: true, force: true }); } catch { /* 忽略 */ }
    entries = readRegistryFile(baseDir, log);
    const summary = { total: entries.length, loaded: 0, failed: [] };
    if (!loadEnabled) return summary;
    for (const entry of entries) {
      if (!entry.enabled) continue;
      try {
        await loadIntoSession(entry);
        summary.loaded += 1;
        log('[extensions] 已加载扩展:', entry.id, entry.name || '');
      } catch (e) {
        const message = String(e?.message ?? e);
        loadErrors.set(entry.id, message);
        summary.failed.push({ id: entry.id, error: message });
        log('[extensions] 扩展加载失败（保留启用状态，下次重启再试）:', entry.id, message);
      }
    }
    return summary;
  }

  /* ---------------- 预览（装前看权限，不正式装） ---------------- */

  function sweepPending() {
    const now = Date.now();
    for (const [token, item] of pending) {
      if (now - item.createdAt > PREVIEW_TTL_MS) {
        pending.delete(token);
        try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      }
    }
  }

  function stagePreview(stagingRoot, source, storeId, packageId = null) {
    const root = findManifestRoot(stagingRoot);
    if (!root) throw new Error('这个包里没有 manifest.json，不是浏览器扩展');
    const manifest = readManifest(root);
    const id = storeId || packageId || deriveLocalId(manifest);
    const token = crypto.randomUUID();
    pending.set(token, {
      stagingRoot, root, source, storeId: storeId || null, manifest, id, createdAt: Date.now(),
    });
    const preview = buildRecord({ id, source, enabled: false, extDir: root, manifest });
    return { ok: true, token, preview };
  }

  async function previewStore({ store, id } = {}) {
    sweepPending();
    let stagingRoot = null;
    try {
      const url = buildStoreDownloadUrl(store, id, deps.prodVersion || undefined);
      const buffer = await normalizeFetched(await fetcher(url));
      if (buffer.length > MAX_PACKAGE_BYTES) throw new Error('扩展包太大（超过 100MB），已拒绝');
      // 下载回来的包必须就是要装的那个：crx 头里的编号对不上就拒绝，
      // 防重定向下错包/换包。纯 zip 没有头编号时退而核 manifest.key
      const packageId = crxExtensionId(buffer);
      if (packageId && packageId !== id) {
        throw new Error(`下载回来的扩展包编号对不上（要装 ${id}，下到 ${packageId}），已拒绝安装`);
      }
      const zip = stripCrxHeader(buffer);
      stagingRoot = path.join(stagingDir, crypto.randomUUID());
      unzipBuffer(zip, stagingRoot);
      return stagePreview(stagingRoot, store, id);
    } catch (e) {
      if (stagingRoot) try { fs.rmSync(stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      return { ok: false, error: String(e?.message ?? e) };
    }
  }

  async function previewLink(url) {
    const parsed = parseStoreLink(url);
    if (!parsed) {
      return {
        ok: false,
        error: '认不出这个链接。只支持 Chrome 网上应用店 / Edge 加载项商店的扩展详情页链接，请复制详情页地址再粘贴',
      };
    }
    return previewStore(parsed);
  }

  async function previewLocalPath(localPath) {
    sweepPending();
    let stagingRoot = null;
    try {
      let stat;
      try { stat = fs.statSync(localPath); } catch {
        throw new Error('选的文件或文件夹不存在或读不了，请重新选择');
      }
      stagingRoot = path.join(stagingDir, crypto.randomUUID());
      let packageId = null;
      if (stat.isDirectory()) {
        copyFolderSafe(localPath, stagingRoot);
      } else if (stat.isFile()) {
        if (stat.size > MAX_PACKAGE_BYTES) throw new Error('扩展包太大（超过 100MB），已拒绝');
        const raw = fs.readFileSync(localPath);
        packageId = crxExtensionId(raw); // 本地 .crx 用它自己的真编号认身份
        const zip = stripCrxHeader(raw);
        unzipBuffer(zip, stagingRoot);
      } else {
        throw new Error('选的不是文件也不是文件夹');
      }
      return stagePreview(stagingRoot, 'local', null, packageId);
    } catch (e) {
      if (stagingRoot) try { fs.rmSync(stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      return { ok: false, error: String(e?.message ?? e) };
    }
  }

  async function previewLocal() {
    if (typeof deps.pickLocalPath !== 'function') {
      return { ok: false, error: '本地安装入口未接线（桌面壳未提供文件选择）' };
    }
    let picked;
    try {
      picked = await deps.pickLocalPath();
    } catch (e) {
      return { ok: false, error: `打开文件选择框失败：${e?.message ?? e}` };
    }
    if (!picked) return { ok: false, error: '已取消选择', cancelled: true };
    return previewLocalPath(picked);
  }

  function cancelPreview(token) {
    const item = pending.get(token);
    if (item) {
      pending.delete(token);
      try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
    }
    return { ok: true };
  }

  /* ---------------- 确认安装 ---------------- */

  /** 搬目录：同盘 rename；跨盘（EXDEV）退回复制+删除，不让安装死在 rename 上 */
  function moveDir(from, to) {
    try {
      fs.renameSync(from, to);
    } catch (e) {
      if (e?.code !== 'EXDEV') throw e;
      fs.cpSync(from, to, { recursive: true });
      fs.rmSync(from, { recursive: true, force: true });
    }
  }

  async function confirmInstallLocked(token) {
    const item = pending.get(token);
    if (!item) return { ok: false, error: '预览已过期或已取消，请重新选择扩展' };
    if (Date.now() - item.createdAt > PREVIEW_TTL_MS) {
      pending.delete(token);
      try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      return { ok: false, error: '预览已过期（超过 1 小时），请重新选择扩展' };
    }
    const compatibility = assessCompatibility(item.manifest);
    if (compatibility.level === 'unsupported') {
      // 装不了就明说，不假装装好；预览保留，用户可取消（或前端关弹窗后等过期清理）
      return { ok: false, error: `这个扩展在梨白里用不了，未安装：${compatibility.reasons.join('；')}` };
    }

    const { id } = item;
    const destDir = path.join(baseDir, id);
    const existing = findEntry(id);
    const previousEntries = entries;
    let backupDir = null;
    let moved = false;
    try {
      if (existing && loadedIds.has(id)) unloadFromSession(existing);
      if (fs.existsSync(destDir)) {
        backupDir = path.join(baseDir, `.backup-${id}-${crypto.randomUUID().slice(0, 8)}`);
        moveDir(destDir, backupDir);
      }
      moveDir(item.root, destDir);
      moved = true;
      const now = new Date().toISOString();
      const entry = {
        id,
        source: item.source,
        storeId: item.storeId,
        enabled: true,
        version: item.manifest.version,
        name: localizeManifestText(destDir, item.manifest, item.manifest.name) || id,
        dir: id,
        installedAt: existing?.installedAt || now,
        updatedAt: now,
      };
      entries = [...entries.filter((e) => e.id !== id), entry];
      persist();
      // 真加载一次验证：加载失败就整体回滚，不留「装了但不能用」的假成功
      await loadIntoSession(entry);
      pending.delete(token);
      try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      if (backupDir) try { fs.rmSync(backupDir, { recursive: true, force: true }); } catch { /* 忽略 */ }
      emitChanged();
      return { ok: true, extension: recordForEntry(entry) };
    } catch (e) {
      const message = String(e?.message ?? e);
      // 回滚：新版若已加载先卸载（loadedIds 不留指向已删目录的记录）、
      // 删新包、恢复旧包与旧清单、旧版原来启用着就重新加载
      try { if (loadedIds.has(id)) unloadFromSession({ id }); } catch { loadedIds.delete(id); }
      try { if (moved) fs.rmSync(destDir, { recursive: true, force: true }); } catch { /* 忽略 */ }
      try { if (backupDir && fs.existsSync(backupDir)) moveDir(backupDir, destDir); } catch { /* 忽略 */ }
      entries = previousEntries;
      try { persist(); } catch { /* 忽略 */ }
      pending.delete(token);
      try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
      if (existing?.enabled) {
        try { await loadIntoSession(existing); } catch (reloadError) {
          loadErrors.set(id, String(reloadError?.message ?? reloadError));
        }
      }
      emitChanged();
      return { ok: false, error: `安装失败，已回滚到安装前状态：${message}` };
    }
  }

  /* ---------------- 启停 / 删除 ---------------- */

  async function setEnabledLocked(id, enabled) {
    const entry = findEntry(id);
    if (!entry) return { ok: false, error: '找不到这个扩展（可能已被删除）' };
    try {
      if (enabled) {
        if (!loadedIds.has(id)) await loadIntoSession(entry);
      } else if (loadedIds.has(id)) {
        unloadFromSession(entry); // 真卸载，立刻停
      }
    } catch (e) {
      const message = String(e?.message ?? e);
      if (enabled) loadErrors.set(id, message);
      emitChanged();
      return {
        ok: false,
        error: enabled ? `启用失败，扩展没有跑起来：${message}` : `停用失败，扩展可能还在运行：${message}`,
      };
    }
    const previousEnabled = entry.enabled;
    entry.enabled = Boolean(enabled);
    try {
      persist();
    } catch (e) {
      // 保存失败就把状态和运行情况都退回去：内存、清单、实际加载三者一致，
      // 不留「界面显示已停用、重启又启用」这种对不上的状态
      entry.enabled = previousEnabled;
      let revertNote = '';
      try {
        if (enabled && loadedIds.has(id)) unloadFromSession(entry);
        if (!enabled && previousEnabled && !loadedIds.has(id)) await loadIntoSession(entry);
      } catch (revertError) {
        revertNote = `；恢复原状态也失败了（${revertError?.message ?? revertError}），请重启梨白后核对`;
      }
      emitChanged();
      return { ok: false, error: `保存启用状态失败，已保持原状态：${e?.message ?? e}${revertNote}` };
    }
    if (!enabled) loadErrors.delete(id);
    emitChanged();
    return { ok: true, extension: recordForEntry(entry) };
  }

  async function removeLocked(id) {
    const entry = findEntry(id);
    if (!entry) return { ok: false, error: '找不到这个扩展（可能已被删除）' };
    const wasLoaded = loadedIds.has(id);
    try {
      if (wasLoaded) unloadFromSession(entry);
    } catch (e) {
      return { ok: false, error: `卸载失败，未删除文件：${e?.message ?? e}` };
    }
    try {
      fs.rmSync(entryDir(entry), { recursive: true, force: true });
    } catch (e) {
      // 文件没删掉就把扩展装回去，不留「显示启用着其实没在跑」
      let reloadNote = '';
      if (wasLoaded) {
        try { await loadIntoSession(entry); } catch (reloadError) {
          loadErrors.set(id, String(reloadError?.message ?? reloadError));
          reloadNote = '；重新加载也失败了，重启梨白会再试';
        }
      }
      emitChanged();
      return { ok: false, error: `删除扩展文件失败，未删除：${e?.message ?? e}${reloadNote}` };
    }
    const previousEntries = entries;
    entries = entries.filter((e) => e.id !== id);
    try {
      persist();
    } catch (e) {
      // 文件已删、清单没存上：内存退回与磁盘一致（条目还在、文件没了，
      // 列表会如实显示文件损坏），不假装删干净了
      entries = previousEntries;
      emitChanged();
      return { ok: false, error: `扩展文件已删，但保存清单失败，列表里还会留着一条损坏记录，请再删一次：${e?.message ?? e}` };
    }
    loadErrors.delete(id);
    loadedIds.delete(id);
    emitChanged();
    return { ok: true };
  }

  /* ---------------- options / popup ---------------- */

  function extensionPageUrl(entry, pagePath) {
    const loadedId = loadedIds.get(entry.id);
    if (!loadedId) return null;
    return `chrome-extension://${loadedId}/${String(pagePath).replace(/^\/+/, '')}`;
  }

  function notLoadedError(entry, what) {
    if (entry.enabled) {
      const why = loadErrors.get(entry.id);
      return `扩展启用着但没跑起来${why ? `（${why}）` : ''}，先停用再启用试试，再打开它的${what}`;
    }
    return `扩展未启用，先启用再打开它的${what}`;
  }

  function openOptions(id) {
    const entry = findEntry(id);
    if (!entry) return { ok: false, error: '找不到这个扩展（可能已被删除）' };
    let manifest;
    try { manifest = readManifest(entryDir(entry)); } catch (e) { return { ok: false, error: String(e?.message ?? e) }; }
    const page = optionsPathOf(manifest);
    if (!page) return { ok: false, error: '这个扩展没有设置页' };
    const url = extensionPageUrl(entry, page);
    if (!url) return { ok: false, error: notLoadedError(entry, '设置页') };
    const record = buildRecord({
      id: entry.id, source: entry.source, enabled: entry.enabled, extDir: entryDir(entry), manifest,
    });
    try {
      if (typeof deps.openOptionsWindow === 'function') {
        deps.openOptionsWindow({ url, title: `${record.name} 设置`, iconDataUrl: record.iconDataUrl });
      } else if (typeof deps.openUrlInTab === 'function') {
        if (deps.openUrlInTab(url) === false) return { ok: false, error: '主窗口不在，设置页没打开成' };
      } else {
        return { ok: false, error: '打开设置页的通道未接线' };
      }
    } catch (e) {
      return { ok: false, error: `打开设置页失败：${e?.message ?? e}` };
    }
    return { ok: true, url };
  }

  function openPopup(id) {
    const entry = findEntry(id);
    if (!entry) return { ok: false, error: '找不到这个扩展（可能已被删除）' };
    let manifest;
    try { manifest = readManifest(entryDir(entry)); } catch (e) { return { ok: false, error: String(e?.message ?? e) }; }
    const page = popupPathOf(manifest);
    if (!page) return { ok: false, error: '这个扩展没有弹窗' };
    const url = extensionPageUrl(entry, page);
    if (!url) return { ok: false, error: notLoadedError(entry, '弹窗') };
    if (typeof deps.createPopupWindow !== 'function') {
      return { ok: false, error: '弹窗窗口通道未接线' };
    }
    const record = buildRecord({
      id: entry.id, source: entry.source, enabled: entry.enabled, extDir: entryDir(entry), manifest,
    });
    try {
      deps.createPopupWindow({ url, title: record.name, iconDataUrl: record.iconDataUrl });
    } catch (e) {
      return { ok: false, error: `打开弹窗失败：${e?.message ?? e}` };
    }
    return { ok: true, url };
  }

  function shutdown() {
    for (const item of pending.values()) {
      try { fs.rmSync(item.stagingRoot, { recursive: true, force: true }); } catch { /* 忽略 */ }
    }
    pending.clear();
  }

  return {
    init,
    list: () => ({ ok: true, extensions: listRecords() }),
    previewStore,
    previewLink,
    previewLocal,
    previewLocalPath,
    confirmInstall: (token) => withMutationLock(() => confirmInstallLocked(token)),
    cancelPreview,
    setEnabled: (id, enabled) => withMutationLock(() => setEnabledLocked(id, enabled)),
    remove: (id) => withMutationLock(() => removeLocked(id)),
    openOptions,
    openPopup,
    shutdown,
  };
}
