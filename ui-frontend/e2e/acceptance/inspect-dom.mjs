import { openApp, goto } from './probe-lib.mjs';

const { browser, page } = await openApp();
await goto(page, '/', { wait: 5000 });
const info = await page.evaluate(() => {
  const aside = document.querySelector('aside[aria-label="侧边栏"]');
  const out = { asideFound: !!aside, asideHtmlHead: aside ? aside.innerHTML.slice(0, 4000) : '' };
  const texts = ['作品', '孵化项目', '封面创作', 'AI 扫榜/排行榜', '漫剧工坊', '素材与灵感', '模型与设置'];
  out.matches = texts.map((t) => {
    const els = [...document.querySelectorAll('*')].filter(
      (e) => e.children.length === 0 && (e.textContent || '').trim() === t,
    );
    return {
      text: t,
      matches: els.slice(0, 4).map((e) => {
        const path = [];
        let n = e;
        for (let i = 0; i < 4 && n; i++) {
          path.push(`${n.tagName.toLowerCase()}${n.className && typeof n.className === 'string' ? '.' + n.className.split(' ').join('.') : ''}${n.getAttribute('aria-label') ? `[aria-label=${n.getAttribute('aria-label')}]` : ''}`);
          n = n.parentElement;
        }
        return path.join(' < ');
      }),
    };
  });
  const ai = document.querySelector('[data-testid="global-input"]');
  out.aiInputFound = !!ai;
  out.aiPanel = (() => {
    const el = ai?.closest('[class*="ai-panel"], [class*="ds-ai"]');
    return el ? el.className : null;
  })();
  return out;
});
console.log(JSON.stringify(info, null, 2));
await browser.close();
