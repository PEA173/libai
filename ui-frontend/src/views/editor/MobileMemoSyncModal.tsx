import React, { useState, useEffect } from 'react';
import {
  Modal,
  Button,
  Tag,
  Space,
  Spin,
  QRCode,
  message,
  Popconfirm,
} from 'antd';
import {
  MobileOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  PlusCircleOutlined,
  CopyOutlined,
  LinkOutlined,
  FormOutlined,
  PaperClipOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import { panelWidth } from '@/design-system/layout/panelBounds';

export interface MobileMemoSyncModalProps {
  open: boolean;
  onClose: () => void;
  novelId: string;
  currentChapterId?: string;
  currentChapterTitle?: string;
  onInsertToEditor?: (memoContent: string) => void;
}

export const MobileMemoSyncModal: React.FC<MobileMemoSyncModalProps> = ({
  open,
  onClose,
  novelId,
  currentChapterId,
  currentChapterTitle,
  onInsertToEditor,
}) => {
  const [loading, setLoading] = useState(false);
  const [memos, setMemos] = useState<any[]>([]);
  const [lanUrl, setLanUrl] = useState<string>('');

  // 1. 获取网络 IP 与闪记列表
  const fetchData = async () => {
    setLoading(true);
    try {
      // 获取局域网 IP
      const netRes: any = await client.get('/settings/mobile/ips');
      const ips = netRes?.data?.ips ?? netRes?.data?.data?.ips ?? netRes?.ips ?? [];
      const primaryIp = ips[0]?.ip || window.location.hostname || '127.0.0.1';
      const port = window.location.port || '5200';
      setLanUrl(`http://${primaryIp}:${port}/mobile/memo`);

      // 获取闪记列表
      const memoRes: any = await client.get('/settings/mobile/memo/list');
      if (memoRes?.code === 0 || memoRes?.data?.code === 0) {
        const list = memoRes?.data?.data ?? memoRes?.data ?? [];
        setMemos(Array.isArray(list) ? list : []);
      }
    } catch (err) {
      console.error('[MobileMemoSyncModal] 获取数据失败:', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      fetchData();
    }
  }, [open]);

  // 2. 一键合并到当前作品
  const handleMergeToNovel = async (memoId: string) => {
    if (!novelId) {
      message.warning('请先选择或打开一部小说');
      return;
    }
    try {
      const res: any = await client.post('/settings/mobile/memo/merge', {
        memo_id: memoId,
        novel_id: novelId,
      });
      if (res?.code === 0 || res?.data?.code === 0) {
        message.success('已成功合并进当前小说灵感暂存箱！');
        fetchData();
      } else {
        message.error(res?.message || res?.data?.message || '合并失败');
      }
    } catch (err) {
      console.error('[MobileMemoSyncModal] 合并失败:', err);
      message.error('合并异常，请重试');
    }
  };

  // 3. 挂接本章
  const handleAttachToChapter = async (memoId: string) => {
    if (!novelId || !currentChapterId) {
      message.warning('当前未定位具体章节');
      return;
    }
    try {
      const res: any = await client.post('/settings/mobile/memo/merge', {
        memo_id: memoId,
        novel_id: novelId,
        chapter_id: currentChapterId,
      });
      if (res?.code === 0 || res?.data?.code === 0) {
        message.success(`已挂接至当前章节「${currentChapterTitle || '本章'}」！`);
        fetchData();
      } else {
        message.error(res?.message || res?.data?.message || '挂接失败');
      }
    } catch (err) {
      console.error('[MobileMemoSyncModal] 挂接失败:', err);
      message.error('挂接异常，请重试');
    }
  };

  // 4. 一键插入当前正文草稿
  const handleInsertToEditor = (content: string) => {
    if (!content) return;
    if (onInsertToEditor) {
      onInsertToEditor(content);
      message.success('已将灵感闪记内容插入当前正文光标处');
    } else {
      navigator.clipboard.writeText(content);
      message.info('正文编辑器未就绪，已复制内容至剪贴板');
    }
  };

  const handleCopyUrl = () => {
    if (!lanUrl) return;
    navigator.clipboard.writeText(lanUrl);
    message.success('已复制手机随身灵感闪记访问地址');
  };

  return (
    <Modal
      title={
        <Space>
          <MobileOutlined style={{ color: 'var(--ds-primary)' }} />
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            移动端随身灵感闪记与局域网 P2P 漫游
          </span>
          <Tag color="cyan">私有零公网泄露</Tag>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={[
        <Button key="close" onClick={onClose}>
          关闭
        </Button>,
        <Button key="refresh" icon={<ReloadOutlined />} loading={loading} onClick={fetchData}>
          刷新同步
        </Button>,
      ]}
      width={panelWidth(720)}
      zIndex={DS_Z.modal}
      styles={{
        body: {
          backgroundColor: 'var(--ds-bg-container)',
          maxHeight: '75vh',
          overflowY: 'auto',
          padding: '16px 20px',
        },
      }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* 二维码与局域网连接卡片 */}
        <div
          style={{
            padding: '14px 18px',
            borderRadius: 8,
            backgroundColor: 'var(--ds-bg-elevated)',
            border: '1px solid var(--ds-border-subtle)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
          }}
        >
          <div>
            <div style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
              手机同一 Wi-Fi 扫码即开，随时记录突发灵感
            </div>
            <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
              无需安装 APP，手机浏览器打开即可离线速记，一键 P2P 推送合并回电脑。
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 8 }}>
              <Tag color="blue" icon={<LinkOutlined />}>
                {lanUrl || '正在解析局域网地址...'}
              </Tag>
              <Button size="small" icon={<CopyOutlined />} onClick={handleCopyUrl}>
                复制地址
              </Button>
            </div>
          </div>
          {lanUrl && (
            <div style={{ padding: 6, backgroundColor: 'var(--ds-bg-layout)', borderRadius: 8 }}>
              <QRCode value={lanUrl} size={88} bordered={false} />
            </div>
          )}
        </div>

        {/* 同步过来的闪记灵感列表 */}
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
            <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
              手机已同步灵感箱（{memos.length}条）
            </span>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              点击「并入小说」可直接沉淀为创作知识库与暂存灵感
            </span>
          </div>

          {loading && memos.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '30px 0' }}>
              <Spin />
            </div>
          ) : memos.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '30px 0', color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
              暂未检测到手机同步记录。请用手机连接同一 Wi-Fi 并扫码速记！
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {memos.map((m) => (
                <div
                  key={m.memo_id}
                  style={{
                    padding: '12px 14px',
                    borderRadius: 8,
                    backgroundColor: 'var(--ds-bg-elevated)',
                    border: '1px solid var(--ds-border-subtle)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontWeight: 600, fontSize: 14, color: 'var(--ds-text-primary)' }}>
                        {m.title}
                      </span>
                      <Tag color="default">{m.category}</Tag>
                      {m.merged_to_novel ? (
                        <Tag color="success" icon={<CheckCircleOutlined />}>
                          已并入工程
                        </Tag>
                      ) : (
                        <Tag color="processing">未并入</Tag>
                      )}
                    </div>
                    <Space size={6}>
                      <Button
                        size="small"
                        type="primary"
                        icon={<FormOutlined />}
                        onClick={() => handleInsertToEditor(m.content)}
                      >
                        插入正文
                      </Button>
                      {currentChapterId && (
                        <Button
                          size="small"
                          icon={<PaperClipOutlined />}
                          onClick={() => handleAttachToChapter(m.memo_id)}
                        >
                          挂接本章
                        </Button>
                      )}
                      {!m.merged_to_novel && (
                        <Popconfirm
                          title="确定将此灵感并入当前小说的灵感暂存箱？"
                          onConfirm={() => handleMergeToNovel(m.memo_id)}
                        >
                          <Button
                            size="small"
                            icon={<PlusCircleOutlined />}
                          >
                            并入小说
                          </Button>
                        </Popconfirm>
                      )}
                    </Space>
                  </div>
                  <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', lineHeight: 1.5 }}>
                    {m.content}
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                    <span>同步时间: {m.synced_at || m.created_at}</span>
                    <span>编号: {m.memo_id}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
};
