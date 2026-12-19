import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Button, Empty, Select, Space, Spin, Tag, Typography } from 'antd';
import { ArrowLeftOutlined, ReloadOutlined, ToolOutlined } from '@ant-design/icons';
import client, { unwrapData } from '@/api/client';
import { MicroPluginHost, microPluginPermissionLabel } from '@/components/plugins/MicroPluginHost';
import { buildNovelContextHandlers } from '@/components/plugins/microPluginContextHandlers';
import { useNovelStore } from '@/stores/useNovelStore';

const { Text } = Typography;

interface MicroPluginRuntimeData {
  slug: string;
  name: string;
  description?: string;
  version: string;
  entry?: string;
  slots?: string[];
  permissions?: string[];
  html: string;
  file_contents?: Record<string, string>;
  fileContents?: Record<string, string>;
}

export const MicroPluginRunner: React.FC = () => {
  const { slug = '' } = useParams<{ slug: string }>();
  const navigate = useNavigate();
  const novels = useNovelStore((s) => s.novels);
  const currentNovel = useNovelStore((s) => s.currentNovel);
  const chapters = useNovelStore((s) => s.chapters);
  const currentChapter = useNovelStore((s) => s.currentChapter);

  const [runtime, setRuntime] = useState<MicroPluginRuntimeData | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorText, setErrorText] = useState('');
  const [selectedNovelId, setSelectedNovelId] = useState<string | undefined>(() => currentNovel?.id);
  const [runNonce, setRunNonce] = useState(() => `run_${Date.now()}`);

  const loadRuntime = useCallback(async () => {
    if (!slug) {
      setErrorText('未指定插件标识');
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorText('');
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(slug)}/runtime`, { params: { slot: 'nav_page' } });
      const data = unwrapData<MicroPluginRuntimeData>(resp);
      if (!data || !data.html) {
        setErrorText('未能加载该微插件页面，请检查是否已安装');
        setRuntime(null);
      } else {
        setRuntime(data);
      }
    } catch (err: any) {
      setErrorText(err?.response?.data?.detail || '加载微插件失败，请确认插件已安装并启用');
      setRuntime(null);
    } finally {
      setLoading(false);
    }
  }, [slug]);

  useEffect(() => {
    void loadRuntime();
  }, [loadRuntime]);

  const activeNovel = useMemo(() => {
    if (selectedNovelId != null) {
      return novels.find((n) => String(n.id) === String(selectedNovelId)) || currentNovel || null;
    }
    return currentNovel || novels[0] || null;
  }, [currentNovel, novels, selectedNovelId]);

  const novelContext = useMemo(() => {
    if (!activeNovel) return null;
    return {
      novelId: activeNovel.id,
      novelTitle: activeNovel.title || '',
      novelSummary: activeNovel.description || '',
    };
  }, [activeNovel]);

  // 只读上下文真数据：人物/大纲走接口、字数走章节列表求和；未绑定作品明示错误
  const contextHandlers = useMemo(
    () =>
      buildNovelContextHandlers({
        novelId: activeNovel?.id,
        novelTitle: activeNovel?.title || '',
        novelSummary: activeNovel?.description || '',
        chapters,
        currentChapter,
        unboundMessage: '当前未绑定作品：先在书架新建或打开一部小说，再回到本页选择绑定作品',
      }),
    [activeNovel, chapters, currentChapter],
  );

  if (loading) {
    return (
      <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Spin tip="正在加载微插件…" />
      </div>
    );
  }

  if (!runtime || errorText) {
    return (
      <div style={{ padding: 32, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16 }}>
        <Empty description={errorText || '插件不可用'} />
        <Space>
          <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/plugins')}>
            返回插件管理
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => void loadRuntime()}>
            重试
          </Button>
        </Space>
      </div>
    );
  }

  const files = runtime.fileContents ?? runtime.file_contents ?? {};

  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', background: 'var(--ds-bg-base)' }}>
      <div
        style={{
          padding: '8px 16px',
          borderBottom: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 12,
          flexWrap: 'wrap',
        }}
      >
        <Space size={8} wrap>
          <Button size="small" icon={<ArrowLeftOutlined />} onClick={() => navigate('/plugins')}>
            插件
          </Button>
          <Text strong>{runtime.name}</Text>
          <Tag style={{ margin: 0 }}>v{runtime.version}</Tag>
          {(runtime.permissions || []).map((perm) => (
            <Tag key={perm} color={perm === 'context.chapter.write' ? 'orange' : 'blue'} style={{ margin: 0, fontSize: 10 }} title={perm}>
              {microPluginPermissionLabel(perm)}
            </Tag>
          ))}
          {runtime.description ? (
            <Text type="secondary" style={{ fontSize: 12 }}>
              {runtime.description}
            </Text>
          ) : null}
        </Space>

        <Space size={8} wrap>
          {!activeNovel && (
            <Tag color="orange" style={{ margin: 0 }}>
              未绑定作品，插件读不到人物/大纲/字数
            </Tag>
          )}
          {novels.length > 0 && (
            <Select
              size="small"
              style={{ minWidth: 180 }}
              placeholder="选择绑定作品"
              value={activeNovel?.id}
              onChange={(val) => setSelectedNovelId(String(val))}
              options={novels.map((n) => ({ value: String(n.id), label: `《${n.title}》` }))}
            />
          )}
          <Button
            size="small"
            icon={<ReloadOutlined />}
            onClick={() => { setRunNonce(`run_${Date.now()}`); void loadRuntime(); }}
          >
            刷新
          </Button>
          <Button
            size="small"
            icon={<ToolOutlined />}
            onClick={() => navigate('/plugins?tab=workbench')}
          >
            去工作台编辑
          </Button>
        </Space>
      </div>

      <div style={{ flex: 1, minHeight: 0 }}>
        <MicroPluginHost
          pluginId={runtime.slug}
          title={runtime.name}
          html={runtime.html}
          fileContents={files}
          permissions={runtime.permissions || []}
          novelContext={novelContext}
          contextHandlers={contextHandlers}
          mode="installed"
          nonce={runNonce}
        />
      </div>
    </div>
  );
};

export default MicroPluginRunner;
