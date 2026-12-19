import { Modal, Space, Typography } from 'antd';
import { DeleteOutlined } from '@ant-design/icons';

const { Text } = Typography;

export interface BatchDeleteConfirmModalProps {
  open: boolean;
  onCancel: () => void;
  onOk: () => void;
  selectedCount: number;
  isDeleting: boolean;
}

export function BatchDeleteConfirmModal({
  open,
  onCancel,
  onOk,
  selectedCount,
  isDeleting,
}: BatchDeleteConfirmModalProps) {
  return (
    <Modal
      title={
        <Space>
          <DeleteOutlined style={{ color: 'var(--ds-error)' }} />
          <span>批量移入回收站确认</span>
        </Space>
      }
      open={open}
      onCancel={onCancel}
      onOk={onOk}
      okText={`移入回收站 ${selectedCount} 部作品`}
      cancelText="取消"
      okButtonProps={{ danger: true, loading: isDeleting }}
      cancelButtonProps={{ disabled: isDeleting }}
      width={420}
    >
      <Text style={{ color: 'var(--ds-text-tertiary)' }}>
        确定要把选中的 <Text strong style={{ color: 'var(--ds-error)' }}>{selectedCount}</Text> 部作品移入回收站吗？
        <br />
        作品和全部章节会在回收站保留 30 天，期间可随时恢复；30 天后自动彻底清除。
      </Text>
    </Modal>
  );
}
