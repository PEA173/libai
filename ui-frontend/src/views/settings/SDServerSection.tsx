import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Progress,
  Row,
  Select,
  Space,
  Switch,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import {
  CheckCircleOutlined,
  CloudDownloadOutlined,
  FolderOpenOutlined,
  PictureOutlined,
  PlayCircleOutlined,
  PoweroffOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
  StopOutlined,
} from '@ant-design/icons';
import {
  sdEngineApi,
  type RecommendedSDModel,
  type SDDownloadProgress,
  type SDEngineStatus,
} from '../../api/sdEngine';

const { Text, Paragraph } = Typography;

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

export const SDServerSection: React.FC = () => {
  const { message } = App.useApp();
  const [status, setStatus] = useState<SDEngineStatus | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [selectedVae, setSelectedVae] = useState<string>('');
  const [selectedLlm, setSelectedLlm] = useState<string>('');
  const [selectedVariant, setSelectedVariant] = useState<string>('');
  const [lowVram, setLowVram] = useState<boolean>(true);
  const [download, setDownload] = useState<SDDownloadProgress | null>(null);
  const prevActiveRef = useRef<boolean>(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const st = await sdEngineApi.status();
      setStatus(st);
      setLoadFailed(false);
      setLowVram(st.lowVramRecommended);
      setDownload(st.download);
      if (!selectedVariant) {
        setSelectedVariant(st.recommendedBinaryVariant || 'vulkan');
      }
      if (!selectedModel && st.scannedModels.length > 0) {
        setSelectedModel(st.activeModel || st.scannedModels[0].path);
      }
      if (!selectedVae && st.vaes.length > 0) {
        setSelectedVae(st.vaes[0].path);
      }
      if (!selectedLlm && st.textEncoders.length > 0) {
        setSelectedLlm(st.textEncoders[0].path);
      }
    } catch (err) {
      console.warn('[SDServerSection] 加载本地生图状态失败:', err);
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, [selectedModel, selectedVae, selectedLlm, selectedVariant]);

  useEffect(() => {
    void load();
  }, [load]);

  // 下载中轮询进度，结束后自动刷新状态与模型清单
  useEffect(() => {
    const isActive = Boolean(download?.active);
    if (prevActiveRef.current && !isActive) {
      if (download?.stage === 'done') {
        message.success(download.message || '下载完成');
      } else if (download?.stage === 'error' && download.error) {
        message.error(download.error);
      }
      void load();
    }
    prevActiveRef.current = isActive;

    if (!isActive) return undefined;
    const timer = window.setInterval(async () => {
      try {
        const prog = await sdEngineApi.downloadStatus();
        setDownload(prog);
      } catch (err) {
        console.warn('[SDServerSection] 轮询下载进度失败:', err);
      }
    }, 1200);
    return () => window.clearInterval(timer);
  }, [download?.active, download?.stage, download?.message, download?.error, load, message]);

  const handleDownloadBinary = async () => {
    setBusy(true);
    try {
      const res = await sdEngineApi.downloadBinary(selectedVariant || status?.recommendedBinaryVariant || 'vulkan');
      setDownload(res.download);
      if (!res.success) {
        message.error(res.message || '无法开始下载引擎，请稍后再试');
      } else {
        message.info('已开始下载本地生图引擎，完成后将自动校验并解压');
      }
    } catch (err) {
      console.warn('[SDServerSection] 启动引擎下载失败:', err);
      message.error('启动下载失败，请稍后再试');
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadModel = async (rec: RecommendedSDModel) => {
    setBusy(true);
    try {
      const res = await sdEngineApi.downloadModel(rec.id);
      setDownload(res.download);
      if (!res.success) {
        message.error(res.message || '无法开始下载模型，请稍后再试');
      } else {
        message.info(`已开始下载 ${rec.name}，支持断点续传`);
      }
    } catch (err) {
      console.warn('[SDServerSection] 启动模型下载失败:', err);
      message.error('启动模型下载失败，请稍后再试');
    } finally {
      setBusy(false);
    }
  };

  const handleCancelDownload = async () => {
    try {
      const prog = await sdEngineApi.cancelDownload();
      setDownload(prog);
      message.info('已发送取消请求');
    } catch (err) {
      console.warn('[SDServerSection] 取消下载失败:', err);
      message.error('取消下载失败，请稍后再试');
    }
  };

  const handleStart = async () => {
    if (!selectedModel) {
      message.warning('请先下载或选择生图模型');
      return;
    }
    setBusy(true);
    try {
      const res = await sdEngineApi.start({
        modelPath: selectedModel,
        vaePath: selectedVae,
        llmPath: selectedLlm,
        lowVram,
      });
      setStatus(res.status);
      if (res.success) {
        message.success('本地生图引擎已启动，可在「封面创作」直接选用本地生图');
      } else {
        message.error(res.message || '启动失败，请检查模型及配套文件');
      }
    } catch (err) {
      console.warn('[SDServerSection] 启动本地生图引擎失败:', err);
      message.error('启动本地生图引擎失败，请稍后再试');
    } finally {
      setBusy(false);
    }
  };

  const handleStop = async () => {
    setBusy(true);
    try {
      const st = await sdEngineApi.stop();
      setStatus(st);
      if (st.running) message.error('停止请求已发出，但引擎还在运行，请稍后再刷新确认');
      else message.success('本地生图引擎已停止');
    } catch (err) {
      console.warn('[SDServerSection] 停止本地生图引擎失败:', err);
      message.error('停止失败，请稍后再试');
    } finally {
      setBusy(false);
    }
  };

  const handleOpenDir = async () => {
    try {
      await sdEngineApi.openModelsDir();
    } catch (err) {
      console.warn('[SDServerSection] 打开模型目录失败:', err);
      message.warning('未能打开目录，请手动前往：' + (status?.modelsDir || ''));
    }
  };

  const isDownloading = Boolean(download?.active);
  const recommendedPrimary = status?.recommendedModels.find((r) => r.id === status.recommendedModelId)
    || status?.recommendedModels[0];

  const gpuSummary = status?.gpuName
    ? `${status.gpuName}${status.vramMb > 0 ? ` · ${(status.vramMb / 1024).toFixed(1)} GB 显存` : ''}`
    : '未检测到独立 NVIDIA 显卡（按低显存保护模式推荐）';

  return (
    <Card
      size="small"
      style={{
        marginTop: 16,
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
      }}
      title={
        <Space size={8} wrap>
          <PictureOutlined style={{ color: 'var(--ds-brand-pear)' }} />
          <span>本地生图引擎</span>
          {status?.available ? (
            <Tag color={status.cudaReady || status.vulkanReady ? 'success' : 'default'} style={{ margin: 0 }}>
              {status.backend} 就绪
            </Tag>
          ) : (
            <Tag color="warning" style={{ margin: 0 }}>待安装引擎</Tag>
          )}
          {status?.running && (
            <Tag color="processing" style={{ margin: 0 }}>
              运行中 :{status.port}
            </Tag>
          )}
          <Tooltip title="纯本地离线图像生成引擎（免 Python 环境），启用后可在「封面创作」直接离线生成小说封面底图">
            <QuestionCircleOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', cursor: 'help' }} />
          </Tooltip>
        </Space>
      }
      extra={
        <Space size={6}>
          <Button size="small" icon={<FolderOpenOutlined />} onClick={() => void handleOpenDir()}>
            打开模型目录
          </Button>
          <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => void load()}>
            刷新
          </Button>
        </Space>
      }
    >
      {loadFailed && !status && (
        <Alert
          type="warning"
          showIcon
          description="暂时无法读取本地生图引擎状态，请点击右上角「刷新」重试。"
        />
      )}

      {status && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* 实时下载进度条 */}
          {download && (download.active || download.stage === 'error') && (
            <div
              style={{
                padding: '10px 12px',
                borderRadius: 8,
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-canvas-secondary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                <Text strong style={{ fontSize: 12 }}>
                  {download.message || (download.active ? '正在下载…' : '下载中断')}
                </Text>
                <Space size={8}>
                  {download.speedBps > 0 && (
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      {formatBytes(download.speedBps)}/s
                    </Text>
                  )}
                  {download.totalBytes > 0 && (
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      {formatBytes(download.downloadedBytes)} / {formatBytes(download.totalBytes)}
                    </Text>
                  )}
                  {download.active && (
                    <Button size="small" danger icon={<StopOutlined />} onClick={() => void handleCancelDownload()}>
                      取消
                    </Button>
                  )}
                </Space>
              </div>
              <Progress
                percent={Math.round(download.percent)}
                status={download.stage === 'error' ? 'exception' : download.active ? 'active' : 'normal'}
                size="small"
              />
              {download.error && (
                <Text type="danger" style={{ fontSize: 11.5, display: 'block', marginTop: 4 }}>
                  {download.error}
                </Text>
              )}
            </div>
          )}

          {/* 状态 1：尚未安装引擎二进制 */}
          {!status.available && (
            <Alert
              type="info"
              showIcon
              description={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <Text style={{ fontSize: 12.5 }}>
                    尚未安装本地生图引擎组件。当前检测设备：<strong>{gpuSummary}</strong>，建议按需下载对应加速版本（下载后自动校验完整性）。
                  </Text>
                  <Space wrap size={8}>
                    <Select
                      size="small"
                      style={{ minWidth: 280 }}
                      value={selectedVariant || status.recommendedBinaryVariant || 'vulkan'}
                      onChange={setSelectedVariant}
                      disabled={isDownloading}
                      options={(status.binaryVariants.length > 0
                        ? status.binaryVariants
                        : [
                            { id: 'vulkan', label: 'Vulkan GPU（推荐 · 仅 31 MB）', backendName: 'Vulkan GPU' },
                            { id: 'cuda', label: 'CUDA 12 GPU（NVIDIA 满血加速）', backendName: 'CUDA GPU' },
                            { id: 'cpu', label: 'CPU 通用模式（约 20 MB）', backendName: 'CPU' },
                          ]
                      ).map((v) => ({ label: v.label, value: v.id }))}
                    />
                    <Button
                      type="primary"
                      size="small"
                      icon={<CloudDownloadOutlined />}
                      loading={busy || (isDownloading && download?.kind === 'binary')}
                      disabled={isDownloading}
                      onClick={() => void handleDownloadBinary()}
                    >
                      一键下载引擎
                    </Button>
                  </Space>
                </div>
              }
            />
          )}

          {/* 状态 2：引擎已就绪，但尚无本地模型 */}
          {status.available && status.scannedModels.length === 0 && (
            <Alert
              type="info"
              showIcon
              description={
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                  <Text style={{ fontSize: 12.5 }}>
                    引擎已就绪（{gpuSummary}），本地模型目录为空。推荐先下载 <strong>{recommendedPrimary?.name || 'FLUX.2 [klein] 4B'}</strong>（适合 {status.vramTier} 显存）。
                  </Text>
                  {recommendedPrimary && (
                    <Button
                      type="primary"
                      size="small"
                      icon={<CloudDownloadOutlined />}
                      disabled={isDownloading}
                      loading={busy || (isDownloading && download?.targetId === recommendedPrimary.id)}
                      onClick={() => void handleDownloadModel(recommendedPrimary)}
                    >
                      一键下载推荐模型
                    </Button>
                  )}
                </div>
              }
            />
          )}

          {/* 状态 3：引擎已就绪，启动控制区 */}
          {status.available && (
            <Row gutter={[10, 10]} align="middle">
              <Col xs={24} md={9}>
                <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>
                  主生图模型（.gguf / .safetensors）
                </Text>
                <Select
                  size="small"
                  style={{ width: '100%' }}
                  placeholder={status.scannedModels.length ? '选择生图模型' : '请先在下方一键下载推荐模型'}
                  value={selectedModel || undefined}
                  onChange={setSelectedModel}
                  options={status.scannedModels.map((m) => ({
                    label: `${m.name} (${Math.round((m.sizeMb ?? m.size_mb ?? 0) / 102.4) / 10} GB)`,
                    value: m.path,
                  }))}
                />
              </Col>
              <Col xs={12} md={5}>
                <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>
                  文本编码器（可选）
                </Text>
                <Select
                  size="small"
                  allowClear
                  style={{ width: '100%' }}
                  placeholder="如 Qwen3-4B"
                  value={selectedLlm || undefined}
                  onChange={(v) => setSelectedLlm(v || '')}
                  options={status.textEncoders.map((m) => ({ label: m.name, value: m.path }))}
                />
              </Col>
              <Col xs={12} md={5}>
                <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>
                  VAE 解码器（可选）
                </Text>
                <Select
                  size="small"
                  allowClear
                  style={{ width: '100%' }}
                  placeholder="如 ae.safetensors"
                  value={selectedVae || undefined}
                  onChange={(v) => setSelectedVae(v || '')}
                  options={status.vaes.map((m) => ({ label: m.name, value: m.path }))}
                />
              </Col>
              <Col xs={24} md={5}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 14 }}>
                  <Tooltip title="6GB 及以下显卡建议开启：自动启用显存卸载与分块解码，显存不足时自动降档重试">
                    <Space size={4}>
                      <Switch size="small" checked={lowVram} onChange={setLowVram} />
                      <Text style={{ fontSize: 11 }}>低显存保护</Text>
                    </Space>
                  </Tooltip>
                  {status.running ? (
                    <Button size="small" danger icon={<PoweroffOutlined />} loading={busy} onClick={() => void handleStop()}>
                      停止
                    </Button>
                  ) : (
                    <Button
                      size="small"
                      type="primary"
                      icon={<PlayCircleOutlined />}
                      loading={busy}
                      disabled={!status.available || !selectedModel || isDownloading}
                      onClick={() => void handleStart()}
                    >
                      启动
                    </Button>
                  )}
                </div>
              </Col>
            </Row>
          )}

          {status.lastError && (
            <Alert type="warning" showIcon description={status.lastError} />
          )}

          {/* 显存分档推荐封面生图模型组合 */}
          {status.recommendedModels.length > 0 && (
            <div>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, marginBottom: 8, flexWrap: 'wrap' }}>
                <Space size={6}>
                  <Text strong style={{ fontSize: 12 }}>推荐封面生图模型（按显存分档）</Text>
                  <Tag style={{ margin: 0, fontSize: 10 }}>当前档位：{status.vramTier} · 建议 {status.recommendedResolution}</Tag>
                </Space>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  支持断点续传与完整性校验，共用编码器自动跳过重复下载
                </Text>
              </div>
              <Row gutter={[10, 10]}>
                {status.recommendedModels.map((rec) => {
                  const isComplete = Boolean(rec.isComplete ?? rec.is_complete);
                  const installedCount = Number(rec.installedCount ?? rec.installed_count ?? 0);
                  const totalFiles = Number(rec.totalFiles ?? rec.total_files ?? rec.files.length);
                  const isForGpu = Boolean(rec.recommendedForGpu ?? rec.recommended_for_gpu);
                  const thisDownloading = isDownloading && download?.kind === 'model' && download?.targetId === rec.id;

                  return (
                    <Col xs={24} md={8} key={rec.id}>
                      <div
                        style={{
                          height: '100%',
                          padding: 10,
                          borderRadius: 8,
                          border: isForGpu ? '1px solid var(--ds-brand-pear)' : '1px solid var(--ds-border)',
                          background: 'var(--ds-canvas-secondary)',
                          display: 'flex',
                          flexDirection: 'column',
                          justifyContent: 'space-between',
                          gap: 6,
                        }}
                      >
                        <div>
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 4, flexWrap: 'wrap' }}>
                            <Text strong style={{ fontSize: 12.5 }}>{rec.name}</Text>
                            <Space size={4}>
                              {isForGpu && (
                                <Tag color="gold" style={{ margin: 0, fontSize: 10 }}>本机推荐</Tag>
                              )}
                              <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>{rec.badge}</Tag>
                            </Space>
                          </div>
                          <div style={{ marginTop: 4, display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                            <Tag style={{ margin: 0, fontSize: 10 }}>{rec.license}</Tag>
                            <Tag style={{ margin: 0, fontSize: 10 }}>{rec.size}</Tag>
                          </div>
                          <Paragraph type="secondary" style={{ fontSize: 11, margin: '6px 0 4px', lineHeight: 1.45 }}>
                            {rec.description}
                          </Paragraph>
                          <Text style={{ fontSize: 10.5, color: 'var(--ds-text-secondary)', display: 'block' }}>
                            适用：{rec.bestFor || rec.best_for}
                          </Text>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingTop: 6, borderTop: '1px solid var(--ds-border)', gap: 6 }}>
                          <Text type="secondary" style={{ fontSize: 10.5 }}>
                            {isComplete ? (
                              <span style={{ color: 'var(--ds-success)' }}>
                                <CheckCircleOutlined /> 已完整安装（{installedCount}/{totalFiles}）
                              </span>
                            ) : (
                              `已安装 ${installedCount}/${totalFiles} 个文件`
                            )}
                          </Text>
                          <Space size={6}>
                            {!isComplete && (
                              <Button
                                type={isForGpu ? 'primary' : 'default'}
                                size="small"
                                icon={<CloudDownloadOutlined />}
                                loading={thisDownloading}
                                disabled={isDownloading}
                                onClick={() => void handleDownloadModel(rec)}
                              >
                                {installedCount > 0 ? '补齐缺失' : '一键下载'}
                              </Button>
                            )}
                            {(rec.searchUrl || rec.search_url) && (
                              <Button
                                type="link"
                                size="small"
                                style={{ padding: 0, height: 22, fontSize: 11 }}
                                onClick={() => window.open(rec.searchUrl || rec.search_url, '_blank', 'noopener,noreferrer')}
                              >
                                魔搭主页
                              </Button>
                            )}
                          </Space>
                        </div>
                      </div>
                    </Col>
                  );
                })}
              </Row>
            </div>
          )}
        </div>
      )}
    </Card>
  );
};

export default SDServerSection;
