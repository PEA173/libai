import React, { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Card, Button, Tag, Modal, Form, Input, Select, Switch,
  Space, Typography, Popconfirm, Tooltip, App,
  Row, Col, Empty, Spin, Tabs, Alert
} from 'antd';
import {
  PlusOutlined, ReloadOutlined, DeleteOutlined,
  ApiOutlined, LinkOutlined, DisconnectOutlined,
  ToolOutlined, CheckCircleOutlined, ExclamationCircleOutlined,
  SyncOutlined, EditOutlined, FileTextOutlined, FolderOpenOutlined
} from '@ant-design/icons';
import {
  mcpApi,
  type MCPServerInfo,
  type MCPToolItem,
  type CreateMCPServerParams,
  type MCPPresetItem,
  type MCPResourceItem,
  type MCPResourceTemplateItem,
  type MCPResourceReadView,
} from '../../api/mcp';
import { renderMessageContent } from '../../components/ai/chat-renderer';

const { Title, Text, Paragraph } = Typography;
const { TextArea } = Input;

function maskSensitiveValue(val: string): string {
  if (!val) return '';
  if (val === '***[CONFIGURED]***') return '***[已配置保密]***';
  if (val.length <= 8) return '********';
  return val.slice(0, 3) + '****' + val.slice(-3);
}

