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
          <span>批量删除确认</span>
        </Space>
      }
      open={open}
      onCancel={onCancel}
      onOk={onOk}
      okText={`确认删除 ${selectedCount} 部作品`}
      cancelText="取消"
      okButtonProps={{ danger: true, loading: isDeleting }}
      cancelButtonProps={{ disabled: isDeleting }}
      width={420}
    >
      <Text style={{ color: 'var(--ds-text-tertiary)' }}>
        确定要删除选中的 <Text strong style={{ color: 'var(--ds-error)' }}>{selectedCount}</Text> 部作品吗？
        <br />
        所有章节内容将一并删除，操作无法恢复，请谨慎操作。
      </Text>
    </Modal>
  );
}
