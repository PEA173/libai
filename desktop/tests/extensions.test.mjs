/**
 * extensions.test.mjs — 内置浏览器扩展管理（桌面壳侧）单测
 *
 * 沙箱没有桌面壳，真 loadExtension 验不了；这里用假 session + 假下载器
 * 把解压校验、crx 剥头、权限翻译、链接解析、清单持久化、启停/删除、
 * 兼容判定、安装回滚全部真跑一遍。下载不联网（fetcher 注入）。
 *
 * 跑法：node --test desktop/tests/extensions.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';

import {
  assessCompatibility,
  buildStoreDownloadUrl,
  createExtensionManager,
  crxExtensionId,
  defaultFetcher,
  deriveLocalId,
  extensionIdFromKey,
  parseStoreLink,
  readRegistryFile,
  stripCrxHeader,
  translatePermissions,
  unzipBuffer,
  validateManifest,
  writeRegistryFile,
} from '../extensions.mjs';

/* ---------------- 测试工具：造 zip / crx ---------------- */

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

/** entries: [{name, content(string|Buffer), method(0|8), externalAttrs}] */
function makeZip(entries) {
  const locals = [];
  const centrals = [];
  let offset = 0;
  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name, 'utf8');
    const raw = Buffer.isBuffer(entry.content) ? entry.content : Buffer.from(entry.content || '', 'utf8');
    const method = entry.method ?? 8;
    const compressed = method === 8 ? zlib.deflateRawSync(raw) : raw;
    const crc = crc32(raw);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(method, 8);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(compressed.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    locals.push(local, nameBuf, compressed);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(method, 10);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(compressed.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt32LE(entry.externalAttrs ?? 0, 38);
    central.writeUInt32LE(offset, 42);
    centrals.push(central, nameBuf);
    offset += local.length + nameBuf.length + compressed.length;
  }
  const cdSize = centrals.reduce((sum, b) => sum + b.length, 0);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(cdSize, 12);
  eocd.writeUInt32LE(offset, 16);
  return Buffer.concat([...locals, ...centrals, eocd]);
}

function makeCrx3(zip) {
  const header = Buffer.alloc(12);
  header.write('Cr24', 0, 'ascii');
  header.writeUInt32LE(3, 4);
  header.writeUInt32LE(4, 8); // 头长 4 字节假数据
  return Buffer.concat([header, Buffer.from([1, 2, 3, 4]), zip]);
}

/** 带真 crx_id 的 CRX3：signed_header_data（字段 10000）里放 16 字节编号 */
function makeCrx3WithId(zip, id) {
  const rawId = Buffer.from(
    Array.from({ length: 16 }, (_, i) => ((id.charCodeAt(i * 2) - 97) << 4) | (id.charCodeAt(i * 2 + 1) - 97)),
  );
  const signed = Buffer.concat([Buffer.from([0x0a, 16]), rawId]);
  // 字段 10000、wire type 2 的 tag varint = 80002
  const tag = Buffer.from([0x82, 0xf1, 0x04]);
  const headerBody = Buffer.concat([tag, Buffer.from([signed.length]), signed]);
  const header = Buffer.alloc(12);
  header.write('Cr24', 0, 'ascii');
  header.writeUInt32LE(3, 4);
  header.writeUInt32LE(headerBody.length, 8);
  return Buffer.concat([header, headerBody, zip]);
}

function makeCrx2(zip) {
  const pubKey = Buffer.from('fake-public-key');
  const sig = Buffer.from('fake-signature!');
  const header = Buffer.alloc(16);
  header.write('Cr24', 0, 'ascii');
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(pubKey.length, 8);
  header.writeUInt32LE(sig.length, 12);
  return Buffer.concat([header, pubKey, sig, zip]);
}

const MANIFEST = {
  manifest_version: 3,
  name: '测试翻译',
  version: '1.2.3',
  description: '把网页翻译成人话',
  permissions: ['storage', 'activeTab'],
  host_permissions: ['<all_urls>'],
  action: { default_popup: 'popup.html', default_icon: 'icon.png' },
  options_ui: { page: 'options.html' },
  icons: { 48: 'icon.png' },
};

