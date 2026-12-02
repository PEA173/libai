import React, { useState, useEffect } from 'react';
import { Modal, Input, Radio, Button, Typography, message } from 'antd';
import { DS_Z } from '../../../design-system/tokens/layers';
import { Icon } from '../../../design-system/icons';
import type { ThemeColors } from '../editorTypes';
import type { TabooWordItem } from '../extensions/TabooWordHighlighter';
import { addGovernanceRule } from '@/utils/governance';
import { policyApi } from '@/api/policy';
import { zhErr } from '@/api/client';

const { Text } = Typography;

export interface TabooWordSinkerModalProps {
  visible: boolean;
  onClose: () => void;
  initialWord: string;
  novelId?: string | number;
  theme: ThemeColors;
  onSuccess: (item: TabooWordItem) => void;
}

export const TabooWordSinkerModal: React.FC<TabooWordSinkerModalProps> = ({
  visible,
  onClose,
  initialWord = '',
  novelId,
  theme,
  onSuccess,
}) => {
  const [word, setWord] = useState('');
  const [severity, setSeverity] = useState<'high' | 'medium'>('high');
  const [reason, setReason] = useState('');
  const [replacement, setReplacement] = useState('');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (visible) {
      setWord(initialWord.trim().slice(0, 30));
      setSeverity('high');
      setReason('');
      setReplacement('');
      setSubmitting(false);
    }
  }, [visible, initialWord]);

  const handleSubmit = async () => {
    const cleanWord = word.trim();
    if (!cleanWord || cleanWord.length < 1) {
      message.warning('请输入有效的避讳词汇');
      return;
    }

    setSubmitting(true);
    try {
      // 1. 存入本地治理规则库
      const rule = addGovernanceRule({
        pattern: cleanWord,
        category: '自定义',
        severity,
        action: 'FLAG',
        description: reason.trim() || '作者自定义避讳词',
        replacement: replacement.trim() || undefined,
      });

      // 2. 若关联了作品，同步至作品的增强策略 forbidden_phrases
      if (novelId) {
        try {
          const res: any = await policyApi.get(String(novelId));
          const currentPolicy = res?.data || {};
          const currentPhrases: string[] = Array.isArray(currentPolicy.forbidden_phrases)
            ? currentPolicy.forbidden_phrases
            : [];
          if (!currentPhrases.includes(cleanWord)) {
            const nextPhrases = [...currentPhrases, cleanWord];
            await policyApi.save({
              ...currentPolicy,
              novel_id: String(novelId),
              forbidden_phrases: nextPhrases,
            });
          }
        } catch (policyErr) {
          console.warn('同步小说策略禁用词轻微异常（已降级至本地治理库）:', policyErr);
        }
      }

      const item: TabooWordItem = {
        id: rule.id,
        word: cleanWord,
        severity,
        reason: reason.trim(),
        replacement: replacement.trim() || undefined,
      };

      message.success(`已将「${cleanWord}」加入避讳词库并实时高亮`);
      onSuccess(item);
      onClose();
    } catch (err) {
      console.error('保存避讳词失败:', err);
      message.error(`保存失败：${zhErr(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      open={visible}
      onCancel={onClose}
      zIndex={DS_Z.modal}
      footer={null}
      destroyOnHidden
      width={440}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Icon name="shield" size={16} tone="danger" />
          <span style={{ fontSize: 15, fontWeight: 600, color: theme.textPrimary }}>
            加入避讳/敏感词库 (Blacklist Sinker)
          </span>
        </div>
      }
      styles={{
        body: {
          background: theme.cardBg,
          color: theme.textPrimary,
          borderRadius: 12,
        },
        header: {
          background: theme.cardBg,
          borderBottom: `1px solid ${theme.border}`,
          paddingBottom: 12,
        },
      }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingTop: 10 }}>
        <div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
            避讳词汇（划词自动填入）
          </Text>
          <Input
            value={word}
            onChange={(e) => setWord(e.target.value)}
            placeholder="输入要避讳或防剧透的词汇"
            maxLength={30}
          />
        </div>

        <div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
            严厉级别
          </Text>
          <Radio.Group
            size="small"
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
          >
            <Radio.Button value="high">严重违禁（波浪红线标记）</Radio.Button>
            <Radio.Button value="medium">慎用警示（虚线橙标提示）</Radio.Button>
          </Radio.Group>
        </div>

        <div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
            避讳原因（可选，悬停时提示）
          </Text>
          <Input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="例如：平台敏感违禁 / 前文设定冲突 / 剧透"
            maxLength={50}
          />
        </div>

        <div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
            建议替换词（可选，支持一键替换）
          </Text>
          <Input
            value={replacement}
            onChange={(e) => setReplacement(e.target.value)}
            placeholder="例如：输入更优雅或合规的替代词"
            maxLength={30}
          />
        </div>

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
          <Button onClick={onClose}>取消</Button>
          <Button
            type="primary"
            danger
            loading={submitting}
            onClick={handleSubmit}
            icon={<Icon name="shield" size={13} tone="default" />}
          >
            加入避讳库并高亮
          </Button>
        </div>
      </div>
    </Modal>
  );
};

export default TabooWordSinkerModal;
