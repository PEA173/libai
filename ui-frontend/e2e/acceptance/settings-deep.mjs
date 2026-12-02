// 设置十个分区：控件清单 + 逐按钮点击反应 + 开关切换 + 左栏可达性
import { openApp, goto, shot, writeResult, visibleText, summarize, resetLogs, textIfPresent } from './probe-lib.mjs';

const TABS = [
  ['general', '通用'],
  ['assistant_mode', '助手模式'],
  ['mobile', '远程访问'],
  ['agent_security', '智能体安全与权限'],
  ['mcp', '外部服务连接'],
  ['plugins', '插件'],
  ['fonts', '字体'],
  ['shortcuts', '快捷键'],
  ['health', '健康诊断'],
  ['obsidian', 'Obsidian'],
];

// 不点击：会弹系统文件选择器 / 走外部登录 / 不可逆清空
const SKIP_CLICK = /更改…|选择文件导入|扫码|登录|清除浏览数据|清空|卸载|删除|移除|启动|停止/;

const { browser, page, logs } = await openApp({ viewport: { width: 1440, height: 900 } });
const out = { tabs: [], nav: {}, issues: [] };

async function closeAi() {
  await page.keyboard.press('Escape').catch(() => {});
  await page.waitForTimeout(300);
}

async function dumpControls() {
  return page.evaluate(() => {
    const isVisible = (el) => {
      const cs = getComputedStyle(el);
      if (cs.visibility === 'hidden' || cs.display === 'none') return false;
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0;
    };
    const q = (sel) => Array.from(document.querySelectorAll(sel)).filter(isVisible);
    const buttons = q('button').filter(
      (b) => !b.className.toString().match(/ds-topbar|ds-ai-avatar|ds-side-panel-item|ds-editor-tab|ai-sidebar|ai-msg-action/),
    );
    return {
      buttons: buttons.map((b) => ({
        text: (b.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40),
        aria: b.getAttribute('aria-label') || '',
        title: b.getAttribute('title') || '',
        disabled: b.disabled,
        switch: b.getAttribute('role') === 'switch',
        checked: b.getAttribute('aria-checked'),
      })),
      inputs: q('input, textarea').map((i) => i.placeholder || i.getAttribute('aria-label') || i.type).slice(0, 30),
      headings: q('h1,h2,h3,h4,.ant-card-head-title').map((h) => (h.innerText || '').replace(/\s+/g, ' ').trim()).filter(Boolean).slice(0, 20),
    };
  });
}

try {
  for (const [key, label] of TABS) {
    resetLogs(logs);
    await goto(page, `/settings?tab=${key}`, { wait: 2400 });
    await closeAi();
    const body = await visibleText(page);
    const rec = {
      key,
      label,
      url: page.url(),
      controls: await dumpControls(),
      clicked: [],
      textHead: body.replace(/\s+/g, ' ').slice(0, 240),
    };

    const btns = rec.controls.buttons.filter((b) => !b.switch && b.text && !b.disabled);
    for (const b of btns) {
      if (SKIP_CLICK.test(b.text)) continue;
      resetLogs(logs);
      const loc = page.getByRole('button', { name: b.text, exact: true }).first();
      const clicked = await loc.click({ timeout: 2500 }).then(() => true).catch(() => false);
      if (!clicked) {
        rec.clicked.push({ text: b.text, clicked: false });
        continue;
      }
      await page.waitForTimeout(800);
      const toast = await textIfPresent(page, '.ant-message');
      const modal = await textIfPresent(page, '.ant-modal-title');
      const pop = await textIfPresent(page, '.ant-popconfirm');
      const s = summarize(logs);
      rec.clicked.push({
        text: b.text,
        clicked: true,
        url: page.url(),
        toast: toast.slice(0, 120),
        modal: modal.slice(0, 60),
        popconfirm: pop.slice(0, 80),
        apiWrites: s.apiCalls.filter((a) => a.method !== 'GET').slice(0, 6),
        apiErrors: s.apiErrors,
      });
      // 收起弹层：取消优先，绝不确认破坏性操作
      if (await page.locator('.ant-popconfirm').first().isVisible().catch(() => false)) {
        await page.locator('.ant-popconfirm').getByRole('button', { name: /取消/ }).first().click().catch(() => {});
      }
      if (modal) {
        const cancel = page.locator('.ant-modal-content').getByRole('button', { name: /取消|关 闭|关闭/ }).first();
        if (await cancel.isVisible().catch(() => false)) await cancel.click().catch(() => {});
        else await page.keyboard.press('Escape').catch(() => {});
      }
      await page.waitForTimeout(200);
      if (page.url() !== rec.url) {
        await goto(page, `/settings?tab=${key}`, { wait: 1500 });
        await closeAi();
      }
    }

    // 开关：切一次再切回
    const switches = rec.controls.buttons.filter((b) => b.switch && !b.disabled);
    rec.switches = [];
    for (let i = 0; i < switches.length; i++) {
      resetLogs(logs);
      const sw = page.locator('button[role="switch"]').nth(i);
      const before = await sw.getAttribute('aria-checked').catch(() => null);
      const ok = await sw.click({ timeout: 2500 }).then(() => true).catch(() => false);
      await page.waitForTimeout(800);
      const after = await sw.getAttribute('aria-checked').catch(() => null);
      const s = summarize(logs);
      rec.switches.push({
        index: i,
        clicked: ok,
        before,
        after,
        apiWrites: s.apiCalls.filter((a) => a.method !== 'GET').slice(0, 5),
        toast: (await textIfPresent(page, '.ant-message')).slice(0, 100),
      });
      if (ok && before !== after) {
        await sw.click().catch(() => {});
        await page.waitForTimeout(400);
      }
    }

    rec.summary = summarize(logs);
    await shot(page, `SETTINGS-${key}`);
    out.tabs.push(rec);
    // 每完成一个分区先落一次盘，避免后续卡住导致全部证据丢失
    writeResult('settings-deep', out);
  }

  // 左栏分组可达性：逐个展开组，确认子项都能点
  await goto(page, '/settings', { wait: 2200 });
  await closeAi();
  const groups = ['通用', '模型与 Agent', '插件与连接', '远程访问', '历史与诊断'];
  for (const g of groups) {
    const row = page.getByRole('button', { name: g, exact: true }).first();
    if (!(await row.count())) {
      out.nav[g] = { found: false };
      continue;
    }
    await row.click().catch(() => {});
    await page.waitForTimeout(600);
    out.nav[g] = { found: true, text: (await visibleText(page)).replace(/\s+/g, ' ').slice(0, 1200) };
  }
  await shot(page, 'SETTINGS-nav-expanded');
  out.issues = out.tabs.filter((t) => !t.controls.buttons.length).map((t) => `分区 ${t.key} 无可见按钮`);
} catch (e) {
  out.fatal = String(e);
} finally {
  writeResult('settings-deep', out);
  await browser.close();
}