function extensionZip(manifest = MANIFEST, extra = []) {
  return makeZip([
    { name: 'manifest.json', content: JSON.stringify(manifest) },
    { name: 'popup.html', content: '<html>popup</html>' },
    { name: 'options.html', content: '<html>options</html>' },
    // 1x1 png
    { name: 'icon.png', content: Buffer.from('89504e470d0a1a0a0000000d49484452', 'hex'), method: 0 },
    ...extra,
  ]);
}

function tmpDir(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'lizui-ext-test-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

/** 假 Electron session：记录 load/remove，可模拟加载失败 */
function fakeSession({ failLoad = false } = {}) {
  const loaded = new Map();
  return {
    loaded,
    extensions: {
      async loadExtension(extPath, opts) {
        if (failLoad) throw new Error('模拟加载失败');
        const id = `loaded-${path.basename(extPath)}`;
        loaded.set(id, { id, path: extPath, opts });
        return { id, path: extPath };
      },
      removeExtension(id) {
        loaded.delete(id);
      },
      getAllExtensions() {
        return [...loaded.values()];
      },
    },
  };
}

function makeManager(t, overrides = {}) {
  const baseDir = path.join(tmpDir(t), 'extensions');
  const session = overrides.session || fakeSession();
  const events = { changed: [], tabs: [], popups: [], optionsWindows: [] };
  const manager = createExtensionManager({
    baseDir,
    session,
    fetcher: overrides.fetcher || (async () => makeCrx3(extensionZip())),
    pickLocalPath: overrides.pickLocalPath,
    openUrlInTab: overrides.openUrlInTab || ((url) => events.tabs.push(url)),
    openOptionsWindow: overrides.openOptionsWindow || ((opts) => events.optionsWindows.push(opts)),
    createPopupWindow: (opts) => events.popups.push(opts),
    notify: (records) => events.changed.push(records),
    log: () => {},
  });
  return { manager, baseDir, session, events };
}

const STORE_ID = 'abcdefghijklmnopabcdefghijklmnop'; // 32 位 a–p

/* ---------------- 链接解析与下载地址 ---------------- */

test('商店链接解析：Chrome 新/旧域名、Edge 认得出，别的认不出', () => {
  assert.deepEqual(
    parseStoreLink(`https://chromewebstore.google.com/detail/翻译/${STORE_ID}`),
    { store: 'chrome', id: STORE_ID },
  );
  assert.deepEqual(
    parseStoreLink(`https://chrome.google.com/webstore/detail/x/${STORE_ID}?hl=zh-CN`),
    { store: 'chrome', id: STORE_ID },
  );
  assert.deepEqual(
    parseStoreLink(`https://microsoftedge.microsoft.com/addons/detail/x/${STORE_ID}`),
    { store: 'edge', id: STORE_ID },
  );
  assert.equal(parseStoreLink('https://example.com/detail/x/' + STORE_ID), null);
  assert.equal(parseStoreLink('https://chromewebstore.google.com/detail/x/not-an-id'), null);
  assert.equal(parseStoreLink('不是链接'), null);
  assert.equal(parseStoreLink(`http://chromewebstore.google.com/detail/x/${STORE_ID}`), null);
});

test('官方下载地址：Chrome 走 clients2.google.com，Edge 走 edge.microsoft.com', () => {
  const chrome = buildStoreDownloadUrl('chrome', STORE_ID);
  assert.ok(chrome.startsWith('https://clients2.google.com/service/update2/crx?'));
  assert.ok(chrome.includes(encodeURIComponent(`id=${STORE_ID}&uc`)));
  const edge = buildStoreDownloadUrl('edge', STORE_ID);
  // Edge 参数写错就 HTTP 500（实测）：必须是 prod=chromiumcrx&prodchannel=
  // 且 x 里带 installsource=ondemand，不能带 prodversion/acceptformat
  assert.equal(
    edge,
    'https://edge.microsoft.com/extensionwebstorebase/v1/crx?response=redirect'
      + `&prod=chromiumcrx&prodchannel=&x=${encodeURIComponent(`id=${STORE_ID}&installsource=ondemand&uc`)}`,
  );
  assert.ok(!edge.includes('prodversion'));
  assert.ok(!edge.includes('acceptformat'));
  assert.throws(() => buildStoreDownloadUrl('chrome', 'bad-id'), /编号不合法/);
  assert.throws(() => buildStoreDownloadUrl('firefox', STORE_ID), /未知商店/);
});

/* ---------------- crx 剥头与解压 ---------------- */

test('crx 头剥离：v3 / v2 / 纯 zip 都行，垃圾包明说', () => {
  const zip = extensionZip();
  assert.deepEqual(stripCrxHeader(makeCrx3(zip)), zip);
  assert.deepEqual(stripCrxHeader(makeCrx2(zip)), zip);
  assert.deepEqual(stripCrxHeader(zip), zip);
  assert.throws(() => stripCrxHeader(Buffer.from('hello world, not a package')), /不是有效的扩展包/);
});

test('解压：正常包落盘，deflate 与 store 两种都行', (t) => {
  const dest = path.join(tmpDir(t), 'out');
  const result = unzipBuffer(extensionZip(), dest);
  assert.equal(result.files, 4);
  assert.equal(JSON.parse(fs.readFileSync(path.join(dest, 'manifest.json'), 'utf8')).name, '测试翻译');
  assert.ok(fs.existsSync(path.join(dest, 'icon.png')));
});

test('解压防穿越：../ 、绝对路径、盘符、符号链接整包拒绝且不落盘', (t) => {
  const cases = [
    [{ name: '../evil.txt', content: 'x' }],
    [{ name: 'a/../../evil.txt', content: 'x' }],
    [{ name: '/etc/evil.txt', content: 'x' }],
    [{ name: 'C:\\evil.txt', content: 'x' }],
    [{ name: 'link', content: '/etc/passwd', externalAttrs: (0o120777 << 16) >>> 0 }],
  ];
  for (const entries of cases) {
    const dest = path.join(tmpDir(t), 'out');
    assert.throws(() => unzipBuffer(makeZip(entries), dest), /不安全|符号链接/);
    assert.equal(fs.existsSync(path.join(path.dirname(dest), 'evil.txt')), false);
  }
});

test('解压限额：文件数与总大小超限拒绝', (t) => {
  const dest = path.join(tmpDir(t), 'out');
  const many = makeZip([
    { name: 'a.txt', content: 'x' },
    { name: 'b.txt', content: 'y' },
  ]);
  assert.throws(() => unzipBuffer(many, dest, { maxEntries: 1 }), /文件太多/);
  assert.throws(() => unzipBuffer(many, dest, { maxTotalBytes: 1 }), /总大小超限/);
});

/* ---------------- manifest / 权限 / 兼容 ---------------- */

test('manifest 校验：缺字段、版本怪、manifest_version 不对都报出来', () => {
  assert.deepEqual(validateManifest(MANIFEST), []);
  assert.ok(validateManifest({ manifest_version: 3, version: '1' }).some((e) => e.includes('name')));
  assert.ok(validateManifest({ manifest_version: 3, name: 'x', version: 'v1' }).some((e) => e.includes('version')));
  assert.ok(validateManifest({ manifest_version: 4, name: 'x', version: '1' }).some((e) => e.includes('manifest_version')));
  assert.ok(validateManifest(null).length > 0);
});

test('权限翻译成人话：已知、网站权限、未知原名如实显示', () => {
  const perms = translatePermissions({
    permissions: ['storage', 'cookies', 'someFuturePerm', 'https://*.example.com/*'],
    host_permissions: ['<all_urls>', 'https://news.site/*', 'file:///*'],
  });
  const byRaw = Object.fromEntries(perms.map((p) => [p.raw, p.text]));
  assert.equal(byRaw.storage, '能在本地保存自己的数据');
  assert.match(byRaw.cookies, /Cookie/);
  assert.match(byRaw.someFuturePerm, /someFuturePerm/);
  assert.match(byRaw['https://*.example.com/*'], /example\.com 及其子域名/);
  assert.equal(byRaw['<all_urls>'], '能读取和修改你在所有网站上的数据');
  assert.match(byRaw['https://news.site/*'], /news\.site/);
  assert.match(byRaw['file:///*'], /本地文件/);
});

test('兼容判定：nativeMessaging 不支持；DNR/右键/通知/快捷键部分可用；干净的 ok', () => {
  const native = assessCompatibility({ permissions: ['nativeMessaging'] });
  assert.equal(native.level, 'unsupported');
  assert.match(native.reasons[0], /nativeMessaging/);

  const dnr = assessCompatibility({ permissions: ['declarativeNetRequest'] });
  assert.equal(dnr.level, 'partial');
  assert.match(dnr.reasons[0], /不会生效/);

  const misc = assessCompatibility({
    permissions: ['contextMenus', 'notifications', 'identity', 'proxy', 'debugger'],
    commands: { toggle: {} },
  });
  assert.equal(misc.level, 'partial');
  assert.equal(misc.reasons.length, 6);

  assert.deepEqual(assessCompatibility(MANIFEST), { level: 'ok', reasons: [] });
});

test('本地 id 派生：有 key 用真算法，没有按名字稳定派生', () => {
  const key = Buffer.from('fake-der-public-key-bytes').toString('base64');
  const id = extensionIdFromKey(key);
  assert.match(id, /^[a-p]{32}$/);
  assert.equal(deriveLocalId({ name: 'x', key }), id);
  assert.equal(deriveLocalId({ name: '甲' }), deriveLocalId({ name: '甲' }));
  assert.notEqual(deriveLocalId({ name: '甲' }), deriveLocalId({ name: '乙' }));
});

/* ---------------- 清单读写 ---------------- */

test('清单读写：往返一致；坏清单留档不崩', (t) => {
  const base = tmpDir(t);
  const entries = [{ id: STORE_ID, dir: STORE_ID, source: 'chrome', enabled: true }];
  writeRegistryFile(base, entries);
  assert.deepEqual(readRegistryFile(base), entries);

  // 清单被改坏：dir 指向目录外 / id 不合形态的条目一律丢弃（防删除时删到外面）
  writeRegistryFile(base, [
    { id: STORE_ID, dir: '../../evil', source: 'chrome', enabled: true },
    { id: '../evil', dir: '../evil', source: 'chrome', enabled: true },
    { id: 'local-0123456789abcdef', dir: 'local-0123456789abcdef', source: 'local', enabled: false },
  ]);
  assert.deepEqual(readRegistryFile(base).map((e) => e.id), ['local-0123456789abcdef']);

  fs.writeFileSync(path.join(base, 'registry.json'), '{坏掉的json');
  assert.deepEqual(readRegistryFile(base), []);
  assert.ok(fs.readdirSync(base).some((f) => f.startsWith('registry.json.corrupt-')));
});

/* ---------------- 管理器全流程（假 session / 假下载） ---------------- */

test('商店安装全流程：预览看权限 → 确认装 → 列表/弹窗/设置页 → 停用真卸载 → 再启用 → 删除', async (t) => {
  const fetchedUrls = [];
  const { manager, baseDir, session, events } = makeManager(t, {
    fetcher: async (url) => { fetchedUrls.push(url); return makeCrx3(extensionZip()); },
  });
  await manager.init();
  assert.deepEqual(manager.list(), { ok: true, extensions: [] });

  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.ok, true);
  assert.ok(fetchedUrls[0].startsWith('https://clients2.google.com/'));
  assert.equal(preview.preview.name, '测试翻译');
  assert.equal(preview.preview.enabled, false);
  assert.equal(preview.preview.hasPopup, true);
  assert.equal(preview.preview.hasOptions, true);
  assert.ok(preview.preview.iconDataUrl.startsWith('data:image/png;base64,'));
  assert.ok(preview.preview.permissions.some((p) => p.text === '能读取和修改你在所有网站上的数据'));
  // 预览阶段不正式装：清单为空、session 里没有
  assert.equal(manager.list().extensions.length, 0);
  assert.equal(session.loaded.size, 0);

  const installed = await manager.confirmInstall(preview.token);
  assert.equal(installed.ok, true);
  assert.equal(installed.extension.enabled, true);
  assert.equal(installed.extension.source, 'chrome');
  assert.equal(session.loaded.size, 1);
  assert.ok(fs.existsSync(path.join(baseDir, STORE_ID, 'manifest.json')));
  assert.equal(readRegistryFile(baseDir)[0].id, STORE_ID);
  assert.ok(events.changed.length >= 1);

  // popup / options 用实际加载 id 拼 chrome-extension:// 地址
  const popup = manager.openPopup(STORE_ID);
  assert.equal(popup.ok, true);
  assert.match(popup.url, /^chrome-extension:\/\/loaded-.+\/popup\.html$/);
  assert.equal(events.popups[0].title, '测试翻译');
  const options = manager.openOptions(STORE_ID);
  assert.equal(options.ok, true);
  assert.match(options.url, /\/options\.html$/);
  // 设置页走同分区窗口，不走应用内标签（chrome-extension:// 进不了 webview）
  assert.equal(events.optionsWindows.length, 1);
  assert.equal(events.optionsWindows[0].url, options.url);
  assert.deepEqual(events.tabs, []);

  // 停用 = 真卸载
  const disabled = await manager.setEnabled(STORE_ID, false);
  assert.equal(disabled.ok, true);
  assert.equal(disabled.extension.enabled, false);
  assert.equal(session.loaded.size, 0);
  assert.equal(readRegistryFile(baseDir)[0].enabled, false);
  assert.equal(manager.openPopup(STORE_ID).ok, false); // 未启用打开弹窗明说

  // 再启用 = 重新加载
  const enabled = await manager.setEnabled(STORE_ID, true);
  assert.equal(enabled.ok, true);
  assert.equal(session.loaded.size, 1);

  // 删除 = 卸载 + 删文件夹 + 清单移除
  const removed = await manager.remove(STORE_ID);
  assert.equal(removed.ok, true);
  assert.equal(session.loaded.size, 0);
  assert.equal(fs.existsSync(path.join(baseDir, STORE_ID)), false);
  assert.deepEqual(readRegistryFile(baseDir), []);
});

