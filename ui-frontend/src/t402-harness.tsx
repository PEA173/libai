/* T-402 真机实测台：把**三个面板的输入卡**（同一份 ComposerBar，各自真实接线）并排挂进
   真实 antd / 真实 CSS 里，量底行顺序与 320px 是否横溢，并截图。
   只用于验证（dev server 直开 /t402-harness.html），不参与应用路由。

   为什么不用 AssistantShell 当容器：壳的根节点是 position:fixed 的停靠面板（右侧抽屉），
   三个实例会互相叠在同一个位置，截出来只有最上面一层。这里改用等效的卡框 + **同一个**
   密度上下文（AI_PANEL_NARROW_MAX_WIDTH），让窄面板按窄档渲染，量和截图才有意义。 */
import React from 'react';
import ReactDOM from 'react-dom/client';
import { App as AntApp, ConfigProvider } from 'antd';
import './styles/tailwind.css';
import './styles/globals.css';
import './styles/components.css';
import './styles/theme.css';
import './design-system/components.css';
import './design-system/motion/glyph.css';
import './styles/mobile.css';

import ComposerBar from './components/ai/ComposerBar';
import { ComposerWebSearchToggle } from './components/ai/ComposerWebSearchToggle';
import { AiPanelDensityContext, AI_PANEL_NARROW_MAX_WIDTH } from './components/ai/AssistantShell';
import { useSettingsStore } from './stores/useSettingsStore';

/* 模型胶囊要有东西可显示：给一个假模型（不发请求、不落盘） */
useSettingsStore.setState({
  models: [
    {
      id: 'harness-model',
      name: 'deepseek-v4-flash',
      provider: 'deepseek',
      model: 'deepseek-v4-flash',
      maxTokens: 8192,
      temperature: 0.7,
      capabilities: ['chat'],
      apiKey: '',
      reasoningEfforts: ['low', 'medium', 'high'],
    },
  ] as never,
  currentModelId: 'harness-model',
  reasoningEffort: 'auto',
});

const PANES = [
  { key: 'global', label: '全局面板', attach: true, extras: false, count: true },
  { key: 'incubation', label: '孵化面板', attach: false, extras: false, count: false },
  { key: 'creative', label: '创作面板', attach: false, extras: true, count: false },
] as const;

const stubButton = (text: string) => (
  <button
    type="button"
    style={{
      height: 28,
      borderRadius: 'var(--ds-radius-pill)',
      border: '1px solid var(--ds-border)',
      background: 'transparent',
      color: 'var(--ds-text-tertiary)',
      fontSize: 'var(--ds-text-caption)',
      padding: '0 var(--ds-space-2)',
      whiteSpace: 'nowrap',
      flexShrink: 0,
    }}
  >
    {text}
  </button>
);

/** 面板卡框：与真实面板一样的上下结构（会话区在上、输入卡在下） */
function Pane({ width, pane }: { width: number; pane: (typeof PANES)[number] }) {
  const [value, setValue] = React.useState('');
  const density = width <= AI_PANEL_NARROW_MAX_WIDTH ? 'narrow' : 'comfortable';
  return (
    <section data-pane={pane.key} style={{ width, flex: '0 0 auto' }}>
      <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', padding: '0 0 6px 2px' }}>
        {pane.label} · {width}px
      </div>
      <AiPanelDensityContext.Provider value={density}>
        <div
          data-pane-card={pane.key}
          style={{
            width,
            height: 300,
            boxSizing: 'border-box',
            display: 'flex',
            flexDirection: 'column',
            justifyContent: 'flex-end',
            border: '1px solid var(--ds-border)',
            borderRadius: 'var(--ds-radius-panel, 12px)',
            background: 'var(--ds-bg-canvas)',
            overflow: 'hidden',
          }}
        >
          <div style={{ flex: 1, padding: 12, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
            会话区（弹层截图只为对齐输入卡）
          </div>
          <div style={{ padding: 12, borderTop: '1px solid var(--ds-border)' }}>
            <ComposerBar
              testId={pane.key + '-composer'}
              inputTestId={pane.key + '-input'}
              sendTestId={pane.key + '-send'}
              attachTestId={pane.key + '-attach'}
              value={value}
              onChange={setValue}
              onSend={() => {}}
              onEnqueue={() => {}}
              onInterrupt={() => {}}
              onStop={() => {}}
              placeholder="发消息或创建任务，/ 唤起指令，@ 引用上下文..."
              isDark={false}
              modelId="harness-model"
              onModelChange={() => {}}
              showCount={pane.count}
              onAttach={pane.attach ? () => {} : undefined}
              afterAttach={<ComposerWebSearchToggle mode="auto" onChange={() => {}} />}
              extras={pane.extras ? <>{stubButton('@ 引用')}{stubButton('生图')}</> : undefined}
            />
          </div>
        </div>
      </AiPanelDensityContext.Provider>
    </section>
  );
}

function App() {
  const [busy, setBusy] = React.useState(false);
  return (
    <div style={{ padding: 16, background: 'var(--ds-bg)', minHeight: '100vh' }}>
      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start', flexWrap: 'nowrap' }} data-row="360">
        {PANES.map((pane) => (
          <Pane key={pane.key} width={360} pane={pane} />
        ))}
      </div>
      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start', marginTop: 24 }} data-row="320">
        {PANES.map((pane) => (
          <Pane key={pane.key} width={320} pane={pane} />
        ))}
      </div>
      {/* 生成中形态：同一颗发送键变停止（截图对照用） */}
      <div style={{ marginTop: 24, width: 360 }} data-busy-demo>
        <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', padding: '0 0 6px 2px' }}>
          生成中（发送 → 停止）· 当前 {busy ? 'stop' : 'send'}
        </div>
        <AiPanelDensityContext.Provider value="narrow">
          <div
            style={{
              width: 360,
              padding: 12,
              border: '1px solid var(--ds-border)',
              borderRadius: 'var(--ds-radius-panel, 12px)',
              background: 'var(--ds-bg-canvas)',
            }}
          >
            <ComposerBar
              testId="busy-composer"
              inputTestId="busy-input"
              sendTestId="busy-send"
              value="这一句会入队"
              onChange={() => {}}
              onSend={() => {}}
              onEnqueue={() => {}}
              onInterrupt={() => {}}
              onStop={() => setBusy((v) => !v)}
              busy={busy}
              placeholder="生成中"
              isDark={false}
              modelId="harness-model"
              onModelChange={() => {}}
              onAttach={() => {}}
              afterAttach={<ComposerWebSearchToggle mode="auto" onChange={() => {}} />}
            />
            <div style={{ marginTop: 8 }}>
              <button type="button" data-testid="toggle-busy" onClick={() => setBusy((v) => !v)}>
                切换生成中
              </button>
            </div>
          </div>
        </AiPanelDensityContext.Provider>
      </div>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <ConfigProvider>
    <AntApp>
      <App />
    </AntApp>
  </ConfigProvider>,
);
