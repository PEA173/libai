/**
 * 手机访问与实时同屏配置面板 (MobileSyncSection)
 *
 * 提供：
 * 1. 局域网智能探测与专属二维码（多网卡切换、秒开低延迟）
 * 2. 公网隧道与外部访问地址配置（支持 Cloudflare Tunnel / cpolar / 自定义公网域名）
 * 3. 实时同屏控制台（信令状态、同屏推流、设备在线大盘）
 */
import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Card,
  Row,
  Col,
  Typography,
  Space,
  Tag,
  Button,
  Input,
  Select,
  QRCode,
  Tooltip,
  Alert,
  Switch,
  Modal,
  App,
  Divider,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  QrcodeOutlined,
  WifiOutlined,
  GlobalOutlined,
  CopyOutlined,
  SyncOutlined,
  DesktopOutlined,
} from '@ant-design/icons';
import { Icon } from '@/design-system/icons';
import {
  getMobileNetworkInfo,
  saveMobilePublicUrl,
  testMobileUrlConnectivity,
  startTunnel,
  stopTunnel,
  updateTunnelPin,
  savePreferredIp,
  setTunnelAutoStart,
  setLanRemote,
  updateMobileSyncFeatures,
  type NetworkIpInfo,
} from '@/api/mobileSync';
import { useMobileSyncStore } from '@/stores/useMobileSyncStore';
import { useNovelStore } from '@/stores/useNovelStore';
import { useLocation, useNavigate } from 'react-router-dom';

const { Title, Text, Paragraph } = Typography;

/**
 * 临时隧道域名（每次开启随机分配、隧道关闭即被后端抹除）
 * 不能作为固定公网直达目标，也不该出现在任何用户可见文案里。
 */
const EPHEMERAL_TUNNEL_HOST = 'trycloudflare.com';

function isEphemeralTunnelUrl(url: string): boolean {
  return url.includes(EPHEMERAL_TUNNEL_HOST);
}

/** 只有真的拿到了 HTTP 状态码才展示；拿不到就什么都不显示（不许编 200） */
function formatStatusSuffix(statusCode?: number): string {
  return typeof statusCode === 'number' && statusCode > 0 ? `（HTTP ${statusCode}）` : '';
}

