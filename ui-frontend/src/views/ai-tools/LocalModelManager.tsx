import { useState, useEffect, useCallback } from 'react';
import {
  Space, Button, Popconfirm, Tag, Badge, Spin, Tooltip, Progress, message, Typography, Modal, Input,
} from 'antd';
import {
  DeleteOutlined, ReloadOutlined, CheckCircleOutlined, DownOutlined, UpOutlined, FolderOpenOutlined,
  SwapOutlined, RollbackOutlined,
} from '@ant-design/icons';
import { Icon } from '../../design-system/icons';
import { showGuidance } from '../../utils/guidance';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { pickDirectory } from '@/components/settings/pickDirectory';
import client, { aiClient } from '@/api/client';

const { Text } = Typography;

export interface LocalModelManagerProps {
  isDark?: boolean;
  onRegisterSuccess?: () => void;
  onDeleteSuccess?: () => void;
}

export function LocalModelManager({ isDark: _isDark, onRegisterSuccess, onDeleteSuccess }: LocalModelManagerProps) {
  const [loading, setLoading] = useState(false);
  const [models, setModels] = useState<Array<{
    filename: string;
    size: number;
    size_human: string;
    registered: boolean;
  }>>([]);
  const [totalSize, setTotalSize] = useState('');
  const [orphanBlobs, setOrphanBlobs] = useState(0);
  const [orphanSize, setOrphanSize] = useState('');
  const [deleting, setDeleting] = useState<string | null>(null);
  const [cleaning, setCleaning] = useState(false);
  const [expanded, setExpanded] = useState(true);
  const [registering, setRegistering] = useState<string | null>(null);
  const [selectedFiles, setSelectedFiles] = useState<Set<string>>(new Set());
  const [batchRegistering, setBatchRegistering] = useState(false);
  // 注册进度: { [model_name]: { progress, stage, status } }
  const [registerProgress, setRegisterProgress] = useState<Record<string, { progress: number; stage: string; status: string }>>({});
  const [modelsDir, setModelsDir] = useState<string>('');
  const [isCustomDir, setIsCustomDir] = useState<boolean>(false);
  const [openingFolder, setOpeningFolder] = useState(false);
  const [changingDir, setChangingDir] = useState(false);
  const [dirModalOpen, setDirModalOpen] = useState(false);
  const [dirInput, setDirInput] = useState('');

  const handleOpenFolder = useCallback(async () => {
    setOpeningFolder(true);
    try {
      const res: any = await client.post('/ollama/open-folder');
      if (res.success) {
        message.success(res.message || '已打开本地模型文件夹');
      } else {
        message.warning(res.message || '打开模型文件夹失败');
      }
    } catch {
      message.error('打开本地模型文件夹请求失败');
    } finally {
      setOpeningFolder(false);
    }
  }, []);

  const fetchModels = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await client.get('/ollama/local-models');
      if (res.success) {
        const d = res.data;
        setModels(d.models || []);
        setTotalSize(d.total_size_human || '0 B');
        setOrphanBlobs(d.orphan_blobs || 0);
        setOrphanSize(d.orphan_size_human || '0 B');
        if (d.models_dir) setModelsDir(d.models_dir);
        setIsCustomDir(Boolean(d.is_custom_dir));
      }
    } catch {
      showGuidance('获取本地模型列表失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchModels(); }, [fetchModels]);

  const applyModelsDir = useCallback(async (targetDir: string | null, reset = false) => {
    setChangingDir(true);
    try {
      const res: any = await client.put('/ollama/models-dir', reset ? { reset: true } : { models_dir: targetDir });
      if (res.success) {
        if (res.data?.models_dir) setModelsDir(res.data.models_dir);
        setIsCustomDir(Boolean(res.data?.is_custom_dir));
        message.success(res.message || (reset ? '已恢复默认模型目录' : '已更改本地模型目录'));
        setDirModalOpen(false);
        await fetchModels();
        onRegisterSuccess?.();
      } else {
        message.warning(res.message || '更改模型目录失败');
      }
    } catch {
      message.error('更改模型目录请求失败');
    } finally {
      setChangingDir(false);
    }
  }, [fetchModels, onRegisterSuccess]);

  const handleChangeDir = useCallback(async () => {
    const hasNativePicker = typeof window !== 'undefined' && (
      typeof (window as any).__LIZUI_SHELL__?.pickDirectory === 'function'
      || typeof (window as any).showDirectoryPicker === 'function'
    );
    if (hasNativePicker) {
      const picked = await pickDirectory();
      if (picked) {
        await applyModelsDir(picked, false);
      }
      return;
    }
    setDirInput(modelsDir || '');
    setDirModalOpen(true);
  }, [applyModelsDir, modelsDir]);

  const handleDelete = useCallback(async (filename: string) => {
    setDeleting(filename);
    try {
      const res: any = await client.post('/ollama/local-models/delete', { filename });
      if (res.success) {
        message.success(res.message || `已删除 ${filename}`);
        const storeModels = useSettingsStore.getState().models;
        const nameNorm = filename.replace('.gguf', '').toLowerCase().replace(/[^a-z0-9]/g, '');
        storeModels.forEach((m: any) => {
          if (m.provider === 'ollama' && m.id) {
            const idNorm = (m.id || '').toLowerCase().replace(/[^a-z0-9]/g, '');
            if (idNorm.includes(nameNorm) || nameNorm.includes(idNorm)) {
              useSettingsStore.getState().deleteModel(m.id);
            }
          }
        });
        fetchModels();
        onDeleteSuccess?.();
      } else {
        showGuidance(res.message || '删除失败');
      }
    } catch {
      showGuidance('删除请求失败');
    } finally {
      setDeleting(null);
    }
  }, [fetchModels, onDeleteSuccess]);

  const handleCleanup = useCallback(async () => {
    setCleaning(true);
    try {
      const res: any = await client.post('/ollama/local-models/cleanup');
      if (res.success) {
        message.success(res.message || '清理完成');
        fetchModels();
      } else {
        showGuidance(res.message || '清理失败');
      }
    } catch {
      showGuidance('清理请求失败');
    } finally {
      setCleaning(false);
    }
  }, [fetchModels]);

  const handleRegisterSingle = useCallback(async (filename: string) => {
    setRegistering(filename);
    try {
      const res: any = await aiClient.post('/ollama/register', { gguf_path: filename });
      if (res.success) {
        if (res.data?.status === 'done') {
          message.success(`${filename} 注册成功`);
          setRegisterProgress(prev => { const n = { ...prev }; delete n[res.data.model_name]; return n; });
          fetchModels();
          onRegisterSuccess?.();
        } else if (res.data?.status === 'running') {
          message.info(`${filename} 正在注册中，请稍候...`);
          setRegisterProgress(prev => ({ ...prev, [res.data.model_name]: { progress: 0, stage: '初始化', status: 'running' } }));
          const pollTimer = setInterval(async () => {
            try {
              const statusRes: any = await aiClient.get('/ollama/register-status', { params: { model_name: res.data.model_name } });
              const taskStatus = statusRes.data?.status;
              const taskMessage = statusRes.data?.message;
              const taskProgress = statusRes.data?.progress ?? 0;
              const taskStage = statusRes.data?.stage ?? '';
              setRegisterProgress(prev => ({ ...prev, [res.data.model_name]: { progress: taskProgress, stage: taskStage, status: taskStatus } }));
              if (taskStatus === 'done') {
                clearInterval(pollTimer);
                clearTimeout(timeoutTimer);
                message.success(`${filename} 注册成功`);
                setRegisterProgress(prev => { const n = { ...prev }; delete n[res.data.model_name]; return n; });
                fetchModels();
                onRegisterSuccess?.();
                setRegistering(null);
              } else if (taskStatus === 'failed') {
                clearInterval(pollTimer);
                clearTimeout(timeoutTimer);
                showGuidance(taskMessage || '注册失败');
                setRegisterProgress(prev => { const n = { ...prev }; delete n[res.data.model_name]; return n; });
                setRegistering(null);
              }
            } catch { /* 继续轮询 */ }
          }, 2000);
          const timeoutTimer = setTimeout(() => {
            clearInterval(pollTimer);
            showGuidance(`${filename} 注册超时，请检查 Ollama 服务状态后重试`);
            setRegisterProgress(prev => { const n = { ...prev }; delete n[res.data.model_name]; return n; });
            setRegistering(null);
          }, 600000);
          return;
        } else {
          message.success(res.message || `${filename} 注册成功`);
          fetchModels();
          onRegisterSuccess?.();
        }
      } else {
        showGuidance(res.message || '注册失败');
      }
    } catch (e: any) {
      const msg = e?.response?.data?.message || e?.message || '注册请求失败';
      showGuidance(msg);
    }
    setRegistering(null);
  }, [fetchModels, onRegisterSuccess]);

  const handleBatchRegister = useCallback(async () => {
    const files = Array.from(selectedFiles).filter(f => {
      const m = models.find(m => m.filename === f);
      return m && !m.registered;
    });
    if (files.length === 0) {
      message.warning('请先选择未注册的模型文件');
      return;
    }
    setBatchRegistering(true);
    message.info(`开始批量注册 ${files.length} 个模型...`);

    const results = await Promise.allSettled(
      files.map(async (filename) => {
        try {
          const res: any = await aiClient.post('/ollama/register', { gguf_path: filename });
          if (res.success && res.data?.status === 'done') {
            return { filename, success: true };
          }
          if (res.success && res.data?.status === 'running') {
            const modelName = res.data.model_name;
            setRegisterProgress(prev => ({ ...prev, [modelName]: { progress: 0, stage: '初始化', status: 'running' } }));
            return new Promise<{ filename: string; success: boolean }>((resolve) => {
              const pollTimer = setInterval(async () => {
                try {
                  const statusRes: any = await aiClient.get('/ollama/register-status', { params: { model_name: modelName } });
                  const taskStatus = statusRes.data?.status;
                  const taskProgress = statusRes.data?.progress ?? 0;
                  const taskStage = statusRes.data?.stage ?? '';
                  setRegisterProgress(prev => ({ ...prev, [modelName]: { progress: taskProgress, stage: taskStage, status: taskStatus } }));
                  if (statusRes.data?.status === 'done') {
                    clearInterval(pollTimer);
                    setRegisterProgress(prev => { const n = { ...prev }; delete n[modelName]; return n; });
                    resolve({ filename, success: true });
                  } else if (statusRes.data?.status === 'failed') {
                    clearInterval(pollTimer);
                    setRegisterProgress(prev => { const n = { ...prev }; delete n[modelName]; return n; });
                    resolve({ filename, success: false });
                  }
                } catch { /* 继续轮询 */ }
              }, 2000);
              setTimeout(() => { clearInterval(pollTimer); setRegisterProgress(prev => { const n = { ...prev }; delete n[modelName]; return n; }); resolve({ filename, success: false }); }, 600000);
            });
          }
          return { filename, success: false };
        } catch {
          return { filename, success: false };
        }
      })
    );

    const successCount = results.filter(r => r.status === 'fulfilled' && r.value.success).length;
    const failCount = files.length - successCount;

    if (successCount > 0) {
      message.success(`${successCount} 个模型注册成功${failCount > 0 ? `，${failCount} 个失败` : ''}`);
    } else {
      showGuidance('全部注册失败，请检查 Ollama 服务状态');
    }

    setSelectedFiles(new Set());
    setBatchRegistering(false);
    fetchModels();
    onRegisterSuccess?.();
  }, [selectedFiles, models, fetchModels, onRegisterSuccess]);

  const toggleSelect = useCallback((filename: string) => {
    setSelectedFiles(prev => {
      const next = new Set(prev);
      if (next.has(filename)) next.delete(filename);
      else next.add(filename);
      return next;
    });
  }, []);

  const unregisteredModels = models.filter(m => !m.registered);
  const allUnregisteredSelected = unregisteredModels.length > 0 && unregisteredModels.every(m => selectedFiles.has(m.filename));

  const filenameToModelName = useCallback((filename: string) => {
    return filename.replace(/\.gguf$/i, '').replace(/ /g, '-').replace(/_/g, '-').replace(/[()]/g, '');
  }, []);

  const getRegisterProgress = useCallback((filename: string) => {
    const modelName = filenameToModelName(filename);
    return registerProgress[modelName] || null;
  }, [registerProgress, filenameToModelName]);

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: expanded ? 12 : 0, flexWrap: 'wrap', gap: 8 }}>
        <Space size={10}>
          <div style={{ width: 34, height: 34, borderRadius: 9, background: 'var(--ds-surface-secondary)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Icon name="folder" size={17} tone="accent" />
          </div>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Text strong style={{ color: 'var(--ds-text-primary)' }}>本地模型文件管理</Text>
              <Text type="secondary" style={{ fontSize: 12 }}>（共 {models.length} 个文件，占用 {totalSize}）</Text>
            </div>
            {modelsDir && (
              <div style={{ fontSize: 11, color: 'var(--ds-text-secondary)', marginTop: 2, display: 'flex', alignItems: 'center', gap: 4 }}>
                <span>存储路径:</span>
                <span
                  style={{
                    maxWidth: 320,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    cursor: 'pointer',
                    textDecoration: 'underline',
                  }}
                  title={`点击打开文件夹: ${modelsDir}`}
                  onClick={handleOpenFolder}
                >
                  {modelsDir}
                </span>
                <Button
                  type="text"
                  size="small"
                  icon={<FolderOpenOutlined />}
                  loading={openingFolder}
                  onClick={handleOpenFolder}
                  style={{ padding: '0 4px', height: 20, fontSize: 11 }}
                  title="在文件资源管理器中打开"
                >
                  打开文件夹
                </Button>
                <Button
                  type="text"
                  size="small"
                  icon={<SwapOutlined />}
                  loading={changingDir}
                  onClick={handleChangeDir}
                  style={{ padding: '0 4px', height: 20, fontSize: 11 }}
                  title="选择电脑上存放 GGUF 模型的其他文件夹"
                >
                  更改路径
                </Button>
                {isCustomDir && (
                  <Button
                    type="text"
                    size="small"
                    icon={<RollbackOutlined />}
                    loading={changingDir}
                    onClick={() => void applyModelsDir(null, true)}
                    style={{ padding: '0 4px', height: 20, fontSize: 11 }}
                    title="恢复默认软件模型目录"
                  >
                    恢复默认
                  </Button>
                )}
              </div>
            )}
          </div>
        </Space>
        <Space size={8}>
          {expanded && (
            <>
              {unregisteredModels.length > 0 && (
                <>
                  <Button
                    size="small"
                    onClick={() => {
                      if (allUnregisteredSelected) {
                        setSelectedFiles(new Set());
                      } else {
                        setSelectedFiles(new Set(unregisteredModels.map(m => m.filename)));
                      }
                    }}
                  >
                    {allUnregisteredSelected ? '取消全选' : `全选未注册(${unregisteredModels.length})`}
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    loading={batchRegistering}
                    disabled={selectedFiles.size === 0}
                    onClick={handleBatchRegister}
                  >
                    批量注册{selectedFiles.size > 0 ? `(${selectedFiles.size})` : ''}
                  </Button>
                </>
              )}
              <Button
                size="small"
                icon={<ReloadOutlined spin={loading} />}
                onClick={fetchModels}
                loading={loading}
              >
                刷新
              </Button>
            </>
          )}
          <Button
            size="small"
            type="text"
            icon={expanded ? <UpOutlined /> : <DownOutlined />}
            onClick={() => setExpanded(e => !e)}
          >
            {expanded ? '收起' : '展开管理'}
          </Button>
        </Space>
      </div>
      <Modal
        title="更改本地模型存储路径"
        open={dirModalOpen}
        onCancel={() => setDirModalOpen(false)}
        onOk={() => void applyModelsDir(dirInput.trim(), false)}
        okText="保存并扫描"
        cancelText="取消"
        confirmLoading={changingDir}
        okButtonProps={{ disabled: !dirInput.trim() }}
      >
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
          请输入存放本地 GGUF 模型文件的绝对文件夹路径，保存后会立即扫描该目录：
        </div>
        <Input
          value={dirInput}
          onChange={(e) => setDirInput(e.target.value)}
          placeholder="例如 D:\AI-Models\gguf"
          onPressEnter={() => { if (dirInput.trim()) void applyModelsDir(dirInput.trim(), false); }}
        />
      </Modal>

      {expanded && (
        <div style={{ marginTop: 8 }}>
          {loading && models.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '24px 0' }}>
              <Spin size="small" />
              <div style={{ marginTop: 8, fontSize: 12, color: 'var(--ds-text-secondary)' }}>加载中...</div>
            </div>
          ) : models.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '16px 0', color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
              暂未检测到本地 GGUF 模型文件。下载模型后将自动保存在此。
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 280, overflowY: 'auto', paddingRight: 4 }}>
                {models.map(m => {
                  const isSelected = selectedFiles.has(m.filename);
                  return (
                    <div
                      key={m.filename}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        padding: '6px 12px',
                        borderRadius: 6,
                        background: isSelected
                          ? 'var(--ds-color-primary-bg)'
                          : 'var(--ds-surface-secondary)',
                        border: isSelected
                          ? '1px solid var(--ds-color-primary-border)'
                          : '1px solid var(--ds-border)',
                        fontSize: 12,
                        transition: 'all 0.15s ease',
                      }}
                    >
                      <Space size={8} style={{ minWidth: 0, flex: 1 }}>
                        {!m.registered && (
                          <input
                            type="checkbox"
                            checked={isSelected}
                            onChange={() => toggleSelect(m.filename)}
                            style={{ cursor: 'pointer', accentColor: 'var(--ds-accent)' }}
                          />
                        )}
                        <Text
                          ellipsis
                          style={{
                            maxWidth: 320,
                            color: 'var(--ds-text-primary)',
                            fontWeight: 500,
                          }}
                          title={m.filename}
                        >
                          {m.filename}
                        </Text>
                        <Tag style={{ margin: 0, fontSize: 11 }}>{m.size_human}</Tag>
                        {m.registered ? (
                          <Tag color="green" icon={<CheckCircleOutlined />} style={{ margin: 0, fontSize: 11 }}>
                            已注册
                          </Tag>
                        ) : (
                          <Tag color="orange" style={{ margin: 0, fontSize: 11 }}>
                            未注册
                          </Tag>
                        )}
                      </Space>
                      <Space size={6} style={{ flexShrink: 0 }}>
                        {!m.registered && (() => {
                          const prog = getRegisterProgress(m.filename);
                          const isRegThis = registering === m.filename || (prog && prog.status === 'running');
                          if (isRegThis && prog) {
                            return (
                              <Space size={4} style={{ minWidth: 140 }}>
                                <Progress
                                  percent={prog.progress}
                                  size="small"
                                  status="active"
                                  style={{ width: 80, margin: 0 }}
                                />
                                <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
                                  {prog.stage || '注册中'}
                                </span>
                              </Space>
                            );
                          }
                          return (
                            <Tooltip title="一键注册到 Ollama 本地模型服务，无需命令行">
                              <Button
                                size="small"
                                type="link"
                                loading={registering === m.filename}
                                onClick={() => handleRegisterSingle(m.filename)}
                                style={{ padding: '0 6px', fontSize: 11 }}
                              >
                                注册到 Ollama
                              </Button>
                            </Tooltip>
                          );
                        })()}
                        <Popconfirm
                          title={`确定要删除 ${m.filename} 吗？`}
                          description="此操作不可恢复，已注册的模型需要重新注册"
                          onConfirm={() => handleDelete(m.filename)}
                          okText="删除"
                          cancelText="取消"
                          okButtonProps={{ danger: true }}
                        >
                          <Button
                            size="small"
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                            loading={deleting === m.filename}
                            style={{ padding: '0 4px' }}
                            title="删除文件"
                          />
                        </Popconfirm>
                      </Space>
                    </div>
                  );
                })}
              </div>

              {orphanBlobs > 0 && (
                <div style={{
                  marginTop: 10,
                  padding: '8px 12px',
                  borderRadius: 6,
                  background: 'var(--ds-color-warning-bg)',
                  border: '1px solid var(--ds-color-warning-border)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 8,
                }}>
                  <Space size={6}>
                    <Badge status="warning" />
                    <Text style={{ fontSize: 12, color: 'var(--ds-color-warning-text)' }}>
                      检测到 {orphanBlobs} 个残留缓存碎片（占用 {orphanSize}）
                    </Text>
                  </Space>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      下载中断或模型移除后留下的临时残留数据
                    </Text>
                    <Popconfirm
                      title="清理缓存碎片"
                      description={`确定要清理这 ${orphanBlobs} 个临时残留碎片（${orphanSize}）吗？不会影响已下载的完整模型。`}
                      onConfirm={handleCleanup}
                      okText="清理"
                      cancelText="取消"
                      okButtonProps={{ danger: true }}
                    >
                      <Button size="small" danger loading={cleaning}>一键清理</Button>
                    </Popconfirm>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </>
  );
}
