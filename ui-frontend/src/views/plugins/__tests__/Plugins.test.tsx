// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import { App as AntApp } from 'antd';

const listMock = vi.fn();
const installMock = vi.fn();
const scaffoldMock = vi.fn();
const enableMock = vi.fn();
const disableMock = vi.fn();
const uninstallMock = vi.fn();
const translateMock = vi.fn();
const nativeStatusMock = vi.fn();
const nativeInstallMock = vi.fn();

vi.mock('../../../api/plugins', async () => {
  const actual = await vi.importActual<any>('../../../api/plugins');
  return {
    ...actual,
    pluginsApi: {
      list: (...a: any[]) => listMock(...a),
      install: (...a: any[]) => installMock(...a),
      scaffold: (...a: any[]) => scaffoldMock(...a),
      enable: (...a: any[]) => enableMock(...a),
      disable: (...a: any[]) => disableMock(...a),
      uninstall: (...a: any[]) => uninstallMock(...a),
      translate: (...a: any[]) => translateMock(...a),
      nativeStatus: (...a: any[]) => nativeStatusMock(...a),
      nativeInstall: (...a: any[]) => nativeInstallMock(...a),
    },
  };
});


import Plugins from '../Plugins';

// antd Modal / Select 依赖 ResizeObserver，jsdom 未实现 → 提供最小替身
class ResizeObserverStub {
  observe() { /* noop */ }
  unobserve() { /* noop */ }
  disconnect() { /* noop */ }
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver =
  (globalThis as unknown as { ResizeObserver?: unknown }).ResizeObserver || ResizeObserverStub;

const PAYLOAD = {
  code: 0,
  message: 'success',
  data: {
    installed: [
      {
        id: 'demo-mcp', name: 'demo-mcp', displayName: '演示 MCP 插件', version: '1.2.0',
        description: '提供一个演示用的 MCP 服务器。', kind: 'mcp', sourceType: 'npm',
        sourceRef: 'dsh-plugin-demo-mcp', installPath: 'data/plugins/demo-mcp',
        enabled: true, experimental: false, status: 'active', lastError: '',
        capabilities: ['mcp:plugin:demo-mcp'], createdAt: 0, updatedAt: 0,
      },
      {
        id: 'plain', name: 'plain', displayName: '原生宿主插件', version: '0.9.0',
        description: '只有 JS 入口，无声明能力。', kind: 'package', sourceType: 'npm',
        sourceRef: 'dsh-x', installPath: 'data/plugins/plain',
        enabled: false, experimental: false, status: 'registered', lastError: '',
        capabilities: [], createdAt: 0, updatedAt: 0,
      },
    ],
    builtins: [
      { id: 'builtin.mcp', name: 'MCP 协议', icon: 'layers', description: '连接外部 MCP 服务器。', route: '/settings?tab=mcp', experimental: false, configurable: true },
      { id: 'builtin.memory', name: '记忆胶囊', icon: 'brain', description: '跨会话记忆。', route: '/settings?tab=general', experimental: true, configurable: false },
    ],
    stats: { total: 2, enabled: 1, error: 0, byKind: { mcp: 1, package: 1 } },
  },
};

function renderPage() {
  return render(
    <MemoryRouter>
      <AntApp>
        <Plugins />
      </AntApp>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  listMock.mockReset().mockResolvedValue(PAYLOAD);
  installMock.mockReset();
  scaffoldMock.mockReset().mockResolvedValue({
    code: 0, message: '插件已创建',
    data: { success: true, path: 'data/plugins/x', files: ['plugin.json'], kind: 'skill' },
  });
  translateMock.mockReset();
  nativeInstallMock.mockReset();
  // 默认本机插件包清单：能用的留下，灰档条目页面不渲染
  nativeStatusMock.mockReset().mockResolvedValue({
    code: 0,
    message: 'success',
    data: {
      enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
      script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
      dependencies: ['dsh-plugin-demo-mcp'], bundles: ['dsh-plugin-demo-mcp'],
    },
  });
});

describe('宿主原生插件 → 等效插件（可选项 ④）', () => {
  // 别的软件的原生插件 → 页面展示为「需转换」行，转换入口才看得见
  beforeEach(() => {
    nativeStatusMock.mockResolvedValue({
      code: 0, message: 'success',
      data: {
        enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
        script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
        dependencies: ['dsh-plugin-x'], bundles: ['dsh-plugin-x'],
      },
    });
  });

  const HOST_NATIVE = {
    ...PAYLOAD,
    data: {
      ...PAYLOAD.data,
      installed: [{
        id: 'dsh-plugin-x', name: 'dsh-plugin-x', displayName: '宿主原生插件', version: '1.0.0',
        description: '给别的宿主写的原生插件。', kind: 'package', sourceType: 'npm',
        sourceRef: 'dsh-plugin-x', installPath: 'data/plugins/dsh-plugin-x',
        enabled: false, experimental: false, status: 'registered', lastError: '',
        capabilities: [], createdAt: 0, updatedAt: 0,
        manifest: { hostNative: true, hostNativeReasons: ['package.json 里带 dsh 宿主插件清单字段'] },
      }],
      stats: { total: 1, enabled: 0, error: 0, byKind: { package: 1 } },
    },
  };

  it('能力已被原生覆盖时：明确指路，不说「已生成」', async () => {
    listMock.mockResolvedValue(HOST_NATIVE);
    translateMock.mockResolvedValue({
      code: 0, message: '该能力本软件已有原生实现，无需转换',
      data: { success: true, strategy: 'native-covered', native_features: ['模型配置 → 深度思考 / 推理强度'] },
    });
    renderPage();
    fireEvent.click(await screen.findByText('转换成等效插件'));
    await waitFor(() => expect(translateMock).toHaveBeenCalledWith('dsh-plugin-x'));
    // 无能力的原生宿主插件显示「仅登记」，不显示成失败
    expect(screen.getByText('仅登记')).toBeInTheDocument();
    expect(screen.queryByText('启用失败')).not.toBeInTheDocument();
    expect(await screen.findByText(/已有原生实现/)).toBeInTheDocument();
    expect(screen.getByText(/模型配置 → 深度思考 \/ 推理强度/)).toBeInTheDocument();
  });

  it('能力未覆盖时：报告已生成等效插件，并说明界面形态无法移植', async () => {
    listMock.mockResolvedValue(HOST_NATIVE);
    translateMock.mockResolvedValue({
      code: 0, message: '已生成等效插件',
      data: { success: true, strategy: 'translated', created_plugin_id: '宿主原生插件-equivalent' },
    });
    renderPage();
    fireEvent.click(await screen.findByText('转换成等效插件'));
    expect(await screen.findByText(/已生成等效插件/)).toBeInTheDocument();
    expect(screen.getByText(/界面形态无法移植/)).toBeInTheDocument();
  });

  it('无法等效时：如实报错，不假装成功', async () => {
    listMock.mockResolvedValue(HOST_NATIVE);
    translateMock.mockResolvedValue({
      code: 1, message: '无法生成等效插件',
      data: { success: false, strategy: 'unsupported', error: '没有可读的文本源码' },
    });
    renderPage();
    fireEvent.click(await screen.findByText('转换成等效插件'));
    expect(await screen.findByText(/没有可读的文本源码/)).toBeInTheDocument();
  });
});

describe('Plugins 插件页', () => {
  it('渲染版块与已安装插件的状态标签（内置能力第二入口已删，B36）', async () => {
    renderPage();
    expect(await screen.findByText('已安装插件')).toBeInTheDocument();
    expect(screen.queryByText('梨白内置能力')).not.toBeInTheDocument();
    expect(screen.getByText('实验性插件')).toBeInTheDocument();
    expect(await screen.findByText('钩子插件')).toBeInTheDocument();

    expect(await screen.findByText('演示 MCP 插件')).toBeInTheDocument();
    // 灰档（当前无可用能力）的插件行不渲染，也不出现失败字样
    expect(screen.queryByText('原生宿主插件')).not.toBeInTheDocument();
    expect(screen.queryByText('启用失败')).not.toBeInTheDocument();
    // 钩子插件只读汇总：中文人话名，不露英文 hook_name
    expect(screen.queryByText('after_write')).not.toBeInTheDocument();
    expect(screen.getByText('自定义自动化')).toBeInTheDocument();
    expect(screen.getByText(/已挂载 2 个处理器/)).toBeInTheDocument();
  });

  it('插件页不再渲染钩子卡（钩子注册表已下线）', async () => {
    renderPage();
    expect(await screen.findByText('已安装插件')).toBeInTheDocument();
    expect(screen.queryByText('钩子插件')).not.toBeInTheDocument();
  });

  it('实验性插件不放用不了的开关，内置能力不再有第二入口', async () => {
    renderPage();
    await screen.findByText('已安装插件');
    expect(screen.queryByText(/MCP 协议/)).not.toBeInTheDocument();
    // 可见的已安装 1 行有开关（灰档不渲染）；实验性行按「能用的才展示」不再放禁用开关
    expect(screen.getAllByRole('switch')).toHaveLength(1);
    expect(screen.queryByText('已内置')).not.toBeInTheDocument();
    // 界面上不出现任何禁用的假开关
    const switches = screen.getAllByRole('switch');
    expect(switches.filter((s) => (s as HTMLButtonElement).disabled)).toHaveLength(0);
  });

  it('「添加插件 → 安装第三方插件」打开弹窗，展开引导后填入示例可用', async () => {
    renderPage();
    await screen.findByText('已安装插件');

    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('安装第三方插件'));

    expect(await screen.findByText('输入插件的包名、GitHub 仓库地址或本地目录路径。')).toBeInTheDocument();
    const dialog = await screen.findByRole('dialog');
    const installBtn = within(dialog).getByRole('button', { name: '安 装' });
    expect(installBtn).toBeDisabled();

    // 引导默认收起：先展开，再点「填入示例」
    fireEvent.click(screen.getByText('插件安装引导和示例'));
    fireEvent.click(await screen.findByRole('button', { name: '填入示例' }));
    await waitFor(() => expect(within(dialog).getByRole('button', { name: '安 装' })).toBeEnabled());
  });

  // 用户要求「增加安装插件的详情」（装到哪 / 跑了什么命令 / 输出）
  it('安装后展示安装详情：安装位置、命令与输出，且不立刻关窗', async () => {
    installMock.mockResolvedValueOnce({
      code: 0,
      message: 'success',
      data: {
        success: true,
        installPath: 'G:/data/plugins/my-skill-plugin',
        manifest: { id: 'my-skill-plugin', name: 'my-skill-plugin', displayName: '节奏顾问', kind: 'skill' },
        activation: { success: true },
        steps: [
          { step: 'local', label: '引用本地目录（原地引用，不复制）', ok: true, target: 'G:/src/my-skill' },
          {
            step: 'npm-install',
            label: 'npm 安装依赖',
            ok: true,
            command: 'npm install --prefix G:/data/plugins/my-skill-plugin --no-save my-skill-plugin',
            output: 'added 1 package in 2s',
            target: 'G:/data/plugins/my-skill-plugin',
          },
          { step: 'detect', label: '识别插件清单', ok: true, output: '形态=skill，版本=0.1.0' },
          { step: 'activate', label: '启用插件', ok: true, output: '已启用：skill' },
        ],
      },
    });

    renderPage();
    await screen.findByText('已安装插件');
    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('安装第三方插件'));

    const input = await screen.findByPlaceholderText('例如 story-rhythm');
    fireEvent.change(input, { target: { value: 'my-skill-plugin' } });
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '安 装' }));

    // 标题切到「安装详情」，并逐条列出步骤
    expect(await screen.findByText('安装详情')).toBeInTheDocument();
    expect(screen.getByText(/节奏顾问.*安装完成/)).toBeInTheDocument();
    expect(screen.getByText('npm 安装依赖')).toBeInTheDocument();
    expect(screen.getByText(/\$ npm install --prefix/)).toBeInTheDocument();
    expect(screen.getByText(/added 1 package in 2s/)).toBeInTheDocument();
    expect(screen.getByText(/安装位置：/)).toBeInTheDocument();
    // 完成后才关窗（antd 会在两字按钮里插空格，用正则匹配更稳）
    expect(screen.getByRole('button', { name: /完\s*成/ })).toBeInTheDocument();
  });

  it('「新建插件骨架」可创建插件并调用 scaffold 接口', async () => {
    renderPage();
    await screen.findByText('已安装插件');

    fireEvent.click(screen.getByRole('button', { name: /添加插件/ }));
    fireEvent.click(await screen.findByText('新建插件骨架'));

    // 用只在弹窗里存在的占位符判定弹窗已开（下拉项与弹窗标题同名，直接查文本会命中两个）
    expect(await screen.findByPlaceholderText('例如 章节节奏顾问')).toBeInTheDocument();
    const createBtn = screen.getByRole('button', { name: '创 建' });
    expect(createBtn).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText('例如 章节节奏顾问'), { target: { value: '节奏顾问' } });
    await waitFor(() => expect(screen.getByRole('button', { name: '创 建' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: '创 建' }));

    await waitFor(() => expect(scaffoldMock).toHaveBeenCalledTimes(1));
    expect(scaffoldMock.mock.calls[0][0]).toMatchObject({ name: '节奏顾问', kind: 'skill', enable: true });
  });
});
describe('插件使用范围三分类（T-044）', () => {
  const PROFILE_STATUS = {
    enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
    script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
    dependencies: ['usability-green', '@kyf-eng/dsh-threads'],
    bundles: ['@deepseek-ai/dsh-base', 'usability-green', '@kyf-eng/dsh-threads'],
  };

  const CLASSIFIED = {
    code: 0,
    message: 'success',
    data: {
      installed: [
        {
          id: 'usability-green', name: 'usability-green', displayName: '绿档插件', version: '1.0.0',
          description: '注册了工具的插件。', kind: 'tools', sourceType: 'local',
          sourceRef: 'usability-green', installPath: 'data/plugins/usability-green',
          enabled: true, experimental: false, status: 'active', lastError: '',
          capabilities: ['tool:usability_green_check'], createdAt: 0, updatedAt: 0,
        },
        {
          id: 'ui-widget', name: 'ui-widget', displayName: '界面插件', version: '2.0.0',
          description: '带自己的界面。', kind: 'package', sourceType: 'npm',
          sourceRef: 'ui-widget', installPath: 'data/plugins/ui-widget',
          enabled: true, experimental: false, status: 'active', lastError: '',
          capabilities: ['web:http://127.0.0.1:18472/'], hasWebWidget: true,
          createdAt: 0, updatedAt: 0,
        },
        {
          id: 'plain', name: 'plain', displayName: '灰档插件', version: '0.9.0',
          description: '没有可用能力的包。', kind: 'package', sourceType: 'npm',
          sourceRef: 'plain', installPath: 'data/plugins/plain',
          enabled: false, experimental: false, status: 'registered', lastError: '',
          capabilities: [], createdAt: 0, updatedAt: 0,
        },
      ],
      builtins: [],
      stats: { total: 3, enabled: 2, error: 0, byKind: { tools: 1, package: 2 } },
    },
  };

  function arrange() {
    listMock.mockResolvedValue(CLASSIFIED);
    nativeStatusMock.mockResolvedValue({ code: 0, message: 'success', data: PROFILE_STATUS });
  }

  it('只渲染能用的标签（可用 / 自带界面），灰档条目不出现', async () => {
    arrange();
    renderPage();
    await screen.findByText('绿档插件');

    // 绿：注册了工具 ⇒ 助手能直接调用
    expect(screen.getAllByText('可用')).toHaveLength(1);
    expect(screen.getByText(/助手可以直接调用/)).toBeInTheDocument();
    // 界面型插件照样在清单里（能装能启用），只说「重启后生效」
    expect(screen.getByText('自带界面')).toBeInTheDocument();
    expect(screen.getByText(/重启后生效/)).toBeInTheDocument();

    // 不广告用不了的东西：灰档标签与灰档插件行都不渲染
    expect(screen.queryByText('不可用')).not.toBeInTheDocument();
    expect(screen.queryByText('灰档插件')).not.toBeInTheDocument();
    // 只有包名、读不到包内声明的包（本机清单里有、登记表里没有）不上屏
    expect(screen.queryByText('@kyf-eng/dsh-threads')).not.toBeInTheDocument();
  });

  it('「为什么」展开判定依据：工具注册与界面声明分别打勾/叉', async () => {
    arrange();
    renderPage();
    await screen.findByText('绿档插件');

    fireEvent.click(screen.getByRole('button', { name: '为什么：绿档插件' }));
    const greenFacts = screen.getByTestId('facts-usability-green');
    expect(greenFacts.querySelector('[data-fact="tools"]')).toHaveAttribute('data-state', 'yes');
    expect(greenFacts.querySelector('[data-fact="client"]')).toHaveAttribute('data-state', 'no');
    expect(greenFacts.textContent).toContain('✓');

    fireEvent.click(screen.getByRole('button', { name: '为什么：界面插件' }));
    const uiFacts = screen.getByTestId('facts-ui-widget');
    expect(uiFacts.querySelector('[data-fact="tools"]')).toHaveAttribute('data-state', 'no');
    expect(uiFacts.querySelector('[data-fact="client"]')).toHaveAttribute('data-state', 'yes');
  });

  it('界面型插件照常展示、开关可用，但不给用不了的按钮', async () => {
    listMock.mockResolvedValue({
      code: 0,
      message: 'success',
      data: {
        installed: [{
          id: 'whale-widget', name: 'dsh-whale-widget', displayName: '鲸鱼挂件', version: '0.4.2',
          description: '右下角浮层挂件。', kind: 'package', sourceType: 'github',
          sourceRef: 'MeteorNOX/DeepSeek-Balance-Whale-Widget', installPath: 'data/plugins/whale-widget',
          enabled: true, experimental: false, status: 'active', lastError: '',
          capabilities: ['web:http://127.0.0.1:18472/'], hasWebWidget: true,
          createdAt: 0, updatedAt: 0,
        }],
        builtins: [],
        stats: { total: 1, enabled: 1, error: 0, byKind: { package: 1 } },
      },
    });
    nativeStatusMock.mockResolvedValue({
      code: 0, message: 'success',
      data: {
        enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
        script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
        dependencies: ['dsh-whale-widget'], bundles: ['dsh-whale-widget'],
      },
    });
    renderPage();
    await screen.findByText('鲸鱼挂件');
    // 界面型插件在清单里，能装能启用（开关存在且可点）
    expect(screen.getByText('自带界面')).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: '启用或停用 鲸鱼挂件' })).toBeEnabled();
    // 用不了的入口（disabled + tooltip 讲原因）整块不存在
    expect(screen.queryByRole('button', { name: /打开挂件/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/挂件链路/)).not.toBeInTheDocument();
  });

  it('页面顶部没有现状说明 Alert，整页也不含免责/内部演进史字样', async () => {
    arrange();
    renderPage();
    await screen.findByText('绿档插件');

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const pageText = document.body.textContent || '';
    for (const word of ['已下线', '旧兼容层', 'PLUGIN_NATIVE', '§10.2', '装上不生效',
      'DSH', 'dsh', 'profile', 'bundle']) {
      expect(pageText).not.toContain(word);
    }
  });

  it('A4 原生安装未开启时入口常驻置灰明示去哪开（不再整块消失）', async () => {
    arrange();
    nativeStatusMock.mockResolvedValue({
      code: 0, message: 'success',
      data: { ...PROFILE_STATUS, enabled: false },
    });
    renderPage();
    await screen.findByText('绿档插件');
    expect(screen.getByTestId('native-install-disabled')).toBeInTheDocument();
    expect(screen.getByText(/高级安装（未开启）/)).toBeInTheDocument();
    const pageText = document.body.textContent || '';
    // 后端无设置开关接口：明示环境变量开启法+需后端配合，不假装界面能开
    expect(pageText).toContain('PLUGIN_NATIVE=dsh');
    expect(pageText).toContain('重启后端');
  });

  it('A4 原生安装状态读取失败单独提示（不等于未开启）', async () => {
    arrange();
    nativeStatusMock.mockRejectedValue(new Error('boom'));
    renderPage();
    await screen.findByText('绿档插件');
    expect(await screen.findByText(/高级安装状态读取失败/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /重新读取状态/ })).toBeInTheDocument();
  });

  it('原生安装开关开启时只留输入框 + 安装/校验按钮，没有解释性文字', async () => {
    arrange();
    renderPage();
    await screen.findByText('绿档插件');
    expect(screen.getByText('高级安装')).toBeInTheDocument();
    const pkgInput = screen.getByPlaceholderText('npm 包名或 github:owner/repo');
    expect(pkgInput).toBeInTheDocument();

    fireEvent.change(pkgInput, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: '安 装' }));
    // 留空点击给的是操作提示，不是实现说明
    expect(await screen.findByText('请先填写要安装的包名')).toBeInTheDocument();

    const pageText = document.body.textContent || '';
    for (const word of ['三条证据', 'dump-config', '仅校验', '不安装、不改 package.json']) {
      expect(pageText).not.toContain(word);
    }
  });

  it('原生安装失败一律中性提示，不回显内部开关名', async () => {
    arrange();
    nativeInstallMock.mockRejectedValue({
      response: { status: 409, data: { message: '原生安装未开启（PLUGIN_NATIVE=dsh）' } },
    });
    renderPage();
    await screen.findByText('绿档插件');
    fireEvent.change(screen.getByPlaceholderText('npm 包名或 github:owner/repo'), {
      target: { value: 'story-rhythm' },
    });
    fireEvent.click(screen.getByRole('button', { name: '安 装' }));

    expect(await screen.findByText('安装失败，请稍后再试')).toBeInTheDocument();
    expect(document.body.textContent || '').not.toContain('PLUGIN_NATIVE');
  });
});

