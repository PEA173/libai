/**
 * T-209 渲染台：把真实的孵化 AI 助手面板挂到空页面上。
 *
 * 用途只有一个 —— 在真实浏览器里量高度、出截图。面板本身、壳、样式全部是线上那份代码，
 * 这里只提供一份写死的项目数据（后端不在线时也能复现同一块界面）。
 */
import React from 'react';
import { createRoot } from 'react-dom/client';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import '@/styles/tailwind.css';
import '@/styles/globals.css';
import '@/styles/components.css';
import '@/styles/theme.css';
import '@/design-system/components.css';
import '@/design-system/motion/glyph.css';
import '@/styles/mobile.css';
import AICopilotPanel from '@/components/incubation/AICopilotPanel';
import { useGlobalAIAssistantStore } from '@/stores/useGlobalAIAssistantStore';
import type { IncubationProject } from '@/types/incubation';
import type { useAutoSaveIncubation } from '@/hooks/useAutoSaveIncubation';

const stageFields: Record<string, any> = {
  source: { draft: '从近三年榜单里挑出的素材：都市高武 + 单变量推演。' },
  category: { fields: { channel: '男频', category: '都市高武' } },
  title: { fields: { title: '一个人改一个变量', intro: '主角只能改一个变量，改得越大代价越重。' } },
  worldview: { fields: { cognition: '世界由单变量规则推演而成。', rules: '每次改动都会留下可见痕迹。' } },
  goldfinger: { fields: { power: '单变量改写：只能动一个参数，且必须偿还。' } },
  characters: { fields: { leads: '陈默：只在必须时才改。', rivals: '裴行：改得越多越强，也越不像人。' } },
  outline: { fields: { volumes: '第一卷 立规矩；第二卷 破规矩；第三卷 换规矩。' } },
};

const project = {
  project_id: 'ip_t209',
  project_name: 'T-209 渲染台',
  current_stage: 'outline',
  blueprint: {
    channel: 'male',
    category: '都市高武',
    title: '一个人改一个变量',
    intro: '主角只能改一个变量，改得越大代价越重。',
    one_liner: '单变量推演撑起的都市高武。',
    genre: '男频-都市高武',
    core_genres: ['都市高武'],
    key_tags: ['单变量推演', '代价'],
    target_reader: '喜欢规则流的男频读者',
  },
  stage_contents: stageFields,
  ai_content: {
    outline: {
      chat_sessions: [
        {
          id: 's1',
          title: '对话 1',
          created_at: '2026-09-30T00:00:00.000Z',
          updated_at: '2026-09-30T00:00:00.000Z',
          messages: [
            { role: 'user', content: '第二卷的主线冲突怎么排更紧？', kind: 'chat' },
            {
              role: 'assistant',
              content:
                '第二卷现在缺一场"必须改、但改了就得还"的正面冲突。建议把裴行第一次改写放到第二卷中段：让主角为了救人必须动手，救完立刻偿还，读者第一次看见代价长什么样。\n\n具体三步：\n1. 前段埋下"不改会死"的压力；\n2. 中段一击成功，读者以为赢了；\n3. 后段代价上门，赢变成欠。',
              kind: 'chat',
            },
            { role: 'user', content: '第三卷换规矩，会不会显得前面白写了？', kind: 'chat' },
            {
              role: 'assistant',
              content:
                '不会，前提是"换规矩"本身是第一卷立的那条硬约束逼出来的结果。读者要的是"规则被推到极限"，不是"规则被推翻"。',
              kind: 'chat',
            },
          ],
        },
      ],
      chat_active: 's1',
    },
  },
  ai_versions: {},
  user_versions: {},
  stage_progress: {},
  source_processing_status: {},
  selected_sources: [],
  created_at: '2026-09-30T00:00:00.000Z',
  updated_at: '2026-09-30T00:00:00.000Z',
} as unknown as IncubationProject;

const autoSave = { schedule: () => {}, status: 'idle', flushNow: () => {}, retry: () => {} } as unknown as ReturnType<typeof useAutoSaveIncubation>;

useGlobalAIAssistantStore.getState().setEmbeddedOpen(true);

createRoot(document.getElementById('root')!).render(
  <MemoryRouter>
    <App>
      <AICopilotPanel project={project} isDark autoSave={autoSave} />
    </App>
  </MemoryRouter>
);
