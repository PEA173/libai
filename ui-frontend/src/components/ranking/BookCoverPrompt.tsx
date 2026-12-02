import { useState } from 'react';
import { Button, Input, Space, Tag, Typography, message } from 'antd';
import { CopyOutlined, PictureOutlined, ReloadOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { getCoverPrompt, type CoverPromptResult } from '../../services/rankingApi';

const { Text } = Typography;

export interface BookCoverPromptProps {
  book: {
    name: string;
    author?: string;
    description?: string;
    tags?: string[];
    category?: string;
    platform?: string;
    coverUrl?: string;
  };
  defaultOpen?: boolean;
}

/** 书籍详情内的 AI 封面词：生成/编辑/复制/带去封面工坊。 */
export default function BookCoverPrompt({ book, defaultOpen = false }: BookCoverPromptProps) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(defaultOpen);
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<CoverPromptResult | null>(null);
  const [prompt, setPrompt] = useState('');
  const [negative, setNegative] = useState('');

  const generate = async () => {
    setOpen(true);
    setLoading(true);
    try {
      const res = await getCoverPrompt({
        name: book.name,
        author: book.author,
        description: book.description,
        tags: book.tags,
        category: book.category,
        platform: book.platform,
      });
      if (!res?.success) {
        message.warning(res?.prompt || '封面词生成失败');
        return;
      }
      setData(res);
      setPrompt(res.prompt);
      setNegative(res.negative_prompt);
    } catch (e: any) {
      message.error(`封面词生成失败：${e?.message || '未知错误'}`);
    } finally {
      setLoading(false);
    }
  };

  const copy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      message.success(`${label}已复制`);
    } catch {
      message.warning('复制失败，请手动选中');
    }
  };

  const goCover = (useReference = false) => {
    if (!prompt.trim() && !(useReference && book.coverUrl)) return;
    try {
      sessionStorage.setItem('cover-prompt-prefill', JSON.stringify({
        prompt,
        negative_prompt: negative,
        title: book.name,
        author: book.author || '',
        cover_url: book.coverUrl || '',
        use_reference: useReference,
      }));
    } catch { /* ignore */ }
    if (prompt.trim()) {
      void copy(prompt, '正向提示词');
    }
    navigate('/cover');
  };

  return (
    <div style={{ marginTop: 10 }}>
      <Space size={8} wrap>
        <Button
          size="small"
          icon={<PictureOutlined />}
          loading={loading}
          onClick={() => void generate()}
          style={{ borderColor: 'var(--ds-primary)', color: 'var(--ds-primary)' }}
        >
          AI 封面词
        </Button>
        {!open && <Text type="secondary" style={{ fontSize: 11 }}>按书名/简介/标签生成英文封面 prompt</Text>}
      </Space>

      {open && data && (
        <div style={{
          marginTop: 10,
          padding: 12,
          borderRadius: 10,
          border: '1px solid var(--ds-border)',
          background: 'var(--ds-brand-50, var(--ds-bg-layout))',
        }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <Text strong style={{ fontSize: 12 }}>
              <PictureOutlined style={{ color: 'var(--ds-primary)', marginRight: 4 }} />
              AI 封面提示词
            </Text>
            <Space size={4}>
              <Tag color="purple" style={{ margin: 0, fontSize: 10 }}>{data.genre}</Tag>
              <Tag style={{ margin: 0, fontSize: 10 }}>{data.source === 'llm' ? 'AI 增强' : '模板'}</Tag>
              <Tag color="blue" style={{ margin: 0, fontSize: 10 }}>生图 agnes</Tag>
            </Space>
          </div>
          <Input.TextArea
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            autoSize={{ minRows: 4, maxRows: 8 }}
            style={{ marginTop: 8, fontSize: 12, lineHeight: 1.65 }}
          />
          <Input.TextArea
            value={negative}
            onChange={(e) => setNegative(e.target.value)}
            autoSize={{ minRows: 2, maxRows: 3 }}
            style={{ marginTop: 6, fontSize: 12, lineHeight: 1.6 }}
            placeholder="负向提示词"
          />
          <Space size={6} wrap style={{ marginTop: 8 }}>
            <Button size="small" icon={<CopyOutlined />} onClick={() => void copy(prompt, '正向提示词')}>复制正向</Button>
            <Button size="small" icon={<CopyOutlined />} onClick={() => void copy(negative, '负向提示词')}>复制负向</Button>
            <Button size="small" type="primary" icon={<PictureOutlined />} onClick={() => goCover(false)}>去封面工坊</Button>
            {book.coverUrl && (
              <Button size="small" icon={<PictureOutlined />} onClick={() => goCover(true)}>带原封面作参考去工坊</Button>
            )}
            <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => void generate()}>重新生成</Button>
          </Space>
        </div>
      )}
    </div>
  );
}
