import React, { useCallback, useEffect, useState } from 'react';
import { App, Button, Card, Col, Row, Select, Space, Switch, Tag, Tooltip, Typography } from 'antd';
import {
  FolderOpenOutlined,
  PictureOutlined,
  PlayCircleOutlined,
  PoweroffOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { sdEngineApi, type SDEngineStatus } from '../../api/sdEngine';

const { Text, Paragraph } = Typography;

export const SDServerSection: React.FC = () => {
  const { message } = App.useApp();
  const [status, setStatus] = useState<SDEngineStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [selectedVae, setSelectedVae] = useState<string>('');
  const [selectedLlm, setSelectedLlm] = useState<string>('');
  const [lowVram, setLowVram] = useState<boolean>(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const st = await sdEngineApi.status();
      setStatus(st);
      setLowVram(st.lowVramRecommended);
      if (!selectedModel && st.scannedModels.length > 0) {
        setSelectedModel(st.activeModel || st.scannedModels[0].path);
      }
      if (!selectedVae && st.vaes.length > 0) {
        setSelectedVae(st.vaes[0].path);
      }
      if (!selectedLlm && st.textEncoders.length > 0) {
        setSelectedLlm(st.textEncoders[0].path);
      }
    } catch {
      // 静默兜底，不阻断页面其他区域
    } finally {
      setLoading(false);
    }
  }, [selectedModel, selectedVae, selectedLlm]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleStart = async () => {
    if (!selectedModel) {
      message.warning('请先将 .gguf 或 .safetensors 生图模型放入模型目录并刷新');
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
    } catch {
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
      message.success('本地生图引擎已停止');
    } catch {
      message.error('停止失败，请稍后再试');
    } finally {
      setBusy(false);
    }
  };

  const handleOpenDir = async () => {
    try {
      await sdEngineApi.openModelsDir();
    } catch {
      message.warning('未能打开目录，请手动前往：' + (status?.modelsDir || ''));
    }
  };

  if (!status || !status.available) return null;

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
          <span>本地生图引擎（sd-server）</span>
          {status?.vulkanReady ? (
            <Tag color="success" style={{ margin: 0 }}>Vulkan GPU 就绪</Tag>
          ) : status?.available ? (
            <Tag color="default" style={{ margin: 0 }}>CPU 模式</Tag>
          ) : (
            <Tag color="warning" style={{ margin: 0 }}>未安装引擎</Tag>
          )}
          {status?.running && (
            <Tag color="processing" style={{ margin: 0 }}>
              运行中 :{status.port}
            </Tag>
          )}
          <Tooltip title="纯 C/C++ 本地图像扩散引擎（免 Python 环境），启动后自动在「封面创作」提供本地生图模型">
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
      {status && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* 启动控制区 */}
          <Row gutter={[10, 10]} align="middle">
            <Col xs={24} md={9}>
              <Text type="secondary" style={{ fontSize: 11, display: 'block', marginBottom: 4 }}>
                主生图模型（.gguf / .safetensors）
              </Text>
              <Select
                size="small"
                style={{ width: '100%' }}
                placeholder={status.scannedModels.length ? '选择生图模型' : '将模型放入目录后点刷新'}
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
                <Tooltip title="6GB 以下显卡（如 GTX 1060）建议开启：自动启用显存卸载与分块解码防爆显存">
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
                    disabled={!status.available || !selectedModel}
                    onClick={() => void handleStart()}
                  >
                    启动
                  </Button>
                )}
              </div>
            </Col>
          </Row>

          {status.lastError && (
            <Text type="danger" style={{ fontSize: 12 }}>
              {status.lastError}
            </Text>
          )}

          {/* 6GB 显存友好封面生图推荐组合 */}
          {status.recommendedModels.length > 0 && (
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
                <Text strong style={{ fontSize: 12 }}>推荐封面生图模型（6GB 显存可跑）</Text>
                <Tooltip title="下载后直接放入上方「打开模型目录」的文件夹中，点「刷新」即可一键启动">
                  <QuestionCircleOutlined style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', cursor: 'help' }} />
                </Tooltip>
              </div>
              <Row gutter={[10, 10]}>
                {status.recommendedModels.map((rec) => (
                  <Col xs={24} md={8} key={rec.id}>
                    <div
                      style={{
                        height: '100%',
                        padding: 10,
                        borderRadius: 8,
                        border: '1px solid var(--ds-border)',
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
                          <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>{rec.badge}</Tag>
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
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', paddingTop: 4, borderTop: '1px solid var(--ds-border)' }}>
                        <Text type="secondary" style={{ fontSize: 10 }}>
                          配套 {rec.files.length} 个文件
                        </Text>
                        {(rec.searchUrl || rec.search_url) && (
                          <Button
                            type="link"
                            size="small"
                            style={{ padding: 0, height: 18, fontSize: 11 }}
                            onClick={() => window.open(rec.searchUrl || rec.search_url, '_blank', 'noopener,noreferrer')}
                          >
                            魔搭获取 →
                          </Button>
                        )}
                      </div>
                    </div>
                  </Col>
                ))}
              </Row>
            </div>
          )}
        </div>
      )}
    </Card>
  );
};

export default SDServerSection;
