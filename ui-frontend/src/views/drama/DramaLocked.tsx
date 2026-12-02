/**
 * 漫剧工坊 · 占位页
 *
 * `/creative/drama` 与 `/creative/drama/:projectId` 在开关关闭时都渲染这一页（手打地址也一样）。
 * 只说一句「正在开发」，不放任何生产动作。开关见 constants/dramaAccess.ts。
 */
import { useNavigate } from 'react-router-dom';
import { Button, Space, Typography } from 'antd';
import { ToolOutlined } from '@ant-design/icons';
import { DRAMA_LOCK_TITLE } from '../../constants/dramaAccess';

const { Text, Title } = Typography;

export default function DramaLocked() {
  const navigate = useNavigate();
  return (
    <div style={{ padding: 24, textAlign: 'center' }}>
      <Space direction="vertical" size={10}>
        <ToolOutlined style={{ fontSize: 26 }} />
        <Title level={4} style={{ margin: 0 }}>{DRAMA_LOCK_TITLE}</Title>
        <Text type="secondary">该工坊当前未启用。</Text>
        <div><Button size="small" onClick={() => navigate('/')}>返回书架</Button></div>
      </Space>
    </div>
  );
}
