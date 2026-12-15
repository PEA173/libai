/**
 * PlotBranchDrawer.tsx
 * 平行剧情分支推演与选择支沙盒抽屉（阶段 M.2）
 *
 * 遵循设计规范：
 * - 0 硬编码颜色（取自 tokens / DS 变量）
 * - z-index 严格使用 DS_Z.drawer
 * - 0 空 catch，0 console.log
 */

import React, { useState, useEffect, useCallback } from 'react';
import {
  Button,
  Space,
  Typography,
  Tag,
  List,
  Input,
  Modal,
  message,
  Popconfirm,
  Empty,
  Spin,
} from 'antd';
import {
  BranchesOutlined,
  PlusOutlined,
  MergeCellsOutlined,
  DeleteOutlined,
  CheckCircleOutlined,
  ExclamationCircleOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import EditorBottomDock from './components/EditorBottomDock';
import { plotBranchApi } from '@/api/creative';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

interface PlotBranchDrawerProps {
  open: boolean;
  chapterId?: string | number | null;
  novelId?: string | number | null;
  chapterTitle?: string;
  currentContent?: string;
  onClose: () => void;
  onMergedSuccess?: (newContent: string) => void;
}

export const PlotBranchDrawer: React.FC<PlotBranchDrawerProps> = ({
  open,
  chapterId,
  novelId,
  chapterTitle = '当前章节',
  currentContent = '',
  onClose,
  onMergedSuccess,
}) => {
  const [branches, setBranches] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);

  // 表单状态
  const [branchName, setBranchName] = useState('');
  const [branchDescription, setBranchDescription] = useState('');
  const [branchContent, setBranchContent] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // 加载分支列表
  const loadBranches = useCallback(async () => {
    if (!chapterId) return;
    setLoading(true);
    try {
      const res: any = await plotBranchApi.list(chapterId);
      const data = res?.data?.data || res?.data || res;
      setBranches(Array.isArray(data) ? data : []);
    } catch (err: any) {
      console.warn('[PlotBranch] 加载分支失败:', err);
    } finally {
      setLoading(false);
    }
  }, [chapterId]);

  useEffect(() => {
    if (open && chapterId) {
      void loadBranches();
    }
  }, [open, chapterId, loadBranches]);

  const handleOpenCreateModal = () => {
    setBranchName(`分支走向 ${branches.length + 1}`);
    setBranchDescription('');
    setBranchContent(currentContent || '');
    setCreateModalOpen(true);
  };

  const handleCreateBranch = async () => {
    if (!branchName.trim()) {
      message.warning('请输入分支名称');
      return;
    }
    if (!chapterId || !novelId) return;

    setSubmitting(true);
    try {
      await plotBranchApi.create(chapterId, {
        novel_id: String(novelId),
        branch_name: branchName.trim(),
        content: branchContent,
        description: branchDescription.trim(),
      });
      message.success('已创建平行推演分支');
      setCreateModalOpen(false);
      void loadBranches();
    } catch (err: any) {
      message.error(err?.message || '创建分支失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleMergeBranch = async (branch: any) => {
    if (!chapterId) return;
    try {
      await plotBranchApi.merge(chapterId, branch.id);
      message.success(`已将分支「${branch.branch_name}」合流至主干正文`);
      if (onMergedSuccess) {
        onMergedSuccess(branch.content);
      }
      void loadBranches();
    } catch (err: any) {
      message.error(err?.message || '合流分支失败');
    }
  };

  const handleDeleteBranch = async (branchId: number) => {
    if (!chapterId) return;
    try {
      await plotBranchApi.delete(chapterId, branchId);
      message.success('已删除平行分支');
      void loadBranches();
    } catch (err: any) {
      message.error(err?.message || '删除分支失败');
    }
  };

  return (
    <>
      <EditorBottomDock
        dockId="plot-branch"
        title={
          <Space>
            <BranchesOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>平行剧情推演沙盒</span>
            <Tag color="cyan">{chapterTitle}</Tag>
          </Space>
        }
        open={open}
        onClose={onClose}
        defaultHeight={380}
        extra={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            size="small"
            onClick={handleOpenCreateModal}
          >
            开辟新分支
          </Button>
        }
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 13 }}>
            为当前章节探索不同剧情走向（如拔剑/隐忍、妥协/死战）。分支独立演化，合流时系统将自动为主干正文建立历史快照。
          </Text>
        </div>

        {loading ? (
          <div style={{ textAlign: 'center', padding: '40px 0' }}>
            <Spin />
          </div>
        ) : branches.length === 0 ? (
          <Empty
            description="当前章节暂无平行分支，点击右上角开辟新分支"
            style={{ marginTop: 60 }}
          />
        ) : (
          <List
            dataSource={branches}
            renderItem={(item) => {
              const diffWords = (item.branch_word_count || 0) - (item.base_word_count || 0);
              return (
                <List.Item
                  key={item.id}
                  style={{
                    padding: '12px 14px',
                    border: '1px solid var(--ds-border)',
                    borderRadius: 8,
                    marginBottom: 10,
                    backgroundColor: item.is_merged
                      ? 'var(--ds-bg-container-secondary)'
                      : 'var(--ds-bg-base)',
                  }}
                  actions={[
                    <Popconfirm
                      key="merge"
                      title="确认合流"
                      description={`合流将用此分支覆盖正文，原正文将自动转存为备份快照。继续？`}
                      onConfirm={() => handleMergeBranch(item)}
                      okText="确认合流"
                      cancelText="取消"
                      icon={<ExclamationCircleOutlined style={{ color: 'var(--ds-warning-500)' }} />}
                    >
                      <Button
                        type="link"
                        size="small"
                        icon={<MergeCellsOutlined />}
                        disabled={item.is_merged}
                      >
                        {item.is_merged ? '已合流' : '合流至正文'}
                      </Button>
                    </Popconfirm>,
                    <Popconfirm
                      key="del"
                      title="删除分支"
                      description="确认彻底删除该分支记录吗？"
                      onConfirm={() => handleDeleteBranch(item.id)}
                      okText="删除"
                      cancelText="取消"
                    >
                      <Button type="text" danger size="small" icon={<DeleteOutlined />} />
                    </Popconfirm>,
                  ]}
                >
                  <List.Item.Meta
                    title={
                      <Space wrap>
                        <Text strong style={{ fontSize: 14 }}>
                          {item.branch_name}
                        </Text>
                        {item.is_merged ? (
                          <Tag icon={<CheckCircleOutlined />} color="success">
                            已合流
                          </Tag>
                        ) : (
                          <Tag color="purple">推演中</Tag>
                        )}
                        <Tag>字数: {item.branch_word_count || 0}</Tag>
                        {diffWords !== 0 && (
                          <Tag color={diffWords > 0 ? 'green' : 'orange'}>
                            {diffWords > 0 ? `+${diffWords}` : diffWords} 字
                          </Tag>
                        )}
                      </Space>
                    }
                    description={
                      <div>
                        {item.description && (
                          <Paragraph
                            type="secondary"
                            style={{ fontSize: 12, marginBottom: 4 }}
                          >
                            说明: {item.description}
                          </Paragraph>
                        )}
                        <Paragraph
                          ellipsis={{ rows: 2, expandable: true, symbol: '展开正文' }}
                          style={{
                            fontSize: 12,
                            color: 'var(--ds-text-secondary)',
                            backgroundColor: 'var(--ds-bg-container-secondary)',
                            padding: '6px 8px',
                            borderRadius: 4,
                            marginBottom: 0,
                          }}
                        >
                          {item.content || '（空白分支）'}
                        </Paragraph>
                      </div>
                    }
                  />
                </List.Item>
              );
            }}
          />
        )}
      </EditorBottomDock>

      {/* 创建平行分支弹窗 */}
      <Modal
        title={
          <Space>
            <BranchesOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>开辟章节平行推演分支</span>
          </Space>
        }
        open={createModalOpen}
        onCancel={() => setCreateModalOpen(false)}
        onOk={handleCreateBranch}
        confirmLoading={submitting}
        okText="保存分支"
        cancelText="取消"
        width={720}
        zIndex={DS_Z.modal}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div>
            <Text strong style={{ display: 'block', marginBottom: 4 }}>
              分支走向名称:
            </Text>
            <Input
              value={branchName}
              onChange={(e) => setBranchName(e.target.value)}
              placeholder="例如：分支A: 妥协隐忍 / 分支B: 拔剑血战"
            />
          </div>

          <div>
            <Text strong style={{ display: 'block', marginBottom: 4 }}>
              剧情构思说明 (可选):
            </Text>
            <Input
              value={branchDescription}
              onChange={(e) => setBranchDescription(e.target.value)}
              placeholder="推演要点：若主角此刻选择退让，后续将如何牵动因果链..."
            />
          </div>

          <div>
            <Text strong style={{ display: 'block', marginBottom: 4 }}>
              分支正文草稿:
            </Text>
            <TextArea
              rows={12}
              value={branchContent}
              onChange={(e) => setBranchContent(e.target.value)}
              placeholder="在此编写该分支的章节演进..."
              style={{ fontFamily: 'inherit' }}
            />
          </div>
        </div>
      </Modal>
    </>
  );
};
