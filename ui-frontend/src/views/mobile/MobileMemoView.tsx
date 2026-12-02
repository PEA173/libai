import React, { useState, useEffect } from 'react';
import {
  Button,
  Input,
  Tag,
  Radio,
  message,
} from 'antd';
import {
  CloudSyncOutlined,
  PlusOutlined,
  CheckCircleOutlined,
  BulbOutlined,
  DeleteOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';

const { TextArea } = Input;

const CATEGORIES = [
  { label: '🔥 剧情反转', value: 'plot' },
  { label: '🗝️ 伏笔悬念', value: 'foreshadow' },
  { label: '👤 人设高光', value: 'character' },
  { label: '✨ 名场面金句', value: 'golden_sentence' },
  { label: '🌍 世界观脑洞', value: 'world' },
];

const LOCAL_STORAGE_KEY = 'lz_mobile_memos_offline_v1';

export const MobileMemoView: React.FC = () => {
  const [memos, setMemos] = useState<any[]>([]);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [category, setCategory] = useState('plot');
  const [syncing, setSyncing] = useState(false);

  // 1. 本地离线持久化加载
  useEffect(() => {
    try {
      const cached = localStorage.getItem(LOCAL_STORAGE_KEY);
      if (cached) {
        setMemos(JSON.parse(cached));
      }
    } catch (err) {
      console.error('[MobileMemoView] 读取离线缓存失败:', err);
    }
  }, []);

  const saveToLocal = (newMemos: any[]) => {
    setMemos(newMemos);
    try {
      localStorage.setItem(LOCAL_STORAGE_KEY, JSON.stringify(newMemos));
    } catch (err) {
      console.error('[MobileMemoView] 写入离线缓存失败:', err);
    }
  };

  // 2. 添加闪记卡片
  const handleAddMemo = () => {
    if (!content.trim() && !title.trim()) {
      message.warning('请至少输入灵感内容或标题');
      return;
    }
    const newMemo = {
      memo_id: `memo_mob_${Date.now()}_${Math.random().toString(36).substring(2, 7)}`,
      title: title.trim() || '随手灵感',
      content: content.trim(),
      category: category,
      created_at: new Date().toLocaleString(),
      synced: false,
    };
    const updated = [newMemo, ...memos];
    saveToLocal(updated);
    setTitle('');
    setContent('');
    message.success('已存入手机随身灵感盒！');
  };

  // 3. 局域网 P2P 同步到电脑
  const handleSyncToPC = async () => {
    if (memos.length === 0) {
      message.info('当前暂无待同步的灵感');
      return;
    }
    setSyncing(true);
    try {
      const res: any = await client.post('/settings/mobile/memo/sync', {
        memos: memos,
      });
      if (res?.code === 0 || res?.data?.code === 0) {
        const marked = memos.map((m) => ({ ...m, synced: true }));
        saveToLocal(marked);
        const syncedCount = res?.data?.synced_count ?? res?.data?.data?.synced_count ?? memos.length;
        message.success(`已成功同步 ${syncedCount} 条灵感至桌面端！`);
      } else {
        message.error('同步失败，请确认手机与电脑在同一 Wi-Fi');
      }
    } catch (err) {
      console.error('[MobileMemoView] 局域网同步失败:', err);
      message.error('无法连接电脑，请确认手机与电脑处于同一局域网并已放行防火墙');
    } finally {
      setSyncing(false);
    }
  };

  const handleDeleteMemo = (id: string) => {
    const updated = memos.filter((m) => m.memo_id !== id);
    saveToLocal(updated);
  };

  return (
    <div
      style={{
        minHeight: '100vh',
        backgroundColor: 'var(--ds-bg-layout)',
        color: 'var(--ds-text-primary)',
        padding: '16px',
        maxWidth: 500,
        margin: '0 auto',
      }}
    >
      {/* 顶部标题与局域网同步操作栏 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          paddingBottom: 12,
          borderBottom: '1px solid var(--ds-border-subtle)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <BulbOutlined style={{ fontSize: 20, color: 'var(--ds-primary)' }} />
          <div>
            <div style={{ fontWeight: 700, fontSize: 16 }}>随身灵感闪记</div>
            <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>局域网 P2P 极速漫游</div>
          </div>
        </div>
        <Button
          type="primary"
          icon={<CloudSyncOutlined />}
          loading={syncing}
          onClick={handleSyncToPC}
          style={{ borderRadius: 16 }}
        >
          同步到电脑
        </Button>
      </div>

      {/* 录入表单卡片 */}
      <div
        style={{
          marginTop: 16,
          padding: 14,
          borderRadius: 12,
          backgroundColor: 'var(--ds-bg-container)',
          border: '1px solid var(--ds-border-subtle)',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-secondary)' }}>
          灵感分类：
        </div>
        <Radio.Group
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          size="small"
          style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}
        >
          {CATEGORIES.map((c) => (
            <Radio.Button key={c.value} value={c.value} style={{ fontSize: 11, borderRadius: 12 }}>
              {c.label}
            </Radio.Button>
          ))}
        </Radio.Group>

        <Input
          placeholder="灵感主题（例如：九龙拉棺起手）"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          style={{ borderRadius: 8 }}
        />

        <TextArea
          placeholder="快速随手记：剧情脑洞、对白反差、突发伏笔..."
          value={content}
          onChange={(e) => setContent(e.target.value)}
          rows={4}
          style={{ borderRadius: 8 }}
        />

        <Button
          type="primary"
          icon={<PlusOutlined />}
          onClick={handleAddMemo}
          style={{ borderRadius: 8, height: 38, fontWeight: 600 }}
        >
          记录闪现灵感
        </Button>
      </div>

      {/* 灵感卡片列表 */}
      <div style={{ marginTop: 20 }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-secondary)', marginBottom: 8 }}>
          本地闪记箱（{memos.length}条）
        </div>

        {memos.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '30px 0', color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
            暂无记录，随手记下第一条灵感吧！
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {memos.map((m) => (
              <div
                key={m.memo_id}
                style={{
                  padding: 12,
                  borderRadius: 10,
                  backgroundColor: 'var(--ds-bg-container)',
                  border: '1px solid var(--ds-border-subtle)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontWeight: 600, fontSize: 14 }}>{m.title}</span>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <Tag color={m.synced ? 'green' : 'orange'}>
                      {m.synced ? <CheckCircleOutlined /> : null} {m.synced ? '已同步' : '未同步'}
                    </Tag>
                    <Button
                      type="text"
                      danger
                      size="small"
                      icon={<DeleteOutlined />}
                      onClick={() => handleDeleteMemo(m.memo_id)}
                    />
                  </div>
                </div>
                <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)', whiteSpace: 'pre-wrap' }}>
                  {m.content}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>
                  <span>{CATEGORIES.find((c) => c.value === m.category)?.label || m.category}</span>
                  <span>{m.created_at}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};

export default MobileMemoView;
