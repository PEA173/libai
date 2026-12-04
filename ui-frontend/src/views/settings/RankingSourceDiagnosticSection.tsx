import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Table, Tag, Button, Space, Typography, Modal, Input, Form, Select, App,
} from 'antd';
import {
  SyncOutlined, CheckCircleOutlined, ClockCircleOutlined,
  CloudUploadOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  getRankingSources,
  syncRankingSource,
  syncAllSources,
  manualImportRanking,
  type RankingSource,
} from '@/services/rankingApi';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

export const RankingSourceDiagnosticSection: React.FC = () => {
  const { message } = App.useApp();
  const [sources, setSources] = useState<RankingSource[]>([]);
  const [loading, setLoading] = useState(false);
  const [syncingKey, setSyncingKey] = useState<string | null>(null);
  const [syncingAll, setSyncingAll] = useState(false);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importing, setImporting] = useState(false);
  const [form] = Form.useForm();

  const loadSources = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getRankingSources();
      if (res?.success) {
        setSources(res.sources || []);
      }
    } catch (e: any) {
      message.error(`读取数据源状态失败: ${e?.message || '网络异常'}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSources();
  }, [loadSources]);

  const handleSyncSingle = async (platform: string, listKey: string, gender: string = 'male') => {
    const opKey = `${platform}:${listKey}:${gender}`;
    setSyncingKey(opKey);
    try {
      const res = await syncRankingSource({ platform, list_key: listKey, gender });
      if (res?.success) {
        message.success(`【${platform}】${res.board_name || listKey} 同步成功，入库 ${res.inserted ?? 0} 本`);
        loadSources();
      } else {
        message.error(`同步失败: ${res?.message || '未知错误'}`);
      }
    } catch (e: any) {
      message.error(`同步异常: ${e?.message || '网络错误'}`);
    } finally {
      setSyncingKey(null);
    }
  };

  const handleSyncAll = async () => {
    setSyncingAll(true);
    try {
      const res = await syncAllSources();
      if (res?.success) {
        message.success(`外部平台全量采集完成：成功 ${res.success_count}/${res.total}`);
      } else {
        message.warning(`部分平台采集未完成：成功 ${res.success_count || 0}/${res.total || 0}`);
      }
      loadSources();
    } catch (e: any) {
      message.error(`批量采集异常: ${e?.message || '网络错误'}`);
    } finally {
      setSyncingAll(false);
    }
  };

  const handleManualImport = async (values: any) => {
    setImporting(true);
    try {
      const res = await manualImportRanking({
        platform: values.platform,
        board_name: values.board_name,
        channel: values.channel,
        category_name: values.category_name || '综合',
        list_key: values.list_key || 'manual',
        raw_text: values.raw_text,
      });
      if (res?.success) {
        message.success(`手动导入成功，已写入 ${res.inserted} 本榜单数据`);
        setImportModalOpen(false);
        form.resetFields();
        loadSources();
      } else {
        message.error(`导入失败: ${res?.message || '未知错误'}`);
      }
    } catch (e: any) {
      message.error(`导入异常: ${e?.message || '数据格式错误'}`);
    } finally {
      setImporting(false);
    }
  };

  const columns = [
    {
      title: '平台名称',
      dataIndex: 'name',
      key: 'name',
      render: (name: string) => (
        <Text strong style={{ fontSize: 14 }}>{name}</Text>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      render: (status: string) => {
        if (status === 'active') {
          return <Tag color="success" icon={<CheckCircleOutlined />}>正常</Tag>;
        }
        if (status === 'dryrun_ok') {
          return <Tag color="processing" icon={<SyncOutlined />}>可用</Tag>;
        }
        return <Tag color="default" icon={<ClockCircleOutlined />}>未启用</Tag>;
      },
    },
    {
      title: '热度指标',
      dataIndex: 'heat_label',
      key: 'heat_label',
      render: (label: string) => <Tag color="blue">{label || '热度'}</Tag>,
    },
    {
      title: '支持榜单',
      dataIndex: 'lists',
      key: 'lists',
      render: (lists: any[]) => {
        if (!lists || lists.length === 0) {
          return <Text type="secondary">暂无榜单</Text>;
        }
        return (
          <Space wrap size={4}>
            {lists.map((l) => (
              <Tag key={l.list_key} style={{ fontSize: 11 }}>
                {l.name}
              </Tag>
            ))}
          </Space>
        );
      },
    },
    {
      title: '同步记录',
      key: 'telemetry',
      render: (_: any, rec: RankingSource) => {
        if (rec.id === 'fanqie' && !rec.last_dryrun_at && (rec.ok_streak ?? 0) === 0) {
          return <Text type="secondary" style={{ fontSize: 12 }}>定时自动同步</Text>;
        }
        return (
          <Space direction="vertical" size={2}>
            <Text style={{ fontSize: 12 }}>
              {(rec.ok_streak ?? 0) > 0
                ? `定时自动同步 · 已同步 ${rec.ok_streak} 次`
                : '定时自动同步 · 待首轮同步'}
            </Text>
            {rec.last_dryrun_at && (
              <Text type="secondary" style={{ fontSize: 11 }}>
                最近：{rec.last_dryrun_at.replace('T', ' ').slice(0, 19)}
              </Text>
            )}
          </Space>
        );
      },
    },
    {
      title: '操作',
      key: 'action',
      render: (_: any, rec: RankingSource) => {
        if (rec.id === 'fanqie') {
          return <Text type="secondary" style={{ fontSize: 12 }}>自动同步中</Text>;
        }
        if (!rec.lists || rec.lists.length === 0 || rec.status === 'planned') {
          return <Text type="secondary" style={{ fontSize: 12 }}>暂未开启</Text>;
        }
        const defaultList = rec.lists[0];
        const defaultGender = rec.id === 'jjwxc' ? 'female' : 'male';
        const opKey = `${rec.id}:${defaultList.list_key}:${defaultGender}`;
        return (
          <Button
            size="small"
            type="link"
            icon={<SyncOutlined spin={syncingKey === opKey} />}
            disabled={syncingKey !== null}
            onClick={() => handleSyncSingle(rec.id, defaultList.list_key, defaultGender)}
          >
            立即同步
          </Button>
        );
      },
    },
  ];

  return (
    <Card
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
          <Space>
            <ThunderboltOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>榜单数据源状态</span>
          </Space>
          <Space>
            <Button
              size="small"
              icon={<CloudUploadOutlined />}
              onClick={() => setImportModalOpen(true)}
            >
              手动导入榜单
            </Button>
            <Button
              size="small"
              type="primary"
              icon={<SyncOutlined spin={syncingAll} />}
              loading={syncingAll}
              onClick={handleSyncAll}
            >
              一键同步全部平台
            </Button>
            <Button
              size="small"
              icon={<SyncOutlined spin={loading} />}
              onClick={loadSources}
            >
              刷新
            </Button>
          </Space>
        </div>
      }
      style={{ marginBottom: 20 }}
    >
      <Table
        dataSource={sources}
        columns={columns}
        rowKey="id"
        pagination={false}
        loading={loading}
        size="small"
      />

      {/* 手动导入榜单模态框 */}
      <Modal
        title={
          <Space>
            <CloudUploadOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>手动导入榜单数据</span>
          </Space>
        }
        open={importModalOpen}
        onCancel={() => setImportModalOpen(false)}
        onOk={() => form.submit()}
        confirmLoading={importing}
        okText="确认导入"
        cancelText="取消"
        width={panelWidth(680)}
      >
        <Paragraph type="secondary" style={{ fontSize: 13, marginBottom: 16 }}>
          支持从公开页面复制表格粘贴，或按行输入作品：
          <br />
          <code>排名, 书名, 作者, 分类, 热度, 字数</code> 或 <code>《书名》 作者</code>。
          导入后即可在 AI 扫榜与榜单分析中查看。
        </Paragraph>
        <Form
          form={form}
          layout="vertical"
          onFinish={handleManualImport}
          initialValues={{
            platform: 'fanqie',
            channel: 'male',
            board_name: '外部导入榜',
            category_name: '综合',
            list_key: 'manual',
          }}
        >
          <Space size={16} wrap style={{ width: '100%' }}>
            <Form.Item name="platform" label="目标平台" rules={[{ required: true }]}>
              <Select style={{ width: 140 }}>
                {sources.map(s => <Select.Option key={s.id} value={s.id}>{s.name}</Select.Option>)}
              </Select>
            </Form.Item>
            <Form.Item name="board_name" label="榜单名称" rules={[{ required: true }]}>
              <Input style={{ width: 140 }} placeholder="例如：外部总分榜" />
            </Form.Item>
            <Form.Item name="channel" label="频道" rules={[{ required: true }]}>
              <Select style={{ width: 100 }}>
                <Select.Option value="male">男频</Select.Option>
                <Select.Option value="female">女频</Select.Option>
                <Select.Option value="all">全站</Select.Option>
              </Select>
            </Form.Item>
            <Form.Item name="category_name" label="品类">
              <Input style={{ width: 120 }} placeholder="例如：玄幻/言情" />
            </Form.Item>
          </Space>
          <Form.Item
            name="raw_text"
            label="榜单数据文本 (每行一本)"
            rules={[{ required: true, message: '请输入要导入的榜单数据内容' }]}
          >
            <TextArea
              rows={8}
              placeholder="示例 1 (CSV格式):&#10;1, 偏偏宠爱, 藤萝为枝, 现代言情, 22282596352, 336649&#10;2, 难哄, 竹已, 现代言情, 21417449472, 389931&#10;&#10;示例 2 (书名列表):&#10;《万相之王》 天蚕土豆&#10;《宿命之环》 爱潜水的乌贼"
            />
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
};
