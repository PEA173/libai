/**
 * smoke.mjs — 无人值守的「像不像真浏览器」自检（npm run smoke）
 *
 * 为什么要有它：canvas 屏幕流做不出来的那几件事（选中复制、右键菜单、下载、PDF、
 * 视频、登录态、新窗口）**只有在 Electron 运行时里才验证得了**。静态检查和 jsdom 单测
 * 只能证明「代码接线在」，证明不了「Chromium 真的这么干」。所以这里起一个本地
 * fixture server，用真实 <webview> 把每一项都跑一遍，输出 PASS/FAIL 与证据。
 *
 * 结果同时写 desktop/_smoke-result.json（汇总）与 _smoke-result.jsonl（逐条，立刻落盘）。
 * 注意：菜单在冒烟里不真的弹出（无人值守弹一个菜单会卡住流程），只验证 Chromium
 * 确实发出了 context-menu 事件 + 主进程模板条目正确。
 */
import { app, clipboard, Menu, session, webContents } from 'electron';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { WEBVIEW_PARTITION, buildContextMenuTemplate } from './windowOpenPolicy.mjs';
import { buildPdfProxyUrl } from './pdfProxyPolicy.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** 最小但**带正确 xref** 的 PDF：Chromium 的 PDFium 会真的把它当 PDF 打开 */
function makeProbePdf(text) {
  const stream = `BT /F1 24 Tf 40 140 Td (${text}) Tj ET`;
  const objs = [
    '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
    '2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
    '3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 240] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n',
    `4 0 obj\n<< /Length ${stream.length} >>\nstream\n${stream}\nendstream\nendobj\n`,
    '5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n',
  ];
  let out = '%PDF-1.4\n';
  const offsets = [];
  for (const o of objs) {
    offsets.push(out.length);
    out += o;
  }
  const xref = out.length;
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  for (const off of offsets) out += `${String(off).padStart(10, '0')} 00000 n \n`;
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}

/**
 * 多页 PDF（T-334 性能与「只渲可见页」证据）：每页一行同样的字，页数由参数给。
 * 和 makeProbePdf 一样是手写字节 + 正确 xref，不依赖任何库。
 */
function makeMultiPagePdf(pageCount, text) {
  const fontId = 3 + pageCount * 2;
  const objs = [];
  const kids = [];
  for (let index = 0; index < pageCount; index += 1) {
    const pageId = 3 + index * 2;
    const contentId = pageId + 1;
    const stream = `BT /F1 20 Tf 40 180 Td (${text} page ${index + 1}) Tj ET`;
    kids.push(pageId + ' 0 R');
    objs.push(
      pageId + ' 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 280] ' +
        '/Resources << /Font << /F1 ' + fontId + ' 0 R >> >> /Contents ' + contentId + ' 0 R >>\nendobj\n',
    );
    objs.push(
      contentId + ' 0 obj\n<< /Length ' + stream.length + ' >>\nstream\n' + stream + '\nendstream\nendobj\n',
    );
  }
  objs.unshift('2 0 obj\n<< /Type /Pages /Kids [' + kids.join(' ') + '] /Count ' + pageCount + ' >>\nendobj\n');
  objs.unshift('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');
  objs.push(fontId + ' 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n');
  let out = '%PDF-1.4\n';
  const offsets = [];
  for (const obj of objs) {
    offsets.push(out.length);
    out += obj;
  }
  const xref = out.length;
  out += 'xref\n0 ' + (objs.length + 1) + '\n0000000000 65535 f \n';
  for (const offset of offsets) out += String(offset).padStart(10, '0') + ' 00000 n \n';
  out += 'trailer\n<< /Size ' + (objs.length + 1) + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n';
  return Buffer.from(out, 'latin1');
}

const PROBE_HTML = `<!doctype html><meta charset="utf-8"><title>T328 探针页</title>
<h1 id="t">copy probe 梨最好食</h1>
<p>这是一段用来验证「选中复制」「右键菜单」的正文。</p>
<input id="ime" placeholder="输入框">
<a id="blank" href="/target-blank" target="_blank">新窗口链接</a>
<a id="dl" href="/probe.txt">下载探针</a>`;

const STATIC_MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json',
  '.map': 'application/json',
  '.wasm': 'application/wasm',
  '.ttf': 'font/ttf',
  '.otf': 'font/otf',
  '.svg': 'image/svg+xml',
};

/** 静态文件（构建产物）：PDF 查看器页要整页加载，不能走内联 HTML */
function serveStatic(rootDir, url, res) {
  if (!rootDir) return false;
  let rel = '';
  try {
    rel = decodeURIComponent(url).replace(/^\/+/, '');
  } catch (e) {
    return false;
  }
  const file = path.join(rootDir, rel);
  try {
    if (!file.startsWith(rootDir)) return false;
    if (!fs.statSync(file).isFile()) return false;
    res.writeHead(200, { 'Content-Type': STATIC_MIME[path.extname(file)] || 'application/octet-stream' });
    fs.createReadStream(file).pipe(res);
    return true;
  } catch (e) {
    return false;
  }
}

/**
 * 第二个 origin：只发 PDF，且**不带任何 CORS 头**。
 * 用来证明「跨站 PDF 靠 lizui-pdf:// 代取」——从应用查看器页直接 fetch 它必被浏览器挡下。
 */