export const MCPSettingsSection: React.FC = () => {
  const { message } = App.useApp();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedServerName = searchParams.get('server');
  const handledServerRequestRef = useRef<string | null>(null);
  const [servers, setServers] = useState<MCPServerInfo[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [serversLoaded, setServersLoaded] = useState(false);
  const [allTools, setAllTools] = useState<MCPToolItem[]>([]);

  // 添加/编辑服务器弹窗状态
  const [isModalOpen, setIsModalOpen] = useState<boolean>(false);
  const [editingServer, setEditingServer] = useState<MCPServerInfo | null>(null);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [testing, setTesting] = useState<boolean>(false);
  const [testingServerName, setTestingServerName] = useState<string | null>(null);
  const [form] = Form.useForm();
  const transportType = Form.useWatch('transport_type', form);
  // 授权可见性：stdio 服务会真的拉起一个本地进程，把最终命令行原样摊给用户看
  const watchCommand = Form.useWatch('command', form);
  const watchArgs = Form.useWatch('args', form);
  const composedCommand = [String(watchCommand ?? '').trim(), String(watchArgs ?? '').trim()]
    .filter(Boolean)
    .join(' ');

  // 工具查看抽屉状态
  const [isDrawerOpen, setIsDrawerOpen] = useState<boolean>(false);
  const [selectedServerName, setSelectedServerName] = useState<string>('');
  const [serverDrawerTools, setServerDrawerTools] = useState<MCPToolItem[]>([]);
  const [drawerLoading, setDrawerLoading] = useState<boolean>(false);
  const [drawerTab, setDrawerTab] = useState<string>('tools');

  // P1-2：资源浏览器（resources / resource templates）+ 预设目录 + 内核同步提示
  const [presets, setPresets] = useState<MCPPresetItem[]>([]);
  const [presetsLoading, setPresetsLoading] = useState<boolean>(false);
  const [serverResources, setServerResources] = useState<MCPResourceItem[]>([]);
  const [resourceTemplates, setResourceTemplates] = useState<MCPResourceTemplateItem[]>([]);
  const [resourceViews, setResourceViews] = useState<Record<string, MCPResourceReadView>>({});
  const [readingUri, setReadingUri] = useState<string>('');
  const [resourcesLoading, setResourcesLoading] = useState<boolean>(false);
  const [resourceNotice, setResourceNotice] = useState<string>('');
  const [syncNotice, setSyncNotice] = useState<string>('');

  const fetchServersAndTools = useCallback(async () => {
    setLoading(true);
    try {
      const res = await mcpApi.listServers();
      const rawServers = res?.data?.servers ?? (res as any)?.servers;
      const normalized: MCPServerInfo[] = Array.isArray(rawServers)
        ? rawServers.map((s: MCPServerInfo) => ({
            ...s,
            transportType: s.transportType || s.transport_type || 'stdio',
            transport_type: s.transport_type || s.transportType || 'stdio',
            toolsCount: s.toolsCount ?? s.tools_count ?? 0,
            tools_count: s.tools_count ?? s.toolsCount ?? 0,
            autoReconnect: (s.autoReconnect ?? s.auto_reconnect) !== false,
            auto_reconnect: (s.auto_reconnect ?? s.autoReconnect) !== false,
            lastError: s.lastError || s.last_error || '',
            last_error: s.last_error || s.lastError || '',
            connectedAt: s.connectedAt ?? s.connected_at,
            connected_at: s.connected_at ?? s.connectedAt,
          }))
        : [];
      setServers(normalized);

      const toolsRes = await mcpApi.listTools();
      const toolList = toolsRes?.data?.tools ?? (toolsRes as any)?.tools;
      setAllTools(Array.isArray(toolList) ? toolList : []);
    } catch (err: unknown) {
      console.warn('[mcp] 读取服务信息失败', err);
      message.error('读取服务信息失败，请稍后再试');
    } finally {
      setLoading(false);
      setServersLoaded(true);
    }
  }, [message]);

  useEffect(() => {
    fetchServersAndTools();
  }, [fetchServersAndTools]);

  const fetchPresets = useCallback(async () => {
    setPresetsLoading(true);
    try {
      const res = await mcpApi.listPresets();
      const list = res?.data?.presets ?? (res as any)?.presets;
      setPresets(Array.isArray(list) ? list : []);
    } catch (err) {
      console.warn('[mcp] 读取预设目录失败', err);
      setPresets([]);
    } finally {
      setPresetsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchPresets();
  }, [fetchPresets]);

  /** P1-2：后端在每次 MCP 变更后给出「下一轮对话生效」的内核同步结论。 */
  const applySyncNotice = useCallback((sync: Record<string, any> | null | undefined) => {
    const msg = sync?.message;
    if (typeof msg === 'string' && msg.trim()) {
      setSyncNotice(msg);
    }
  }, []);

  const parseFormEnvAndArgs = (values: Record<string, any>) => {
    let argsArray: string[] = [];
    if (typeof values.args === 'string' && values.args.trim()) {
      argsArray = values.args.trim().split(/\s+/).filter(Boolean);
    } else if (Array.isArray(values.args)) {
      argsArray = values.args;
    }

    let envObj: Record<string, string> = {};
    if (typeof values.env === 'string' && values.env.trim()) {
      try {
        envObj = JSON.parse(values.env);
      } catch {
        values.env.split('\n').forEach((line: string) => {
          const parts = line.split('=');
          if (parts.length >= 2) {
            envObj[parts[0].trim()] = parts.slice(1).join('=').trim();
          }
        });
      }
    }
    return { argsArray, envObj };
  };

  const handleTestConnection = async () => {
    try {
      const values = await form.validateFields();
      setTesting(true);
      const { argsArray, envObj } = parseFormEnvAndArgs(values);
      const params: CreateMCPServerParams = {
        name: values.name?.trim() || 'probe_test',
        transport_type: values.transport_type,
        command: values.command?.trim() || '',
        args: argsArray,
        url: values.url?.trim() || '',
        env: envObj,
        timeout: 10,
      };
      const res = await mcpApi.testConnection(params);
      if (res?.data?.connected) {
        message.success(res.message || `测试连通成功！已探测到 ${res.data.tools_count} 个工具`);
      } else {
        message.error(res?.message || '连通性测试未通过，请检查命令或服务端点');
      }
    } catch (err: unknown) {
      const e = err as { errorFields?: unknown; response?: { data?: { detail?: string } }; message?: string };
      if (e?.errorFields) return;
      message.error(`测试异常: ${e?.response?.data?.detail || e?.message || '连接失败'}`);
    } finally {
      setTesting(false);
    }
  };

  const handleTestExistingServer = async (server: MCPServerInfo) => {
    setTestingServerName(server.name);
    try {
      const transport = (server.transportType || server.transport_type || 'stdio') as CreateMCPServerParams['transport_type'];
      const params: CreateMCPServerParams = {
        name: server.name,
        transport_type: transport,
        command: server.command || '',
        args: server.args || [],
        url: server.url || '',
        env: server.env || {},
        timeout: 10,
      };
      const res = await mcpApi.testConnection(params);
      if (res?.data?.connected) {
        message.success(`[${server.name}] 连通性测试通过！探测到 ${res.data.tools_count} 个工具`);
      } else {
        message.error(`[${server.name}] 连通测试失败: ${res?.message || '未能建立连接'}`);
      }
    } catch (err: unknown) {
      const e = err as { message?: string };
      message.error(`[${server.name}] 测试失败: ${e?.message || '网络异常'}`);
    } finally {
      setTestingServerName(null);
    }
  };

  const handleOpenAdd = () => {
    setEditingServer(null);
    form.resetFields();
    form.setFieldsValue({
      transport_type: 'stdio',
      auto_reconnect: true,
      timeout: 30,
    });
    setIsModalOpen(true);
  };

  const handleOpenEdit = useCallback((server: MCPServerInfo) => {
    setEditingServer(server);
    let envStr = '';
    if (server.env) {
      envStr = Object.entries(server.env).map(([k, v]) => `${k}=${v}`).join('\n');
    }
    const transport = server.transportType || server.transport_type || 'stdio';
    const autoRec = (server.autoReconnect ?? server.auto_reconnect) !== false;
    form.setFieldsValue({
      name: server.name,
      transport_type: transport,
      command: server.command || '',
      args: (server.args || []).join(' '),
      url: server.url || '',
      env: envStr,
      timeout: server.timeout || 30,
      auto_reconnect: autoRec,
    });
    setIsModalOpen(true);
  }, [form]);

  // 支持从 MCP 管道卡片右键直达指定服务器的编辑窗口，复用原有编辑流程。
  useEffect(() => {
    if (!requestedServerName) {
      handledServerRequestRef.current = null;
      return;
    }
    if (!serversLoaded || loading) return;
    if (handledServerRequestRef.current === requestedServerName) return;
    handledServerRequestRef.current = requestedServerName;

    const server = servers.find((item) => item.name === requestedServerName);
    if (server) {
      handleOpenEdit(server);
    } else {
      message.info(`没有找到「${requestedServerName}」这项服务，请确认它仍然存在。`);
    }

    setSearchParams((current) => {
      const nextParams = new URLSearchParams(current);
      nextParams.delete('server');
      nextParams.set('tab', 'mcp');
      return nextParams;
    }, { replace: true });
  }, [requestedServerName, serversLoaded, loading, servers, handleOpenEdit, setSearchParams, message]);

  const handleOpenDrawer = async (serverName: string) => {
    setSelectedServerName(serverName);
    setIsDrawerOpen(true);
    setDrawerTab('tools');
    setDrawerLoading(true);
    setResourcesLoading(true);
    setResourceViews({});
    setResourceNotice('');
    setServerResources([]);
    setResourceTemplates([]);

    // 三个请求各自落地、互不拖累：资源侧慢/超时不许把「工具」页一起卡住。
    const toolsTask = (async () => {
      try {
        const res = await mcpApi.listTools(serverName);
        const list = res?.data?.tools ?? (res as any)?.tools;
        setServerDrawerTools(Array.isArray(list) ? list : []);
      } catch {
        setServerDrawerTools([]);
      } finally {
        setDrawerLoading(false);
      }
    })();

    const resourcesTask = (async () => {
      try {
        const res = await mcpApi.listResources(serverName);
        const payload = res?.data;
        setServerResources(Array.isArray(payload?.resources) ? payload.resources : []);
        if (res?.code !== 0) {
          setResourceNotice(String(res?.message || ''));
        }
      } catch {
        setResourceNotice('读取资源列表失败，请确认该服务仍然连接');
      }
    })();

    const templatesTask = (async () => {
      try {
        const res = await mcpApi.listResourceTemplates(serverName);
        const payload = res?.data;
        setResourceTemplates(Array.isArray(payload?.templates) ? payload.templates : []);
      } catch {
        setResourceTemplates([]);
      }
    })();

    await Promise.allSettled([toolsTask, resourcesTask, templatesTask]);
    setResourcesLoading(false);
  };

  const handleReadResource = async (uri: string) => {
    setReadingUri(uri);
    try {
      const res = await mcpApi.readResource(selectedServerName, uri);
      const payload = res?.data;
      const view = payload?.documents
        ? { ok: payload.ok, uri: payload.uri || uri, message: res?.message || '', documents: payload.documents }
        : { ok: false, uri, message: res?.message || '读取资源失败', documents: [] };
      setResourceViews(prev => ({ ...prev, [uri]: view as MCPResourceReadView }));
      if (res?.code !== 0) {
        message.warning(res?.message || '该资源没有返回可展示的内容');
      }
    } catch (err: unknown) {
      const e = err as { response?: { data?: { detail?: string } }; message?: string };
      message.error(`读取资源失败: ${e?.response?.data?.detail || e?.message || '网络异常'}`);
    } finally {
      setReadingUri('');
    }
  };

  const handleAddOrUpdateServer = async (values: Record<string, any>) => {
    setSubmitting(true);
    try {
      const { argsArray, envObj } = parseFormEnvAndArgs(values);

      const params: CreateMCPServerParams = {
        name: values.name.trim(),
        transport_type: values.transport_type,
        command: values.command?.trim() || '',
        args: argsArray,
        url: values.url?.trim() || '',
        env: envObj,
        auto_reconnect: values.auto_reconnect !== false,
        timeout: values.timeout ? Number(values.timeout) : 30.0,
      };

      const res = await mcpApi.addServer(params);
      applySyncNotice(res?.data?.dsh_sync);
      message.success(editingServer ? `服务 [${params.name}] 配置已更新` : `服务 [${params.name}] 已添加并尝试连接`);
      setIsModalOpen(false);
      setEditingServer(null);
      form.resetFields();
      await fetchServersAndTools();
      await fetchPresets();
    } catch (err: unknown) {
      console.warn('[mcp] 保存服务失败', err);
      message.error('保存失败，请稍后再试');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteServer = async (name: string) => {
    try {
      const res = await mcpApi.deleteServer(name);
      applySyncNotice(res?.data?.dsh_sync);
      message.success(`服务器 [${name}] 已成功移除`);
      await fetchServersAndTools();
      await fetchPresets();
    } catch (err: unknown) {
      const e = err as { message?: string };
      message.error(`删除失败: ${e?.message || '操作异常'}`);
    }
  };

  const handleToggleConnect = async (server: MCPServerInfo) => {
    try {
      if (server.state === 'connected') {
        const res = await mcpApi.disconnectServer(server.name);
        applySyncNotice(res?.data?.dsh_sync);
        message.info(`已断开服务器 [${server.name}] 连接`);
      } else {
        const res = await mcpApi.connectServer(server.name);
        applySyncNotice(res?.data?.dsh_sync);
        message.success(`已连接服务器 [${server.name}]`);
      }
      await fetchServersAndTools();
    } catch (err: unknown) {
      const e = err as { message?: string };
      message.error(`连接切换失败: ${e?.message || '操作异常'}`);
    }
  };

  const handleRefreshTools = async (name: string) => {
    try {
      const res = await mcpApi.refreshTools(name);
      applySyncNotice(res?.data?.dsh_sync);
      const count = res?.data?.tools_registered ?? 0;
      message.success(`刷新成功，已注册 ${count} 个工具`);
      await fetchServersAndTools();
    } catch (err: unknown) {
      const e = err as { message?: string };
      message.error(`刷新失败: ${e?.message || '操作异常'}`);
    }
  };

  // T-081：列表额外透出的授权可见性字段（后端 snake_case，原样读取，只做展示）
  const spawnVisibility = (server: MCPServerInfo) =>
    server as MCPServerInfo & {
      spawn_blocked?: boolean;
      spawn_blocked_reason?: string;
      orphaned?: boolean;
    };

  const getStateTag = (server: MCPServerInfo) => {
    const vis = spawnVisibility(server);
    // 权限档不允许起本机命令时，不许显示成「未连接/异常」——那会让用户以为出故障而反复重连
    if (vis.spawn_blocked) {
      return <Tag color="orange">需要本地命令，当前权限档不允许</Tag>;
    }
    if (vis.orphaned) {
      return <Tag color="default">已保存，未运行</Tag>;
    }
    switch (server.state) {
      case 'connected':
        return <Tag icon={<CheckCircleOutlined />} color="success">已连接</Tag>;
      case 'connecting':
      case 'reconnecting':
        return <Tag icon={<SyncOutlined spin />} color="processing">连接中</Tag>;
      case 'error':
        return <Tag icon={<ExclamationCircleOutlined />} color="error">异常</Tag>;
      default:
        return <Tag color="default">未连接</Tag>;
    }
  };

  const getTransportTag = (type?: string) => {
    const rawType = String(type || 'stdio').toLowerCase();
    const colors: Record<string, string> = {
      stdio: 'blue',
      sse: 'purple',
      streamable_http: 'cyan',
      websocket: 'geekblue',
    };
    return <Tag color={colors[rawType] || 'default'}>{rawType.toUpperCase()}</Tag>;
  };

  return (
    <div style={{ padding: '8px 0' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <div>
          <Title level={5} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>
            🔌 MCP外部连接服务
          </Title>
          <Text type="secondary" style={{ fontSize: 13 }}>
            接入外部服务（如 GitHub、文件系统、数据库、搜索服务等），把它提供的能力接进 AI 助手。
          </Text>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={fetchServersAndTools} loading={loading}>
            刷新状态
          </Button>
          {servers.length > 0 && (
            <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenAdd}>
              添加外部服务
            </Button>
          )}
        </Space>
      </div>

      {syncNotice && (
        <Alert
          type="info"
          showIcon
          closable
          onClose={() => setSyncNotice('')}
          message="AI 助手内核同步"
          description={syncNotice}
          style={{ marginBottom: 12 }}
        />
      )}

      {/* 状态统计卡片 */}
      <Card size="small" style={{ marginBottom: 16, background: 'var(--ds-surface)' }}>
        <Row gutter={16}>
          <Col span={8}>
            <Text type="secondary">已配置服务器：</Text>
            <Text strong style={{ fontSize: 16, marginLeft: 8 }}>{servers.length}</Text>
          </Col>
          <Col span={8}>
            <Text type="secondary">当前就绪连接：</Text>
            <Text strong style={{ fontSize: 16, marginLeft: 8, color: 'var(--ds-success)' }}>
              {servers.filter(s => s.state === 'connected').length}
            </Text>
          </Col>
          <Col span={8}>
            <Text type="secondary">就绪 Agent 工具：</Text>
            <Text strong style={{ fontSize: 16, marginLeft: 8, color: 'var(--ds-accent)' }}>
              {allTools.length}
            </Text>
          </Col>
        </Row>
      </Card>

      {/* 服务器列表 */}
      {loading && servers.length === 0 ? (
        <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
      ) : servers.length === 0 ? (
        <Card style={{ textAlign: 'center', padding: 24, background: 'var(--ds-surface)' }}>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="暂未配置任何外部服务。既可连接本机程序，也可连接网络地址。"
          >
            <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenAdd}>
              添加外部服务
            </Button>
          </Empty>
        </Card>
      ) : (
        <Row gutter={[16, 16]}>
          {servers.map(server => (
            <Col xs={24} md={12} key={server.name}>
              <Card
                size="small"
                style={{
                  background: 'var(--ds-surface)',
                  border: '1px solid var(--ds-border)',
                  borderRadius: 8,
                }}
                title={
                  <Space>
                    <ApiOutlined style={{ color: 'var(--ds-accent)' }} />
                    <Text strong>{server.name}</Text>
                    {getTransportTag(server.transportType || server.transport_type)}
                    {getStateTag(server)}
                  </Space>
                }
                extra={
                  <Space>
                    {!spawnVisibility(server).spawn_blocked && (
                      <Tooltip title="连通性探测测试">
                        <Button
                          size="small"
                          type="text"
                          icon={<ApiOutlined />}
                          loading={testingServerName === server.name}
                          onClick={() => handleTestExistingServer(server)}
                        />
                      </Tooltip>
                    )}
                    <Tooltip title="编辑配置">
                      <Button
                        size="small"
                        type="text"
                        icon={<EditOutlined />}
                        onClick={() => handleOpenEdit(server)}
                      />
                    </Tooltip>
                    {!spawnVisibility(server).spawn_blocked && (
                      <Tooltip title={server.state === 'connected' ? '断开连接' : '建立连接'}>
                        <Button
                          size="small"
                          type="text"
                          icon={server.state === 'connected' ? <DisconnectOutlined /> : <LinkOutlined />}
                          onClick={() => handleToggleConnect(server)}
                        />
                      </Tooltip>
                    )}
                    <Tooltip title="刷新发现工具">
                      <Button
                        size="small"
                        type="text"
                        icon={<ReloadOutlined />}
                        onClick={() => handleRefreshTools(server.name)}
                      />
                    </Tooltip>
                    <Popconfirm
                      title="确定移除该外部服务？"
                      description="将注销它提供给 AI 助手的全部工具。"
                      onConfirm={() => handleDeleteServer(server.name)}
                    >
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                    </Popconfirm>
                  </Space>
                }
              >
                <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 8, minWidth: 0 }}>
                  {(server.transportType || server.transport_type) === 'stdio' ? (
                    <div style={{ minWidth: 0 }}>
                      <Text type="secondary">启动命令：</Text>
                      <code
                        style={{
                          display: 'block',
                          maxWidth: '100%',
                          marginTop: 2,
                          wordBreak: 'break-all',
                          overflowWrap: 'anywhere',
                          whiteSpace: 'pre-wrap',
                          lineHeight: 1.6,
                        }}
                      >
                        {server.command} {(server.args || []).join(' ')}
                      </code>
                    </div>
                  ) : (
                    <div>
                      <Text type="secondary">服务器地址：</Text>
                      <code style={{ wordBreak: 'break-all' }}>{server.url}</code>
                    </div>
                  )}
                </div>

                {server.env && Object.keys(server.env).length > 0 && (
                  <div style={{ fontSize: 11, marginBottom: 8, padding: '4px 8px', background: 'var(--ds-surface-secondary, var(--ds-bg-layout))', borderRadius: 4 }}>
                    <Text type="secondary" style={{ fontSize: 11 }}>环境变量 (已脱敏)：</Text>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 2 }}>
                      {Object.entries(server.env).map(([k, v]) => (
                        <Tag key={k} style={{ fontSize: 10, fontFamily: 'monospace', margin: 0 }}>
                          {k}={maskSensitiveValue(v)}
                        </Tag>
                      ))}
                    </div>
                  </div>
                )}

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 12 }}>
                  <Space size="small">
                    <Tag color="cyan"><ToolOutlined /> {server.toolsCount ?? server.tools_count ?? 0} 个工具</Tag>
                    {(server.resourcesCount ?? server.resources_count ?? 0) > 0 && (
                      <Tag color="geekblue"><FolderOpenOutlined /> {server.resourcesCount ?? server.resources_count} 个资源</Tag>
                    )}
                    {(server.autoReconnect ?? server.auto_reconnect) && <Tag color="blue">自动重连</Tag>}
                  </Space>
                  <Button
                    size="small"
                    type="link"
                    onClick={() => handleOpenDrawer(server.name)}
                  >
                    浏览工具与资源
                  </Button>
                </div>

                {spawnVisibility(server).spawn_blocked && (
                  <Paragraph type="warning" style={{ fontSize: 11, marginTop: 8, marginBottom: 0 }}>
                    这个服务需要在本机运行命令，当前权限档不允许，所以它不会启动。可以删掉它，或者改成不需要在本机运行命令的连接方式。
                  </Paragraph>
                )}

                {!spawnVisibility(server).spawn_blocked && (server.lastError || server.last_error) && (
                  <Paragraph type="danger" ellipsis={{ rows: 2 }} style={{ fontSize: 11, marginTop: 8, marginBottom: 0 }}>
                    异常：{server.lastError || server.last_error}
                  </Paragraph>
                )}
              </Card>
            </Col>
          ))}
        </Row>
      )}

      {/* 添加/编辑服务器弹窗 */}
      <Modal
        title={editingServer ? `编辑服务 [${editingServer.name}]` : '添加服务'}
        open={isModalOpen}
        onCancel={() => {
          setIsModalOpen(false);
          setEditingServer(null);
        }}
        footer={null}
        destroyOnHidden
      >
        <Form
          form={form}
          layout="vertical"
          initialValues={{
            transport_type: 'stdio',
            auto_reconnect: true,
            timeout: 30,
          }}
          onFinish={handleAddOrUpdateServer}
          onFinishFailed={({ errorFields }) => {
            if (errorFields?.length) {
              message.error(errorFields[0].errors[0] || '请完善配置项后再提交');
            }
          }}
        >
          {!editingServer && (
            <div style={{ marginBottom: 16, padding: '10px 12px', background: 'var(--ds-alias-bg-surface-elevated, var(--ds-surface))', borderRadius: 8, border: '1px solid var(--ds-alias-border-subtle, var(--ds-border-color))' }}>
              <Text strong style={{ fontSize: 12, display: 'block', marginBottom: 6 }}>
                ⚡ 官方精选创作预设（点击一键填入配置）：
              </Text>
              {presetsLoading ? (
                <Spin size="small" />
              ) : presets.length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>预设目录暂时不可用，可直接手动填写下方配置。</Text>
              ) : (
                <Space wrap size={[6, 6]}>
                  {presets.map(preset => {
                    const disabled = !preset.available;
                    const button = (
                      <Button
                        key={preset.id}
                        size="small"
                        disabled={disabled}
                        onClick={() => form.setFieldsValue({
                          name: preset.name,
                          transport_type: preset.transport_type,
                          command: preset.command,
                          args: (preset.args || []).join(' '),
                        })}
                      >
                        {preset.title}
                        {preset.installed ? '（已挂载）' : ''}
                      </Button>
                    );
                    return disabled ? (
                      <Tooltip key={preset.id} title={preset.unavailable_reason || '当前安装包未提供该服务端'}>
                        {button}
                      </Tooltip>
                    ) : button;
                  })}
                </Space>
              )}
            </div>
          )}

          <Form.Item
            name="name"
            label="服务器标识名称"
            rules={[{ required: true, message: '请输入唯一的服务器英文/拼音标识' }]}
          >
            <Input placeholder="例如: github_tools 或 local_sqlite" disabled={!!editingServer} />
          </Form.Item>

          <Form.Item
            name="transport_type"
            label="传输协议类型"
            rules={[{ required: true }]}
          >
            <Select
              options={[
                { label: 'STDIO（本地子进程命令）', value: 'stdio' },
                { label: 'SSE（Server-Sent Events HTTP）', value: 'sse' },
                { label: 'Streamable HTTP（流式 HTTP）', value: 'streamable_http' },
                { label: 'WebSocket（双向通信）', value: 'websocket' },
              ]}
            />
          </Form.Item>

          {transportType === 'stdio' ? (
            <>
              <Form.Item
                name="command"
                label="启动命令 (Command)"
                rules={[{ required: true, message: '请输入可执行命令（如 npx, node, python）' }]}
              >
                <Input placeholder="例如: npx 或 python" />
              </Form.Item>
              <Form.Item
                name="args"
                label="命令参数 (Arguments)"
                tooltip="空格分隔参数，例如: -y @modelcontextprotocol/server-filesystem D:\novels"
              >
                <Input placeholder="例如: -y @modelcontextprotocol/server-everything" />
              </Form.Item>
              <Form.Item
                name="env"
                label="环境变量 (可选)"
                tooltip="支持 JSON 格式或每行 KEY=VALUE"
              >
                <TextArea rows={2} placeholder="例如: GITHUB_TOKEN=ghp_xxx" />
              </Form.Item>
              {composedCommand && (
                <div style={{ marginTop: -8, marginBottom: 12 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    将启动：
                    <code style={{ display: 'block', maxWidth: '100%', marginTop: 2, wordBreak: 'break-all', overflowWrap: 'anywhere', whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>
                      {composedCommand}
                    </code>
                  </Text>
                </div>
              )}
            </>
          ) : (
            <Form.Item
              name="url"
              label="服务器 URL 地址"
              rules={[{ required: true, message: '请输入服务器端点 URL' }]}
            >
              <Input placeholder="例如: http://localhost:8000/sse 或 https://mcp.exa.ai/mcp" />
            </Form.Item>
          )}

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="timeout" label="请求超时时间 (秒)">
                <Input type="number" min={5} max={300} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="auto_reconnect" label="断开自动重连" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>

          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 16 }}>
            <Button
              icon={<ApiOutlined />}
              onClick={handleTestConnection}
              loading={testing}
            >
              测试连通性
            </Button>
            <Space>
              <Button onClick={() => {
                setIsModalOpen(false);
                setEditingServer(null);
              }}>取消</Button>
              <Button type="primary" htmlType="submit" loading={submitting}>
                {editingServer ? '保存并重新连接' : '确认添加'}
              </Button>
            </Space>
          </div>
        </Form>
      </Modal>

      {/* 浏览服务器内容：工具 / 资源 / 资源模板 */}
      <Modal
        title={`服务内容 [${selectedServerName}]`}
        open={isDrawerOpen}
        onCancel={() => setIsDrawerOpen(false)}
        footer={null}
        centered
        width={620}
      >
        <Tabs
          activeKey={drawerTab}
          onChange={setDrawerTab}
          items={[
            {
              key: 'tools',
              label: `工具（${serverDrawerTools.length}）`,
              children: drawerLoading ? (
                <div style={{ textAlign: 'center', padding: '40px 0' }}>
                  <Spin size="large" />
                  <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                    正在读取该服务器关联的专属工具...
                  </div>
                </div>
              ) : serverDrawerTools.length === 0 ? (
                <Empty description="该服务器暂无已发现的工具或尚未建立连接" />
              ) : (
                <Space direction="vertical" style={{ width: '100%' }} size="middle">
                  <div style={{ marginBottom: 4 }}>
                    <Text type="secondary">该服务器已向系统 Agent 工具总线注入 {serverDrawerTools.length} 个专属工具：</Text>
                  </div>
                  {serverDrawerTools.map(tool => (
                    <Card key={tool.name} size="small" style={{ background: 'var(--ds-surface)' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <Text strong style={{ fontFamily: 'monospace' }}>{tool.name}</Text>
                        <Tag color="blue">{tool.category}</Tag>
                      </div>
                      <Paragraph type="secondary" style={{ fontSize: 12, margin: 0 }}>
                        {tool.description || '无详细描述'}
                      </Paragraph>
                    </Card>
                  ))}
                </Space>
              ),
            },
            {
              key: 'resources',
              label: `资源（${serverResources.length}）`,
              children: resourcesLoading ? (
                <div style={{ textAlign: 'center', padding: '40px 0' }}>
                  <Spin size="large" />
                  <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                    正在读取该服务声明的资源...
                  </div>
                </div>
              ) : (
                <Space direction="vertical" style={{ width: '100%' }} size="middle">
                  {resourceNotice && (
                    <Alert type="info" showIcon message={resourceNotice} />
                  )}
                  {serverResources.length === 0 ? (
                    <Empty description="该服务没有声明可浏览的资源（resources/list 为空）" />
                  ) : (
                    serverResources.map(item => {
                      const view = resourceViews[item.uri];
                      return (
                        <Card
                          key={item.uri}
                          size="small"
                          style={{ background: 'var(--ds-surface)' }}
                          title={
                            <Space wrap>
                              <FileTextOutlined />
                              <Text strong>{item.name || item.uri}</Text>
                              {item.mime_type && <Tag>{item.mime_type}</Tag>}
                            </Space>
                          }
                          extra={
                            <Button
                              size="small"
                              type="link"
                              loading={readingUri === item.uri}
                              onClick={() => handleReadResource(item.uri)}
                            >
                              {view ? '重新读取' : '读取'}
                            </Button>
                          }
                        >
                          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', wordBreak: 'break-all', marginBottom: view ? 8 : 0 }}>
                            <Text type="secondary" style={{ fontSize: 12 }}>URI：</Text>
                            <code>{item.uri}</code>
                            {item.description && (
                              <div style={{ marginTop: 4 }}>{item.description}</div>
                            )}
                          </div>
                          {view && (
                            view.ok && view.documents.length > 0 ? (
                              view.documents.map(doc => (
                                <div
                                  key={doc.uri}
                                  style={{
                                    marginTop: 8,
                                    padding: '8px 10px',
                                    borderRadius: 6,
                                    background: 'var(--ds-surface-secondary, var(--ds-bg-layout))',
                                    border: '1px solid var(--ds-border)',
                                  }}
                                >
                                  {doc.is_binary ? (
                                    <Text type="secondary">二进制资源（{doc.bytes} 字节）</Text>
                                  ) : doc.text ? (
                                    <>
                                      {renderMessageContent(doc.text)}
                                      {doc.truncated && (
                                        <Tag color="orange" style={{ marginTop: 6 }}>
                                          已截断（共 {doc.chars} 字符）
                                        </Tag>
                                      )}
                                    </>
                                  ) : (
                                    <Text type="secondary">该资源没有文本内容。</Text>
                                  )}
                                </div>
                              ))
                            ) : (
                              <Alert
                                type="warning"
                                showIcon
                                message={view.message || '该资源没有返回可展示的内容'}
                              />
                            )
                          )}
                        </Card>
                      );
                    })
                  )}
                </Space>
              ),
            },
            {
              key: 'templates',
              label: `资源模板（${resourceTemplates.length}）`,
              children: resourcesLoading ? (
                <div style={{ textAlign: 'center', padding: '40px 0' }}>
                  <Spin size="large" />
                  <div style={{ marginTop: 12, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                    正在读取该服务声明的资源模板...
                  </div>
                </div>
              ) : resourceTemplates.length === 0 ? (
                <Empty description="该服务没有声明资源模板（resources/templates/list 为空）" />
              ) : (
                <Space direction="vertical" style={{ width: '100%' }} size="middle">
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    资源模板是「按参数展开的 URI 规则」。把 {"{novel_id}"} 这类占位符换成真实值后，可在「资源」页读取。
                  </Text>
                  {resourceTemplates.map(tpl => (
                    <Card key={tpl.uri_template} size="small" style={{ background: 'var(--ds-surface)' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <FolderOpenOutlined />
                        <Text strong>{tpl.name || tpl.uri_template}</Text>
                        {tpl.mime_type && <Tag>{tpl.mime_type}</Tag>}
                      </div>
                      <div style={{ fontSize: 12, wordBreak: 'break-all' }}>
                        <code>{tpl.uri_template}</code>
                      </div>
                      {tpl.description && (
                        <Paragraph type="secondary" style={{ fontSize: 12, margin: '4px 0 0' }}>
                          {tpl.description}
                        </Paragraph>
                      )}
                    </Card>
                  ))}
                </Space>
              ),
            },
          ]}
        />
      </Modal>
    </div>
  );
};