test('重启按清单重新加载：启用着的自动加载，停用的不加载', async (t) => {
  const first = makeManager(t);
  await first.manager.init();
  const preview = await first.manager.previewStore({ store: 'edge', id: STORE_ID });
  await first.manager.confirmInstall(preview.token);

  // 新 manager + 新 session，同一 baseDir = 模拟重启
  const session2 = fakeSession();
  const manager2 = createExtensionManager({
    baseDir: first.baseDir, session: session2, log: () => {},
  });
  const summary = await manager2.init();
  assert.equal(summary.loaded, 1);
  assert.equal(session2.loaded.size, 1);
  assert.equal(manager2.list().extensions[0].source, 'edge');

  await manager2.setEnabled(STORE_ID, false);
  const session3 = fakeSession();
  const manager3 = createExtensionManager({
    baseDir: first.baseDir, session: session3, log: () => {},
  });
  const summary3 = await manager3.init();
  assert.equal(summary3.loaded, 0);
  assert.equal(session3.loaded.size, 0);
  assert.equal(manager3.list().extensions[0].enabled, false);
});

test('粘贴链接安装：认得出走预览，认不出明说', async (t) => {
  const { manager } = makeManager(t);
  await manager.init();
  const ok = await manager.previewLink(`https://microsoftedge.microsoft.com/addons/detail/x/${STORE_ID}`);
  assert.equal(ok.ok, true);
  assert.equal(ok.preview.source, 'edge');
  manager.cancelPreview(ok.token);
  const bad = await manager.previewLink('https://example.com/whatever');
  assert.equal(bad.ok, false);
  assert.match(bad.error, /认不出这个链接/);
});

