/**
 * Aris 首次引导卡（2026-12-20 用户拍板 A + 引导卡片形态）。
 * 一张卡只问三项：写作类型 / 目标平台 / 笔名，全部可空可跳过；
 * 保存或跳过后后端记状态、不再弹。其余靠对话顺手学，学到在
 * 「最近学会的」小卡可撤销；填的之后可改可删，不锁死。
 */
import { useEffect, useState } from 'react';
import { Button, Card, Input, Space, Typography, message } from 'antd';
import { personaCenterApi } from '@/api/personaCenter';

const { Text, Paragraph } = Typography;

export default function ArisGuideCard() {
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [genres, setGenres] = useState('');
  const [platforms, setPlatforms] = useState('');
  const [penName, setPenName] = useState('');

  useEffect(() => {
    let cancelled = false;
    personaCenterApi.authorProfile?.()
      .then((r) => { if (!cancelled) setVisible(r.profile.guide?.status === 'pending'); })
      .catch(() => { /* 读不到就不打扰 */ });
    return () => { cancelled = true; };
  }, []);

  if (!visible) return null;

  const split = (s: string) => s.split(/[、,，\s]+/).map((x) => x.trim()).filter(Boolean);

  const finish = async (action: 'complete' | 'skip') => {
    setBusy(true);
    try {
      await personaCenterApi.guideAuthorProfile(action, action === 'complete' ? {
        genres: split(genres),
        target_platforms: split(platforms),
        pen_name: penName.trim(),
      } : undefined);
      setVisible(false);
      message.success(action === 'complete'
        ? '记下了，之后在「关于你」里随时能改能删'
        : '好，不再问了；聊到时我会顺手学');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card size="small" title="先认识一下" style={{ marginBottom: 12 }} data-testid="aris-guide-card">
      <Paragraph type="secondary" style={{ marginTop: 0, fontSize: 13 }}>
        就三项，都可以空着。填了 Aris 更懂你；不填也没关系，之后对话里顺手学，
        学到的都能撤销，填的随时能改能删，不会锁死。
      </Paragraph>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12 }}>
        <label>
          <Text type="secondary">写作类型</Text>
          <Input value={genres} onChange={(e) => setGenres(e.target.value)}
            placeholder="如：玄幻、都市（可多个）" aria-label="写作类型" />
        </label>
        <label>
          <Text type="secondary">目标平台</Text>
          <Input value={platforms} onChange={(e) => setPlatforms(e.target.value)}
            placeholder="如：番茄、起点" aria-label="目标平台" />
        </label>
        <label>
          <Text type="secondary">笔名</Text>
          <Input value={penName} onChange={(e) => setPenName(e.target.value)}
            placeholder="你的笔名" aria-label="笔名" />
        </label>
      </div>
      <Space style={{ marginTop: 12 }}>
        <Button type="primary" loading={busy} onClick={() => void finish('complete')}>就这样</Button>
        <Button loading={busy} onClick={() => void finish('skip')}>跳过，别再问</Button>
      </Space>
    </Card>
  );
}
