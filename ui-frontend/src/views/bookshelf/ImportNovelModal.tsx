import { Modal, Space, Typography, Upload, Progress, Tag, Select, Divider, Switch } from 'antd';
import {
  ImportOutlined,
  ThunderboltOutlined,
  InboxOutlined,
  FileTextOutlined,
  FileWordOutlined,
  BookOutlined,
} from '@ant-design/icons';

const { Text } = Typography;
const { Dragger } = Upload;

export interface ImportNovelModalProps {
  open: boolean;
  onCancel: () => void;
  isDark?: boolean;
  handleImportUpload: (file: any) => Promise<boolean>;
  importUploading: boolean;
  importFileName: string;
  importProgress: number;
  importEncoding: string;
  setImportEncoding: (encoding: string) => void;
  importAutoChapter: boolean;
  setImportAutoChapter: (auto: boolean) => void;
}

export function ImportNovelModal({
  open,
  onCancel,
  isDark: _isDark,
  handleImportUpload,
  importUploading,
  importFileName,
  importProgress,
  importEncoding,
  setImportEncoding,
  importAutoChapter,
  setImportAutoChapter,
}: ImportNovelModalProps) {
  return (
    <Modal
      title={
        <Space>
          <ImportOutlined style={{ color: 'var(--ds-accent)' }} />
          <span>导入作品</span>
        </Space>
      }
      open={open}
      onCancel={onCancel}
      footer={null}
      width={560}
      destroyOnHidden
    >
      {/* 拖拽上传区域（支持批量多文件） */}
      <Dragger
        accept=".txt,.md,.docx"
        multiple
        beforeUpload={handleImportUpload}
        showUploadList={false}
        disabled={importUploading}
        aria-label="上传作品文件（支持拖入多个文件批量导入）"
        style={{ 
          background: 'var(--ds-surface-secondary)', 
          border: '1px dashed var(--ds-border)', 
          borderRadius: 8, 
          marginBottom: 16 
        }}
      >
        <p className="ant-upload-drag-icon">
          {importUploading ? (
            <ThunderboltOutlined style={{ color: 'var(--ds-accent)', fontSize: 40, animation: 'pulse 1.5s infinite' }} />
          ) : (
            <InboxOutlined style={{ color: 'var(--ds-accent)', fontSize: 40 }} />
          )}
        </p>
        <p style={{ color: 'var(--ds-text-primary)', fontSize: 15, margin: '8px 0 4px' }}>
          {importUploading ? `正在导入 ${importFileName}...` : '点击或拖拽文件到此区域上传'}
        </p>
        <Text type="secondary">支持 TXT、MD、DOCX 格式，可同时拖入多个文件批量导入</Text>
      </Dragger>

      {/* 上传进度条 */}
      {importUploading && (
        <div style={{ marginBottom: 16 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
            <Text style={{ color: 'var(--ds-text-primary)', fontSize: 13 }}>
              上传进度
            </Text>
            <Text style={{ color: 'var(--ds-accent)', fontSize: 13, fontWeight: 600 }}>
              {importProgress}%
            </Text>
          </div>
          <Progress
            percent={importProgress}
            status="active"
            strokeColor={{
              '0%': 'var(--ds-accent)',
              '100%': 'var(--ds-accent)',
            }}
            trailColor="var(--ds-border)"
            showInfo={false}
            strokeWidth={8}
            style={{ margin: 0 }}
          />
          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 4 }}>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {importFileName}
            </Text>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {importProgress < 30
                ? '正在准备作品...'
                : importProgress < 70
                ? '正在上传文件...'
                : importProgress < 90
                ? '正在解析章节...'
                : '即将完成...'}
            </Text>
          </div>
        </div>
      )}

      {/* 支持的格式 */}
      <div style={{ marginBottom: 16, display: 'flex', gap: 12 }}>
        {[
          { name: 'TXT', icon: <FileTextOutlined />, desc: '纯文本', color: 'var(--ds-info)' },
          { name: 'DOCX', icon: <FileWordOutlined />, desc: 'Word文档', color: 'var(--ds-success)' },
          { name: 'EPUB', icon: <BookOutlined />, desc: '电子书', color: 'var(--ds-accent)' },
        ].map(f => (
          <Tag key={f.name} icon={f.icon} color={f.color} style={{ margin: 0 }}>
            {f.name} {f.desc}
          </Tag>
        ))}
      </div>

      {/* 导入选项 */}
      <div style={{ background: 'var(--ds-surface-secondary)', border: '1px solid var(--ds-border)', borderRadius: 8, padding: '12px 16px' }}>
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Space>
              <FileTextOutlined style={{ color: 'var(--ds-accent)' }} />
              <Text style={{ color: 'var(--ds-text-primary)', fontSize: 13 }}>文件编码</Text>
            </Space>
            <Select
              value={importEncoding}
              onChange={setImportEncoding}
              size="small"
              style={{ width: 140 }}
              options={[
                { value: 'utf-8', label: 'UTF-8' },
                { value: 'gbk', label: 'GBK / GB2312' },
                { value: 'gb18030', label: 'GB18030' },
                { value: 'big5', label: 'Big5 (繁体)' },
              ]}
            />
          </div>
          <Divider style={{ margin: '2px 0', borderColor: 'var(--ds-border)' }} />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Space>
              <FileTextOutlined style={{ color: 'var(--ds-accent)' }} />
              <Text style={{ color: 'var(--ds-text-primary)', fontSize: 13 }}>自动分章</Text>
              <Text type="secondary" style={{ fontSize: 12 }}>按"第X章"模式自动分割</Text>
            </Space>
            <Switch size="small" checked={importAutoChapter} onChange={setImportAutoChapter} aria-label="切换自动分章" />
          </div>
        </Space>
      </div>
    </Modal>
  );
}
