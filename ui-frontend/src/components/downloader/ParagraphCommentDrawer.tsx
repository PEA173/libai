import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Modal, List, Avatar, Space, Typography, Tag, Spin, Empty, Button, Segmented } from 'antd';
import { LikeOutlined, MessageOutlined, FireOutlined, UserOutlined } from '@ant-design/icons';
import { getParagraphCommentsDetail, type ParagraphComment } from '../../api/downloader';
import { DS_Z } from '../../design-system/tokens/layers';

const { Text, Paragraph } = Typography;

interface ParagraphCommentDrawerProps {
  open: boolean;
  novelId: string;
  itemId: string;
  paraIndex: number;
  paraText: string;
  onClose: () => void;
}

export const ParagraphCommentDrawer: React.FC<ParagraphCommentDrawerProps> = ({
  open,
  novelId,
  itemId,
  paraIndex,
  paraText,
  onClose,
}) => {
  const [comments, setComments] = useState<ParagraphComment[]>([]);
  const [loading, setLoading] = useState(false);
  const [filterType, setFilterType] = useState<'all' | 'hot'>('all');

  const fetchComments = useCallback(async () => {
    if (!open || !itemId) return;
    setLoading(true);
    try {
      const res = await getParagraphCommentsDetail(novelId, itemId, paraIndex, 0, 50);
      setComments(Array.isArray(res?.comments) ? res.comments : []);
    } catch (err) {
      console.error('获取段评失败:', err);
      setComments([]);
    } finally {
      setLoading(false);
    }
  }, [open, novelId, itemId, paraIndex]);

  useEffect(() => {
    if (open) {
      void fetchComments();
    }
  }, [open, fetchComments]);

  const displayedComments = useMemo(() => {
    if (filterType === 'hot') {
      return comments.filter((c) => c.is_hot || c.digg_count >= 5);
    }
    return comments;
  }, [comments, filterType]);

  const formatTime = (ts: number) => {
    if (!ts) return '';
    try {
      const d = new Date(ts * 1000);
      return `${d.getFullYear()}/${(d.getMonth() + 1).toString().padStart(2, '0')}/${d.getDate().toString().padStart(2, '0')}`;
    } catch (err) {
      console.warn('格式化时间戳失败', err);
      return '';
    }
  };

  return (
    <Modal
      title={
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', paddingRight: 28 }}>
          <Space>
            <MessageOutlined style={{ color: 'var(--ds-accent)' }} />
            <span>段落评论</span>
            <Tag color="purple">第 {paraIndex + 1} 段</Tag>
          </Space>
          <Segmented
            size="small"
            value={filterType}
            onChange={(val) => setFilterType(val as 'all' | 'hot')}
            options={[
              { label: `全部 (${comments.length})`, value: 'all' },
              { label: '🔥 热门', value: 'hot' },
            ]}
          />
        </div>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      centered
      width={560}
      zIndex={DS_Z.topmostBackdrop}
      destroyOnClose
    >
      {/* 引用段落原话 */}
      <div
        style={{
          padding: '10px 14px',
          background: 'var(--ds-bg-canvas-secondary)',
          borderRadius: 8,
          marginBottom: 16,
          borderLeft: '3px solid var(--ds-interactive-bg)',
        }}
      >
        <Text type="secondary" style={{ fontSize: 13, display: 'block', marginBottom: 4 }}>
          原段落：
        </Text>
        <Paragraph
          ellipsis={{ rows: 3, expandable: true, symbol: '展开' }}
          style={{ marginBottom: 0, fontSize: 13.5, fontStyle: 'italic', color: 'var(--ds-text-primary)' }}
        >
          {paraText || '（暂无段落引用）'}
        </Paragraph>
      </div>

      {loading ? (
        <div style={{ textAlign: 'center', padding: '40px 0' }}>
          <Spin />
        </div>
      ) : displayedComments.length === 0 ? (
        <Empty description={filterType === 'hot' ? '该段落暂无高赞热评' : '该段落暂无读者发表段评'} style={{ marginTop: 40 }} />
      ) : (
        <List
          itemLayout="vertical"
          dataSource={displayedComments}
          renderItem={(item) => {
            const avatarSrc = item.avatar_url
              ? (item.avatar_url.startsWith('/api/')
                  ? item.avatar_url
                  : `/api/ranking/proxy-image?url=${encodeURIComponent(item.avatar_url)}`)
              : '';
            return (
              <List.Item
                key={item.comment_id}
                style={{
                  padding: '12px 0',
                  borderBottom: '1px solid var(--ds-border-default)',
                }}
              >
                <List.Item.Meta
                  avatar={
                    avatarSrc ? (
                      <Avatar src={avatarSrc} size={36} icon={<UserOutlined />} />
                    ) : (
                      <Avatar icon={<UserOutlined />} size={36} />
                    )
                  }
                  title={
                    <Space size="small" wrap>
                      <Text strong style={{ fontSize: 14, color: 'var(--ds-text-primary)' }}>
                        {item.user_name}
                      </Text>
                      {item.has_author_digg && (
                        <Tag color="gold">作者赞过</Tag>
                      )}
                      {item.is_hot && (
                        <Tag color="red" icon={<FireOutlined />}>
                          热评
                        </Tag>
                      )}
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {formatTime(item.create_time)}
                      </Text>
                    </Space>
                  }
                  description={
                    <div style={{ marginTop: 6 }}>
                      <Text style={{ fontSize: 14, color: 'var(--ds-text-primary)', whiteSpace: 'pre-wrap' }}>
                        {item.content}
                      </Text>
                      <div style={{ marginTop: 8, display: 'flex', justifyContent: 'flex-end', gap: 12 }}>
                        {typeof item.reply_count === 'number' && item.reply_count > 0 && (
                          <Text type="secondary" style={{ fontSize: 12, lineHeight: '24px' }}>
                            {item.reply_count} 条回复
                          </Text>
                        )}
                        <Button
                          type="text"
                          size="small"
                          icon={<LikeOutlined style={{ color: item.digg_count > 0 ? 'var(--ds-status-error-fg)' : undefined }} />}
                          style={{ fontSize: 12 }}
                        >
                          {item.digg_count > 0 ? item.digg_count : '赞'}
                        </Button>
                      </div>
                    </div>
                  }
                />
              </List.Item>
            );
          }}
        />
      )}
    </Modal>
  );
};
