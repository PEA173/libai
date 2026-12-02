import { useEffect } from 'react';
import { Result, Button } from 'antd';
import { useLocation, useNavigate } from 'react-router-dom';

/**
 * 兜底页（T-208）：
 * 界面上只说人话——「页面不存在」+「返回首页」，不出现任何内部路径、路由名或术语；
 * 需要定位问题的人从控制台看那条 warn（诊断信息进日志，不进界面）。
 */
export default function NotFound() {
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    console.warn('[Route] 没有任何路由匹配当前地址，已落到兜底页', {
      pathname: location.pathname,
      search: location.search,
    });
  }, [location.pathname, location.search]);

  return (
    <div style={{
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      minHeight: '100%',
      background: 'var(--ds-bg-primary)',
    }}>
      <Result
        status="404"
        title={<span style={{ color: 'var(--ds-text-primary)' }}>页面不存在</span>}
        subTitle={<span style={{ color: 'var(--ds-text-secondary)' }}>抱歉，您访问的页面不存在</span>}
        extra={
          <Button type="primary" onClick={() => navigate('/')}>
            返回首页
          </Button>
        }
      />
    </div>
  );
}
