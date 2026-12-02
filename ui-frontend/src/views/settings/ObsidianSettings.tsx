/**
 * Obsidian 知识库集成设置页面
 *
 * 功能：
 * - Vault 路径配置
 * - 连接状态检测
 * - 文件浏览
 * - 导入/同步
 * - 错误状态展示
 */
import { useState, useEffect, useCallback } from 'react';
import {
  Card,
  Button,
  Input,
  Space,
  Tag,
  message,
  Spin,
  Table,
  Alert,
  Descriptions,
  Modal,
  Empty,
  Popconfirm,
  Typography,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  FolderOpenOutlined,
  LinkOutlined,
  DisconnectOutlined,
  FileTextOutlined,
  FolderOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  ReloadOutlined,
  SettingOutlined,
  RadarChartOutlined,
} from '@ant-design/icons';
import axios from 'axios';

const { Title, Text, Paragraph } = Typography;

// ============================================================
// 类型定义
// ============================================================

interface VaultConfig {
  vault_path: string;
  vault_name: string;
  connected: boolean;
  file_count: number;
}

interface VaultFile {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
}

interface DetectedVault {
  id: string;
  path: string;
  exists: boolean;
  is_vault: boolean;
  name: string;
  is_current: boolean;
}

// ============================================================
// 组件
// ============================================================

/**
 * embedded = 挂在系统设置页的「Obsidian」标签里。
 * 独立页时自带 900 上限居中容器与 level=3 大标题；内嵌时两者都去掉，
 * 由设置页提供容器与标题（理由同 HealthDiagnostic）。
 */
