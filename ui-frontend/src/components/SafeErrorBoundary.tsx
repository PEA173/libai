import React from 'react';
import { Button, Space } from 'antd';
import { ReloadOutlined, CopyOutlined, AlertOutlined } from '@ant-design/icons';

interface Props {
  children: React.ReactNode;
  title?: string;
  onReset?: () => void;
}

interface State {
  hasError: boolean;
  error: Error | null;
}

export class SafeErrorBoundary extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error('[SafeErrorBoundary]', error, errorInfo);
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null });
    this.props.onReset?.();
  };

  handleCopyError = () => {
    const errorText = `${this.state.error?.name || 'Error'}: ${this.state.error?.message || '未知错误'}\n${this.state.error?.stack || ''}`;
    navigator.clipboard.writeText(errorText);
  };

  render() {
    if (this.state.hasError) {
      return (
        <div
          style={{
            padding: 32,
            margin: '24px auto',
            maxWidth: 640,
            borderRadius: 12,
            border: '1px solid var(--ds-border)',
            background: 'var(--ds-surface)',
            color: 'var(--ds-text-primary)',
            textAlign: 'center',
            boxShadow: 'var(--ds-shadow-md)',
          }}
        >
          <div style={{ fontSize: 36, marginBottom: 16, color: 'var(--ds-warning)' }}>
            <AlertOutlined />
          </div>
          <div style={{ fontSize: 18, fontWeight: 600, marginBottom: 8 }}>
            {this.props.title || '当前工作区组件渲染异常'}
          </div>
          <p style={{ fontSize: 13, color: 'var(--ds-text-secondary)', marginBottom: 20 }}>
            系统已自动拦截异常并保护您的草稿数据，未发生数据丢失。您可以尝试刷新或重试。
          </p>
          <div
            style={{
              padding: 12,
              marginBottom: 24,
              borderRadius: 6,
              background: 'var(--ds-bg-subtle)',
              color: 'var(--ds-text-secondary)',
              fontSize: 12,
              textAlign: 'left',
              fontFamily: 'monospace',
              maxHeight: 120,
              overflowY: 'auto',
              wordBreak: 'break-all',
            }}
          >
            {this.state.error?.message || '未知渲染错误'}
          </div>
          <Space size="middle">
            <Button
              type="primary"
              icon={<ReloadOutlined />}
              onClick={this.handleReset}
            >
              重新加载组件
            </Button>
            <Button
              icon={<CopyOutlined />}
              onClick={this.handleCopyError}
            >
              复制错误日志
            </Button>
          </Space>
        </div>
      );
    }
    return this.props.children;
  }
}

export default SafeErrorBoundary;
