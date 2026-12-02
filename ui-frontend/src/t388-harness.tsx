/* T-388 真机实测台：把**真实组件**挂进真实 antd / 真实 CSS 里量 rect。
   只用于验证（dev server 直开 /t388-harness.html?panel=...），不参与应用路由。 */
import ReactDOM from 'react-dom/client';
import { App as AntApp, ConfigProvider, Drawer, Modal } from 'antd';
import { BrowserRouter } from 'react-router-dom';
import './styles/tailwind.css';
import './styles/globals.css';
import './styles/components.css';
import './styles/theme.css';
import './design-system/components.css';
import './design-system/motion/glyph.css';
import './design-system/layout/panelBounds.css';
import './styles/mobile.css';

import { ModelManagerModal } from './components/ai/ModelManagerModal';
import { AgentActionConfirmModal } from './components/ai/AgentActionConfirmModal';
import { panelDrawerProps, panelModalProps } from './design-system/layout/panelBounds';
import ModelConfig from './views/ai-tools/ModelConfig';

const panel = new URLSearchParams(location.search).get('panel') || 'model-manager';

function ApprovalSlot() {
  const request = {
    id: 't388',
    tool: 'terminal',
    arguments: {
      command: 'Get-ChildItem -Path "G:\\梨最好食" -Recurse | Where-Object { $_.Length -gt 1MB } | Select-Object -First 40 Name,Length',
      cwd: 'G:\\梨最好食',
      reason: '统计体积异常的文件，用于清理',
    },
    title: '统计体积异常的文件',
    description: 'Agent 提议扫描目录并按大小排序，结果只读，不写入任何文件。',
  } as any;
  return (
    <AgentActionConfirmModal open request={request} onClose={() => {}} onConfirm={() => {}} onReject={() => {}} />
  );
}

/** 带 antd footer 的普通 Modal：验证「内容塞满 ⇒ 内容区内部滚动、footer 始终可见」 */
function FooterSlot() {
  const props = panelModalProps(720, 520);
  return (
    <Modal
      open
      title="底部操作栏可见性实测"
      okText="保存"
      cancelText="取消"
      onOk={() => {}}
      onCancel={() => {}}
      {...props}
    >
      <div style={{ height: 3200 }}>超长内容</div>
    </Modal>
  );
}

function DrawerSlot() {
  const props = panelDrawerProps(480);
  return (
    <Drawer open title="抽屉长内容实测" size={props.size}>
      <div style={{ height: 2400 }}>抽屉长内容（用于验证内部滚动）</div>
    </Drawer>
  );
}

function Slot() {
  if (panel === 'footer') return <FooterSlot />;
  if (panel === 'drawer') return <DrawerSlot />;
  if (panel === 'approval') return <ApprovalSlot />;
  if (panel === 'model-config') return <ModelConfig />;
  return <ModelManagerModal open onClose={() => {}} />;
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <BrowserRouter>
    <ConfigProvider>
      <AntApp>
        <Slot />
      </AntApp>
    </ConfigProvider>
  </BrowserRouter>,
);