const ObsidianSettings: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const [config, setConfig] = useState<VaultConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [vaultPath, setVaultPath] = useState('');
  const [files, setFiles] = useState<VaultFile[]>([]);
  const [currentPath, setCurrentPath] = useState('');
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [selectedFile, setSelectedFile] = useState<{ path: string; content: string } | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [detectedVaults, setDetectedVaults] = useState<DetectedVault[]>([]);
  const [showDetected, setShowDetected] = useState(false);
  const [obsidianInstalled, setObsidianInstalled] = useState(false);

  // ============================================================
  // 加载配置
  // ============================================================

  const fetchConfig = useCallback(async () => {
    try {
      const res = await axios.get('/api/obsidian/vault/config');
      if (res.data.success) {
        setConfig(res.data.data);
        setVaultPath(res.data.data.vault_path || '');
      }
    } catch (err) {
      console.error('获取 Obsidian 配置失败:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchConfig();
  }, [fetchConfig]);

  // ============================================================
  // 自动检测本机 Obsidian
  // ============================================================

  const handleDetect = useCallback(async () => {
    setDetecting(true);
    try {
      const res = await axios.get('/api/obsidian/detect');
      if (res.data?.success) {
        const list: DetectedVault[] = res.data.data?.vaults ?? [];
        setObsidianInstalled(!!res.data.data?.obsidian_installed);
        setDetectedVaults(list);
        setShowDetected(true);
        if (list.length === 0) {
          message.info(
            res.data.data?.obsidian_installed
              ? '本机已安装 Obsidian，但未找到可用的 Vault'
              : '未在本机检测到 Obsidian，请手动输入 Vault 路径'
          );
        } else {
          const usable = list.find((v) => v.exists);
          message.success(`检测到 ${list.length} 个 Vault`);
          if (usable && list.length === 1) {
            // 只有一个候选时直接填入，待用户确认连接
            setVaultPath(usable.path);
          }
        }
      } else {
        message.error(res.data?.msg || '检测失败');
      }
    } catch (err) {
      console.error('自动检测 Obsidian 失败:', err);
      message.error('自动检测失败，请手动输入 Vault 路径');
    } finally {
      setDetecting(false);
    }
  }, []);

  const handleUseDetected = useCallback((vault: DetectedVault) => {
    setVaultPath(vault.path);
    setShowDetected(false);
  }, []);

  // ============================================================
  // 保存配置
  // ============================================================

  const handleSaveConfig = useCallback(async () => {
    if (!vaultPath.trim()) {
      message.warning('请输入 Vault 路径');
      return;
    }

    setSaving(true);
    try {
      const res = await axios.post('/api/obsidian/vault/config', {
        vault_path: vaultPath.trim(),
        vault_name: vaultPath.split(/[/\\]/).pop() || '',
      });
      if (res.data.success) {
        message.success('Vault 配置已保存');
        setConfig(res.data.data);
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  }, [vaultPath]);

  // ============================================================
  // 断开连接
  // ============================================================

  const handleDisconnect = useCallback(async () => {
    try {
      await axios.delete('/api/obsidian/vault/config');
      setConfig(null);
      setVaultPath('');
      setFiles([]);
      message.success('已断开 Vault 连接');
    } catch (err) {
      message.error('断开连接失败');
    }
  }, []);

  // ============================================================
  // 浏览文件
  // ============================================================

  const fetchFiles = useCallback(async (path: string = '') => {
    setLoadingFiles(true);
    try {
      const res = await axios.get('/api/obsidian/vault/files', { params: { path } });
      if (res.data.success) {
        setFiles(res.data.data.files || []);
        setCurrentPath(res.data.data.current_path || '');
      }
    } catch (err) {
      message.error('获取文件列表失败');
    } finally {
      setLoadingFiles(false);
    }
  }, []);

  useEffect(() => {
    if (config?.connected) {
      fetchFiles();
    }
  }, [config?.connected, fetchFiles]);

  // ============================================================
  // 读取文件
  // ============================================================

  const handleReadFile = useCallback(async (filePath: string) => {
    try {
      const res = await axios.get('/api/obsidian/vault/file', { params: { path: filePath } });
      if (res.data.success) {
        setSelectedFile({ path: filePath, content: res.data.data.content });
      }
    } catch (err) {
      message.error('读取文件失败');
    }
  }, []);

  // ============================================================
  // 渲染：加载中
  // ============================================================

  if (loading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', padding: 48 }}>
        <Spin size="large" />
        <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>加载中...</div>
      </div>
    );
  }

  // ============================================================
  // 渲染
  // ============================================================

  return (
    <div style={embedded ? undefined : { maxWidth: 900, margin: '0 auto', padding: 24 }}>
      {/* 内嵌在设置页标签里时不再重复大标题：设置页顶部已有「系统设置」标题，
          这里再放一个 level=3 就是同一屏两个标题 */}
      {!embedded && (
        <Title level={3}>
          <SettingOutlined style={{ marginRight: 8 }} />
          Obsidian 知识库集成
        </Title>
      )}

      <Paragraph type="secondary" style={{ marginBottom: 24 }}>
        连接 Obsidian Vault，将小说创作笔记与世界知识库双向同步。
        支持导入 Markdown 笔记作为创作素材，导出小说内容到 Vault 进行深度管理。
      </Paragraph>

      {/* 连接状态 */}
      <Card
        title={
          <Space>
            <LinkOutlined />
            连接状态
            {config?.connected ? (
              <Tag color="green" icon={<CheckCircleOutlined />}>
                已连接
              </Tag>
            ) : (
              <Tag color="red" icon={<CloseCircleOutlined />}>
                未连接
              </Tag>
            )}
          </Space>
        }
        style={{ marginBottom: 16 }}
      >
        {config?.connected ? (
          <Descriptions column={1} size="small">
            <Descriptions.Item label="Vault 名称">
              <Text strong>{config.vault_name}</Text>
            </Descriptions.Item>
            <Descriptions.Item label="Vault 路径">
              <Text code>{config.vault_path}</Text>
            </Descriptions.Item>
            <Descriptions.Item label="Markdown 文件数">
              <Tag color="blue">{config.file_count} 个文件</Tag>
            </Descriptions.Item>
          </Descriptions>
        ) : (
          <Alert
            type="info"
            message="尚未配置 Obsidian Vault"
            description="请在下方的输入框中输入 Vault 的本地路径。"
            showIcon
          />
        )}
      </Card>

      {/* 配置 */}
      <Card
        title={
          <Space>
            <FolderOpenOutlined />
            Vault 配置
          </Space>
        }
        style={{ marginBottom: 16 }}
      >
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Input
            placeholder="输入 Obsidian Vault 路径，如 C:\Users\xxx\Documents\MyVault"
            value={vaultPath}
            onChange={(e) => setVaultPath(e.target.value)}
            prefix={<FolderOutlined />}
            size="large"
          />
          <Space wrap>
            <Button
              icon={<RadarChartOutlined />}
              onClick={handleDetect}
              loading={detecting}
            >
              自动检测本机 Obsidian
            </Button>
            <Button
              type="primary"
              icon={<LinkOutlined />}
              onClick={handleSaveConfig}
              loading={saving}
            >
              连接 Vault
            </Button>
            {config?.connected && (
              <Popconfirm
                title="确定要断开 Vault 连接吗？"
                onConfirm={handleDisconnect}
                okText="确定"
                cancelText="取消"
              >
                <Button danger icon={<DisconnectOutlined />}>
                  断开连接
                </Button>
              </Popconfirm>
            )}
          </Space>
          {showDetected && detectedVaults.length > 0 && (
            <div
              style={{
                border: '1px solid var(--ds-border)',
                borderRadius: 8,
                padding: 12,
                background: 'var(--ds-surface-secondary)',
              }}
            >
              <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
                检测到本机 {obsidianInstalled ? 'Obsidian Vault' : '目录'}，选择后将自动填入路径：
              </div>
              {detectedVaults.map((vault) => (
                <div
                  key={vault.id || vault.path}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '6px 8px',
                    borderRadius: 6,
                    marginBottom: 4,
                    background: 'var(--ds-surface)',
                    border: vault.is_current ? '1px solid var(--ds-success)' : '1px solid var(--ds-border-subtle)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <FolderOutlined style={{ color: vault.exists ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)' }} />
                    <span style={{ fontWeight: 500 }}>{vault.name}</span>
                    <span
                      style={{
                        color: 'var(--ds-text-tertiary)',
                        fontSize: 12,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        maxWidth: 280,
                      }}
                    >
                      {vault.path}
                    </span>
                    {vault.is_current ? (
                      <Tag color="green" style={{ marginInlineEnd: 0 }}>
                        当前使用
                      </Tag>
                    ) : !vault.exists ? (
                      <Tag color="default" style={{ marginInlineEnd: 0 }}>
                        路径失效
                      </Tag>
                    ) : (
                      <Tag color="blue" style={{ marginInlineEnd: 0 }}>
                        可用
                      </Tag>
                    )}
                  </div>
                  <Button size="small" type="link" onClick={() => handleUseDetected(vault)}>
                    使用此路径
                  </Button>
                </div>
              ))}
            </div>
          )}
        </Space>
      </Card>

      {/* 文件浏览 */}
      {config?.connected && (
        <Card
          title={
            <Space>
              <FileTextOutlined />
              Vault 文件
              <Button
                type="text"
                size="small"
                icon={<ReloadOutlined />}
                onClick={() => fetchFiles(currentPath)}
              />
            </Space>
          }
          extra={
            <Space>
              {currentPath && (
                <Button
                  size="small"
                  onClick={() => {
                    const parent = currentPath.split('/').slice(0, -1).join('/');
                    fetchFiles(parent);
                  }}
                >
                  上级目录
                </Button>
              )}
            </Space>
          }
          style={{ marginBottom: 16 }}
        >
          {loadingFiles ? (
            <Spin />
          ) : files.length === 0 ? (
            <Empty description="当前目录为空" />
          ) : (
            <Table
              dataSource={files}
              rowKey="path"
              size="small"
              pagination={false}
              columns={[
                {
                  title: '名称',
                  dataIndex: 'name',
                  key: 'name',
                  render: (name: string, record: VaultFile) => (
                    <Button
                      type="link"
                      icon={record.is_dir ? <FolderOutlined /> : <FileTextOutlined />}
                      onClick={() => {
                        if (record.is_dir) {
                          fetchFiles(record.path);
                        } else {
                          handleReadFile(record.path);
                        }
                      }}
                      style={{ padding: 0 }}
                    >
                      {name}
                    </Button>
                  ),
                },
                {
                  title: '类型',
                  dataIndex: 'is_dir',
                  key: 'type',
                  width: 80,
                  render: (isDir: boolean) =>
                    isDir ? (
                      <Tag color="blue">目录</Tag>
                    ) : (
                      <Tag>文件</Tag>
                    ),
                },
                {
                  title: '大小',
                  dataIndex: 'size',
                  key: 'size',
                  width: 100,
                  render: (size: number) =>
                    size > 1024 ? `${(size / 1024).toFixed(1)} KB` : `${size} B`,
                },
              ]}
            />
          )}
        </Card>
      )}

      {/* 文件内容预览 */}
      <Modal
        title={selectedFile?.path}
        open={!!selectedFile}
        onCancel={() => setSelectedFile(null)}
        width={panelWidth(800)}
        footer={null}
      >
        <div
          style={{
            maxHeight: 500,
            overflow: 'auto',
            background: 'var(--ds-surface-secondary)',
            padding: 16,
            borderRadius: 8,
            fontFamily: 'monospace',
            fontSize: 13,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          {selectedFile?.content || '无内容'}
        </div>
      </Modal>
    </div>
  );
};

export default ObsidianSettings;