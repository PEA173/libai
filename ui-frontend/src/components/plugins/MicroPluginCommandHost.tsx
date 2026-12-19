/**
 * 命令槽位（command）宿主：命令面板选中微插件命令后，在当前页弹窗运行，
 * 不跳页、不占导航。挂在 MainLayout 一处，靠窗口事件唤起。
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Button, Empty, Modal, Space, Spin, Tag } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import client, { unwrapData } from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';
import { useNovelStore } from '@/stores/useNovelStore';
import { MicroPluginHost, microPluginPermissionLabel } from './MicroPluginHost';
import { buildNovelContextHandlers } from './microPluginContextHandlers';

export const OPEN_MICRO_PLUGIN_COMMAND_EVENT = 'libai:open-micro-plugin-command';

export function openMicroPluginCommand(slug: string): void {
  window.dispatchEvent(new CustomEvent(OPEN_MICRO_PLUGIN_COMMAND_EVENT, { detail: { slug } }));
}

interface CommandRuntime {
  slug: string;
  name: string;
  description?: string;
  version: string;
  permissions?: string[];
  html: string;
  file_contents?: Record<string, string>;
  fileContents?: Record<string, string>;
}

export const MicroPluginCommandHost: React.FC = () => {
  const navigate = useNavigate();
  const currentNovel = useNovelStore((s) => s.currentNovel);
  const chapters = useNovelStore((s) => s.chapters);
  const currentChapter = useNovelStore((s) => s.currentChapter);
  const [slug, setSlug] = useState('');
  const [runtime, setRuntime] = useState<CommandRuntime | null>(null);
  const [loading, setLoading] = useState(false);
  const [nonce, setNonce] = useState('');
  const [errorText, setErrorText] = useState('');

  useEffect(() => {
    const onOpen = (ev: Event) => {
      const next = String((ev as CustomEvent)?.detail?.slug || '');
      if (!next) return;
      setSlug(next);
      setRuntime(null);
      setNonce(`cmd_${Date.now()}`);
    };
    window.addEventListener(OPEN_MICRO_PLUGIN_COMMAND_EVENT, onOpen);
    return () => window.removeEventListener(OPEN_MICRO_PLUGIN_COMMAND_EVENT, onOpen);
  }, []);

  const loadRuntime = useCallback(async (target: string) => {
    setLoading(true);
    try {
      const resp: any = await client.get(`/plugins/workbench/${encodeURIComponent(target)}/runtime`, { params: { slot: 'command' } });
      setRuntime(unwrapData<CommandRuntime>(resp) || null);
      setErrorText('');
    } catch (err: any) {
      setRuntime(null);
      setErrorText(err?.response?.data?.detail || '微插件加载失败，请确认它已安装并启用');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (slug) void loadRuntime(slug);
  }, [loadRuntime, slug]);

  const novelContext = useMemo(
    () =>
      currentNovel
        ? {
            novelId: currentNovel.id,
            novelTitle: currentNovel.title || '',
            novelSummary: currentNovel.description || '',
          }
        : null,
    [currentNovel],
  );
  // 只读上下文真数据：人物/大纲走接口、字数走章节列表求和；未打开作品明示错误
  const contextHandlers = useMemo(
    () =>
      buildNovelContextHandlers({
        novelId: currentNovel?.id,
        novelTitle: currentNovel?.title || '',
        novelSummary: currentNovel?.description || '',
        chapters,
        currentChapter,
        unboundMessage: '当前未绑定作品：先在书架打开一部小说，再运行本命令',
      }),
    [chapters, currentChapter, currentNovel],
  );

  if (!slug) return null;

  return (
    <Modal
      open
      onCancel={() => setSlug('')}
      footer={null}
      centered
      width="min(720px, calc(100vw - 32px))"
      zIndex={DS_Z.modal}
      title={
        <Space size={8}>
          <span>{runtime?.name || '微插件命令'}</span>
          {runtime ? <Tag style={{ margin: 0 }}>v{runtime.version}</Tag> : null}
          <Tag style={{ margin: 0 }} color="blue">命令</Tag>
          {(runtime?.permissions || []).map((perm) => (
            <Tag key={perm} color={perm === 'context.chapter.write' ? 'orange' : 'blue'} style={{ margin: 0, fontSize: 10 }} title={perm}>
              {microPluginPermissionLabel(perm)}
            </Tag>
          ))}
        </Space>
      }
      styles={{ body: { padding: 0, height: 'min(560px, 72vh)', display: 'flex', flexDirection: 'column' } }}
    >
      <div
        style={{
          padding: '6px 12px',
          borderBottom: '1px solid var(--ds-border)',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          fontSize: 12,
          color: 'var(--ds-text-secondary)',
        }}
      >
        <span style={{ flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {runtime?.description || '命令面板触发的微插件工具'}
          {currentNovel
            ? ` · 已绑定《${currentNovel.title}》`
            : ' · 未绑定作品，插件读不到人物/大纲/字数'}
        </span>
        <Button size="small" icon={<ReloadOutlined />} onClick={() => { setNonce(`cmd_${Date.now()}`); if (slug) void loadRuntime(slug); }}>
          刷新
        </Button>
        <Button
          size="small"
          onClick={() => {
            setSlug('');
            navigate('/plugins?tab=workbench');
          }}
        >
          去工作台编辑
        </Button>
      </div>
      <div style={{ flex: 1, minHeight: 0 }} data-testid="micro-plugin-command-body">
        {loading ? (
          <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Spin tip="正在加载微插件…" />
          </div>
        ) : runtime ? (
          <MicroPluginHost
            pluginId={runtime.slug}
            title={runtime.name}
            html={runtime.html}
            fileContents={runtime.fileContents ?? runtime.file_contents ?? {}}
            permissions={runtime.permissions || []}
            novelContext={novelContext}
            contextHandlers={contextHandlers}
            mode="installed"
            nonce={nonce}
          />
        ) : (
          <div style={{ padding: 32 }}>
            <Empty description={errorText || '微插件加载失败，请确认它已安装并启用'} />
          </div>
        )}
      </div>
    </Modal>
  );
};

export default MicroPluginCommandHost;
