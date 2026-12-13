import React, { useState, useEffect, useCallback } from 'react';
import {
  App,
  Card,
  Button,
  Spin,
  List,
  Input,
  Tag,
  Typography,
  Empty,
  Modal,
  Space,
  Divider,
  message,
  Select,
} from 'antd';
import {
  SearchOutlined,
  PlusOutlined,
  EyeOutlined,
  CopyOutlined,
  FileTextOutlined,
  ReloadOutlined,
  BulbOutlined,
} from '@ant-design/icons';
import { useParams } from 'react-router-dom';
import { inspirationApi, deconstructBook } from '@/api/inspiration';
import { useIncubationStore } from '@/stores/useIncubationStore';

const { Title, Text, Paragraph } = Typography;

interface InspirationObject {
  id: string;
  title: string;
  source_type: string;
  user_note: string;
  evidence: string;
  usage: 'reference' | 'core' | 'contrast';
  source_work: string;
  created_at: string;
}

interface InspirationSourceProcessorProps {
  sourceKey: 'inspiration';
  onComplete: () => void;
  project: any;
}

export const InspirationSourceProcessor: React.FC<InspirationSourceProcessorProps> = ({
  onComplete,
  project,
}) => {
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const projectId = routeProjectId || project?.project_id;
  const { modal } = App.useApp();
  const updateProject = useIncubationStore((s) => s.updateProject);
  const [inspirations, setInspirations] = useState<InspirationObject[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState<InspirationObject[]>([]);
  const [searching, setSearching] = useState(false);
  const [selectedInspiration, setSelectedInspiration] = useState<InspirationObject | null>(null);
  const [showDetailModal, setShowDetailModal] = useState(false);
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [creating] = useState(false);
  const [newInspiration, setNewInspiration] = useState({
    title: '',
    source_type: 'manual' as const,
    user_note: '',
    evidence: '',
    usage: 'reference' as const,
    source_work: '',
  });

  const loadInspirations = useCallback(async () => {
    setLoading(true);
    try {
      const res = await inspirationApi.list({ limit: 100, status: 'active' });
      const data = res?.data ?? res;
      setInspirations(Array.isArray(data) ? data : (data?.items || []));
    } catch (e: any) {
      message.error(`加载灵感失败: ${e?.response?.data?.detail || e?.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadInspirations();
  }, [loadInspirations]);

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearching(true);
    try {
      const res = await inspirationApi.search({ query: searchQuery, limit: 20 });
      const data = res?.data ?? res;
      setSearchResults(Array.isArray(data) ? data : (data?.items || []));
    } catch (e: any) {
      message.error(`搜索失败: ${e?.response?.data?.detail || e?.message}`);
    } finally {
      setSearching(false);
    }
  };

  const handleCreate = async () => {
    if (!newInspiration.title.trim()) {
      message.warning('请填写标题');
      return;
    }
    setShowCreateModal(false);
    try {
      await inspirationApi.create(newInspiration);
      message.success('灵感已创建');
      setNewInspiration({ title: '', source_type: 'manual', user_note: '', evidence: '', usage: 'reference', source_work: '' });
      loadInspirations();
    } catch (e: any) {
      message.error(`创建失败: ${e?.response?.data?.detail || e?.message}`);
    }
  };

  const handleDeconstruct = async (workId: string) => {
    setLoading(true);
    try {
      await deconstructBook(workId, 'fanqie', 'L2');
      message.success('解构任务已提交');
    } catch (e: any) {
      message.error(`解构失败: ${e?.response?.data?.detail || e?.message}`);
    } finally {
      setLoading(false);
    }
  };

  const handleView = (item: InspirationObject) => {
    setSelectedInspiration(item);
    setShowDetailModal(true);
  };

  const handleAddToPool = async (item: InspirationObject) => {
    try {
      await updateProject(projectId!, {
        ai_content: {
          ...project.ai_content,
          sources_text: (project.ai_content?.sources_text || '') + `\n\n[灵感] ${item.title}: ${item.evidence || item.user_note}`.slice(0, 2000),
        },
      });
      message.success('已加入卡池素材');
    } catch (e: any) {
      message.error('加入失败');
    }
  };

  const handleComplete = () => {
    if (inspirations.length === 0 && searchResults.length === 0) {
      // 内嵌 WebView 会静默拦截 window.confirm（直接返回 undefined），于是这个
      // "跳过"永远走取消分支，点完成像没反应——确认门一律用 antd 的 modal 实例。
      modal.confirm({
        title: '暂无灵感素材',
        content: '确定要跳过这一步吗？跳过不会写入任何灵感卡，之后可回到本阶段补做。',
        okText: '仍要跳过',
        cancelText: '留在这一步',
        onOk: () => onComplete(),
      });
      return;
    }
    onComplete();
  };

  if (loading) {
    return (
      <div style={{ padding: '48px 0', textAlign: 'center' }}>
        <Spin size="large" />
      </div>
    );
  }

  return (
    <div style={{ padding: '8px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
        <BulbOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
        <Title level={4} style={{ margin: 0 }}>我的灵感</Title>
        <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>来源处理 · 真实接入</Tag>
      </div>
      <Text type="secondary" style={{ fontSize: 13, display: 'block', marginBottom: 16 }}>
        管理你的灵感素材：搜索、创建、解构。完成后点击下方按钮推进到下一个来源（或完成孵化）。
      </Text>

      <Card style={{ marginBottom: 16 }}>
        <Space style={{ marginBottom: 12 }}>
          <Input
            placeholder="搜索灵感（语义搜索）"
            value={searchQuery}
            onChange={e => setSearchQuery(e.target.value)}
            onPressEnter={handleSearch}
            allowClear
            style={{ width: 300 }}
            prefix={<SearchOutlined />}
          />
          <Button type="primary" onClick={handleSearch} loading={searching} icon={<SearchOutlined />}>
            搜索
          </Button>
          <Button icon={<ReloadOutlined />} onClick={loadInspirations} disabled={loading}>
            刷新列表
          </Button>
        </Space>

        {searchResults.length > 0 && (
          <Divider style={{ margin: '8px 0' }}>搜索结果 ({searchResults.length})</Divider>
        )}

        <List
          dataSource={searchQuery.trim() ? searchResults : inspirations}
          renderItem={item => (
            <List.Item
              actions={[
                <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => handleView(item)}>
                  查看
                </Button>,
                <Button type="link" size="small" icon={<CopyOutlined />} onClick={() => handleAddToPool(item)}>
                  加入卡池
                </Button>,
                item.source_type !== 'manual' && item.source_work && (
                  <Button type="link" size="small" icon={<FileTextOutlined />} onClick={() => handleDeconstruct(item.source_work)}>
                    深度解构
                  </Button>
                ),
              ]}
            >
              <List.Item.Meta
                title={<Text strong>{item.title}</Text>}
                description={
                  <Space direction="vertical" style={{ width: '100%' }}>
                    <Tag color={item.source_type === 'ranking' ? 'gold' : item.source_type === 'book_analysis' ? 'cyan' : item.source_type === 'ai_reader' ? 'purple' : 'blue'}>
                      {item.source_type}
                    </Tag>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {item.user_note || item.evidence || '无备注'}
                    </Text>
                  </Space>
                }
              />
            </List.Item>
          )}
          locale={{ emptyText: <Empty description={searchQuery.trim() ? '无搜索结果' : '暂无灵感素材，点击右上角新建或搜索'} /> }}
        />
      </Card>

      <Card>
        <Space style={{ marginBottom: 12 }}>
          <Button
            type="dashed"
            icon={<PlusOutlined />}
            onClick={() => setShowCreateModal(true)}
          >
            新建灵感
          </Button>
          <Button
            type="primary"
            onClick={handleComplete}
            style={{ marginLeft: 8, background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
          >
            完成「我的灵感」处理
          </Button>
        </Space>
      </Card>

      <Modal
        title={selectedInspiration?.title}
        open={showDetailModal}
        onCancel={() => { setShowDetailModal(false); setSelectedInspiration(null); }}
        width={600}
        footer={null}
      >
        {selectedInspiration && (
          <div style={{ padding: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Text type="secondary">{selectedInspiration.source_type}</Text>
              <Divider />
              <Paragraph>{selectedInspiration.user_note}</Paragraph>
              {selectedInspiration.evidence && (
                <>
                  <Divider>证据</Divider>
                  <Paragraph style={{ background: 'var(--ds-surface-secondary)', padding: 12, borderRadius: 6 }}>{selectedInspiration.evidence}</Paragraph>
                </>
              )}
              {selectedInspiration.source_work && (
                <>
                  <Divider>来源作品</Divider>
                  <Text>{selectedInspiration.source_work}</Text>
                </>
              )}
              <Divider>用途</Divider>
              <Tag color={selectedInspiration.usage === 'core' ? 'red' : selectedInspiration.usage === 'contrast' ? 'orange' : 'blue'}>
                {selectedInspiration.usage}
              </Tag>
            </Space>
          </div>
        )}
      </Modal>

      <Modal
        title="新建灵感"
        open={showCreateModal}
        onCancel={() => setShowCreateModal(false)}
        onOk={handleCreate}
        okButtonProps={{ loading: creating }}
        width={600}
      >
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input placeholder="标题" value={newInspiration.title} onChange={e => setNewInspiration({...newInspiration, title: e.target.value})} />
          <Input.TextArea placeholder="你的想法/备注" rows={3} value={newInspiration.user_note} onChange={e => setNewInspiration({...newInspiration, user_note: e.target.value})} />
          <Input.TextArea placeholder="证据/原文片段" rows={2} value={newInspiration.evidence} onChange={e => setNewInspiration({...newInspiration, evidence: e.target.value})} />
          <Space>
            <Input placeholder="来源作品" value={newInspiration.source_work} onChange={e => setNewInspiration({...newInspiration, source_work: e.target.value})} style={{ width: 200 }} />
            <Select value={newInspiration.usage} onChange={v => setNewInspiration({...newInspiration, usage: v})} style={{ width: 140 }}>
              <Select.Option value="reference">参考</Select.Option>
              <Select.Option value="core">核心</Select.Option>
              <Select.Option value="contrast">对比</Select.Option>
            </Select>
          </Space>
        </Space>
      </Modal>
    </div>
  );
};

export default InspirationSourceProcessor;