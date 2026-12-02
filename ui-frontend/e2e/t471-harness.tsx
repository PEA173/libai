/**
 * T-471 实测台：把**真实的**审批入口（ApprovalHost）挂到一个假面板旁边，
 * 好让「面板开 ⇒ 卡片在面板里 / 面板关 ⇒ 通知弹窗」这件事在真浏览器里量得出像素。
 *
 * 为什么需要：宽度与落位都是布局问题，jsdom 没有布局引擎，量不出 rect。
 * 但验收不能真去改用户机器上的文件，所以：
 *   · client.get / client.post 在本文件里离线答复（不联网、不落盘）；
 *   · 假面板用真实标记（data-ai-assistant-shell + data-ai-region="composer"），
 *     收起时和真面板一样把它推到视口外（right: -width）—— 这正是「卡片插到屏幕外」那个坑。
 * 生产代码一行都不改：这里只是把 ApprovalHost 换个宿主页面挂起来。
 */
/* 真实令牌表：截图要能跟应用里长得一样（--ds-bg-surface / --ds-interactive-bg / --ds-shadow-floating …） */
import '@/design-system/tokens/index.css';
import { createRoot } from 'react-dom/client';
import { App } from 'antd';
import client from '@/api/client';
import ApprovalHost from '@/components/ai/ApprovalHost';
import type { AIWriteTicket } from '@/components/ai/AIWriteApprovalCard';

const params = new URLSearchParams(location.search);
const COUNT = Math.max(1, Math.min(3, Number(params.get('count') || '1')));
const PANEL_OPEN = params.get('panel') === 'open';

const BASE_PATH = 'backend/data/novel/第一章.md';

const makeTicket = (id: string, index: number): AIWriteTicket => ({
  ticket_id: id,
  tool: 'write',
  tool_label: 'write: file_path: ' + BASE_PATH,
  summary: ['file_path: ' + BASE_PATH],
  target_path: BASE_PATH,
  status: 'pending',
  status_text: '等你确认',
  created_at: Math.floor(Date.now() / 1000) - index * 12,
  expires_at: Math.floor(Date.now() / 1000) + 300,
  action_kind: 'write',
  command: '',
  cwd: null,
  target_exists: false,
  touches_outside_workspace: false,
  arguments: { file_path: BASE_PATH, content: '第一行\n第二行' },
  arguments_truncated: false,
  arguments_original_length: 60,
  expires_in_s: 300,
});

let items: AIWriteTicket[] = Array.from({ length: COUNT }, (_, i) => makeTicket('wt-' + (i + 1), i));

const logEl = document.getElementById('t471-decide-log') as HTMLElement;

/* 裁决接口离线答复 + 把发出去的请求原样记下来（截图里能看见「调的是哪个接口」） */
(client as unknown as { get: (url: string) => Promise<unknown> }).get = async () => ({
  data: { data: { items } },
});
(client as unknown as { post: (url: string, body?: unknown) => Promise<unknown> }).post = async (url, body) => {
  logEl.textContent = 'POST ' + url + '  ' + JSON.stringify(body ?? {});
  const id = decodeURIComponent(String(url).split('/tickets/')[1]?.split('/')[0] || '');
  items = items.filter((item) => item.ticket_id !== id);
  return { data: { success: true } };
};

/* 假面板：真实标记 + 真实的收起方式（推到视口外，DOM 还在） */
const SHELL_WIDTH = 380;
function mountPanel(open: boolean): void {
  let shell = document.getElementById('t471-shell');
  if (!shell) {
    shell = document.createElement('aside');
    shell.id = 't471-shell';
    shell.setAttribute('data-ai-assistant-shell', '1');
    shell.style.cssText =
      'position:fixed;top:0;bottom:0;width:' + SHELL_WIDTH + 'px;background:#fff;'
      + 'border-left:1px solid #ddd;display:flex;flex-direction:column;justify-content:flex-end;'
      + 'padding:12px;box-sizing:border-box;gap:8px;box-shadow:-4px 0 12px rgba(0,0,0,.06);';
    const title = document.createElement('div');
    title.textContent = 'AI 写作助手（假面板）';
    title.style.cssText = 'font-size:12.5px;font-weight:600;color:#555;';
    const composer = document.createElement('div');
    composer.setAttribute('data-ai-region', 'composer');
    composer.innerHTML = '<textarea placeholder="输入消息" style="width:100%;height:66px;box-sizing:border-box"></textarea>';
    shell.appendChild(title);
    shell.appendChild(composer);
    document.body.appendChild(shell);
  }
  shell.setAttribute('data-open', open ? 'true' : 'false');
  shell.style.right = open ? '0px' : '-' + SHELL_WIDTH + 'px';
}

mountPanel(PANEL_OPEN);

document.getElementById('t471-toggle')?.addEventListener('click', () => {
  const shell = document.getElementById('t471-shell');
  const open = shell?.getAttribute('data-open') !== 'true';
  mountPanel(open);
  const btn = document.getElementById('t471-toggle');
  if (btn) btn.textContent = open ? '收起面板' : '展开面板';
});

createRoot(document.getElementById('root-anchor') || document.body).render(
  <App>
    <ApprovalHost />
  </App>,
);