export function MobileSyncSection() {
  const { message } = App.useApp();
  const [, setLoading] = useState(false);
  const [showDashboard, setShowDashboard] = useState(false);
  const [ips, setIps] = useState<NetworkIpInfo[]>([]);
  const [selectedIp, setSelectedIp] = useState<string>('');
  const [frontendPort, setFrontendPort] = useState<number>(5200);
  const [lanPort, setLanPort] = useState<number>(5200);
  const [publicUrlInput, setPublicUrlInput] = useState<string>('');
  const [savedPublicUrl, setSavedPublicUrl] = useState<string>('');
  const [testingUrl, setTestingUrl] = useState(false);
  const [savingPublicUrl, setSavingPublicUrl] = useState(false);
  const [tunnelModalOpen, setTunnelModalOpen] = useState(false);
  const [tunnelRunning, setTunnelRunning] = useState(false);
  const [tunnelUrl, setTunnelUrl] = useState('');
  const [tunnelPin, setTunnelPin] = useState('');
  const [tunnelInstalled, setTunnelInstalled] = useState(false);
  const [tunnelLoading, setTunnelLoading] = useState(false);
  const [autoStartTunnel, setAutoStartTunnel] = useState(false);
  const [autoStartSaving, setAutoStartSaving] = useState(false);
  const [lanEnabled, setLanEnabled] = useState(false);
  const [lanListening, setLanListening] = useState(false);
  const [lanSaving, setLanSaving] = useState(false);
  const [features, setFeatures] = useState({ syncEnabled: false, screenMirrorEnabled: false, allowRemoteControl: false });
  const [featureSaving, setFeatureSaving] = useState<string>('');
  const publicUrlDirtyRef = useRef(false);

  const {
    connected,

    connect,
    isScreenSharing,
    setIsScreenSharing,
    sendScreenFrame,
    currentPath,
    chapterTitle,
    wordCount,
    connectedDevices,
    deviceListLive,
  } = useMobileSyncStore();

  const location = useLocation();
  const navigate = useNavigate();
  const screenCaptureIntervalRef = useRef<any>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);

  // 初始化加载网络信息并尝试建立 PC 端 WebSocket
  const loadNetwork = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const data = await getMobileNetworkInfo();
      const validIps = data.ips || [];
      setIps(validIps);
      const nextFrontendPort = data.frontendPort || 5200;
      setFrontendPort(nextFrontendPort);
      if (data.lanPort) setLanPort(data.lanPort);
      setLanEnabled(!!data.lanRemoteEnabled);
      setLanListening(!!data.lanListening);
      setFeatures({
        syncEnabled: !!data.syncEnabled,
        screenMirrorEnabled: !!data.screenMirrorEnabled,
        allowRemoteControl: !!data.allowRemoteControl,
      });
      setAutoStartTunnel(!!data.autoStartTunnel);
      // 设备名单先用后端快照垫底；之后的 DEVICE_JOINED / DEVICE_LEFT 才把它变成实时
      useMobileSyncStore.getState().seedDevices(data.connectedDevices);

      // 自动优选并锁定真实局域网 IP（优先使用之前保存的偏好或后端推荐的真实 Wi-Fi）
      const storedPref = localStorage.getItem('preferred_mobile_ip');
      const preferredCandidate = storedPref && validIps.some((i: any) => i.ip === storedPref)
        ? storedPref
        : (data.preferredIp && validIps.some((i: any) => i.ip === data.preferredIp) ? data.preferredIp : null);
      const chosenIp = preferredCandidate || data.primaryIp || (validIps[0]?.ip ?? '127.0.0.1');
      setSelectedIp(chosenIp);

      // 自建域名只认 customPublicUrl，隧道临时地址绝不覆盖它；
      // 轮询刷新时不冲掉用户正在输入的内容
      const customUrl = data.customPublicUrl ?? data.publicUrl ?? '';
      setSavedPublicUrl(customUrl);
      if (!publicUrlDirtyRef.current) setPublicUrlInput(customUrl);
      if (data.tunnel) {
        setTunnelRunning(data.tunnel.running);
        setTunnelUrl(data.tunnel.url || '');
        if (data.tunnel.pin) setTunnelPin(data.tunnel.pin);
        setTunnelInstalled(data.tunnel.installed);
      }
    } catch (e: any) {
      console.warn('[MobileSync] 加载网络信息异常:', e);
      if (!silent) message.error('暂时读不到本机网络配置，请稍后再试');
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadNetwork();
    connect('pc', '电脑端工作台');
  }, [loadNetwork, connect]);

  // 隧道/局域网状态定时刷新：断线重连、地址变化、PIN 轮换后界面不过期
  useEffect(() => {
    const timer = setInterval(() => { void loadNetwork(true); }, 5000);
    return () => clearInterval(timer);
  }, [loadNetwork]);

  // 路由变化 + 章节本身（标题/正文）变化都要广播，否则字数与章节名只在换页时才刷新
  useEffect(() => {
    let debounceTimer: ReturnType<typeof setTimeout> | null = null;

    const pushSnapshot = () => {
      const novelStore = useNovelStore.getState();
      const currentNovel = novelStore.currentNovel;
      const currentChapter = novelStore.currentChapter;
      useMobileSyncStore.getState().broadcastState({
        currentPath: location.pathname,
        novelId: currentNovel?.id ? String(currentNovel.id) : null,
        chapterId: currentChapter?.id ? String(currentChapter.id) : null,
        chapterTitle: currentChapter?.title || (currentNovel ? `《${currentNovel.title}》` : '书架主页'),
        wordCount: currentChapter?.content ? currentChapter.content.length : 0,
      });
    };

    pushSnapshot();
    const unsubscribe = useNovelStore.subscribe(() => {
      if (debounceTimer) clearTimeout(debounceTimer);
      debounceTimer = setTimeout(pushSnapshot, 600);
    });

    return () => {
      if (debounceTimer) clearTimeout(debounceTimer);
      unsubscribe();
    };
  }, [location.pathname]);

  // 离开面板就停掉采帧与本机屏幕捕获，别留后台定时器
  useEffect(() => {
    return () => {
      if (screenCaptureIntervalRef.current) {
        clearInterval(screenCaptureIntervalRef.current);
        screenCaptureIntervalRef.current = null;
      }
      if (mediaStreamRef.current) {
        mediaStreamRef.current.getTracks().forEach((track) => track.stop());
        mediaStreamRef.current = null;
      }
    };
  }, []);

  // 手机端是否真的挂在信令中枢上（来自后端推送的设备名单，而不是我们自己点的开关）
  const mobileDeviceCount = React.useMemo(
    () => connectedDevices.filter((device) => device.type === 'mobile').length,
    [connectedDevices]
  );

  // 计算局域网访问地址（一码直达手机同屏与工作区，自动携带安全 PIN 免手输）
  const lanUrl = React.useMemo(() => {
    const hostIp = selectedIp || '127.0.0.1';
    // 优先使用后端返回的静态托管端口（8000，已打包并预压缩），避免手机端直连 Vite 开发服拉取数百个未打包模块
    const port = String(lanPort || window.location.port || frontendPort);
    const pinParam = tunnelPin ? `?pin=${encodeURIComponent(tunnelPin)}` : '';
    return `http://${hostIp}:${port}/mobile${pinParam}`;
  }, [selectedIp, lanPort, frontendPort, tunnelPin]);

  // 计算公网访问地址（一码直达手机同屏与工作区，带安全 PIN 认证）
  const wanUrl = React.useMemo(() => {
    // 优先：若快速隧道正在运行，必须使用当前活跃的隧道域名（PIN 只在隧道活着时随地址下发）
    if (tunnelRunning && tunnelUrl) {
      const cleanBase = tunnelUrl.endsWith('/') ? tunnelUrl.slice(0, -1) : tunnelUrl;
      const pinParam = tunnelPin ? `?pin=${encodeURIComponent(tunnelPin)}` : '';
      return `${cleanBase}/mobile${pinParam}`;
    }
    // 其次：若用户配置了第三方自建穿透域名且非已失效的临时域名，可以使用（同样带 PIN）
    if (savedPublicUrl && !isEphemeralTunnelUrl(savedPublicUrl)) {
      const cleanBase = savedPublicUrl.endsWith('/') ? savedPublicUrl.slice(0, -1) : savedPublicUrl;
      const pinParam = tunnelPin ? `?pin=${encodeURIComponent(tunnelPin)}` : '';
      return `${cleanBase}/mobile${pinParam}`;
    }
    return '';
  }, [tunnelRunning, tunnelUrl, savedPublicUrl, tunnelPin]);

  const handleToggleTunnel = async () => {
    setTunnelLoading(true);
    try {
      if (tunnelRunning) {
        const res = await stopTunnel();
        if (res.success) {
          // 隧道已关：临时地址作废、PIN 已轮换；自建域名不受影响。
          // 重新拉一次状态拿到轮换后的 PIN，局域网二维码随之更新。
          setTunnelRunning(false);
          setTunnelUrl('');
          setTunnelPin('');
          void loadNetwork(true);
          message.success('公网直连已关闭');
        } else {
          console.warn('[MobileSync] 关闭公网直连失败:', res?.msg);
          message.error('未能关闭公网直连，请稍后再试');
        }
      } else {
        message.loading({ content: '正在建立公网直连（约 3-5 秒）...', key: 'tunnel_op', duration: 0 });
        const res = await startTunnel(frontendPort);
        message.destroy('tunnel_op');
        if (res.success && res.url) {
          setTunnelRunning(true);
          setTunnelUrl(res.url);
          if (res.pin) setTunnelPin(res.pin);
          message.success('公网直连已开启！手机或平板扫码即可访问');
        } else {
          console.warn('[MobileSync] 开启公网直连失败:', res?.msg);
          message.error(
            /未检测到|一键补齐/.test(res?.msg ?? '')
              ? '公网直连组件还没下载，请到「本地推理引擎 → 可选引擎」一键补齐（约 53 MB）'
              : '未能开启公网直连，请稍后再试',
          );
        }
      }
    } catch (e: any) {
      message.destroy('tunnel_op');
      console.warn('[MobileSync] 公网直连操作异常:', e);
      message.error('公网直连操作未完成，请稍后再试');
    } finally {
      setTunnelLoading(false);
    }
  };

  const handleRefreshPin = async () => {
    try {
      const res = await updateTunnelPin();
      if (res?.pin) {
        setTunnelPin(res.pin);
        message.success('安全访问 PIN 已更新，旧 PIN 立即失效');
      } else {
        message.error('PIN 更新没得到后端确认，旧 PIN 可能还有效，请重试');
      }
    } catch (e: any) {
      console.warn('[MobileSync] 更新安全 PIN 失败:', e);
      message.error('更新安全 PIN 失败，请稍后再试');
    }
  };

  // 复制文本快捷方式
  // 用户切换并持久化偏好 IP（免除每次手动点选）
  const handleSelectIp = async (ip: string) => {
    setSelectedIp(ip);
    localStorage.setItem('preferred_mobile_ip', ip);
    try {
      await savePreferredIp(ip);
      message.success(`已锁定偏好网络: ${ip}，后续无需重复选择`);
    } catch {
      message.warning('偏好网络只记在了这台电脑的浏览器里，后端没存上，换设备还要重选');
    }
  };

  // 设置随服务自动开启公网直连
  // 先把设置写到后端，成功后才翻开关；失败则开关保持原状（不做乐观更新）
  const handleToggleAutoStart = async (checked: boolean) => {
    if (autoStartSaving) return;
    setAutoStartSaving(true);
    try {
      await setTunnelAutoStart(checked);
      setAutoStartTunnel(checked);
      message.success(checked ? '已开启：每次启动自动建立公网直连' : '已关闭随启动自动开启公网直连');
    } catch (e: any) {
      console.warn('[MobileSync] 保存随启动自动开启开关失败:', e);
      message.error('设置未保存成功，请稍后再试');
    } finally {
      setAutoStartSaving(false);
    }
  };

  // 局域网远程开关：先写后端成功才翻状态；关闭后 PIN 轮换、旧二维码失效
  const handleToggleLan = async (checked: boolean) => {
    if (lanSaving) return;
    setLanSaving(true);
    try {
      const res = await setLanRemote(checked);
      if (res.lanRemoteEnabled !== checked) {
        throw new Error(checked ? '局域网远程没开起来' : '局域网远程没关掉');
      }
      setLanEnabled(res.lanRemoteEnabled);
      setLanListening(res.lanListening);
      if (res.lanPort) setLanPort(res.lanPort);
      if (res.pin) setTunnelPin(res.pin);
      if (!checked) void loadNetwork(true);
      message.success(checked ? '局域网远程已开启，扫码即可连接' : '局域网远程已关闭，旧二维码已失效');
    } catch (e: any) {
      console.warn('[MobileSync] 局域网远程开关失败:', e);
      message.error('局域网远程操作未完成，请稍后再试');
    } finally {
      setLanSaving(false);
    }
  };

  // 同步/镜像/远控开关：默认关，后端保存成功才翻状态，运行时真消费
  const handleToggleFeature = async (key: keyof typeof features, checked: boolean) => {
    if (featureSaving) return;
    setFeatureSaving(key);
    try {
      const saved = await updateMobileSyncFeatures({ [key]: checked });
      if (saved) setFeatures((prev) => ({ ...prev, ...saved }));
      // 镜像权限关掉时后端会丢帧：正在推流就同步停掉，不留「开着却发不出去」的假状态
      if (key === 'screenMirrorEnabled' && !checked && isScreenSharing) {
        await toggleScreenSharing(false);
        message.info('屏幕镜像权限已关闭，实时推流已一并停止');
      }
    } catch (e: any) {
      console.warn('[MobileSync] 同步开关保存失败:', e);
      message.error('设置未保存成功，请稍后再试');
    } finally {
      setFeatureSaving('');
    }
  };

  const handleCopy = (text: string, label: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text).then(() => {
      message.success(`${label}已复制到剪贴板`);
    }).catch(() => {
      message.error('复制失败，请手动选取复制');
    });
  };


  // 保存公网地址
  const handleSavePublicUrl = async (value?: string) => {
    const target = value ?? publicUrlInput;
    setSavingPublicUrl(true);
    try {
      const saved = await saveMobilePublicUrl(target);
      publicUrlDirtyRef.current = false;
      setSavedPublicUrl(saved);
      setPublicUrlInput(saved);
      if (isEphemeralTunnelUrl(saved)) {
        // 后端在关闭隧道时会主动抹除这类临时地址，保存了也不会生效 —— 不能报成功
        message.warning(
          tunnelInstalled
            ? '这个地址是临时的，隧道一关就失效，不能作为固定公网目标；请改用上方「一键开启公网直连」'
            : '这个地址是临时的，隧道一关就失效，不能作为固定公网目标；请填你自己固定的公网域名',
        );
      } else {
        message.success(saved ? '公网直达地址已更新' : '公网直达地址已清除');
      }
    } catch (e: any) {
      console.warn('[MobileSync] 保存公网地址失败:', e);
      message.error('保存未成功，请稍后再试');
    } finally {
      setSavingPublicUrl(false);
    }
  };

  // 测试公网连通性
  const handleTestPublicUrl = async () => {
    const target = publicUrlInput.trim();
    if (!target) {
      message.warning('请先填写要测试的公网地址');
      return;
    }
    if (isEphemeralTunnelUrl(target)) {
      message.info(
        tunnelInstalled
          ? '这个地址是临时分配的，隧道关闭后即失效；请直接点上方「一键开启公网直连」，无需手动填写'
          : '这个地址是临时分配的，隧道关闭后即失效；请填入你自己固定的公网域名',
      );
      return;
    }
    setTestingUrl(true);
    try {
      const res = await testMobileUrlConnectivity(target);
      if (res.reachable) {
        message.success(`连通测试通过！延迟 ${res.latencyMs}ms${formatStatusSuffix(res.statusCode)}`);
      } else {
        console.warn('[MobileSync] 连通测试未通过:', res.msg);
        message.error('暂时连不上这个地址，请稍后再试');
      }
    } catch (e: any) {
      console.warn('[MobileSync] 测试连通性失败:', e);
      message.error('连通测试未完成，请稍后再试');
    } finally {
      setTestingUrl(false);
    }
  };

  // 检测当前活跃公网隧道的网络连通性
  const handleTestTunnelUrl = async (url: string) => {
    if (!url) return;
    setTestingUrl(true);
    message.loading({ content: '正在检测公网连通性...', key: 'tunnel_ping', duration: 0 });
    try {
      const res = await testMobileUrlConnectivity(url);
      message.destroy('tunnel_ping');
      if (res.reachable) {
        message.success(`公网通道畅通！延迟 ${res.latencyMs}ms${formatStatusSuffix(res.statusCode)}`);
      } else {
        console.warn('[MobileSync] 公网通道检测未通过:', res.msg);
        message.warning('公网通道暂时没有响应，请稍后再试');
      }
    } catch (e: any) {
      message.destroy('tunnel_ping');
      console.warn('[MobileSync] 公网通道检测异常:', e);
      message.error('公网通道检测未完成，请稍后再试');
    } finally {
      setTestingUrl(false);
    }
  };

  // 屏幕共享推流开关（WebRTC / Canvas 抓帧推给手机实现"实时同屏"）
  const toggleScreenSharing = async (checked: boolean) => {
    if (checked && !features.screenMirrorEnabled) {
      // 推流与镜像权限是同一件事的两半：权限关着时后端丢帧，开推流只会假装在推。
      // 先把权限打开（明示），失败就不开推流。
      try {
        const saved = await updateMobileSyncFeatures({ screenMirrorEnabled: true });
        if (saved) setFeatures((prev) => ({ ...prev, ...saved }));
        message.info('已一并开启下方「屏幕镜像」权限（关掉它会同时停推流）');
      } catch {
        message.error('屏幕镜像权限没打开，推流未开启，请稍后再试');
        return;
      }
    }
    if (!checked) {
      if (screenCaptureIntervalRef.current) {
        clearInterval(screenCaptureIntervalRef.current);
        screenCaptureIntervalRef.current = null;
      }
      if (mediaStreamRef.current) {
        mediaStreamRef.current.getTracks().forEach((track) => track.stop());
        mediaStreamRef.current = null;
      }
      setIsScreenSharing(false);
      message.info('已停止屏幕推流');
      return;
    }

    try {
      // 请求浏览器屏幕捕获
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: 15, width: { max: 1280 } },
        audio: false,
      });
      mediaStreamRef.current = stream;

      const video = document.createElement('video');
      video.srcObject = stream;
      video.muted = true;
      video.playsInline = true;
      await video.play();
      // 等首帧真正可绘制再开始采帧；没等到就采只会采出纯色空白帧
      await new Promise<void>((resolve) => {
        if (video.readyState >= 2 && video.videoWidth > 0) return resolve();
        const done = () => resolve();
        video.addEventListener('loadeddata', done, { once: true });
        setTimeout(done, 3000);
      });

      const canvas = document.createElement('canvas');
      const ctx = canvas.getContext('2d');

      setIsScreenSharing(true);
      // 只有手机端确实挂在信令中枢上，才敢说"可实时观看"；否则只能说还在等手机接入
      if (mobileDeviceCount > 0) {
        message.success(`已开启实时同屏推流，${mobileDeviceCount} 台手机已在线，可实时观看电脑画面`);
      } else {
        message.info('已开始采集屏幕，正在等待手机接入；手机接入后画面会自动推过去');
      }

      // 周期性截帧并通过 WebSocket 广播给远端设备
      let frameCounter = 0;
      let blankStreak = 0;
      screenCaptureIntervalRef.current = setInterval(() => {
        if (!video.videoWidth || !video.videoHeight || !ctx || video.readyState < 2) return;
        const track = stream.getVideoTracks()[0];
        if (!track || track.readyState !== 'live' || track.muted) {
          // 捕获源没了/被系统静音：停推并明示，不继续发纯色空白帧
          void toggleScreenSharing(false);
          message.warning('屏幕捕获已中断，实时推流已停止；请重新开启并选择要共享的窗口');
          return;
        }
        frameCounter++;
        // 性能流畅度优化：当暂无移动/远端设备在线时，降频至 1 秒 1 帧节约资源
        if (mobileDeviceCount === 0 && frameCounter % 5 !== 0) {
          return;
        }
        // 宽度上限 840px，jpeg 质量 0.52，体积缩减 70% 以上，实现超低延迟流畅推流
        const targetWidth = Math.min(840, video.videoWidth);
        const targetHeight = Math.round((targetWidth * video.videoHeight) / video.videoWidth);
        if (canvas.width !== targetWidth || canvas.height !== targetHeight) {
          canvas.width = targetWidth;
          canvas.height = targetHeight;
        }
        ctx.drawImage(video, 0, 0, targetWidth, targetHeight);
        // 空白/纯色帧检测：抽样像素几乎无变化视为坏帧，不发送（远程端保留上一帧不闪）；
        // 连续坏帧说明捕获源不对，自动停推明示，而不是让画面不断变色闪烁。
        try {
          const sample = ctx.getImageData(0, 0, targetWidth, targetHeight).data;
          let min = 255; let max = 0;
          for (let i = 0; i < sample.length; i += 4096) {
            const v = sample[i];
            if (v < min) min = v;
            if (v > max) max = v;
          }
          if (max - min < 8) {
            blankStreak++;
            if (blankStreak >= 15) {
              void toggleScreenSharing(false);
              message.warning('采到的画面是空白的，实时推流已自动停止；请重新开启并选择梨白窗口，不要选空白桌面');
            }
            return;
          }
          blankStreak = 0;
        } catch { /* 抽样失败不阻断推流 */ }
        const base64 = canvas.toDataURL('image/jpeg', 0.52);
        sendScreenFrame(base64);
      }, 200); // 5 FPS 节能平衡流

      // 监听用户点击浏览器原生的"停止共享"
      stream.getVideoTracks()[0].onended = () => {
        toggleScreenSharing(false);
      };
    } catch (err: any) {
      console.error('[MobileSync] 开启屏幕共享失败:', err);
      message.warning('未开启屏幕共享（或已取消授权）');
      setIsScreenSharing(false);
    }
  };

  // 推流状态只报能证明的部分：没有手机挂在信令上就只是"在等"，
  const streamStateLabel = !isScreenSharing
    ? '未推流'
    : !features.screenMirrorEnabled
      ? '屏幕镜像权限已关，画面发不出去'
    : !connected
      ? '信令未连接，画面发不出去'
      : mobileDeviceCount > 0
        ? '手机端可实时观看'
        : '等待手机连接';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
      {/* 顶部总览状态栏 */}
      <Card
        size="small"
        style={{
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 'var(--ds-radius-small)',
        }}
        styles={{ body: { padding: '16px 20px' } }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <div
              style={{
                width: 40,
                height: 40,
                borderRadius: 'var(--ds-radius-small)',
                background: 'var(--ds-info-bg)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: 'var(--ds-accent)',
              }}
            >
              <Icon name="smartphone" size={24} />
            </div>
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <Title level={5} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>
                  远程访问与多端同屏
                </Title>
                {connected ? (
                  // 已在线的信令通道没有"重连"这回事（store 会直接 early-return），所以不给点击手
                  <Tag color="success">● 已连接</Tag>
                ) : (
                  <Tooltip title="点击重新连接">
                    <Tag
                      color="warning"
                      style={{ cursor: 'pointer' }}
                      onClick={() => connect('pc', '电脑端工作台')}
                    >
                      ○ 连接中...（点击重连）
                    </Tag>
                  </Tooltip>
                )}
              </div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                支持局域网秒级同屏与公网穿透访问；手机、平板与电脑实时同步阅读进度、正文内容与设备在线状态
              </Text>
            </div>
          </div>

          <Space size="middle" wrap>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Text style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>实时屏幕推流：</Text>
              <Switch
                aria-label="实时屏幕推流"
                checked={isScreenSharing}
                onChange={toggleScreenSharing}
              />
            </div>
          </Space>
        </div>
      </Card>

      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
        <Button type="link" size="small" onClick={() => setTunnelModalOpen(true)} style={{ padding: 0 }}>
          公网内网穿透配置教程
        </Button>
      </div>

      {/* 双通道扫码区：局域网 + 公网 */}
      <Row gutter={[20, 20]} align="stretch">
        {/* 左侧：局域网访问（Wi-Fi 直连） */}
        <Col xs={24} lg={12} style={{ display: 'flex' }}>
          <Card
            title={
              <Space>
                <WifiOutlined style={{ color: 'var(--ds-success-500)' }} />
                <span>局域网访问（同一 Wi-Fi）</span>
                <Tag color={lanEnabled && lanListening ? 'success' : 'default'}>
                  {lanEnabled && lanListening ? '● 局域网远程已开启' : '局域网远程未开启'}
                </Tag>
              </Space>
            }
            size="small"
            style={{
              flex: 1,
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
              borderRadius: 'var(--ds-radius-small)',
              display: 'flex',
              flexDirection: 'column',
            }}
            styles={{ body: { padding: 20, flex: 1, display: 'flex', flexDirection: 'column' } }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
              <Space size={8} wrap>
                <Text style={{ fontSize: 13 }}>开启局域网远程</Text>
                <Switch
                  aria-label="开启局域网远程"
                  checked={lanEnabled}
                  loading={lanSaving}
                  disabled={lanSaving}
                  onChange={handleToggleLan}
                />
                {lanEnabled && tunnelPin && (
                  <Tag style={{ cursor: 'pointer', margin: 0 }} onClick={handleRefreshPin} title="点击更换安全 PIN">
                    安全 PIN: {tunnelPin} 🔄
                  </Tag>
                )}
              </Space>
              <Text type="secondary" style={{ fontSize: 11 }}>
                {lanEnabled ? '同一 Wi-Fi 设备扫码即可连接，关闭后旧二维码失效' : '默认关闭：开启后才对局域网开放，并自动启用 PIN 鉴权'}
              </Text>
            </div>
            <div style={{ display: 'flex', gap: 20, alignItems: 'center', flexWrap: 'wrap' }}>
              <div
                style={{
                  background: 'var(--ds-bg-container)',
                  padding: 10,
                  borderRadius: 'var(--ds-radius-control)',
                  boxShadow: 'var(--ds-shadow-sm)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                {!lanEnabled || !lanListening ? (
                  <div style={{ width: 170, height: 170, display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center', padding: 12 }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      先开启上方「局域网远程」，这里才会生成可扫码连接的二维码。
                    </Text>
                  </div>
                ) : (selectedIp || ips[0]?.ip || '').startsWith('127.') || !(selectedIp || ips[0]?.ip) ? (
                  <div style={{ width: 170, height: 170, display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center', padding: 12 }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      未检测到局域网地址，二维码暂不可用。请确认电脑已连 Wi-Fi 或网线。
                    </Text>
                  </div>
                ) : (
                  <QRCode
                    value={lanUrl}
                    size={170}
                    bordered={false}
                    errorLevel="M"
                  />
                )}
              </div>

              <div style={{ flex: 1, minWidth: 200, display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                    <Text type="secondary" style={{ fontSize: 12 }}>网络接口与 IP：</Text>
                    {ips.length <= 1 && (
                      <Tag  style={{ margin: 0, fontSize: 11 }}>✓ 自动优选 Wi-Fi</Tag>
                    )}
                  </div>
                  {ips.length <= 1 ? (
                    <div
                      style={{
                        padding: '6px 10px',
                        background: 'var(--ds-success-bg)',
                        border: '1px solid var(--ds-success-border)',
                        borderRadius: 6,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                      }}
                    >
                      <Space size={6}>
                        <WifiOutlined style={{ color: 'var(--ds-success-500)' }} />
                        <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                          {ips[0]?.name || 'WLAN'} ({selectedIp || ips[0]?.ip || '192.168.5.8'})
                        </span>
                      </Space>
                      {(selectedIp || ips[0]?.ip || '').startsWith('127.') ? (
                        <span style={{ fontSize: 11, color: 'var(--ds-warning-600)' }}>未检测到局域网地址</span>
                      ) : (
                        <span style={{ fontSize: 11, color: 'var(--ds-success-500)' }}>已自动选好</span>
                      )}
                    </div>
                  ) : (
                    <Select
                      style={{ width: '100%' }}
                      value={selectedIp}
                      onChange={handleSelectIp}
                      options={ips.map((item) => ({
                        label: `${item.name} (${item.ip})${item.isRecommended ? ' ★ 自动推荐' : ''}`,
                        value: item.ip,
                      }))}
                    />
                  )}
                </div>

                <div>
                  <Text type="secondary" style={{ fontSize: 12 }}>访问地址：</Text>
                  <div
                    style={{
                      marginTop: 4,
                      padding: '6px 10px',
                      background: 'var(--ds-canvas-secondary)',
                      borderRadius: 6,
                      fontSize: 12,
                      fontFamily: 'monospace',
                      wordBreak: 'break-all',
                      color: 'var(--ds-text-primary)',
                      border: '1px solid var(--ds-border)',
                    }}
                  >
                    {!lanEnabled || !lanListening
                      ? '局域网远程未开启'
                      : (selectedIp || ips[0]?.ip || '').startsWith('127.')
                        ? '未检测到局域网地址'
                        : lanUrl}
                  </div>
                </div>

                <Space style={{ marginTop: 4 }}>
                  <Button
                    size="small"
                    icon={<CopyOutlined />}
                    disabled={!lanEnabled || !lanListening}
                    onClick={() => handleCopy(lanUrl, '局域网链接')}
                  >
                    复制链接
                  </Button>
                  <Button
                    size="small"
                    icon={<DesktopOutlined />}
                    disabled={!lanEnabled || !lanListening}
                    onClick={() => window.open(lanUrl, '_blank')}
                  >
                    在新标签打开
                  </Button>
                </Space>
              </div>
            </div>

            <div style={{ marginTop: 'auto', paddingTop: 16 }}>
              <Alert
                type="info"
                showIcon
                description="使用说明：确保手机或平板已连接与当前电脑同一台路由器（Wi-Fi 或手机热点），用微信或系统相机直接扫码即可秒级直达。连接后可在手机界面顶部随时自由切换「专属同屏」或「完整工作区」，无需重新扫码。"
                style={{ fontSize: 12 }}
              />
            </div>
          </Card>
        </Col>

        {/* 右侧：公网远程访问（零配置 Cloudflare Tunnel / 自定义外网 IP） */}
        <Col xs={24} lg={12} style={{ display: 'flex' }}>
          <Card
            title={
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                <Space>
                  <GlobalOutlined style={{ color: 'var(--ds-info-500)' }} />
                  <span>公网访问（4G/5G 直连）</span>
                </Space>
                <Tag color={tunnelRunning ? 'success' : 'default'}>
                  {tunnelRunning ? '● 公网直达已开启' : '公网直达未开启'}
                </Tag>
              </div>
            }
            size="small"
            style={{
              flex: 1,
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
              borderRadius: 'var(--ds-radius-small)',
              display: 'flex',
              flexDirection: 'column',
            }}
            styles={{ body: { padding: 20, flex: 1, display: 'flex', flexDirection: 'column' } }}
          >
            <div style={{ display: 'flex', gap: 20, alignItems: 'center', flexWrap: 'wrap' }}>
              <div
                style={{
                  background: 'var(--ds-bg-container)',
                  padding: 10,
                  borderRadius: 'var(--ds-radius-control)',
                  boxShadow: 'var(--ds-shadow-sm)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                {wanUrl ? (
                  <QRCode
                    value={wanUrl}
                    size={170}
                    bordered={false}
                    errorLevel="M"
                  />
                ) : (
                  <div
                    style={{
                      width: 170,
                      height: 170,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      justifyContent: 'center',
                      background: 'var(--ds-canvas-secondary)',
                      borderRadius: 'var(--ds-radius-small)',
                      border: '1px dashed var(--ds-border)',
                      padding: 12,
                      textAlign: 'center',
                    }}
                  >
                    <QrcodeOutlined style={{ fontSize: 32, color: 'var(--ds-text-tertiary)' }} />
                    <Text type="secondary" style={{ fontSize: 11, marginTop: 8 }}>
                      {tunnelInstalled ? (
                        <>开启公网直连后<br />自动生成专属公网二维码</>
                      ) : (
                        <>保存可用的公网域名后<br />自动生成公网二维码</>
                      )}
                    </Text>
                  </div>
                )}
              </div>

              <div style={{ flex: 1, minWidth: 200, display: 'flex', flexDirection: 'column', gap: 10 }}>
                {/* 一键公网直连入口常驻：组件未下载时明示未下载 + 去一键补齐，
                    不整块消失（消失了用户无从知道缺什么、去哪补） */}
                {!tunnelInstalled ? (
                  <div style={{ padding: '10px 12px', background: 'var(--ds-info-bg)', borderRadius: 6, border: '1px solid var(--ds-info-border)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>
                        ⚡ 零配置公网直达
                      </Text>
                      <Button type="primary" size="small" onClick={() => navigate('/settings/local-engine')}>
                        去一键补齐（约 53 MB）
                      </Button>
                    </div>
                    <Tag color="warning" style={{ margin: 0 }}>未下载 · 公网直连组件</Tag>
                    <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)', display: 'block', marginTop: 6 }}>
                      下载后回到本页即可一键开启，无需重启梨白；不下载也能用下方自己的固定公网域名。
                    </Text>
                  </div>
                ) : (
                  <div style={{ padding: '10px 12px', background: 'var(--ds-info-bg)', borderRadius: 6, border: '1px solid var(--ds-info-border)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <Text strong style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>
                        ⚡ 零配置公网直达
                      </Text>
                      <Button
                        type={tunnelRunning ? 'default' : 'primary'}
                        danger={tunnelRunning}
                        size="small"
                        loading={tunnelLoading}
                        onClick={handleToggleTunnel}
                      >
                        {tunnelRunning ? '停止公网隧道' : '一键开启公网直连'}
                      </Button>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        {tunnelRunning ? (
                          <>
                            <Tag color="success" style={{ margin: 0 }}>● 在线联通中</Tag>
                            {/* PIN 只在隧道活着时才有意义：隧道一关就随地址一起作废 */}
                            {tunnelPin && (
                              <Tag  style={{ cursor: 'pointer', margin: 0 }} onClick={handleRefreshPin} title="点击更换安全 PIN">
                                安全 PIN: {tunnelPin} 🔄
                              </Tag>
                            )}
                          </>
                        ) : (
                          <Tag color="default" style={{ margin: 0 }}>已就绪 · 可随时开启</Tag>
                        )}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <Text style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>随启动自动开启</Text>
                        <Switch
                          size="small"
                          aria-label="随启动自动开启公网直连"
                          checked={autoStartTunnel}
                          loading={autoStartSaving}
                          disabled={autoStartSaving}
                          onChange={handleToggleAutoStart}
                        />
                      </div>
                    </div>
                  </div>
                )}

                <div>
                  <Text type="secondary" style={{ fontSize: 12 }}>完整公网直达目标：</Text>
                  <div
                    style={{
                      marginTop: 4,
                      padding: '6px 10px',
                      background: 'var(--ds-canvas-secondary)',
                      borderRadius: 6,
                      fontSize: 12,
                      fontFamily: 'monospace',
                      wordBreak: 'break-all',
                      color: wanUrl ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                      border: '1px solid var(--ds-border)',
                    }}
                  >
                    {wanUrl ||
                      (tunnelInstalled ? '（尚未开启公网直连或保存公网地址）' : '（尚未保存公网地址）')}
                  </div>
                </div>

                <Space style={{ marginTop: 4 }} wrap>
                  <Button
                    size="small"
                    icon={<CopyOutlined />}
                    disabled={!wanUrl}
                    onClick={() => handleCopy(wanUrl, '公网链接')}
                  >
                    复制链接
                  </Button>
                  <Button
                    size="small"
                    type={wanUrl ? 'primary' : 'default'}
                    ghost={!!wanUrl}
                    icon={<DesktopOutlined />}
                    disabled={!wanUrl}
                    onClick={() => window.open(wanUrl, '_blank')}
                  >
                    测试打开
                  </Button>
                  {tunnelRunning && tunnelUrl && (
                    <Button
                      size="small"
                      icon={<SyncOutlined spin={testingUrl} />}
                      onClick={() => handleTestTunnelUrl(tunnelUrl)}
                    >
                      检测公网连通性
                    </Button>
                  )}
                </Space>

                <div style={{ marginTop: 6, paddingTop: 6, borderTop: '1px dashed var(--ds-border)' }}>
                  <Text type="secondary" style={{ fontSize: 11 }}>第三方穿透域名（可选，仅当您有自建穿透服务时填写）：</Text>
                  <Space.Compact style={{ width: '100%', marginTop: 3 }}>
                    <Input
                      size="small"
                      placeholder={
                        tunnelInstalled
                          ? '自建穿透域名，如 https://example.com'
                          : '自建穿透域名，如 https://example.com'
                      }
                      value={publicUrlInput}
                      onChange={(e: any) => {
                        publicUrlDirtyRef.current = true;
                        setPublicUrlInput(e.target.value);
                        // 点清除（变空）且已有已保存域名：立即清除，不留假状态
                        if (!e.target.value && savedPublicUrl) void handleSavePublicUrl('');
                      }}
                      onBlur={() => { if (publicUrlInput.trim() && publicUrlInput.trim() !== savedPublicUrl) void handleSavePublicUrl(); }}
                      onPressEnter={() => { void handleSavePublicUrl(); }}
                      allowClear
                    />
                    <Button
                      size="small"
                      loading={savingPublicUrl}
                      disabled={publicUrlInput.trim() === savedPublicUrl}
                      onClick={() => void handleSavePublicUrl()}
                    >
                      保存
                    </Button>
                    {savedPublicUrl ? (
                      <Button
                        size="small"
                        danger
                        disabled={savingPublicUrl}
                        onClick={() => void handleSavePublicUrl('')}
                      >
                        清除域名
                      </Button>
                    ) : null}
                    <Button
                      size="small"
                      icon={<SyncOutlined spin={testingUrl} />}
                      onClick={handleTestPublicUrl}
                      disabled={!publicUrlInput.trim()}
                    >
                      连通测试
                    </Button>
                  </Space.Compact>
                </div>
              </div>
            </div>

            <div style={{ marginTop: 'auto', paddingTop: 16 }}>
              {tunnelInstalled ? (
                <Alert
                  type="info"
                  showIcon
                  description="无需路由器公网 IP 或复杂端口映射，点击「一键开启公网直连」即可完成穿透。使用 4G/5G 或外部网络扫码/访问，在室外、差旅中也能同屏与写作。"
                  style={{ fontSize: 12 }}
                />
              ) : (
                <Alert
                  type="info"
                  showIcon
                  description="本机没有可用的公网直连能力，这里只能使用你自己已有的固定公网域名（例如自建穿透服务给出的地址）。"
                  style={{ fontSize: 12 }}
                />
              )}
            </div>
          </Card>
        </Col>
      </Row>

      {/* 同步/镜像/远控权限开关：默认关，显式开启才放行对应同屏能力。
          批4A：全关时折叠成一行（敏感权限不自动开），任一开启自动展开可见。 */}
      <details open={features.syncEnabled || features.screenMirrorEnabled || features.allowRemoteControl}>
        <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
          同屏权限（默认全关，需要时点开逐项开启）
        </summary>
        <div style={{ marginTop: 12 }}>
      <Card
        size="small"
        title="同屏权限（默认关闭）"
        style={{
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 'var(--ds-radius-small)',
        }}
        styles={{ body: { padding: 16 } }}
      >
        <Row gutter={[16, 12]}>
          {([
            ['syncEnabled', '实时同步', '手机与电脑互相同步当前页面与阅读进度'],
            ['screenMirrorEnabled', '屏幕镜像', '允许手机观看电脑端实时推流画面'],
            ['allowRemoteControl', '远程控制', '允许手机向电脑发送翻页、保存等遥控指令'],
          ] as const).map(([key, label, desc]) => (
            <Col xs={24} md={8} key={key}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div>
                  <Text style={{ fontSize: 13 }}>{label}</Text>
                  <div><Text type="secondary" style={{ fontSize: 11 }}>{desc}</Text></div>
                </div>
                <Switch
                  aria-label={label}
                  checked={features[key]}
                  loading={featureSaving === key}
                  disabled={!!featureSaving}
                  onChange={(checked) => void handleToggleFeature(key, checked)}
                />
              </div>
            </Col>
          ))}
        </Row>
      </Card>
        </div>
      </details>

      {/* 同屏状态：有设备接入才显示，空态不占卡（B19） */}
      {connectedDevices.length > 0 ? (
      <Card
        title={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Space>
              <DesktopOutlined style={{ color: 'var(--ds-accent)' }} />
              <span>同屏状态</span>
            </Space>
            {connectedDevices.length > 0 && (
              <Space size={6}>
                <Tag >在线设备 {connectedDevices.length}</Tag>
                {/* 名单来自后端快照时，必须说清它不是实时的 */}
                {!deviceListLive && (
                  <Text type="secondary" style={{ fontSize: 11 }}>上次刷新时的状态</Text>
                )}
                {mobileDeviceCount === 0 && (
                  <Text type="secondary" style={{ fontSize: 11 }}>· 暂无设备接入</Text>
                )}
              </Space>
            )}
          </div>
        }
        size="small"
        style={{
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          borderRadius: 'var(--ds-radius-small)',
        }}
        styles={{ body: { padding: 16 } }}
        extra={<Button size="small" type="link" onClick={() => setShowDashboard((v) => !v)}>{showDashboard ? '收起' : '展开'}</Button>}
      >
        {showDashboard ? (
        <Row gutter={[16, 16]}>
          <Col xs={24} md={8}>
            <div style={{ padding: 12, background: 'var(--ds-canvas-secondary)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
              <Text type="secondary" style={{ fontSize: 11 }}>当前打开的页面</Text>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', marginTop: 4, fontFamily: 'monospace' }}>
                {currentPath || '/'}
              </div>
            </div>
          </Col>
          <Col xs={24} md={8}>
            <div style={{ padding: 12, background: 'var(--ds-canvas-secondary)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
              <Text type="secondary" style={{ fontSize: 11 }}>当前阅读/编辑内容</Text>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', marginTop: 4 }}>
                {chapterTitle || '无活动章节'}
              </div>
            </div>
          </Col>
          <Col xs={24} md={8}>
            <div style={{ padding: 12, background: 'var(--ds-canvas-secondary)', borderRadius: 6, border: '1px solid var(--ds-border)' }}>
              <Text type="secondary" style={{ fontSize: 11 }}>章节字数与同屏状态</Text>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)', marginTop: 4 }}>
                {wordCount > 0 ? `${wordCount} 字（上次保存时统计）` : '本章暂未统计'} · {streamStateLabel}
              </div>
            </div>
          </Col>
        </Row>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>
            {connectedDevices.length > 0 ? `在线设备 ${connectedDevices.length} 台 · ${streamStateLabel}` : '暂无设备接入，扫码连接后这里显示同屏状态。'}
          </Text>
        )}
      </Card>
      ) : null}

      {/* 公网隧道简易搭建说明弹窗 */}
      <Modal
        title="公网远程访问配置指引"
        open={tunnelModalOpen}
        onOk={() => setTunnelModalOpen(false)}
        onCancel={() => setTunnelModalOpen(false)}
        footer={[
          <Button key="close" type="primary" onClick={() => setTunnelModalOpen(false)}>
            我知道了
          </Button>
        ]}
        width={panelWidth(680)}
      >
        <Paragraph style={{ fontSize: 13 }}>
          {tunnelInstalled
            ? '若您希望在室外、差旅或离开局域网时仍能在手机/平板上实时访问和同屏，按下面两种方式之一配置即可：'
            : '若您希望在室外、差旅或离开局域网时仍能在手机/平板上实时访问和同屏，按下面方式配置即可：'}
        </Paragraph>

        <Divider style={{ margin: '12px 0' }} />

        {tunnelInstalled && (
          <>
            <Title level={5} style={{ fontSize: 14 }}>方式一：一键开启公网直连（推荐）</Title>
            <Paragraph style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
              回到本页「公网访问」，点击「一键开启公网直连」。几秒后该卡片会生成可用的公网地址与二维码，移动端扫码即可打开。
            </Paragraph>
            <Paragraph style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              这个地址每次开启都会重新分配，关闭后立即失效；重新开启后请用新的二维码扫码。
            </Paragraph>

            <Divider style={{ margin: '12px 0' }} />
          </>
        )}

        <Title level={5} style={{ fontSize: 14 }}>方式二：使用您自己的固定公网域名</Title>
        <Paragraph style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          若您已有固定的公网域名（例如自建穿透服务给出的地址），把它填进「第三方穿透域名」输入框并点「保存」，公网直达目标会立即换成这个域名并生成对应二维码。
        </Paragraph>
        <Paragraph style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
          随机分配的临时地址不要填在这里：它关掉就失效，面板不会把它当作可用的公网地址。
        </Paragraph>
      </Modal>
    </div>
  );
}

export default MobileSyncSection;