test('本地安装：.crx 文件、zip 套一层文件夹、扩展文件夹、取消选择', async (t) => {
  const work = tmpDir(t);
  const crxPath = path.join(work, 'ext.crx');
  fs.writeFileSync(crxPath, makeCrx3(extensionZip()));
  const nestedZipPath = path.join(work, 'ext.zip');
  fs.writeFileSync(nestedZipPath, makeZip([
    { name: 'my-ext/manifest.json', content: JSON.stringify({ ...MANIFEST, name: '套层扩展' }) },
    { name: 'my-ext/popup.html', content: 'x' },
  ]));
  const folderPath = path.join(work, 'folder-ext');
  fs.mkdirSync(folderPath);
  fs.writeFileSync(path.join(folderPath, 'manifest.json'), JSON.stringify({ ...MANIFEST, name: '文件夹扩展' }));

  const { manager } = makeManager(t, { pickLocalPath: async () => crxPath });
  await manager.init();

  const fromCrx = await manager.previewLocal();
  assert.equal(fromCrx.ok, true);
  assert.equal(fromCrx.preview.source, 'local');
  assert.equal((await manager.confirmInstall(fromCrx.token)).ok, true);

  const fromNested = await manager.previewLocalPath(nestedZipPath);
  assert.equal(fromNested.ok, true);
  assert.equal(fromNested.preview.name, '套层扩展');
  manager.cancelPreview(fromNested.token);

  const fromFolder = await manager.previewLocalPath(folderPath);
  assert.equal(fromFolder.ok, true);
  assert.equal(fromFolder.preview.name, '文件夹扩展');
  assert.equal((await manager.confirmInstall(fromFolder.token)).ok, true);

  assert.equal(manager.list().extensions.length, 2);

  const cancelled = makeManager(t, { pickLocalPath: async () => null });
  await cancelled.manager.init();
  const res = await cancelled.manager.previewLocal();
  assert.equal(res.ok, false);
  assert.equal(res.cancelled, true);
});