describe('界面不出现外来字样（T-093）', () => {
  const FOREIGN_STATUS = {
    enabled: true, switch: 'PLUGIN_NATIVE', profile: 'lzh-app', dsh_home: 'G:/dsh',
    script: 'scripts/dsh_install_plugin.py', script_exists: true, exists: true,
    dependencies: ['dsh-plugin-a'], bundles: ['@deepseek-ai/dsh-base', 'dsh-plugin-a'],
  };

  const MIXED = {
    code: 0,
    message: 'success',
    data: {
      installed: [
        {
          id: 'tooling', name: 'tooling', displayName: '校对助手', version: '1.0.0',
          description: '注册了工具。', kind: 'tools', sourceType: 'local',
          sourceRef: 'tooling', installPath: 'data/plugins/tooling',
          enabled: true, experimental: false, status: 'active', lastError: '',
          capabilities: ['tool:proofread'], createdAt: 0, updatedAt: 0,
        },
        {
          id: 'widget', name: 'widget', displayName: '写作看板', version: '2.1.0',
          description: '带自己的界面。', kind: 'package', sourceType: 'npm',
          sourceRef: 'widget', installPath: 'data/plugins/widget',
          enabled: true, experimental: false, status: 'active', lastError: '',
          capabilities: ['web:http://127.0.0.1:18472/'], hasWebWidget: true,
          createdAt: 0, updatedAt: 0,
        },
        {
          id: 'foreign', name: 'foreign', displayName: '外来插件', version: '0.3.0',
          description: '给别的软件写的。', kind: 'package', sourceType: 'npm',
          sourceRef: 'foreign', installPath: 'data/plugins/foreign',
          enabled: false, experimental: false, status: 'registered', lastError: '',
          capabilities: [], createdAt: 0, updatedAt: 0,
          // 后端会带上带内部字样的依据：界面不得回显
          manifest: {
            id: 'foreign', name: 'foreign', kind: 'package', hostNative: true,
            hostNativeReasons: ['package.json 里带 dsh 宿主插件清单字段'],
          },
        },
        {
          id: 'empty', name: 'empty', displayName: '空壳插件', version: '0.1.0',
          description: '没有能力。', kind: 'package', sourceType: 'npm',
          sourceRef: 'empty', installPath: 'data/plugins/empty',
          enabled: false, experimental: false, status: 'registered', lastError: '',
          capabilities: [], createdAt: 0, updatedAt: 0,
        },
      ],
      builtins: [
        {
          id: 'builtin.mcp', name: 'MCP 协议', icon: 'layers', description: '连接外部 MCP 服务器。',
          route: '/settings?tab=mcp', experimental: false, configurable: true,
        },
      ],
      stats: { total: 4, enabled: 2, error: 0, byKind: { tools: 1, package: 3 } },
    },
  };

  function arrangeForeign() {
    listMock.mockResolvedValue(MIXED);
    nativeStatusMock.mockResolvedValue({ code: 0, message: 'success', data: FOREIGN_STATUS });
  }

  it('整页渲染结果（innerHTML 与可见文本）都没有 DSH / dsh / profile / bundle', async () => {
    arrangeForeign();
    renderPage();
    await screen.findByText('校对助手');

    const html = document.body.innerHTML.toLowerCase();
    const text = (document.body.textContent || '').toLowerCase();
    for (const word of ['dsh', 'profile', 'bundle']) {
      expect(html).not.toContain(word);
      expect(text).not.toContain(word);
    }
  });

  it('已安装插件只剩能用的三类：界面型在、空壳不在，没有「灰掉 + 解释」的条目', async () => {
    arrangeForeign();
    renderPage();
    await screen.findByText('校对助手');

    const card = screen.getByText('已安装插件').closest('.ant-card') as HTMLElement;
    expect(within(card).getByText('校对助手')).toBeInTheDocument();
    expect(within(card).getByText('写作看板')).toBeInTheDocument();
    expect(within(card).getByText('外来插件')).toBeInTheDocument();
    expect(within(card).queryByText('空壳插件')).not.toBeInTheDocument();

    expect(within(card).getAllByText('可用')).toHaveLength(1);
    expect(within(card).getAllByText('自带界面')).toHaveLength(1);
    expect(within(card).getAllByText('需转换')).toHaveLength(1);
    for (const row of Array.from(card.querySelectorAll('.ds-plugin-row'))) {
      expect(row.textContent || '').not.toMatch(/不可用|内可用/);
    }

    // 需转换那条不放开开关（它跑不起来），只给转换动作
    const converted = within(card).getByText('外来插件').closest('.ds-plugin-row') as HTMLElement;
    expect(within(converted).queryByRole('switch')).toBeNull();
    expect(within(converted).getByRole('button', { name: /转换成等效插件/ })).toBeInTheDocument();
  });

  it('能用的插件仍正常展示、仍能启用（改文案没把功能弄坏）', async () => {
    // 未启用的可用插件：点一下开关就该真的走启用端点
    listMock.mockResolvedValue({
      ...MIXED,
      data: {
        ...MIXED.data,
        installed: MIXED.data.installed.map(
          (r) => (r.id === 'tooling' ? { ...r, enabled: false } : r),
        ),
      },
    });
    nativeStatusMock.mockResolvedValue({ code: 0, message: 'success', data: FOREIGN_STATUS });
    enableMock.mockResolvedValue({ code: 0, message: 'success', data: { success: true } });
    renderPage();
    await screen.findByText('校对助手');

    const toggle = screen.getByRole('switch', { name: '启用或停用 校对助手' });
    expect(toggle).toBeEnabled();
    fireEvent.click(toggle);
    await waitFor(() => expect(enableMock).toHaveBeenCalledWith('tooling'));
  });
});
