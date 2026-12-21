/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent, act } from '@testing-library/react';
import { App } from 'antd';
import '@testing-library/jest-dom/vitest';
import { MobileSyncSection } from '../MobileSyncSection';
import { MemoryRouter } from 'react-router-dom';
import { useMobileSyncStore } from '@/stores/useMobileSyncStore';
import { useNovelStore } from '@/stores/useNovelStore';

// 面板里「第三方穿透域名」输入框的占位文案（自建穿透服务场景；前半句随安装态变化，尾句不变）
const PUBLIC_URL_PLACEHOLDER = /自建穿透域名/;
// 公网直达地址尚未建立时的占位文案
const WAN_EMPTY_HINT = /尚未.*保存公网地址/;

// JSDOM mock for matchMedia and ResizeObserver
(window as any).matchMedia = (query: string) => ({
  matches: false,
  media: query,
  onchange: null,
  addListener: vi.fn(),
  removeListener: vi.fn(),
  addEventListener: vi.fn(),
  removeEventListener: vi.fn(),
  dispatchEvent: vi.fn(),
});

class ROStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

// Mock canvas getContext for QRCode
HTMLCanvasElement.prototype.getContext = vi.fn().mockReturnValue({
  drawImage: vi.fn(),
  clearRect: vi.fn(),
  fillRect: vi.fn(),
  getImageData: vi.fn(),
  putImageData: vi.fn(),
  createImageData: vi.fn(),
  setTransform: vi.fn(),
  resetTransform: vi.fn(),
  scale: vi.fn(),
  translate: vi.fn(),
  rotate: vi.fn(),
  arc: vi.fn(),
  stroke: vi.fn(),
  fill: vi.fn(),
  beginPath: vi.fn(),
  closePath: vi.fn(),
}) as any;

// Mock WebSocket
class MockWS {
  static OPEN = 1;
  static CONNECTING = 0;
  static CLOSING = 2;
  static CLOSED = 3;
  static last: MockWS | null = null;
  readyState = 1;
  send = vi.fn();
  close = vi.fn();
  onopen: any = null;
  onmessage: any = null;
  onerror: any = null;
  onclose: any = null;
  constructor() {
    MockWS.last = this;
    setTimeout(() => {
      if (this.onopen) this.onopen({});
    }, 10);
  }
}
(globalThis as any).WebSocket = MockWS;

// 屏幕捕获与 <video>.play 在 jsdom 里都不存在，补最小可用实现
const mockStopTrack = vi.fn();
const fakeMediaStream: any = {
  getTracks: () => [{ stop: mockStopTrack }],
  getVideoTracks: () => [{ stop: mockStopTrack }],
};
Object.defineProperty(navigator, 'mediaDevices', {
  configurable: true,
  value: { getDisplayMedia: vi.fn().mockResolvedValue(fakeMediaStream) },
});
Object.defineProperty(HTMLMediaElement.prototype, 'play', {
  configurable: true,
  value: vi.fn().mockResolvedValue(undefined),
});

// Mock mobileSync API
const mockGetMobileNetworkInfo = vi.fn();
const mockSaveMobilePublicUrl = vi.fn();
const mockTestMobileUrlConnectivity = vi.fn();
const mockStartTunnel = vi.fn();
const mockStopTunnel = vi.fn();
const mockUpdateTunnelPin = vi.fn();
const mockSetTunnelAutoStart = vi.fn();
const mockSavePreferredIp = vi.fn();
const mockSetLanRemote = vi.fn();
const mockUpdateMobileSyncFeatures = vi.fn();

vi.mock('@/api/mobileSync', () => ({
  getMobileNetworkInfo: () => mockGetMobileNetworkInfo(),
  saveMobilePublicUrl: (url: string) => mockSaveMobilePublicUrl(url),
  testMobileUrlConnectivity: (url: string) => mockTestMobileUrlConnectivity(url),
  startTunnel: (port: number) => mockStartTunnel(port),
  stopTunnel: () => mockStopTunnel(),
  updateTunnelPin: (pin?: string) => mockUpdateTunnelPin(pin),
  setTunnelAutoStart: (autoStart: boolean) => mockSetTunnelAutoStart(autoStart),
  savePreferredIp: (ip: string) => mockSavePreferredIp(ip),
  setLanRemote: (enabled: boolean) => mockSetLanRemote(enabled),
  updateMobileSyncFeatures: (f: any) => mockUpdateMobileSyncFeatures(f),
}));