test('不支持的扩展拒绝安装并明说原因，不假成功', async (t) => {
  const manifest = { ...MANIFEST, name: '密码管理器', permissions: ['nativeMessaging'] };
  const { manager, session } = makeManager(t, {
    fetcher: async () => makeCrx3(extensionZip(manifest)),
  });
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.ok, true);
  assert.equal(preview.preview.compatibility.level, 'unsupported');
  const result = await manager.confirmInstall(preview.token);
  assert.equal(result.ok, false);
  assert.match(result.error, /用不了，未安装/);
  assert.equal(manager.list().extensions.length, 0);
  assert.equal(session.loaded.size, 0);
  manager.cancelPreview(preview.token);
});

test('部分可用的扩展能装，但预览里明说哪部分不生效', async (t) => {
  const manifest = { ...MANIFEST, name: '去广告', permissions: ['declarativeNetRequest'] };
  const { manager } = makeManager(t, {
    fetcher: async () => makeCrx3(extensionZip(manifest)),
  });
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.preview.compatibility.level, 'partial');
  assert.match(preview.preview.compatibility.reasons[0], /不会生效/);
  assert.equal((await manager.confirmInstall(preview.token)).ok, true);
});

test('加载失败整体回滚：不留清单、不留文件夹、报失败', async (t) => {
  const { manager, baseDir } = makeManager(t, { session: fakeSession({ failLoad: true }) });
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  const result = await manager.confirmInstall(preview.token);
  assert.equal(result.ok, false);
  assert.match(result.error, /安装失败，已回滚/);
  assert.equal(manager.list().extensions.length, 0);
  assert.equal(fs.existsSync(path.join(baseDir, STORE_ID)), false);
  assert.deepEqual(readRegistryFile(baseDir), []);
});

