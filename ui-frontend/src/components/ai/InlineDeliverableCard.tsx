import React, { useEffect, useState } from 'react';
import { Modal, Button, message as antdMessage } from 'antd';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import client from '@/api/client';
import { DS_Z } from '@/design-system/tokens/layers';

export interface InlineDeliverableItem {
  path: string;
  description?: string;
}

interface PreviewData {
  kind: 'markdown' | 'html' | 'image' | 'video' | 'audio' | 'text' | 'file';
  name: string;
  ext: string;
  path: string;
  size: number;
  mime: string;
  truncated: boolean;
  textPreview: string;
  rawUrl: string;
}

function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function basenameOf(p: string): string {
  const idx = Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'));
  return idx >= 0 ? p.slice(idx + 1) : p;
}

function extOf(p: string): string {
  const name = basenameOf(p);
  const dot = name.lastIndexOf('.');
  return dot >= 0 ? name.slice(dot + 1).toUpperCase() : 'FILE';
}

export const InlineDeliverableCard: React.FC<{ item: InlineDeliverableItem }> = ({ item }) => {
  const [data, setData] = useState<PreviewData | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [retryKey, setRetryKey] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setFailed(false);
    client
      .get('/ai/artifact-preview', {
        params: { path: item.path, mode: 'preview' },
        headers: { 'X-Silent-Error': '1' },
      })
      .then((res: any) => {
        if (!active) return;
        const payload = res?.data?.data ?? res?.data ?? null;
        if (payload && payload.name) {
          setData({
            kind: payload.kind || 'file',
            name: payload.name,
            ext: payload.ext || extOf(item.path),
            path: payload.path || item.path,
            size: Number(payload.size || 0),
            mime: payload.mime || '',
            truncated: Boolean(payload.truncated),
            textPreview: String(payload.textPreview ?? payload.text_preview ?? ''),
            rawUrl: String(payload.rawUrl ?? payload.raw_url ?? ''),
          });
        } else {
          setFailed(true);
        }
      })
      .catch(() => {
        if (active) setFailed(true);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [item.path, retryKey]);

  const fileName = data?.name || basenameOf(item.path);
  const extLabel = data?.ext || extOf(item.path);
  const kind = data?.kind || 'file';

  const handleCopyText = async () => {
    const content = data?.textPreview || item.path;
    try {
      await navigator.clipboard.writeText(content);
      antdMessage.success(data?.truncated ? '已复制前 64 KB 预览内容' : '已复制到剪贴板');
    } catch {
      antdMessage.error('复制失败，请稍后再试');
    }
  };

  const renderThumb = () => {
    if (loading) {
      return (
        <div
          style={{
            height: 112,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 12,
            color: 'var(--ds-text-tertiary)',
          }}
        >
          正在加载预览…
        </div>
      );
    }
    if (failed || !data) {
      return (
        <div
          style={{
            padding: '12px 14px',
            fontSize: 12,
            color: 'var(--ds-text-secondary)',
            lineHeight: 1.6,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
          }}
        >
          <span>{item.description || '预览加载失败'}</span>
          <Button
            size="small"
            onClick={(e) => {
              e.stopPropagation();
              setRetryKey((k) => k + 1);
            }}
          >
            重试
          </Button>
        </div>
      );
    }

    if (kind === 'image') {
      if (data.size > 50 * 1024 * 1024) {
        return (
          <div style={{ padding: '14px', fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            图片体积较大（{formatSize(data.size)}），点击后可下载原文件查看
          </div>
        );
      }
      return (
        <div style={{ width: '100%', maxHeight: 200, overflow: 'hidden', background: 'var(--ds-surface-subtle)' }}>
          <img
            src={data.rawUrl}
            alt={fileName}
            style={{ width: '100%', maxHeight: 200, objectFit: 'cover', display: 'block' }}
          />
        </div>
      );
    }

    if (kind === 'video') {
      if (data.size > 200 * 1024 * 1024) {
        return (
          <div style={{ padding: '14px', fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            视频超过 200 MB，请打开原文件播放
          </div>
        );
      }
      return (
        <div
          style={{ width: '100%', maxHeight: 210, background: 'var(--ds-surface-subtle)' }}
          onClick={(e) => e.stopPropagation()}
        >
          <video
            src={data.rawUrl}
            controls
            preload="metadata"
            style={{ width: '100%', maxHeight: 210, display: 'block' }}
          />
        </div>
      );
    }

    if (kind === 'audio') {
      return (
        <div style={{ padding: '12px 14px' }} onClick={(e) => e.stopPropagation()}>
          <audio src={data.rawUrl} controls preload="metadata" style={{ width: '100%', height: 34 }} />
        </div>
      );
    }

    if (kind === 'html') {
      return (
        <div style={{ position: 'relative', height: 150, overflow: 'hidden', background: 'var(--ds-surface)' }}>
          <iframe
            title={fileName}
            srcDoc={data.textPreview}
            sandbox=""
            style={{
              width: '200%',
              height: 300,
              border: 'none',
              transform: 'scale(0.5)',
              transformOrigin: 'top left',
              pointerEvents: 'none',
            }}
          />
          <div
            style={{
              position: 'absolute',
              left: 0,
              right: 0,
              bottom: 0,
              height: 36,
              background: 'linear-gradient(to bottom, transparent, var(--ds-surface))',
              pointerEvents: 'none',
            }}
          />
        </div>
      );
    }

    if (kind === 'file') {
      return (
        <div style={{ padding: '14px', fontSize: 12, color: 'var(--ds-text-secondary)', lineHeight: 1.6 }}>
          该文件类型（{extLabel}）暂不支持在线预览，点击后可打开原文件下载查看
        </div>
      );
    }

    // markdown / text
    return (
      <div
        style={{
          position: 'relative',
          maxHeight: 148,
          overflow: 'hidden',
          padding: '12px 14px 16px',
          fontSize: 11.5,
          lineHeight: 1.55,
          color: 'var(--ds-text-primary)',
          background: 'var(--ds-surface)',
        }}
      >
        {kind === 'markdown' ? (
          <div className="inline-deliverable-md" style={{ pointerEvents: 'none' }}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{data.textPreview.slice(0, 900)}</ReactMarkdown>
          </div>
        ) : (
          <pre
            style={{
              margin: 0,
              fontFamily: 'var(--ds-font-mono)',
              fontSize: 11,
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
              color: 'var(--ds-text-secondary)',
            }}
          >
            {data.textPreview.slice(0, 700)}
          </pre>
        )}
        <div
          style={{
            position: 'absolute',
            left: 0,
            right: 0,
            bottom: 0,
            height: 40,
            background: 'linear-gradient(to bottom, transparent, var(--ds-surface))',
            pointerEvents: 'none',
          }}
        />
      </div>
    );
  };

  const renderFullPreview = () => {
    if (!data) return null;
    if (kind === 'image') {
      if (data.size > 50 * 1024 * 1024) {
        return <div style={{ padding: 24, textAlign: 'center', color: 'var(--ds-text-secondary)' }}>图片超过 50 MB，请点击下方「打开原文件」下载查看</div>;
      }
      return (
        <div style={{ textAlign: 'center', maxHeight: '72vh', overflow: 'auto' }}>
          <img src={data.rawUrl} alt={fileName} style={{ maxWidth: '100%', maxHeight: '70vh', borderRadius: 8 }} />
        </div>
      );
    }
    if (kind === 'video') {
      if (data.size > 200 * 1024 * 1024) {
        return <div style={{ padding: 24, textAlign: 'center', color: 'var(--ds-text-secondary)' }}>视频超过 200 MB，请打开原文件播放</div>;
      }
      return <video src={data.rawUrl} controls autoPlay style={{ width: '100%', maxHeight: '72vh', borderRadius: 8 }} />;
    }
    if (kind === 'audio') {
      return <audio src={data.rawUrl} controls style={{ width: '100%' }} />;
    }
    if (kind === 'html') {
      return (
        <div>
          {data.truncated && (
            <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--ds-warning)' }}>
              内容已截断，当前仅预览前 64 KB（静态安全沙箱模式，不执行脚本）。
            </div>
          )}
          <iframe
            title={fileName}
            srcDoc={data.textPreview}
            sandbox=""
            style={{ width: '100%', height: '72vh', border: '1px solid var(--ds-border)', borderRadius: 8, background: 'var(--ds-surface)' }}
          />
        </div>
      );
    }
    if (kind === 'file') {
      return (
        <div style={{ padding: 24, textAlign: 'center', color: 'var(--ds-text-secondary)', fontSize: 13 }}>
          该文件类型（{extLabel}）暂不支持在线预览，请点击下方「打开原文件」下载查看。
        </div>
      );
    }
    if (kind === 'markdown') {
      return (
        <div style={{ maxHeight: '72vh', overflowY: 'auto', padding: '4px 8px', fontSize: 13.5, lineHeight: 1.75 }}>
          {data.truncated && (
            <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--ds-warning)' }}>
              文档较长，当前仅展示前 64 KB 预览内容，完整内容请打开原文件查看。
            </div>
          )}
          <ReactMarkdown remarkPlugins={[remarkGfm]}>{data.textPreview}</ReactMarkdown>
        </div>
      );
    }
    return (
      <div>
        {data.truncated && (
          <div style={{ marginBottom: 8, fontSize: 12, color: 'var(--ds-warning)' }}>
            内容已截断，当前仅展示前 64 KB，完整内容请打开原文件查看。
          </div>
        )}
        <pre
          style={{
            maxHeight: '72vh',
            overflow: 'auto',
            padding: 12,
            borderRadius: 8,
            background: 'var(--ds-surface-subtle)',
            fontFamily: 'var(--ds-font-mono)',
            fontSize: 12,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            margin: 0,
          }}
        >
          {data.textPreview}
        </pre>
      </div>
    );
  };

  return (
    <>
      <div
        data-testid="inline-deliverable-card"
        onClick={() => { if (data) setModalOpen(true); }}
        style={{
          width: '100%',
          maxWidth: 320,
          borderRadius: 12,
          overflow: 'hidden',
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-surface)',
          boxShadow: 'var(--ds-shadow-sm)',
          cursor: data ? 'pointer' : 'default',
          transition: 'border-color 0.15s ease, box-shadow 0.15s ease',
        }}
      >
        {renderThumb()}
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            padding: '10px 12px',
            background: 'var(--ds-surface-subtle)',
            borderTop: '1px solid var(--ds-border)',
          }}
        >
          <div
            style={{
              width: 30,
              height: 30,
              borderRadius: 7,
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 10,
              fontWeight: 700,
              color: 'var(--ds-text-secondary)',
              flexShrink: 0,
            }}
          >
            {extLabel.slice(0, 4)}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div
              style={{
                fontSize: 12.5,
                fontWeight: 600,
                color: 'var(--ds-text-primary)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
              title={fileName}
            >
              {fileName}
            </div>
            <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
              {extLabel}{data?.size ? ` · ${formatSize(data.size)}` : ''}
            </div>
          </div>
        </div>
      </div>

      <Modal
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        title={fileName}
        width={kind === 'html' || kind === 'markdown' || kind === 'video' ? 880 : 720}
        zIndex={DS_Z.modal}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ fontSize: 11.5, color: 'var(--ds-text-tertiary)' }}>{data?.path}</span>
            <div style={{ display: 'flex', gap: 8 }}>
              {(kind === 'markdown' || kind === 'html' || kind === 'text') && (
                <Button size="small" onClick={() => void handleCopyText()}>复制内容</Button>
              )}
              {data?.rawUrl && (
                <Button size="small" href={data.rawUrl} target="_blank" rel="noreferrer">打开原文件</Button>
              )}
              <Button size="small" type="primary" onClick={() => setModalOpen(false)}>关闭</Button>
            </div>
          </div>
        }
      >
        {renderFullPreview()}
      </Modal>
    </>
  );
};

export const InlineDeliverableList: React.FC<{ items?: InlineDeliverableItem[] }> = ({ items }) => {
  if (!items || items.length === 0) return null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 10 }}>
      {items.map((it) => (
        <InlineDeliverableCard key={it.path} item={it} />
      ))}
    </div>
  );
};
