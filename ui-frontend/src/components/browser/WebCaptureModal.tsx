/**
 * WebCaptureModal.tsx — 对标 Edge 网页捕获 (Web Capture)
 *
 * 截取当前网页无损高清全景/可视区域截图，支持一键复制到剪贴板或保存为 PNG 图片，
 * 方便小说创作者保存网页设定图、参考文献、灵感截图。
 */

import { useEffect, useState } from 'react';
import { Button, Modal, Spin, message } from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  CameraOutlined,
  CopyOutlined,
  DownloadOutlined,
} from '@ant-design/icons';
import { webBrowserApi } from '@/api/webBrowser';

export interface WebCaptureModalProps {
  open: boolean;
  sessionId: string;
  pageTitle: string;
  onClose: () => void;
}

export default function WebCaptureModal({
  open,
  sessionId,
  pageTitle,
  onClose,
}: WebCaptureModalProps) {
  const [loading, setLoading] = useState(false);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [imgUrl, setImgUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      if (imgUrl) {
        URL.revokeObjectURL(imgUrl);
        setImgUrl(null);
      }
      setBlob(null);
      return;
    }

    let active = true;
    setLoading(true);

    webBrowserApi
      .still(sessionId)
      .then((res: any) => {
        if (!active) return;
        if (res instanceof Blob) {
          setBlob(res);
          const u = URL.createObjectURL(res);
          setImgUrl(u);
        } else {
          message.error('捕获网页截图失败');
        }
      })
      .catch((err) => {
        if (!active) return;
        message.error(`捕获截图异常: ${err?.message || err}`);
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [open, sessionId]);

  const copyToClipboard = async () => {
    if (!blob) return;
    try {
      if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
        await navigator.clipboard.write([
          new ClipboardItem({ 'image/png': blob }),
        ]);
        message.success('截图已复制到剪贴板');
      } else {
        message.warning('当前环境不支持直接复制图片，请使用下载按钮');
      }
    } catch (e) {
      console.error('[WebCapture] 复制图片失败:', e);
      message.error('复制图片到剪贴板失败，请使用「保存图片」');
    }
  };

  const downloadImage = () => {
    if (!imgUrl) return;
    const cleanTitle = (pageTitle || 'webpage_capture')
      .replace(/[\/\\:*?"<>|]/g, '_')
      .slice(0, 40);
    const filename = `${cleanTitle}_${Date.now()}.png`;
    const a = document.createElement('a');
    a.href = imgUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    message.success('已下载截图');
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <CameraOutlined style={{ color: 'var(--ds-primary)' }} />
          <span>网页捕获 (Web Capture)</span>
        </div>
      }
      width={panelWidth(780)}
      footer={
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button onClick={onClose}>关闭</Button>
          <Button
            icon={<CopyOutlined />}
            onClick={copyToClipboard}
            disabled={!blob || loading}
          >
            复制到剪贴板
          </Button>
          <Button
            type="primary"
            icon={<DownloadOutlined />}
            onClick={downloadImage}
            disabled={!imgUrl || loading}
          >
            保存图片 (.png)
          </Button>
        </div>
      }
      styles={{ body: { maxHeight: '70vh', overflow: 'auto', textAlign: 'center' } }}
    >
      {loading ? (
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            height: 320,
            gap: 16,
          }}
        >
          <Spin size="large" />
          <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
            正在生成高分辨率无损快照…
          </span>
        </div>
      ) : imgUrl ? (
        <div style={{ padding: 8 }}>
          <img
            src={imgUrl}
            alt="网页截屏"
            style={{
              maxWidth: '100%',
              height: 'auto',
              borderRadius: 6,
              border: '1px solid var(--ds-border)',
              boxShadow: 'var(--ds-shadow-card)',
            }}
          />
        </div>
      ) : (
        <div style={{ padding: 40, color: 'var(--ds-text-tertiary)' }}>
          未能获取到截图画面
        </div>
      )}
    </Modal>
  );
}