/** 后端 /settings/mobile/network 的真实返回形状（public_url 为自建穿透域名） */
function networkPayload(publicUrl: string) {
  return {
    ips: [
      { name: 'WLAN', ip: '192.168.5.8', isLan: true, isRecommended: true, type: 'wifi' },
      { name: '以太网', ip: '10.0.0.12', isLan: true, isRecommended: false, type: 'ethernet' },
    ],
    primaryIp: '192.168.5.8',
    frontendPort: 5200,
    backendPort: 8000,
    lanPort: 18766,
    lanRemoteEnabled: true,
    lanListening: true,
    customPublicUrl: publicUrl,
    publicUrl,
    syncEnabled: false,
    screenMirrorEnabled: false,
    allowRemoteControl: false,
    roomId: 'default_room',
    connectedDevices: [
      { id: 'dev_iphone_1', type: 'mobile', name: 'iPhone 15 Pro', connectedAt: '2026-10-20T18:00:00Z', latencyMs: 14 }
    ],
    deviceCount: 1,
  };
}

/** 带公网隧道状态的后端返回（installed 决定「一键开启公网直连」是否该出现） */
function tunnelPayload(opts: { installed: boolean; running: boolean; url?: string; pin?: string }) {
  const payload: any = networkPayload('https://my-novel.cpolar.top');
  payload.tunnel = {
    installed: opts.installed,
    binaryPath: opts.installed ? 'cloudflared' : '',
    running: opts.running,
    url: opts.url || '',
    pin: opts.pin || '',
    error: '',
  };
  return payload;
}

function renderPanel() {
  return render(
    <App>
      <MemoryRouter>
        <MobileSyncSection />
      </MemoryRouter>
    </App>
  );
}