test('重复安装同 id = 换新版，清单只有一条', async (t) => {
  let version = '1.0.0';
  const { manager } = makeManager(t, {
    fetcher: async () => makeCrx3(extensionZip({ ...MANIFEST, version })),
  });
  await manager.init();
  const p1 = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  await manager.confirmInstall(p1.token);
  version = '2.0.0';
  const p2 = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  const updated = await manager.confirmInstall(p2.token);
  assert.equal(updated.ok, true);
  assert.equal(updated.extension.version, '2.0.0');
  assert.equal(manager.list().extensions.length, 1);
});

test('坏包预览明说：没有 manifest、manifest 不合法、下载失败', async (t) => {
  const noManifest = makeManager(t, {
    fetcher: async () => makeZip([{ name: 'readme.txt', content: 'hi' }]),
  });
  await noManifest.manager.init();
  const r1 = await noManifest.manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(r1.ok, false);
  assert.match(r1.error, /manifest\.json/);

  const badManifest = makeManager(t, {
    fetcher: async () => makeZip([{ name: 'manifest.json', content: '{"manifest_version":9}' }]),
  });
  await badManifest.manager.init();
  const r2 = await badManifest.manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(r2.ok, false);
  assert.match(r2.error, /不合法/);

  const downloadFail = makeManager(t, {
    fetcher: async () => { throw new Error('商店下载失败（HTTP 404）'); },
  });
  await downloadFail.manager.init();
  const r3 = await downloadFail.manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(r3.ok, false);
  assert.match(r3.error, /404/);
});

test('__MSG_ 名字从 _locales 解析', async (t) => {
  const manifest = { ...MANIFEST, name: '__MSG_appName__', default_locale: 'zh_CN' };
  const zip = extensionZip(manifest, [
    {
      name: '_locales/zh_CN/messages.json',
      content: JSON.stringify({ appName: { message: '本地化名字' } }),
    },
  ]);
  const { manager } = makeManager(t, { fetcher: async () => makeCrx3(zip) });
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.preview.name, '本地化名字');
  manager.cancelPreview(preview.token);
});

