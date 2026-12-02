import { Modal, Form, Input, Collapse, Row, Col, Button, type FormInstance } from 'antd';
import { panelModalProps } from '@/design-system/layout/panelBounds';

export interface LocalModelEditModalProps {
  open: boolean;
  onCancel: () => void;
  onOk: () => void;
  saving?: boolean;
  form: FormInstance;
  watchedProvider?: string;
  ggufDetecting: boolean;
  autoDetectGguf: (filePath?: string) => Promise<boolean>;
}

export function LocalModelEditModal({
  open,
  onCancel,
  onOk,
  saving = false,
  form,
  watchedProvider,
  ggufDetecting,
  autoDetectGguf,
}: LocalModelEditModalProps) {
  return (
    <Modal
      title="本机模型设置"
      open={open}
      onOk={onOk}
      onCancel={onCancel}
      confirmLoading={saving}
      okText="保存"
      cancelText="取消"
      {...panelModalProps(520)}
      forceRender
    >
      <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
        <Form.Item name="provider" hidden>
          <Input />
        </Form.Item>

        {watchedProvider === 'ollama' ? (
          <>
            <Form.Item name="apiKey" hidden initialValue="">
              <Input />
            </Form.Item>
            <Form.Item name="baseUrl" label="Ollama 服务地址" initialValue="http://localhost:11434" rules={[{ required: true }]}>
              <Input placeholder="http://localhost:11434" />
            </Form.Item>
            <Form.Item name="modelId" label="模型 ID" rules={[{ required: true, message: '请输入 Ollama 模型 ID' }]}>
              <Input placeholder="例如: qwen2.5:7b" />
            </Form.Item>
            <Form.Item name="maxTokens" label="最大 Token" initialValue={4096}>
              <Input type="number" placeholder="4096" />
            </Form.Item>
          </>
        ) : (
          <>
            <Form.Item name="apiKey" hidden initialValue="">
              <Input />
            </Form.Item>
            <Form.Item name="baseUrl" hidden initialValue="">
              <Input />
            </Form.Item>
            <Form.Item
              name="filePath"
              label="模型文件路径 (.gguf)"
              rules={[{ required: true, message: '请输入本地 .gguf 文件的绝对路径' }]}
              extra="填写路径后自动识别模型名称与上下文长度"
            >
              <Input
                placeholder="例如: D:\models\qwen2.5-7b-instruct-q4_k_m.gguf"
                onBlur={() => autoDetectGguf()}
                addonAfter={
                  <Button
                    type="link"
                    size="small"
                    loading={ggufDetecting}
                    onClick={() => autoDetectGguf()}
                    style={{ padding: 0, height: 'auto' }}
                  >
                    自动识别
                  </Button>
                }
              />
            </Form.Item>
            <Form.Item name="modelId" label="模型显示名称">
              <Input placeholder="自动从模型文件识别，可手动修改" />
            </Form.Item>
            <Collapse
              ghost
              items={[{
                key: 'adv',
                label: '高级设置（GPU 加速 / CPU 线程）',
                children: (
                  <Row gutter={16}>
                    <Col span={12}>
                      <Form.Item name="nGpuLayers" label="GPU 加速层数" initialValue={24}>
                        <Input type="number" placeholder="6G 显存建议 20-30" />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item name="nThreads" label="CPU 线程数" initialValue={4}>
                        <Input type="number" placeholder="建议设为 4 或 6" />
                      </Form.Item>
                    </Col>
                  </Row>
                ),
              }]}
            />
            <Form.Item name="maxTokens" label="最大上下文长度" initialValue={4096}>
              <Input type="number" placeholder="根据模型自动设置" />
            </Form.Item>
          </>
        )}
      </Form>
    </Modal>
  );
}