describe('MobileSyncSection (手机访问与实时同屏配置面板)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockGetMobileNetworkInfo.mockResolvedValue(networkPayload('https://my-novel.cpolar.top'));
  });

  afterEach(() => {
    useMobileSyncStore.getState().disconnect();
    // store 是模块级单例：不重置会把上一个用例的设备名单/推流状态带进下一个用例
    useMobileSyncStore.setState({
      connectedDevices: [],
      deviceListLive: false,
      isScreenSharing: false,
      latestScreenFrame: null,
      wordCount: 0,
    });
    useNovelStore.setState({ currentChapter: null, currentNovel: null });
    MockWS.last = null;
    vi.clearAllTimers();
  });

  it('成功渲染局域网与公网两大扫码通道以及推荐 IP', async () => {
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText('远程访问与多端同屏')).toBeInTheDocument();
    });

    // 检查局域网通道和公网通道
    expect(screen.getByText(/局域网访问（同一 Wi-Fi）/)).toBeInTheDocument();
    expect(screen.getByText(/公网访问（4G\/5G 直连）/)).toBeInTheDocument();

    // 检查探测到的推荐 IP 是否呈现在页面中
    await waitFor(() => {
      const match = screen.getAllByText((content) => content.includes('192.168.5.8'));
      expect(match.length).toBeGreaterThan(0);
    });

    // 局域网二维码指向局域网监听端口（显式开启后才监听），不是前端开发端口
    const expectedPort = '18766'; // 后端返回的 lanPort
    await waitFor(() => {
      expect(document.body.textContent).toContain(`http://192.168.5.8:${expectedPort}/mobile`);
    });

    // 两个通道的二维码都应真实生成（canvas 渲染），而不是空占位
    expect(document.querySelectorAll('canvas').length).toBe(2);
  });

  it('自建穿透域名会被拼成带 /mobile 的公网直达地址并生成二维码', async () => {
    renderPanel();

    // 保存的公网域名必须被采纳为公网直达目标，并补齐移动端入口路径
    await waitFor(() => {
      expect(screen.getByText('https://my-novel.cpolar.top/mobile')).toBeInTheDocument();
    });
    // 公网二维码已生成，且不再显示「未配置」占位
    expect(document.querySelectorAll('canvas').length).toBe(2);
    expect(screen.queryByText(WAN_EMPTY_HINT)).not.toBeInTheDocument();
  });

  it('不把 trycloudflare 临时域名当作可用公网地址（自建域名与隧道地址分开）', async () => {
    const payload: any = networkPayload('');
    payload.publicUrl = 'https://test-novel.trycloudflare.com';
    payload.customPublicUrl = '';
    mockGetMobileNetworkInfo.mockResolvedValue(payload);
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/局域网访问（同一 Wi-Fi）/)).toBeInTheDocument();
    });

    // 临时域名不进自建域名输入框，也不渲染成可用公网目标；只有局域网二维码
    expect(screen.queryByDisplayValue('https://test-novel.trycloudflare.com')).not.toBeInTheDocument();
    expect(screen.getByText(WAN_EMPTY_HINT)).toBeInTheDocument();
    expect(document.querySelectorAll('canvas').length).toBe(1);
  });

  it('支持保存公网访问地址并触发 API，保存后立即生效为公网直达目标', async () => {
    mockSaveMobilePublicUrl.mockResolvedValue('https://my-novel.example.com');
    renderPanel();

    await waitFor(() => {
      expect(screen.getByPlaceholderText(PUBLIC_URL_PLACEHOLDER)).toBeInTheDocument();
    });

    const input = screen.getByPlaceholderText(PUBLIC_URL_PLACEHOLDER);
    fireEvent.change(input, { target: { value: 'https://my-novel.example.com' } });

    const saveBtn = screen.getByRole('button', { name: /保\s*存/ });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(mockSaveMobilePublicUrl).toHaveBeenCalledWith('https://my-novel.example.com');
    });

    // 保存必须真的生效：公网直达目标随之指向新域名（而不是"保存成功但界面没变"）
    await waitFor(() => {
      expect(screen.getByText('https://my-novel.example.com/mobile')).toBeInTheDocument();
    });
  });

  it('测试公网连通性按钮点击后调用 testMobileUrlConnectivity', async () => {
    mockTestMobileUrlConnectivity.mockResolvedValue({
      reachable: true,
      statusCode: 200,
      latencyMs: 25,
      msg: '连接成功',
    });

    renderPanel();

    await waitFor(() => {
      const btn = screen.getByRole('button', { name: /连通测试/ });
      expect(btn).toBeInTheDocument();
      expect(btn).not.toBeDisabled();
    });

    const testBtn = screen.getByRole('button', { name: /连通测试/ });
    fireEvent.click(testBtn);

    await waitFor(() => {
      expect(mockTestMobileUrlConnectivity).toHaveBeenCalledWith('https://my-novel.cpolar.top');
    });
  });

  it('教程弹窗不再出现已不存在的「公网访问 URL」字段，步骤指向真实字段', async () => {
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText('远程访问与多端同屏')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /公网内网穿透配置教程/ }));

    await waitFor(() => {
      expect(screen.getByText('公网远程访问配置指引')).toBeInTheDocument();
    });

    // ① 死字段名必须消失，且不再教用户把手动地址“粘贴到上方输入框”后就地生效
    expect(screen.queryByText(/公网访问 URL/)).not.toBeInTheDocument();
    expect(screen.queryByText(/公网访问URL/)).not.toBeInTheDocument();

    // ② 步骤必须指向真实存在的字段名（「第三方穿透域名」在输入框标签与弹窗里各出现一次）
    expect(screen.getAllByText(/第三方穿透域名/).length).toBeGreaterThan(0);
  });

  it('拿不到 HTTP 状态码时不编造 200', async () => {
    mockTestMobileUrlConnectivity.mockResolvedValue({
      reachable: true,
      latencyMs: 22,
      msg: '连接成功',
    });

    renderPanel();

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /连通测试/ })).not.toBeDisabled();
    });
    fireEvent.click(screen.getByRole('button', { name: /连通测试/ }));

    await waitFor(() => {
      expect(document.body.textContent).toContain('连通测试通过');
    });

    // 状态码未知：既不编 200，也不出现「HTTP」字样
    expect(document.body.textContent).not.toContain('HTTP 200');
    expect(document.body.textContent).not.toContain('(HTTP');
  });

  it('拿到真实状态码时才展示状态码', async () => {
    mockTestMobileUrlConnectivity.mockResolvedValue({
      reachable: true,
      statusCode: 204,
      latencyMs: 18,
      msg: '连接成功',
    });

    renderPanel();

    await waitFor(() => {
      expect(screen.getByRole('button', { name: /连通测试/ })).not.toBeDisabled();
    });
    fireEvent.click(screen.getByRole('button', { name: /连通测试/ }));

    await waitFor(() => {
      expect(document.body.textContent).toContain('HTTP 204');
    });
  });

  it('网络信息加载失败时只给中性提示，不回显端点名与内部错误', async () => {
    mockGetMobileNetworkInfo.mockRejectedValueOnce(
      new Error('Request failed with status code 500 (/api/settings/mobile/network) axios')
    );

    renderPanel();

    await waitFor(() => {
      expect(document.body.textContent).toContain('暂时读不到本机网络配置');
    });

    const text = document.body.textContent || '';
    expect(text).not.toContain('/api/');
    expect(text).not.toContain('axios');
    expect(text).not.toContain('status code');
    expect(text).not.toContain('500');
  });

  it('保存公网地址失败时只给中性提示，不回显端点名与内部错误', async () => {
    mockSaveMobilePublicUrl.mockRejectedValueOnce(
      new Error('Unprocessable Entity 422 (/api/settings/mobile/public-url) axios')
    );

    renderPanel();

    await waitFor(() => {
      expect(screen.getByPlaceholderText(PUBLIC_URL_PLACEHOLDER)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByPlaceholderText(PUBLIC_URL_PLACEHOLDER), {
      target: { value: 'https://my-novel.example.org' },
    });
    fireEvent.click(screen.getByRole('button', { name: /保\s*存/ }));

    await waitFor(() => {
      expect(document.body.textContent).toContain('保存未成功');
    });

    const text = document.body.textContent || '';
    expect(text).not.toContain('/api/');
    expect(text).not.toContain('axios');
    expect(text).not.toContain('status code');
    expect(text).not.toContain('422');
  });

  it('不展示硬编码房间 ID，在线设备数取后端返回值而非前端连接数', async () => {
    const payload = networkPayload('https://my-novel.cpolar.top');
    payload.roomId = 'room_9f3c2a';
    payload.deviceCount = 2;
    payload.connectedDevices = [
      { id: 'dev_iphone_1', type: 'mobile', name: 'iPhone 15 Pro', connectedAt: '2026-10-20T18:00:00Z', latencyMs: 14 },
      { id: 'dev_ipad_2', type: 'mobile', name: 'iPad Air', connectedAt: '2026-10-20T18:01:00Z', latencyMs: 20 },
    ];
    mockGetMobileNetworkInfo.mockResolvedValue(payload);

    const { container } = renderPanel();

    await waitFor(() => {
      expect(screen.getByText('在线设备 2')).toBeInTheDocument();
    });

    // 房间 ID 是内部标识且后端也写死为常量：不得再展示
    expect(screen.queryByText(/房间 ID/)).not.toBeInTheDocument();
    expect(container.innerHTML).not.toContain('default_room');
    expect(container.innerHTML).not.toContain('room_9f3c2a');
  });

  it('界面上不出现厂商名与二进制代号（含教程弹窗）', async () => {
    const { container } = renderPanel();

    await waitFor(() => {
      expect(screen.getByText('远程访问与多端同屏')).toBeInTheDocument();
    });

    expect(container.innerHTML.toLowerCase()).not.toContain('cloudflare');
    expect(container.innerHTML.toLowerCase()).not.toContain('cloudflared');
    expect(container.innerHTML.toLowerCase()).not.toContain('trycloudflare');

    fireEvent.click(screen.getByRole('button', { name: /公网内网穿透配置教程/ }));
    await waitFor(() => {
      expect(screen.getByText('公网远程访问配置指引')).toBeInTheDocument();
    });

    const bodyHtml = document.body.innerHTML.toLowerCase();
    expect(bodyHtml).not.toContain('cloudflare');
    expect(bodyHtml).not.toContain('cloudflared');
    expect(bodyHtml).not.toContain('trycloudflare');
  });

  it('未填写域名时连通测试按钮不可点击（不会发出无目标的探测请求）', async () => {
    mockGetMobileNetworkInfo.mockResolvedValue(networkPayload(''));
    renderPanel();

    await waitFor(() => {
      expect(screen.getByPlaceholderText(PUBLIC_URL_PLACEHOLDER)).toBeInTheDocument();
    });

    const testBtn = screen.getByRole('button', { name: /连通测试/ });
    expect(testBtn).toBeDisabled();
    fireEvent.click(testBtn);
    expect(mockTestMobileUrlConnectivity).not.toHaveBeenCalled();
  });

  it('停止公网隧道后 PIN 与公网二维码一起消失（不留一个已作废的 PIN）', async () => {
    const runningPayload: any = tunnelPayload({ installed: true, running: true, url: 'https://alpha-beta.trycloudflare.com', pin: 'AB12CD' });
    runningPayload.lanRemoteEnabled = false;
    runningPayload.lanListening = false;
    runningPayload.customPublicUrl = '';
    runningPayload.publicUrl = '';
    const stoppedPayload: any = tunnelPayload({ installed: true, running: false, pin: 'ZZ99YY' });
    stoppedPayload.lanRemoteEnabled = false;
    stoppedPayload.lanListening = false;
    stoppedPayload.customPublicUrl = '';
    stoppedPayload.publicUrl = '';
    mockGetMobileNetworkInfo.mockResolvedValueOnce(runningPayload).mockResolvedValue(stoppedPayload);
    mockStopTunnel.mockResolvedValue({ success: true, msg: 'stopped' });

    const { container } = renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/安全 PIN: AB12CD/)).toBeInTheDocument();
    });
    expect(document.querySelectorAll('canvas').length).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /停止公网隧道/ }));

    await waitFor(() => {
      expect(mockStopTunnel).toHaveBeenCalled();
    });
    await waitFor(() => {
      expect(screen.queryByText(/安全 PIN/)).not.toBeInTheDocument();
    });

    // 隧道已关：PIN 数字不该留在界面上，公网二维码退回"未开启"占位
    expect(container.textContent).not.toContain('AB12CD');
    expect(document.querySelectorAll('canvas').length).toBe(0);
    expect(screen.getByText(WAN_EMPTY_HINT)).toBeInTheDocument();
  });

  it('「随启动自动开启」保存失败时开关回到原状态（不做乐观更新）', async () => {
    mockGetMobileNetworkInfo.mockResolvedValue(tunnelPayload({ installed: true, running: false }));
    mockSetTunnelAutoStart.mockRejectedValue(new Error('500 auto-start'));

    renderPanel();

    const autoSwitch = await screen.findByRole('switch', { name: '随启动自动开启公网直连' });
    expect(autoSwitch).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(autoSwitch);

    await waitFor(() => {
      expect(document.body.textContent).toContain('设置未保存成功');
    });

    // 后端没保存成功：开关必须还在原位，也不能报"已开启"
    expect(screen.getByRole('switch', { name: '随启动自动开启公网直连' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
    expect(mockSetTunnelAutoStart).toHaveBeenCalledWith(true);
    expect(document.body.textContent).not.toContain('已开启：每次启动自动建立公网直连');
  });

  it('手机没接入时不声称"可实时观看"，只显示等待手机连接', async () => {
    const payload: any = networkPayload('https://my-novel.cpolar.top');
    payload.connectedDevices = [];
    payload.deviceCount = 0;
    mockGetMobileNetworkInfo.mockResolvedValue(payload);

    renderPanel();

    const streamSwitch = await screen.findByRole('switch', { name: '实时屏幕推流' });
    fireEvent.click(streamSwitch);

    // 无设备接入时同屏状态卡不渲染（B19），只以采集态为准
    await waitFor(() => {
      expect(useMobileSyncStore.getState().isScreenSharing).toBe(true);
    });
    expect(useMobileSyncStore.getState().isScreenSharing).toBe(true);
    expect(document.body.textContent).not.toContain('可实时观看');
    expect(document.body.textContent).not.toContain('手机端可在同屏页实时观看');
  });

  it('信令已连接时顶部 Tag 不给点击手，也不再声称「点击可手动重连」', async () => {
    const originalConnect = useMobileSyncStore.getState().connect;
    const connectSpy = vi.fn((...args: any[]) => (originalConnect as any)(...args));
    useMobileSyncStore.setState({ connect: connectSpy as any });

    try {
      renderPanel();

      await waitFor(() => {
        expect(useMobileSyncStore.getState().connected).toBe(true);
      });
      const onlineTag = await screen.findByText('● 已连接');

      connectSpy.mockClear();
      fireEvent.click(onlineTag);

      // 已连接时点它不应该产生任何重连动作
      expect(connectSpy).not.toHaveBeenCalled();
      expect(document.body.textContent).not.toContain('点击可手动重连');
      expect((onlineTag as HTMLElement).style.cursor).not.toBe('pointer');
    } finally {
      useMobileSyncStore.setState({ connect: originalConnect });
    }
  });

  it('本机没有公网直连组件时入口常驻：明示未下载 + 去一键补齐，不给必失败的开启按钮', async () => {
    mockGetMobileNetworkInfo.mockResolvedValue(tunnelPayload({ installed: false, running: false }));

    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/公网访问（4G\/5G 直连）/)).toBeInTheDocument();
    });

    expect(screen.queryByRole('button', { name: /一键开启公网直连/ })).not.toBeInTheDocument();
    expect(screen.getByText(/未下载 · 公网直连组件/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /去一键补齐（约 53 MB）/ })).toBeInTheDocument();

    // 连教程弹窗里也不许再承诺这个入口
    fireEvent.click(screen.getByRole('button', { name: /公网内网穿透配置教程/ }));
    await waitFor(() => {
      expect(screen.getByText('公网远程访问配置指引')).toBeInTheDocument();
    });
    expect(document.body.textContent).not.toContain('一键开启公网直连');
  });

  it('副标题不再承诺「反向遥控」（本面板没有遥控控件）', async () => {
    const { container } = renderPanel();

    await waitFor(() => {
      expect(screen.getByText('远程访问与多端同屏')).toBeInTheDocument();
    });

    expect(container.textContent).not.toContain('反向遥控');
    expect(container.textContent).toContain('设备在线状态');
  });

  it('章节正文变化后字数会重新广播，不再等到换页才更新', async () => {
    mockGetMobileNetworkInfo.mockResolvedValue(networkPayload(''));

    useNovelStore.setState({
      currentChapter: { id: 'ch_1', title: '第一章', content: 'x'.repeat(1200) } as any,
    });

    renderPanel();

    fireEvent.click(await screen.findByRole('button', { name: '展开' }));
    await waitFor(() => {
      expect(document.body.textContent).toContain('1200 字');
    });

    act(() => {
      useNovelStore.setState({
        currentChapter: { id: 'ch_1', title: '第一章', content: 'x'.repeat(1580) } as any,
      });
    });

    await waitFor(
      () => {
        expect(document.body.textContent).toContain('1580 字');
      },
      { timeout: 3000 },
    );
  });

  it('设备名单走信令推送（DEVICE_JOINED / DEVICE_LEFT），不再只能等刷新', async () => {
    mockGetMobileNetworkInfo.mockResolvedValue(networkPayload(''));

    renderPanel();

    await waitFor(() => {
      expect(screen.getByText('在线设备 1')).toBeInTheDocument();
    });
    // 收到推送之前，如实标注这是上次刷新时的快照
    expect(screen.getByText('上次刷新时的状态')).toBeInTheDocument();

    act(() => {
      MockWS.last!.onmessage({
        data: JSON.stringify({
          type: 'DEVICE_JOINED',
          device: { id: 'dev_pixel', type: 'mobile', name: 'Pixel 8', connected_at: '2026-10-21T10:00:00Z' },
          device_count: 2,
        }),
      });
    });

    await waitFor(() => {
      expect(screen.getByText('在线设备 2')).toBeInTheDocument();
    });
    expect(screen.queryByText('上次刷新时的状态')).not.toBeInTheDocument();

    act(() => {
      MockWS.last!.onmessage({
        data: JSON.stringify({ type: 'DEVICE_LEFT', device_id: 'dev_pixel', device_count: 1 }),
      });
    });

    await waitFor(() => {
      expect(screen.getByText('在线设备 1')).toBeInTheDocument();
    });
  });

  it('局域网远程默认关闭时不展示二维码，开启后才生成并调用后端', async () => {
    const payload: any = networkPayload('');
    payload.lanRemoteEnabled = false;
    payload.lanListening = false;
    mockGetMobileNetworkInfo.mockResolvedValue(payload);
    mockSetLanRemote.mockResolvedValue({ lanRemoteEnabled: true, lanListening: true, lanPort: 18766, pin: 'AB12CD' });

    renderPanel();

    await waitFor(() => {
      expect(screen.getByText(/先开启上方「局域网远程」/)).toBeInTheDocument();
    });
    expect(document.querySelectorAll('canvas').length).toBe(0);
    expect(document.body.textContent).not.toContain('http://192.168.5.8:18766/mobile');

    fireEvent.click(screen.getByRole('switch', { name: '开启局域网远程' }));

    await waitFor(() => {
      expect(mockSetLanRemote).toHaveBeenCalledWith(true);
    });
    await waitFor(() => {
      expect(document.body.textContent).toContain('http://192.168.5.8:18766/mobile?pin=AB12CD');
    });
    expect(document.querySelectorAll('canvas').length).toBe(1);
  });

  it('同步/镜像/远控开关默认关，拨动后写后端才翻状态', async () => {
    mockUpdateMobileSyncFeatures.mockResolvedValue({
      syncEnabled: true, screenMirrorEnabled: false, allowRemoteControl: false,
    });
    renderPanel();

    const syncSwitch = await screen.findByRole('switch', { name: '实时同步' });
    expect(syncSwitch).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByRole('switch', { name: '屏幕镜像' })).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByRole('switch', { name: '远程控制' })).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(syncSwitch);
    await waitFor(() => {
      expect(mockUpdateMobileSyncFeatures).toHaveBeenCalledWith({ syncEnabled: true });
    });
    await waitFor(() => {
      expect(screen.getByRole('switch', { name: '实时同步' })).toHaveAttribute('aria-checked', 'true');
    });
  });

  it('自建域名可清除，清除后公网二维码消失', async () => {
    mockSaveMobilePublicUrl.mockResolvedValue('');
    renderPanel();

    await waitFor(() => {
      expect(screen.getByText('https://my-novel.cpolar.top/mobile')).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('button', { name: /清除域名/ }));

    await waitFor(() => {
      expect(mockSaveMobilePublicUrl).toHaveBeenCalledWith('');
    });
    await waitFor(() => {
      expect(screen.queryByText('https://my-novel.cpolar.top/mobile')).not.toBeInTheDocument();
    });
  });

  it('状态轮询：5 秒后自动重新拉取网络状态', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderPanel();
      await waitFor(() => {
        expect(mockGetMobileNetworkInfo).toHaveBeenCalledTimes(1);
      });
      await act(async () => {
        vi.advanceTimersByTime(5100);
      });
      await waitFor(() => {
        expect(mockGetMobileNetworkInfo.mock.calls.length).toBeGreaterThanOrEqual(2);
      });
    } finally {
      vi.useRealTimers();
    }
  });
});