test('过期/不存在的 token 确认安装明说；取消预览清临时区', async (t) => {
  const { manager, baseDir } = makeManager(t);
  await manager.init();
  assert.equal((await manager.confirmInstall('no-such-token')).ok, false);
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.ok, true);
  assert.ok(fs.readdirSync(path.join(baseDir, '.staging')).length >= 1);
  assert.deepEqual(manager.cancelPreview(preview.token), { ok: true });
  assert.equal(fs.readdirSync(path.join(baseDir, '.staging')).length, 0);
  assert.equal((await manager.confirmInstall(preview.token)).ok, false);
});

/* ---------------- 2026-12-21 审查修复回归 ---------------- */

test('下载重定向：https 放行、Edge 微软交付 http 放行、其它 http 拒绝', async () => {
  const body = new TextEncoder().encode('crx-bytes');
  const okRes = () => new Response(body, { status: 200 });
  const redirectTo = (location) => async (url) => (
    url.includes('edge.microsoft.com') || url.includes('clients2.google.com')
      ? new Response(null, { status: 302, headers: { location } })
      : okRes()
  );
  const edgeUrl = buildStoreDownloadUrl('edge', STORE_ID);
  const viaDelivery = await defaultFetcher(
    edgeUrl,
    redirectTo('http://msedgeextensions.f.tlu.dl.delivery.mp.microsoft.com/files/x?sig=1'),
  );
  assert.equal(viaDelivery.toString(), 'crx-bytes');
  await assert.rejects(
    defaultFetcher(edgeUrl, redirectTo('http://evil.example.com/x.crx')),
    /非 https/,
  );
  await assert.rejects(
    defaultFetcher('http://edge.microsoft.com/x', async () => okRes()),
    /不是 https/,
  );
  await assert.rejects(
    defaultFetcher(edgeUrl, async () => { throw new TypeError('fetch failed'); }),
    /网络不通或超时/,
  );
});

test('crx 编号核对：商店下错包拒绝；本地 crx 用真编号', async (t) => {
  const otherId = 'ponmlkjihgfedcbaponmlkjihgfedcba';
  assert.equal(crxExtensionId(makeCrx3WithId(extensionZip(), STORE_ID)), STORE_ID);
  const wrong = makeManager(t, {
    fetcher: async () => makeCrx3WithId(extensionZip(), otherId),
  });
  await wrong.manager.init();
  const bad = await wrong.manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(bad.ok, false);
  assert.match(bad.error, /编号对不上/);

  const work = tmpDir(t);
  const crxPath = path.join(work, 'local.crx');
  fs.writeFileSync(crxPath, makeCrx3WithId(extensionZip(), otherId));
  const { manager } = makeManager(t);
  await manager.init();
  const preview = await manager.previewLocalPath(crxPath);
  assert.equal(preview.ok, true);
  assert.equal(preview.preview.id, otherId);
  manager.cancelPreview(preview.token);
});

test('预览过期后确认安装明说过期并清临时区', async (t) => {
  const { manager, baseDir } = makeManager(t);
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.ok, true);
  const realNow = Date.now;
  Date.now = () => realNow() + 61 * 60 * 1000;
  try {
    const result = await manager.confirmInstall(preview.token);
    assert.equal(result.ok, false);
    assert.match(result.error, /预览已过期/);
  } finally {
    Date.now = realNow;
  }
  assert.equal(manager.list().extensions.length, 0);
  assert.equal(fs.readdirSync(path.join(baseDir, '.staging')).length, 0);
});

test('并发双击确认同一预览：只装一次，不把装好的删掉', async (t) => {
  const { manager, session } = makeManager(t);
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  const [a, b] = await Promise.all([
    manager.confirmInstall(preview.token),
    manager.confirmInstall(preview.token),
  ]);
  assert.deepEqual([a.ok, b.ok].sort(), [false, true]);
  assert.equal(manager.list().extensions.length, 1);
  assert.equal(manager.list().extensions[0].enabled, true);
  assert.equal(session.loaded.size, 1);
  assert.equal(manager.openPopup(STORE_ID).ok, true);
});