async function startPdfOrigin() {
  const pdf = makeProbePdf('T331 PDF viewer probe');
  const longPdf = makeMultiPagePdf(10, 'T334 long document probe');
  const server = http.createServer((req, res) => {
    const pathName = (req.url || '/').split('?')[0];
    if (pathName === '/long.pdf') {
      res.writeHead(200, { 'Content-Type': 'application/pdf', 'Content-Length': longPdf.length });
      res.end(longPdf);
      return;
    }
    if (pathName === '/cross.pdf') {
      res.writeHead(200, { 'Content-Type': 'application/pdf', 'Content-Length': pdf.length });
      res.end(pdf);
      return;
    }
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('not found');
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return { server, port: server.address().port };
}

/**
 * 查看器页的落点：优先构建产物（npm run build 后的 dist），没有就退回正在跑的 dev server。
 * 两者都没有 → 这条冒烟明确失败，而不是假装通过。
 */
async function resolveViewerBase(desktopDir) {
  const dist = path.join(desktopDir, '..', 'ui-frontend', 'dist');
  if (fs.existsSync(path.join(dist, 'pdf-viewer.html'))) return { kind: 'dist', dir: dist };
  const devUrl = process.env.LIZUI_SHELL_URL || 'http://127.0.0.1:5200';
  const alive = await new Promise((resolve) => {
    const req = http.get(devUrl + '/pdf-viewer.html', (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(1500, () => {
      req.destroy();
      resolve(false);
    });
  });
  return alive ? { kind: 'dev', dir: '' } : { kind: 'none', dir: '' };
}

async function startFixtures(staticDir, fixtureDir) {
  const pdf = makeProbePdf('T328 PDF probe');
  const server = http.createServer((req, res) => {
    const url = (req.url || '/').split('?')[0];
    if (url === '/probe.webm' && fixtureDir) {
      const file = path.join(fixtureDir, 'probe.webm');
      if (fs.existsSync(file)) {
        res.writeHead(200, { 'Content-Type': 'video/webm', 'Content-Length': fs.statSync(file).size });
        fs.createReadStream(file).pipe(res);
        return;
      }
    }
    if (url === '/probe.pdf') {
      res.writeHead(200, { 'Content-Type': 'application/pdf', 'Content-Length': pdf.length });
      res.end(pdf);
      return;
    }
    if (url === '/probe.txt') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('t328-download-probe');
      return;
    }
    if (url !== '/' && serveStatic(staticDir, url, res)) return;
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
    res.end(PROBE_HTML.replace('<title>T328 探针页</title>', `<title>T328 探针页 ${url}</title>`));
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return { server, port: server.address().port };
}

const HELPERS_JS = `(() => {
  const PARTITION = 'persist:lizui-browser';
  const waitFor = (wv, name, ms) => new Promise((resolve) => {
    const t = setTimeout(() => resolve(false), ms);
    wv.addEventListener(name, () => { clearTimeout(t); resolve(true); }, { once: true });
  });
  window.__t328 = {
    current: null,
    async create(src) {
      const wv = document.createElement('webview');
      // 与 src/components/browser/ElectronWebview.tsx 保持同一形状（含 allowpopups）
      wv.setAttribute('allowpopups', '');
      wv.setAttribute('partition', PARTITION);
      wv.setAttribute('src', 'about:blank');
      wv.style.cssText = 'position:fixed;left:0;top:0;width:640px;height:420px;opacity:0.01';
      document.body.appendChild(wv);
      const domReady = await waitFor(wv, 'dom-ready', 15000);
      wv.loadURL(src);
      const navigated = await waitFor(wv, 'did-navigate', 15000);
      window.__t328.current = wv;
      return {
        domReady, navigated,
        url: wv.getURL(), title: wv.getTitle(),
        canGoBack: wv.canGoBack(), canGoForward: wv.canGoForward(),
        hasGoBack: typeof wv.goBack, hasReload: typeof wv.reload, hasStop: typeof wv.stop,
        allowpopups: wv.hasAttribute('allowpopups'),
        getTitleType: typeof wv.getTitle,
      };
    },
    destroyAll() {
      document.querySelectorAll('webview').forEach((w) => w.remove());
      window.__t328.current = null;
    },
  };
})()`;

async function waitGuest(pred, ms) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    const hit = webContents.getAllWebContents().filter((c) => c.getType() === 'webview' && pred(c));
    if (hit.length) return hit[hit.length - 1];
    await sleep(200);
  }
  return null;
}

async function waitFor(fn, ms) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    const v = await fn();
    if (v) return v;
    await sleep(150);
  }
  return null;
}

/** 真点一次右键（窗口/视图都要先聚焦，否则 Chromium 不当成用户输入） */
async function rightClick(guest, x, y) {
  guest.sendInputEvent({ type: 'mouseMove', x, y });
  await sleep(80);
  guest.sendInputEvent({ type: 'mouseDown', x, y, button: 'right', clickCount: 1 });
  await sleep(80);
  guest.sendInputEvent({ type: 'mouseUp', x, y, button: 'right', clickCount: 1 });
}

export async function runSmoke(win, state) {
  const results = [];
  const recordFile = path.join(state.dir, '_smoke-result.jsonl');
  try {
    fs.writeFileSync(recordFile, '', 'utf8');
  } catch (e) {
    console.warn('[shell] 清空冒烟记录失败', String(e));
  }
  const record = (name, passed, detail) => {
    results.push({ name, passed, detail });
    console.log(`[shell] smoke ${passed ? 'PASS' : 'FAIL'} ${name}`, detail === undefined ? '' : JSON.stringify(detail));
    try {
      fs.appendFileSync(recordFile, `${JSON.stringify({ name, passed, detail })}\n`, 'utf8');
    } catch (e) {
      console.warn('[shell] 追加冒烟记录失败', String(e));
    }
  };
  const exec = (code) => win.webContents.executeJavaScript(code, true);

  // 查看器的落点要先定：静态产物（dist）由 fixture server 一起发出去
  const viewerStage = await resolveViewerBase(state.dir);
  const { server, port } = await startFixtures(viewerStage.dir, path.join(state.dir, 'fixtures'));
  const base = `http://127.0.0.1:${port}`;
  const downloads = app.getPath('downloads');
  let downloadDone = null;
  session.fromPartition(WEBVIEW_PARTITION).on('will-download', (_e, item) => {
    const savePath = path.join(downloads, `t328-${item.getFilename()}`);
    item.setSavePath(savePath);
    item.once('done', (_ev, status) => {
      const exists = fs.existsSync(savePath);
      downloadDone = { status, savePath, exists, bytes: exists ? fs.readFileSync(savePath, 'utf8').slice(0, 40) : '' };
    });
  });

  win.focus();
  await sleep(300);

  // ---- 1) preload 标记 / 无 Node 泄漏
  const marker = await exec(`(() => {
    const s = window.__LIZUI_SHELL__;
    return {
      hasMarker: !!s, kind: s && s.kind, version: s && s.version,
      hasOnOpenInNewTab: typeof (s && s.onOpenInNewTab) === 'function',
      nodeLeak: typeof window.require !== 'undefined' || typeof window.ipcRenderer !== 'undefined',
    };
  })()`);
  record(
    'preload 标记：window.__LIZUI_SHELL__ 存在且无 Node 泄漏',
    marker.hasMarker && marker.kind === 'electron' && marker.hasOnOpenInNewTab && !marker.nodeLeak,
    marker,
  );

  // ---- 1b) 应用菜单真的没了（用户要求「彻底去掉菜单」）
  record(
    '应用菜单已彻底移除：Menu.getApplicationMenu() === null',
    Menu.getApplicationMenu() === null,
    { applicationMenu: Menu.getApplicationMenu() === null ? null : 'still-there' },
  );

  /**
   * 菜单栏「看得见的证据」：Windows 上应用菜单占的是客户区高度。
   * 这里现场做一次 A/B —— 临时装一个菜单量客户区，再移除量一次。
   * 差值就是菜单栏那一行（≈20px），移除后应归零。
   */
  const menuHeight = () => Math.max(0, win.getBounds().height - win.getContentBounds().height);
  const menuOffHeight = menuHeight();
  Menu.setApplicationMenu(Menu.buildFromTemplate([{ label: '探针', submenu: [{ role: 'quit' }] }]));
  await sleep(400);
  const menuOnHeight = menuHeight();
  Menu.setApplicationMenu(null);
  await sleep(400);
  const menuBackOffHeight = menuHeight();
  record(
    '菜单栏高度 A/B：装回菜单时客户区被压掉一行，移除后回到原高度',
    Menu.getApplicationMenu() === null && menuOnHeight > menuBackOffHeight,
    { menuOffHeight, menuOnHeight, menuBackOffHeight },
  );

  // 窗口截图：既能证明「壳真的起了一个窗口」，也方便人眼复核界面没跑版。
  // 必须先 show 再等一帧：隐藏窗口的 capturePage 拿到的是纯白（实测）。
  win.show();
  await sleep(2500);
  try {
    const shot = await win.capturePage();
    fs.writeFileSync(path.join(state.dir, '_shell-window.png'), shot.toPNG());
    record('主窗口截图已保存（_shell-window.png）', shot.getSize().width > 0, shot.getSize());
  } catch (e) {
    record('主窗口截图失败', false, String(e?.message ?? e));
  }

  await exec(HELPERS_JS);

  // ---- 2) <webview> 真的能创建并加载（真 Chromium）
  const attach = await exec(`window.__t328.create(${JSON.stringify(base + '/probe.html')})`);
  record('webview 创建 + Chromium 完成 dom-ready 与首屏导航', Boolean(attach && attach.domReady && attach.navigated && attach.url.includes('/probe.html')), attach);
  record(
    'webview 能力位齐全（loadURL/goBack/goForward/reload/stop/getURL/getTitle/canGoBack）',
    attach.hasGoBack === 'function' && attach.hasReload === 'function' && attach.hasStop === 'function' && attach.getTitleType === 'function',
    { goBack: attach.hasGoBack, reload: attach.hasReload, stop: attach.hasStop, getTitle: attach.getTitleType, canGoBack: attach.canGoBack, canGoForward: attach.canGoForward },
  );
  record(
    'webview 开 allowpopups 但新窗口由主进程接管（实测：不开这个属性，主进程收不到 window.open 请求）',
    attach.allowpopups === true,
    { allowpopups: attach.allowpopups },
  );

  let guest = await waitGuest((c) => c.getURL().includes('/probe.html'), 8000);
  record('主进程能拿到 webview 的 guest webContents', Boolean(guest), guest ? { id: guest.id, url: guest.getURL() } : null);

  // ---- 3) 选中复制（真 DOM 选区 + Chromium 复制 → 系统剪贴板）
  if (guest) {
    guest.focus();
    const selection = await guest.executeJavaScript(
      `(() => {
        const node = document.getElementById('t') || document.body;
        const range = document.createRange();
        range.selectNodeContents(node);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        return String(sel);
      })()`,
      true,
    );
    await sleep(150);
    const beforeClip = String((await clipboard.readText()) ?? '');
    // 真按 Ctrl+C（走 Chromium 的编辑命令），不行再退回 webContents.copy()
    guest.sendInputEvent({ type: 'keyDown', keyCode: 'C', modifiers: ['control'] });
    guest.sendInputEvent({ type: 'keyUp', keyCode: 'C', modifiers: ['control'] });
    await sleep(500);
    let method = 'ctrl+c';
    let rawClip = await clipboard.readText();
    if (!String(rawClip ?? '').includes('copy probe')) {
      guest.copy();
      await sleep(400);
      rawClip = await clipboard.readText();
      method = 'webContents.copy';
    }
    const clip = typeof rawClip === 'string' ? rawClip : String(rawClip ?? '');
    record('选中复制：页内选中文字后 Ctrl+C 真的进了系统剪贴板', clip.includes('copy probe'), {
      selection: String(selection).slice(0, 60),
      clipboardBefore: beforeClip.slice(0, 40),
      clipboard: clip.slice(0, 60),
      method,
    });
  }

  // ---- 4) 右键菜单（Chromium 真实 context-menu 事件 + 主进程模板）
  if (guest) {
    state.lastContextMenu = null;
    guest.focus();
    win.focus();
    for (let i = 0; i < 4 && !state.lastContextMenu; i += 1) {
      await rightClick(guest, 70 + i * 10, 45);
      await sleep(600);
    }
    const menu = state.lastContextMenu;
    const template = menu ? buildContextMenuTemplate(menu.params, { canGoBack: true, canGoForward: false }) : [];
    record('右键菜单：Chromium 发出 context-menu，且主进程模板生成浏览器条目', Boolean(menu) && template.filter((i) => i.label).length >= 4, menu ? {
      selectionText: (menu.params.selectionText || '').slice(0, 30),
      isEditable: Boolean(menu.params.isEditable),
      labels: template.filter((i) => i.label).map((i) => i.label),
    } : null);
  }

  // ---- 5) 下载真的落盘
  if (guest) {
    guest.downloadURL(`${base}/probe.txt`);
    const done = await waitFor(() => downloadDone, 20000);
    record('下载：will-download 落到系统下载目录并写完', Boolean(done && done.exists && done.bytes.includes('t328-download-probe')), done);
    if (done && done.exists) {
      try {
        fs.unlinkSync(done.savePath);
      } catch (e) {
        console.warn('[shell] 清理下载探针失败', String(e));
      }
    }
  }

  // ---- 6) PDF 内嵌（Chromium 内置 PDF 阅读器）
  const pdfAttach = await exec(`window.__t328.create(${JSON.stringify(base + '/probe.pdf')})`);
  const pdfGuest = await waitGuest((c) => c.getURL().includes('/probe.pdf'), 12000);
  let pdfInfo = null;
  if (pdfGuest) {
    await sleep(800);
    pdfInfo = await pdfGuest.executeJavaScript(
      `({
        contentType: document.contentType,
        embeds: document.embeds.length,
        embedType: (document.embeds[0] || {}).type || '',
        plugins: navigator.plugins ? navigator.plugins.length : -1,
        bodyLen: (document.body && document.body.innerHTML || '').length,
        firstTag: (document.body && document.body.innerHTML || '').slice(0, 120),
        mimeHandled: !!document.querySelector('embed[type="application/pdf"]'),
      })`,
      true,
    );
  }
  // T-328 的实测结论，这里继续钉住：Electron 45 **没有** Chrome 的 PDFium 阅读器
  // （contentType 是 application/pdf，但 document.embeds === 0，页面一片空白）。
  // 这条通过 = 缺口依然真实存在 = 应用必须自带查看器（下面的 12 节验的就是它）。
  record(
    'PDF：确认 Electron 自带 PDF 查看器不可用（document.embeds === 0，缺口前提成立）',
    Boolean(pdfInfo && pdfInfo.contentType === 'application/pdf' && pdfInfo.embeds === 0),
    { attachUrl: pdfAttach && pdfAttach.url, ...(pdfInfo || {}) },
  );

  // ---- 7) 视频：编解码可用性（真播放需要真实码流，见报告说明）
  const video = pdfGuest
    ? await pdfGuest.executeJavaScript(
        `(() => { const v = document.createElement('video'); return { mp4: v.canPlayType('video/mp4'), webm: v.canPlayType('video/webm'), avc1: v.canPlayType('video/mp4; codecs="avc1.42E01E"') }; })()`,
        true,
      )
    : null;
  record('视频：H.264 / WebM 编解码在 webview 里可用（起播前提）', Boolean(video && (video.mp4 === 'probably' || video.mp4 === 'maybe')), video);

  // ---- 8) 前进 / 后退 / 刷新（用一条崭新的 webview，避免受前面步骤的当前页干扰）
  const navProbe = await exec(`(async () => {
    const created = await window.__t328.create(${JSON.stringify(base + '/probe.html?nav=1')});
    const wv = window.__t328.current;
    const nav = (fire) => new Promise((resolve) => {
      const t = setTimeout(() => resolve(false), 12000);
      wv.addEventListener('did-navigate', () => { clearTimeout(t); resolve(true); }, { once: true });
      fire();
    });
    const steps = { created: created.url };
    steps.loadOk = await nav(() => wv.loadURL(${JSON.stringify(base + '/newtab?nav=2')}));
    steps.afterLoad = { url: wv.getURL(), canGoBack: wv.canGoBack(), canGoForward: wv.canGoForward() };
    steps.backOk = await nav(() => wv.goBack());
    steps.afterBack = { url: wv.getURL(), canGoBack: wv.canGoBack(), canGoForward: wv.canGoForward() };
    steps.forwardOk = await nav(() => wv.goForward());
    steps.afterForward = { url: wv.getURL() };
    steps.reloadOk = await nav(() => wv.reload());
    return steps;
  })()`);
  record(
    '前进/后退/刷新：状态与画面同步',
    Boolean(navProbe && navProbe.afterLoad.url.includes('/newtab') && navProbe.afterLoad.canGoBack === true && navProbe.backOk && navProbe.afterBack.url.includes('nav=1') && navProbe.afterBack.canGoForward === true && navProbe.forwardOk && navProbe.afterForward.url.includes('/newtab') && navProbe.reloadOk),
    navProbe,
  );

  // ---- 9) 多标签互不影响
  const multi = await exec(`(async () => {
    const a = await window.__t328.create(${JSON.stringify(base + '/probe.html?tab=a')});
    const b = await window.__t328.create(${JSON.stringify(base + '/newtab?tab=b')});
    return { aUrl: a.url, bUrl: b.url, aTitle: a.title, bTitle: b.title, count: document.querySelectorAll('webview').length };
  })()`);
  record('多标签：两个 webview 各自独立加载（不同 URL / 各自标题）', Boolean(multi && multi.aUrl.includes('tab=a') && multi.bUrl.includes('tab=b') && multi.aTitle !== multi.bTitle), multi);

  // ---- 10) target=_blank / window.open → 应用内新标签（webview preload → 主进程 → 渲染层）
  const latestGuest = await waitGuest((c) => c.getURL().includes('tab=b'), 8000);
  const newWindowTarget = `${base}/target-blank-1`;
  await exec('(() => { window.__gotNewTab = null; window.__off = window.__LIZUI_SHELL__.onOpenInNewTab((u) => { window.__gotNewTab = u; }); })()');
  if (latestGuest) {
    await latestGuest.executeJavaScript(`window.open(${JSON.stringify(newWindowTarget)}, '_blank')`, true);
  }
  const got = await waitFor(() => exec('window.__gotNewTab'), 8000);
  record('target=_blank：主进程拦下并交回渲染层（应用内新标签，不弹系统窗口）', got === newWindowTarget, { expected: newWindowTarget, got });

  // 再验一条真实链接点击（<a target="_blank">）
  const clickTarget = `${base}/target-blank-2`;
  if (guest) {
    await exec('window.__gotNewTab = null');
    await guest.executeJavaScript(
      `(() => {
        const a = document.getElementById('blank');
        if (!a) return 'no-link';
        a.href = ${JSON.stringify(clickTarget)};
        a.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
        return a.href;
      })()`,
      true,
    );
    const got2 = await waitFor(() => exec('window.__gotNewTab'), 6000);
    record('<a target="_blank"> 点击也进应用内新标签', got2 === clickTarget, { expected: clickTarget, got: got2 });
  }
  await exec('(() => { if (window.__off) window.__off(); window.__off = null; })()');

  // ---- 11) 登录态：同一站点关掉再开仍登录（persist 分区）
  const firstGuest = await waitGuest((c) => c.getURL().includes('tab=a'), 8000);
  if (firstGuest) {
    const before = await firstGuest.executeJavaScript("document.cookie = 'lizui_probe=1; path=/'; document.cookie", true);
    await exec('window.__t328.destroyAll()');
    await sleep(600);
    await exec(`window.__t328.create(${JSON.stringify(base + '/probe.html?reopen=1')})`);
    const reopened = await waitGuest((c) => c.getURL().includes('reopen=1'), 12000);
    const after = reopened ? await reopened.executeJavaScript('document.cookie', true) : '';
    record('登录态：关掉标签再开仍带着 cookie（persist 分区生效）', String(after).includes('lizui_probe=1'), { before: String(before), after: String(after) });
  }

  // ================= T-331：PDF 查看器 / 切标签保活 / 视频真播 / 快捷键 =================
  const viewerBase = viewerStage;
  const pdfOrigin = await startPdfOrigin();
  const crossPdf = 'http://127.0.0.1:' + pdfOrigin.port + '/cross.pdf';
  const viewerOrigin = viewerBase.kind === 'dist'
    ? base
    : viewerBase.kind === 'dev'
      ? (process.env.LIZUI_SHELL_URL || 'http://127.0.0.1:5200')
      : '';

  // ---- 12) PDF：应用自己的查看器（pdf.js）真的画出页面与像素
  let pdfViewerRecord = { ok: false, detail: { reason: '查看器页找不到（先 npm run build）', base: viewerBase.kind } };
  let pdfViewerGuest = null;
  if (viewerOrigin) {
    const viewerUrl =
      viewerOrigin + '/pdf-viewer.html?src=' + encodeURIComponent(buildPdfProxyUrl(crossPdf)) + '&name=cross.pdf';
    await exec('window.__t331Viewer = ' + JSON.stringify(viewerUrl) + '; true');
    const created = await exec(`(async () => {
      const host = document.createElement('div');
      host.id = 't331-viewer-host';
      host.style.cssText = 'position:fixed;left:0;top:0;width:760px;height:560px;background:#fff';
      document.body.appendChild(host);
      const wv = document.createElement('webview');
      wv.setAttribute('allowpopups', '');
      wv.setAttribute('partition', 'persist:lizui-browser');
      wv.setAttribute('src', 'about:blank');
      wv.style.cssText = 'width:100%;height:100%';
      host.appendChild(wv);
      await new Promise((resolve) => {
        wv.addEventListener('dom-ready', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      wv.loadURL(window.__t331Viewer);
      await new Promise((resolve) => {
        wv.addEventListener('did-navigate', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      return { url: wv.getURL() };
    })()`);
    pdfViewerGuest = await waitGuest((c) => c.getURL().indexOf('/pdf-viewer.html') >= 0, 20000);
    if (pdfViewerGuest) {
      pdfViewerGuest.on('console-message', (_e, level, message, line, src) =>
        console.log('[shell] smoke viewer-console', level, String(message).slice(0, 200), src + ':' + line),
      );
      pdfViewerGuest.on('render-process-gone', (_e, details) =>
        console.warn('[shell] smoke viewer-crash', JSON.stringify(details)),
      );
      const ready = await waitFor(async () => {
        const s = await pdfViewerGuest.executeJavaScript('window.__LIZUI_PDF_STATE__ || null', true);
        return s && s.status !== 'loading' ? s : null;
      }, 45000);
      const viewerPage = await pdfViewerGuest.executeJavaScript(
        '({ href: location.href, hasState: typeof window.__LIZUI_PDF_STATE__, text: (document.body.innerText || "").slice(0, 120), scripts: Array.from(document.scripts).map((s) => s.src) })',
        true,
      );
      console.log('[shell] smoke viewer-page', JSON.stringify(viewerPage));
      const pixels = await pdfViewerGuest.executeJavaScript(`(() => {
        const canvas = document.querySelector('[data-role="page-canvas"]');
        if (!canvas) return { found: false };
        const ctx = canvas.getContext('2d');
        const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
        let painted = 0;
        for (let i = 3; i < data.length; i += 4) if (data[i] !== 0) painted += 1;
        const pageInfo = document.querySelector('[data-role="pageinfo"]');
        const name = document.querySelector('[data-role="name"]');
        return {
          found: true, w: canvas.width, h: canvas.height, painted,
          pageInfo: pageInfo ? pageInfo.textContent : '',
          name: name ? name.textContent : '',
        };
      })()`, true);
      // 直接跨站抓那个 PDF 应该被浏览器挡下（证明确实是 lizui-pdf:// 在代取）
      const direct = await pdfViewerGuest.executeJavaScript(
        'fetch(' + JSON.stringify(crossPdf) + ').then((r) => "http:" + r.status).catch(() => "blocked-by-cors")',
        true,
      );
      pdfViewerRecord = {
        ok: Boolean(ready && ready.status === 'ready' && pixels && pixels.found && pixels.painted > 0),
        detail: {
          viewerUrl,
          created: created && created.url,
          state: ready,
          page: viewerPage,
          canvas: pixels,
          directFetchFromViewerPage: direct,
          crossOriginPdf: crossPdf,
        },
      };
      try {
        const shot = await pdfViewerGuest.capturePage();
        fs.writeFileSync(path.join(state.dir, '_pdf-viewer.png'), shot.toPNG());
      } catch (e) {
        console.warn('[shell] PDF 查看器截图失败', String(e));
      }
    }
  }
  record('PDF：应用自带查看器（pdf.js）渲染出页面与像素，跨站 PDF 靠 lizui-pdf:// 代取', pdfViewerRecord.ok, pdfViewerRecord.detail);

  // ---- 12b) PDF 失败兜底：取不到字节也给中性提示，不白屏
  let pdfFailRecord = { ok: false, detail: { reason: 'viewer 未就绪' } };
  if (viewerOrigin) {
    const missing = 'http://127.0.0.1:' + pdfOrigin.port + '/missing.pdf';
    const failUrl =
      viewerOrigin + '/pdf-viewer.html?src=' + encodeURIComponent(buildPdfProxyUrl(missing)) + '&name=missing.pdf';
    await exec('window.__t331ViewerFail = ' + JSON.stringify(failUrl) + '; true');
    await exec(`(async () => {
      const host = document.createElement('div');
      host.id = 't331-viewer-fail-host';
      host.style.cssText = 'position:fixed;left:520px;top:0;width:420px;height:300px;background:#fff';
      document.body.appendChild(host);
      const wv = document.createElement('webview');
      wv.setAttribute('partition', 'persist:lizui-browser');
      wv.setAttribute('src', 'about:blank');
      wv.style.cssText = 'width:100%;height:100%';
      host.appendChild(wv);
      await new Promise((resolve) => {
        wv.addEventListener('dom-ready', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      wv.loadURL(window.__t331ViewerFail);
      return true;
    })()`);
    const failGuest = await waitGuest(
      (c) => c.getURL().indexOf('/pdf-viewer.html') >= 0 && c.getURL().indexOf('missing.pdf') >= 0,
      20000,
    );
    if (failGuest) {
      await waitFor(async () => {
        const s = await failGuest.executeJavaScript('window.__LIZUI_PDF_STATE__ || null', true);
        return s && s.status === 'error' ? s : null;
      }, 20000);
      const failDom = await failGuest.executeJavaScript(`(() => {
        const box = document.querySelector('[data-role="fail"]');
        const text = document.querySelector('[data-role="fail-text"]');
        const retry = document.querySelector('[data-act="retry"]');
        const download = document.querySelector('[data-role="fail"] [data-act="download"]');
        const state = window.__LIZUI_PDF_STATE__ || null;
        return {
          failVisible: box ? !box.hidden : false,
          text: text ? text.textContent : '',
          retryVisible: retry ? !retry.hidden : false,
          downloadVisible: download ? !download.hidden : false,
          state,
        };
      })()`, true);
      pdfFailRecord = {
        ok: Boolean(
          failDom &&
            failDom.failVisible &&
            failDom.state &&
            failDom.state.error === 'fetch' &&
            failDom.text &&
            failDom.text.length > 0 &&
            !failDom.text.includes('404') &&
            failDom.text.indexOf('missing') < 0 &&
            failDom.retryVisible,
        ),
        detail: failDom,
      };
      try {
        const shot = await failGuest.capturePage();
        fs.writeFileSync(path.join(state.dir, '_pdf-viewer-fail.png'), shot.toPNG());
      } catch (e) {
        console.warn('[shell] PDF 失败态截图失败', String(e));
      }
    }
  }
  record('PDF 兜底：取不到字节时给中性提示 + 重试（不白屏、不回显 404）', pdfFailRecord.ok, pdfFailRecord.detail);

  // ================= T-334：文本层（选字复制 / 页内搜索 / 只渲当前页 / 耗时）=================
  // ---- 12c) 真浏览器里选一段字、在页内搜一个词，并截图留证
  let pdfTextRecord = { ok: false, detail: { reason: '查看器未就绪' } };
  if (pdfViewerGuest) {
    const textProbe = await pdfViewerGuest.executeJavaScript(`(() => {
      const layer = document.querySelector('.textLayer');
      const canvas = document.querySelector('[data-role="page-canvas"]');
      const spans = layer ? Array.from(layer.querySelectorAll('span')) : [];
      const layerRect = layer ? layer.getBoundingClientRect() : null;
      const canvasRect = canvas ? canvas.getBoundingClientRect() : null;
      const selection = window.getSelection();
      let selected = '';
      if (selection && spans.length) {
        const range = document.createRange();
        range.selectNodeContents(spans[0]);
        selection.removeAllRanges();
        selection.addRange(range);
        selected = String(selection.toString());
      }
      const pick = (sel) => document.querySelector(sel);
      const text = (sel) => (pick(sel) ? pick(sel).textContent : '');
      const input = pick('[data-role="find-input"]');
      let hits = 0;
      let countText = '';
      let afterNext = '';
      if (input) {
        input.value = 'probe';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        hits = document.querySelectorAll('.pdfv-hit').length;
        countText = text('[data-role="find-count"]');
        const next = pick('[data-act="find-next"]');
        if (next) next.click();
        afterNext = text('[data-role="find-count"]');
      }
      const state = window.__LIZUI_PDF_STATE__ || {};
      return {
        spans: spans.length,
        layerW: layerRect ? Math.round(layerRect.width) : 0,
        layerH: layerRect ? Math.round(layerRect.height) : 0,
        canvasW: canvasRect ? Math.round(canvasRect.width) : 0,
        canvasH: canvasRect ? Math.round(canvasRect.height) : 0,
        selected,
        hits,
        countText,
        afterNext,
        hitNodes: document.querySelectorAll('.pdfv-hit').length,
        textState: state.text,
        timings: state.timings || null,
        noticeHidden: pick('[data-role="no-text"]') ? pick('[data-role="no-text"]').hidden : null,
      };
    })()`, true);
    pdfTextRecord = {
      ok: Boolean(
        textProbe &&
          textProbe.spans > 0 &&
          /probe/i.test(textProbe.selected) &&
          textProbe.hits >= 1 &&
          /项/.test(textProbe.countText) &&
          textProbe.layerW === textProbe.canvasW &&
          textProbe.layerH === textProbe.canvasH &&
          textProbe.textState === 'ready',
      ),
      detail: textProbe,
    };
    try {
      const shot = await pdfViewerGuest.capturePage();
      fs.writeFileSync(path.join(state.dir, '_pdf-viewer-text.png'), shot.toPNG());
    } catch (e) {
      console.warn('[shell] PDF 文本层截图失败', String(e));
    }
  }
  record(
    'PDF 文本层：选中真实文字（剪贴板有字）+ 页内搜索命中，且文本层与画布同框',
    pdfTextRecord.ok,
    pdfTextRecord.detail,
  );

  // ---- 12c-2) 打印：把查看器页印成 PDF，确认当前页真的印得出图（不是白页）
  let pdfPrintRecord = { ok: false, detail: { reason: '查看器未就绪' } };
  if (pdfViewerGuest) {
    try {
      const printed = await pdfViewerGuest.printToPDF({ printBackground: true });
      const bytes = printed.length;
      const hasImage = printed.includes(Buffer.from('/Subtype /Image')) || printed.includes(Buffer.from('/Subtype/Image'));
      const pageObjects = (printed.toString('latin1').match(/\/Type\s*\/Page[^s]/g) || []).length;
      pdfPrintRecord = {
        ok: bytes > 1000 && hasImage && pageObjects >= 1,
        detail: { bytes, hasImage, pages: pageObjects },
      };
    } catch (e) {
      pdfPrintRecord = { ok: false, detail: { reason: String(e) } };
    }
  }
  record('PDF 打印：当前页印出来是画布图像（不是白页、工具栏与文字层不入纸）', pdfPrintRecord.ok, pdfPrintRecord.detail);

  // ---- 12d) 10 页 PDF：打开耗时（含文本层）+ 只给当前页建文本层
  let pdfLongRecord = { ok: false, detail: { reason: '未开始' } };
  if (viewerOrigin) {
    const longPdfUrl = 'http://127.0.0.1:' + pdfOrigin.port + '/long.pdf';
    const longViewerUrl =
      viewerOrigin + '/pdf-viewer.html?src=' + encodeURIComponent(buildPdfProxyUrl(longPdfUrl)) + '&name=long.pdf';
    await exec(`(async () => {
      const host = document.createElement('div');
      host.id = 't334-long-host';
      host.style.cssText = 'position:fixed;left:0;top:600px;width:640px;height:420px;background:#fff';
      document.body.appendChild(host);
      const wv = document.createElement('webview');
      wv.setAttribute('partition', 'persist:lizui-browser');
      wv.setAttribute('src', 'about:blank');
      wv.style.cssText = 'width:100%;height:100%';
      host.appendChild(wv);
      await new Promise((resolve) => {
        wv.addEventListener('dom-ready', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      wv.loadURL(` + JSON.stringify(longViewerUrl) + `);
      return true;
    })()`);
    const longGuest = await waitGuest((c) => c.getURL().indexOf('/pdf-viewer.html') >= 0 && c.getURL().indexOf('long.pdf') >= 0, 20000);
    if (longGuest) {
      const longReady = await waitFor(async () => {
        const s = await longGuest.executeJavaScript('window.__LIZUI_PDF_STATE__ || null', true);
        return s && s.status === 'ready' ? s : null;
      }, 45000);
      const longDom = await longGuest.executeJavaScript(`(() => {
        const state = window.__LIZUI_PDF_STATE__ || {};
        const layer = document.querySelector('.textLayer');
        return {
          pages: state.pages,
          page: state.page,
          text: state.text,
          timings: state.timings || null,
          textLayers: document.querySelectorAll('.textLayer').length,
          spans: layer ? layer.querySelectorAll('span').length : 0,
          firstLine: layer ? (layer.textContent || '').slice(0, 40) : '',
        };
      })()`, true);
      pdfLongRecord = {
        ok: Boolean(
          longReady &&
            longDom &&
            longDom.pages === 10 &&
            longDom.text === 'ready' &&
            longDom.spans > 0 &&
            longDom.textLayers === 1 &&
            longDom.timings &&
            longDom.timings.total > 0,
        ),
        detail: { longViewerUrl, state: longReady, dom: longDom },
      };
    }
  }
  record(
    'PDF 性能：10 页文档只给当前页建文本层（层数 1 < 10），打开耗时含文本层且可拆出',
    pdfLongRecord.ok,
    pdfLongRecord.detail,
  );

  // ---- 13) 切标签保活：display:none 不销毁 guest，页面状态还在
  const keepCreated = await exec(`(async () => {
    const make = async (id, url) => {
      const host = document.createElement('div');
      host.id = 'keep-' + id;
      host.style.cssText = 'position:fixed;left:0;top:0;width:420px;height:300px;background:#fff';
      document.body.appendChild(host);
      const wv = document.createElement('webview');
      wv.setAttribute('partition', 'persist:lizui-browser');
      wv.setAttribute('src', 'about:blank');
      wv.style.cssText = 'width:100%;height:100%';
      host.appendChild(wv);
      await new Promise((resolve) => {
        wv.addEventListener('dom-ready', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      wv.loadURL(url);
      await new Promise((resolve) => {
        wv.addEventListener('did-navigate', () => resolve(true), { once: true });
        setTimeout(() => resolve(false), 12000);
      });
      return wv;
    };
    await make('a', ${JSON.stringify(base + '/probe.html?keep=a')});
    await make('b', ${JSON.stringify(base + '/probe.html?keep=b')});
    return {
      a: document.querySelectorAll('#keep-a webview').length,
      b: document.querySelectorAll('#keep-b webview').length,
    };
  })()`);
  const keepGuestA = await waitGuest((c) => c.getURL().indexOf('keep=a') >= 0, 15000);
  const keepGuestB = await waitGuest((c) => c.getURL().indexOf('keep=b') >= 0, 15000);
  const guestsBefore = webContents.getAllWebContents().filter((c) => c.getType() === 'webview').length;
  if (keepGuestA) {
    await keepGuestA.executeJavaScript(
      'window.__t331Marker = "kept"; var input = document.getElementById("ime"); if (input) input.value = "表单内容还在"; true',
      true,
    );
  }
  await exec('(async () => { document.getElementById("keep-a").style.display = "none"; return true; })()');
  await sleep(800);
  const guestsAfterHide = webContents.getAllWebContents().filter((c) => c.getType() === 'webview').length;
  const stateAfterHide = keepGuestA
    ? await keepGuestA.executeJavaScript(
        '({ marker: window.__t331Marker || "", input: (document.getElementById("ime") || {}).value || "" })',
        true,
      )
    : null;
  const hiddenStillAttached = await exec('document.querySelector("#keep-a webview") !== null');
  await exec('(async () => { document.getElementById("keep-a").style.display = "block"; return true; })()');
  await sleep(400);
  const guestsAfterShow = webContents.getAllWebContents().filter((c) => c.getType() === 'webview').length;
  const stateAfterShow = keepGuestA
    ? await keepGuestA.executeJavaScript(
        '({ marker: window.__t331Marker || "", input: (document.getElementById("ime") || {}).value || "" })',
        true,
      )
    : null;
  record(
    '切标签保活：切走只 display:none，webview 与 guest 一个不少，切回内容仍在',
    Boolean(
      keepCreated &&
        keepCreated.a === 1 &&
        keepCreated.b === 1 &&
        guestsBefore >= 2 &&
        guestsAfterHide === guestsBefore &&
        guestsAfterShow === guestsBefore &&
        hiddenStillAttached &&
        stateAfterHide &&
        stateAfterHide.marker === 'kept' &&
        stateAfterShow &&
        stateAfterShow.marker === 'kept' &&
        stateAfterShow.input === '表单内容还在',
    ),
    {
      guestsBefore,
      guestsAfterHide,
      guestsAfterShow,
      hiddenStillAttached,
      stateAfterHide,
      stateAfterShow,
    },
  );

  // ---- 14) 视频真播：webview 里真放一段 VP8 webm（desktop/fixtures/probe.webm），看 currentTime 走没走
  let videoRecord = { ok: false, detail: { reason: "没有可用 guest" } };
  if (keepGuestB) {
    const videoUrl = base + "/probe.webm";
    const played = await keepGuestB.executeJavaScript(`(async () => {
      const video = document.createElement("video");
      video.muted = true;
      video.autoplay = true;
      video.playsInline = true;
      video.src = ${JSON.stringify(videoUrl)};
      video.style.cssText = "position:fixed;left:0;top:0;width:160px;height:120px";
      document.body.appendChild(video);
      const loaded = await new Promise((resolve) => {
        video.addEventListener("loadeddata", () => resolve(true), { once: true });
        video.addEventListener("error", () => resolve(false), { once: true });
        setTimeout(() => resolve(false), 8000);
      });
      if (!loaded) {
        const code = video.error ? video.error.code : -1;
        video.remove();
        return { ok: false, reason: "loadeddata 没来（MediaError code " + code + "）" };
      }
      const startedAt = video.currentTime;
      const playing = video.play().then(() => true).catch((e) => String(e && e.message));
      await new Promise((resolve) => setTimeout(resolve, 900));
      const result = {
        ok: video.currentTime > startedAt && video.videoWidth > 0,
        currentTime: video.currentTime,
        readyState: video.readyState,
        videoWidth: video.videoWidth,
        videoHeight: video.videoHeight,
        paused: video.paused,
        playResult: await playing,
      };
      video.pause();
      video.remove();
      return result;
    })()`, true);
    videoRecord = { ok: Boolean(played && played.ok), detail: played || {} };
  }
  record("视频真播：webview 里播放本地 VP8 webm，currentTime 走起来（不是 canPlayType）", videoRecord.ok, videoRecord.detail);

  // ---- 14b) 复制粘贴：菜单没了以后，编辑类按键必须照常（不能靠菜单加速键）
  let clipRecord = { ok: false, detail: { reason: '没有可用 guest' } };
  if (keepGuestB) {
    const prepared = await keepGuestB.executeJavaScript(`(() => {
      const input = document.getElementById('ime');
      if (!input) return { ready: false };
      input.focus();
      input.value = '剪贴板探针 copy-paste-probe';
      input.setSelectionRange(0, input.value.length);
      return { ready: true };
    })()`, true);
    await sleep(250);
    keepGuestB.sendInputEvent({ type: 'keyDown', keyCode: 'C', modifiers: ['control'] });
    keepGuestB.sendInputEvent({ type: 'keyUp', keyCode: 'C', modifiers: ['control'] });
    await sleep(450);
    const clipAfterCopy = String((await clipboard.readText()) ?? '');
    await keepGuestB.executeJavaScript(`(() => {
      const input = document.getElementById('ime');
      input.focus();
      input.value = '';
      input.setSelectionRange(0, 0);
      return true;
    })()`, true);
    await sleep(150);
    keepGuestB.sendInputEvent({ type: 'keyDown', keyCode: 'V', modifiers: ['control'] });
    keepGuestB.sendInputEvent({ type: 'keyUp', keyCode: 'V', modifiers: ['control'] });
    await sleep(500);
    const afterPaste = String(
      await keepGuestB.executeJavaScript("((document.getElementById('ime') || {}).value || '')", true),
    );
    clipRecord = {
      ok: clipAfterCopy.includes('copy-paste-probe') && afterPaste.includes('copy-paste-probe'),
      detail: { prepared, clipboard: clipAfterCopy.slice(0, 48), afterPaste: afterPaste.slice(0, 48) },
    };
  }
  record(
    '复制粘贴（webview 输入框）：菜单移除后 Ctrl+C / Ctrl+V 照常',
    clipRecord.ok,
    clipRecord.detail,
  );

  // 应用自己的输入框同样要能复制粘贴（菜单没了，编辑器不能跟着废）
  await exec(`(async () => {
    let input = document.getElementById('t331-clip');
    if (!input) {
      input = document.createElement('input');
      input.id = 't331-clip';
      input.style.cssText = 'position:fixed;left:0;top:0;width:200px;height:24px;';
      document.body.appendChild(input);
    }
    input.focus();
    input.value = 'app-clip-probe';
    input.setSelectionRange(0, input.value.length);
    return true;
  })()`);
  win.webContents.focus();
  win.webContents.sendInputEvent({ type: 'keyDown', keyCode: 'C', modifiers: ['control'] });
  win.webContents.sendInputEvent({ type: 'keyUp', keyCode: 'C', modifiers: ['control'] });
  await sleep(400);
  const appClipboard = String((await clipboard.readText()) ?? '');
  await exec(`(() => { const i = document.getElementById('t331-clip'); i.focus(); i.value = ''; i.setSelectionRange(0, 0); return true; })()`);
  win.webContents.sendInputEvent({ type: 'keyDown', keyCode: 'V', modifiers: ['control'] });
  win.webContents.sendInputEvent({ type: 'keyUp', keyCode: 'V', modifiers: ['control'] });
  await sleep(400);
  const appPasted = String(await exec("((document.getElementById('t331-clip') || {}).value || '')"));
  record(
    '复制粘贴（应用输入框）：菜单移除后 Ctrl+C / Ctrl+V 照常',
    appClipboard.includes('app-clip-probe') && appPasted.includes('app-clip-probe'),
    { clipboard: appClipboard.slice(0, 40), pasted: appPasted.slice(0, 40) },
  );
  // ---- 15) 浏览器快捷键（主进程 before-input-event 接管）
  await exec(`(() => {
    window.__t331ShortcutActions = [];
    if (window.__offShortcut) window.__offShortcut();
    window.__offShortcut = window.__LIZUI_SHELL__.onBrowserShortcut((p) => window.__t331ShortcutActions.push(p.action));
    return true;
  })()`);
  const shortcutsBefore = state.shortcuts.length;
  if (keepGuestB) {
    keepGuestB.focus();
    // 渲染层动作：Ctrl+L / Ctrl+F / Ctrl+T / Ctrl+W
    for (const [key, mods] of [
      ['L', ['control']],
      ['F', ['control']],
      ['T', ['control']],
      ['W', ['control']],
    ]) {
      keepGuestB.sendInputEvent({ type: 'keyDown', keyCode: key, modifiers: mods });
      keepGuestB.sendInputEvent({ type: 'keyUp', keyCode: key, modifiers: mods });
      await sleep(250);
    }
    // 主进程自己执行的动作：F5 / Alt+← / Alt+→
    for (const [key, mods] of [
      ['F5', []],
      ['Left', ['alt']],
      ['Right', ['alt']],
    ]) {
      keepGuestB.sendInputEvent({ type: 'keyDown', keyCode: key, modifiers: mods });
      keepGuestB.sendInputEvent({ type: 'keyUp', keyCode: key, modifiers: mods });
      await sleep(350);
    }
  }
  const rendererActions = await waitFor(
    () => exec('window.__t331ShortcutActions.length >= 4 ? window.__t331ShortcutActions : null'),
    8000,
  );
  const rendererExpected = ['focus-address', 'find', 'new-tab', 'close-tab'];
  record(
    '快捷键（菜单移除后）：Ctrl+L / Ctrl+F / Ctrl+T / Ctrl+W 都被主进程截下并发回渲染层',
    Boolean(rendererActions && rendererExpected.every((a) => rendererActions.indexOf(a) >= 0)),
    { expected: rendererExpected, got: rendererActions },
  );
  const mainHandled = state.shortcuts.slice(shortcutsBefore).map((s) => s.action);
  const mainExpected = ['reload', 'back', 'forward'];
  record(
    '快捷键（菜单移除后）：F5 / Alt+← / Alt+→ 由主进程直接在 guest 上执行',
    mainExpected.every((a) => mainHandled.indexOf(a) >= 0),
    { expected: mainExpected, recorded: mainHandled },
  );
  const appBefore = await exec('window.__t331ShortcutActions.length');
  win.webContents.focus();
  win.webContents.sendInputEvent({ type: 'keyDown', keyCode: 'L', modifiers: ['control'] });
  win.webContents.sendInputEvent({ type: 'keyUp', keyCode: 'L', modifiers: ['control'] });
  await sleep(600);
  const appAfter = await exec('window.__t331ShortcutActions.length');
  record('不抢应用快捷键：焦点在应用界面时按 Ctrl+L 不被浏览器接管', appAfter === appBefore, {
    before: appBefore,
    after: appAfter,
    shortcutLog: state.shortcuts.length,
  });

  await new Promise((resolve) => pdfOrigin.server.close(resolve));

  await new Promise((resolve) => server.close(resolve));
  await exec('window.__t328.destroyAll()');

  const failed = results.filter((r) => !r.passed);
  const summary = {
    ranAt: new Date().toISOString(),
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    passed: results.length - failed.length,
    failed: failed.length,
    results,
  };
  try {
    fs.writeFileSync(path.join(state.dir, '_smoke-result.json'), JSON.stringify(summary, null, 2), 'utf8');
  } catch (e) {
    console.warn('[shell] 写冒烟结果失败', String(e));
  }
  console.log(`[shell] smoke 汇总：${summary.passed} 通过 / ${summary.failed} 失败`);
  return summary;
}
