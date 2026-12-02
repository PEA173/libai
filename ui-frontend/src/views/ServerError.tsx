import { Result, Button, Space } from 'antd';
import { useNavigate } from 'react-router-dom';

export default function ServerError() {
  const navigate = useNavigate();

  return (
    <div style={{
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      minHeight: '100%',
      background: 'var(--ds-bg-primary)',
    }}>
      <Result
        status="500"
        title={<span style={{ color: 'var(--ds-text-primary)' }}>服务器错误</span>}
        subTitle={<span style={{ color: 'var(--ds-text-secondary)' }}>抱歉，服务器发生了错误</span>}
        extra={
          <Space>
            <Button type="primary" onClick={() => navigate('/')}>
              返回首页
            </Button>
            <Button onClick={() => window.location.reload()}>
              重试
            </Button>
          </Space>
        }
      />
    </div>
  );
}