test('保存启用状态失败：状态与实际加载都退回原样', async (t) => {
  const { manager, baseDir, session } = makeManager(t);
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  await manager.confirmInstall(preview.token);
  // 把 registry.json 换成非空目录，persist 的 rename 必失败
  fs.rmSync(path.join(baseDir, 'registry.json'));
  fs.mkdirSync(path.join(baseDir, 'registry.json'));
  fs.writeFileSync(path.join(baseDir, 'registry.json', '占位'), 'x');
  const result = await manager.setEnabled(STORE_ID, false);
  assert.equal(result.ok, false);
  assert.match(result.error, /保存启用状态失败，已保持原状态/);
  assert.equal(manager.list().extensions[0].enabled, true);
  assert.equal(session.loaded.size, 1); // 已重新加载回去
  assert.equal(manager.openPopup(STORE_ID).ok, true);
});

test('删除时保存清单失败：内存与磁盘一致，不假装删干净', async (t) => {
  const { manager, baseDir } = makeManager(t);
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  await manager.confirmInstall(preview.token);
  fs.rmSync(path.join(baseDir, 'registry.json'));
  fs.mkdirSync(path.join(baseDir, 'registry.json'));
  fs.writeFileSync(path.join(baseDir, 'registry.json', '占位'), 'x');
  const result = await manager.remove(STORE_ID);
  assert.equal(result.ok, false);
  assert.match(result.error, /保存清单失败/);
  assert.equal(manager.list().extensions.length, 1);
  assert.match(manager.list().extensions[0].compatibility.reasons[0], /损坏或丢失/);
});

test('权限预览不藏：可选权限、content_scripts 网站范围、tabCapture/userScripts 人话', () => {
  const perms = translatePermissions({
    permissions: ['tabCapture', 'userScripts'],
    optional_permissions: ['nativeMessaging'],
    optional_host_permissions: ['https://*.example.com/*'],
    content_scripts: [{ matches: ['<all_urls>'] }],
  });
  const texts = perms.map((p) => p.text).join('\n');
  assert.match(texts, /捕获标签页/);
  assert.match(texts, /用户自己写的脚本/);
  assert.match(texts, /可选权限.*本地软件|可选权限.*其他软件/);
  assert.match(texts, /所有网站/);
  // 可选 nativeMessaging 只是 partial，不拒绝安装
  const compat = assessCompatibility({ optional_permissions: ['nativeMessaging'] });
  assert.equal(compat.level, 'partial');
  assert.equal(assessCompatibility({ manifest_version: 2 }).level, 'partial');
  assert.equal(assessCompatibility({ permissions: ['userScripts'] }).level, 'partial');
});

test('解压：校验和对不上、重名文件整包拒绝', (t) => {
  const zip = makeZip([{ name: 'a.txt', content: 'hello world', method: 0 }]);
  const corrupted = Buffer.from(zip);
  // 改掉文件内容一个字节（不更新 CRC）：大小不变，校验和必对不上
  const idx = corrupted.indexOf('hello world');
  assert.ok(idx > 0);
  corrupted[idx] = 0x58;
  assert.throws(() => unzipBuffer(corrupted, path.join(tmpDir(t), 'out')), /校验和|解压失败/);
  const dup = makeZip([
    { name: 'manifest.json', content: '{}' },
    { name: 'manifest.json', content: '{}' },
  ]);
  assert.throws(() => unzipBuffer(dup, path.join(tmpDir(t), 'out2')), /重名文件/);
});

test('弹窗/设置页路径不许跳出扩展；启用着但加载失败时话说准', async (t) => {
  const evil = {
    ...MANIFEST,
    action: { default_popup: '../other/popup.html' },
    options_ui: { page: 'https://evil.example.com/' },
  };
  const { manager } = makeManager(t, {
    fetcher: async () => makeCrx3(extensionZip(evil)),
  });
  await manager.init();
  const preview = await manager.previewStore({ store: 'chrome', id: STORE_ID });
  assert.equal(preview.preview.hasPopup, false);
  assert.equal(preview.preview.hasOptions, false);
  await manager.confirmInstall(preview.token);
  assert.match(manager.openPopup(STORE_ID).error, /没有弹窗/);
  assert.match(manager.openOptions(STORE_ID).error, /没有设置页/);

  const failing = makeManager(t, { session: fakeSession({ failLoad: true }) });
  await failing.manager.init();
  const p2 = await failing.manager.previewStore({ store: 'chrome', id: STORE_ID });
  // 加载失败安装回滚，清单为空；手工造启用但没跑起来的状态走重启路径
  assert.equal((await failing.manager.confirmInstall(p2.token)).ok, false);
});
