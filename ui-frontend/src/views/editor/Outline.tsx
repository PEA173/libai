/**
 * @deprecated 死文件（2026-12-19 功能漏排查 C-04 标注）：零生产引用，
 * 仅专属测试还在 import。AI 面板已统一为 GlobalAIAssistant 一个面板
 * 按上下文切换（见 components/ai/panelCapabilities.ts），不要再往
 * 本文件接新能力。本批先标注不删：整删需连带专属测试一起处理，
 * 与并行修复批同改易冲突，留待统一死代码清理批整删。
 */
import { useState, useEffect, useCallback } from 'react';
import {
  Button, Modal, Form, Input, Space, Popconfirm, message, Empty,
  Typography, Spin, List, Tag,
} from 'antd';
import {
  PlusOutlined, EditOutlined, DeleteOutlined, SearchOutlined, UnorderedListOutlined,
} from '@ant-design/icons';
import { outlinesApi } from '@/api/creative';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

interface OutlineItem {
  id: string;
  novelId: string;
  title: string;
  content: string;
  chapter_range: string;
  chapterId?: string; // F-007: chapter-level outline mapping (stored via chapter_range="chapter:<id>" for backward compat)
  order: number;
  createdAt: string;
  updatedAt: string;
}

function parseChapterId(item: OutlineItem): string | null {
  if ((item as any).chapterId) return (item as any).chapterId;
  if (item.chapter_range?.startsWith('chapter:')) return item.chapter_range.slice(8);
  return null;
}

export default function Outline({ novelId, theme, chapterId }: { novelId: string; theme?: import('./editorTypes').ThemeColors; chapterId?: string | null }) {
  const [items, setItems] = useState<OutlineItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<OutlineItem | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [searchKeyword, setSearchKeyword] = useState('');
  const [form] = Form.useForm();

  const resolvedTheme = theme || {
    cardBg: 'var(--ds-bg-container)',
    border: 'var(--ds-border)',
    accent: 'var(--ds-accent)',
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
  };

  const fetchItems = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const res = await outlinesApi.list(novelId) as any;
      if (res.code === 0) {
        setItems(((res.data || []) as OutlineItem[]).sort((a: OutlineItem, b: OutlineItem) => a.order - b.order));
      }
    } catch (err) {
      console.error('加载大纲失败:', err);
    } finally {
      setLoading(false);
    }
  }, [novelId]);

  useEffect(() => { fetchItems(); }, [fetchItems]);

  const handleCreate = () => {
    setEditingItem(null);
    form.resetFields();
    setModalOpen(true);
  };

  const handleEdit = (item: OutlineItem) => {
    setEditingItem(item);
    form.setFieldsValue(item);
    setModalOpen(true);
  };

  const handleDelete = async (id: string) => {
    try {
      await outlinesApi.remove(id);
      message.success('删除成功');
      fetchItems();
    } catch { message.error('删除失败'); }
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();
      // F-007: 章节级大纲 — 优先写入 chapterId 到 chapter_range="chapter:<id>" 以兼容旧后端
      const payload: any = { ...values, novel_id: novelId };
      if (chapterId) {
        // 新建时绑定当前章节，未指定则保持原 chapter_range
        if (!editingItem) {
          payload.chapter_range = `chapter:${chapterId}`;
        } else if (parseChapterId(editingItem) === chapterId) {
          // 编辑时保持原绑定
          payload.chapter_range = `chapter:${chapterId}`;
        }
      }
      if (editingItem) {
        await outlinesApi.update(editingItem.id, payload);
        message.success('更新成功');
      } else {
        await outlinesApi.create({ ...payload, order: items.length });
        message.success('创建成功');
      }
      setModalOpen(false);
      fetchItems();
    } catch { /* validation */ }
  };

  // F-007: 章节级大纲稳定映射 — 按 chapterId 过滤，不串数据
  const filteredByChapter = chapterId
    ? items.filter(i => {
        const cid = parseChapterId(i);
        // 仅显示当前章节的大纲 + 全局大纲(无chapterId)
        return cid === null || cid === chapterId;
      })
    : items;

  const filtered = filteredByChapter.filter(i =>
    !searchKeyword || i.title.includes(searchKeyword) || i.content?.includes(searchKeyword)
  );

  return (
    <div>
      {/* 顶部操作栏 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 16, gap: 8 }}>
        <Input
          placeholder="搜索大纲..."
          prefix={<SearchOutlined />}
          value={searchKeyword}
          onChange={e => setSearchKeyword(e.target.value)}
          allowClear
          size="small"
          style={{ flex: 1 }}
        />
        <Button type="primary" icon={<PlusOutlined />} size="small" onClick={handleCreate}>
          新增
        </Button>
      </div>

      <Spin spinning={loading}>
        {filtered.length === 0 ? (
          <Empty description="暂无大纲" style={{ padding: '40px 0' }} />
        ) : (
          <List
            dataSource={filtered}
            renderItem={(item) => (
              <List.Item
                style={{
                  padding: '12px 16px',
                  borderRadius: 8,
                  marginBottom: 8,
                  background: resolvedTheme.cardBg,
                  border: `1px solid ${resolvedTheme.border}`,
                  cursor: 'pointer',
                }}
                onClick={() => setExpandedId(expandedId === item.id ? null : item.id)}
                actions={[
                  <Button key="edit" type="text" size="small" icon={<EditOutlined />}
                    onClick={e => { e.stopPropagation(); handleEdit(item); }} aria-label="编辑大纲" />,
                  <Popconfirm key="del" title="确定删除？" onConfirm={() => handleDelete(item.id)}>
                    <Button type="text" size="small" danger icon={<DeleteOutlined />}
                      onClick={e => e.stopPropagation()} aria-label="删除大纲" />
                  </Popconfirm>,
                ]}
              >
                <List.Item.Meta
                  avatar={<UnorderedListOutlined style={{ fontSize: 18, color: resolvedTheme.accent, marginTop: 4 }} />}
                  title={
                    <Space>
                      <Text strong style={{ color: resolvedTheme.textPrimary }}>{item.title}</Text>
                      {item.chapter_range && <Tag color="blue" style={{ fontSize: 11 }}>{item.chapter_range}</Tag>}
                    </Space>
                  }
                  description={
                    <div>
                      <Paragraph ellipsis={{ rows: expandedId === item.id ? undefined : 2 }}
                        style={{ color: resolvedTheme.textSecondary, marginBottom: 0, fontSize: 13, whiteSpace: 'pre-wrap' }}>
                        {item.content || '暂无内容'}
                      </Paragraph>
                    </div>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Spin>

      {/* 新增/编辑弹窗 */}
      <Modal
        title={editingItem ? '编辑大纲' : '新增大纲'}
        open={modalOpen}
        onOk={handleSubmit}
        onCancel={() => setModalOpen(false)}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
      >
        <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item name="title" label="标题" rules={[{ required: true, message: '请输入标题' }]}>
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item name="chapter_range" label="章节范围">
            <Input placeholder="例如：第1-10章" />
          </Form.Item>
          <Form.Item name="content" label="内容">
            <TextArea rows={6} maxLength={5000} showCount placeholder="输入大纲内容..." />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
