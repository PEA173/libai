/**
 * SecurityInfoPopover.tsx — 对标 Chrome / Edge 的网站信息与安全标识弹窗
 *
 * 点击地址栏锁标时展开，展示协议信息，并提供「在系统默认浏览器中打开」等快捷操作。
 * 本应用拿不到证书链与 TLS 版本，只报地址栏协议本身，不编造证书有效性。
 */

import React from 'react';
import { Button, Popover, Tooltip, message } from 'antd';
import {
  CheckCircleFilled,
  ExclamationCircleFilled,
  GlobalOutlined,
  LockFilled,
  CopyOutlined,
  ExportOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import { webBrowserApi } from '@/api/webBrowser';

export interface SecurityInfoPopoverProps {
  url: string;
  children: React.ReactNode;
}

export default function SecurityInfoPopover({ url, children }: SecurityInfoPopoverProps) {
  let hostname = '';
  let isHttps = false;
  let isBlank = false;

  try {
    if (!url || url === 'about:blank' || url.startsWith('about:')) {
      isBlank = true;
    } else {
      const u = new URL(url);
      hostname = u.hostname;
      isHttps = u.protocol === 'https:';
    }
  } catch {
    hostname = url;
    isHttps = /^https:\/\//i.test(url);
  }

  const copyUrl = () => {
    if (!url) return;
    navigator.clipboard
      .writeText(url)
      .then(() => message.success('已复制网址到剪贴板'))
      .catch(() => message.error('复制失败'));
  };

  const openInSystemBrowser = () => {
    if (!url || isBlank) return;
    webBrowserApi
      .openExternal(url)
      .then(() => message.success('已调用系统默认浏览器打开'))
      .catch((err) => message.error(`打开失败: ${err?.message || err}`));
  };

  const content = isBlank ? (
    <div style={{ width: 260, padding: '4px 2px', fontSize: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, marginBottom: 6 }}>
        <GlobalOutlined style={{ color: 'var(--ds-primary)' }} />
        <span>本地新标签页</span>
      </div>
      <div style={{ color: 'var(--ds-text-tertiary)', lineHeight: 1.5 }}>
        当前显示内置起始页，可在地址栏输入网址或搜索词开始浏览。
      </div>
    </div>
  ) : (
    <div style={{ width: 280, padding: '4px 2px', fontSize: 12 }}>
      {/* 头部域名与安全指示 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        {isHttps ? (
          <CheckCircleFilled style={{ color: 'var(--ds-success)', fontSize: 18 }} />
        ) : (
          <ExclamationCircleFilled style={{ color: 'var(--ds-warning)', fontSize: 18 }} />
        )}
        <div style={{ minWidth: 0, flex: 1 }}>
          <div
            style={{
              fontWeight: 600,
              fontSize: 13,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
            title={hostname}
          >
            {hostname}
          </div>
          <div style={{ fontSize: 11, color: isHttps ? 'var(--ds-success)' : 'var(--ds-warning)' }}>
            {isHttps ? 'HTTPS 连接（加密传输）' : '非安全连接 (HTTP)'}
          </div>
        </div>
      </div>

      {/* 详情项目 */}
      <div
        style={{
          background: 'var(--ds-surface-secondary)',
          borderRadius: 6,
          padding: '8px 10px',
          marginBottom: 12,
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <SafetyCertificateOutlined style={{ color: isHttps ? 'var(--ds-success)' : 'var(--ds-text-tertiary)' }} />
          <span>{isHttps ? '证书详情本应用未读取，无法在此核验' : '未启用 SSL/TLS 加密'}</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--ds-text-secondary)' }}>
          <LockFilled style={{ fontSize: 11 }} />
          <span>协议: {isHttps ? 'HTTPS（TLS 版本未读取）' : 'HTTP (明文传输)'}</span>
        </div>
      </div>

      {/* 快捷操作 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
        <Button
          size="small"
          icon={<CopyOutlined />}
          onClick={copyUrl}
          style={{ justifyContent: 'flex-start', textAlign: 'left', fontSize: 12 }}
        >
          复制完整网址
        </Button>
        <Tooltip title="在 Windows 默认外部浏览器 (Edge / Chrome) 中打开">
          <Button
            size="small"
            icon={<ExportOutlined />}
            onClick={openInSystemBrowser}
            style={{ justifyContent: 'flex-start', textAlign: 'left', fontSize: 12 }}
          >
            在外部浏览器中打开
          </Button>
        </Tooltip>
      </div>
    </div>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      placement="bottomLeft"
      styles={{ content: { padding: 12 } }}
    >
      {children}
    </Popover>
  );
}
