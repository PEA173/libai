/**
 * ArisSettingsSection —— 「Aris 人设与记忆」单页（2026-12-19 瘦身）。
 *
 * 原六页签（人设/作者档案/记忆胶囊/故事账/连接器/成长）撤掉，
 * 日常三节一页看完：性格 / 待确认 / 记忆；页尾两折：
 * 连接 Obsidian、高级（故事账 + 成长与自检），默认收起、不加载。
 *
 * 旧 ?aris= 六种深链全部有落点（settingsNav.resolveArisSection）：
 * persona→性格节，profile/capsules→记忆节，connectors→展开连接
 * Obsidian，ledger/growth→展开高级并定位对应块。不 404、不丢数据。
 * 锚点点击写 ?aris=persona|pending|memory，与深链同一真源。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Badge, Button, Card, Space, Typography, message } from 'antd';
import { useSearchParams } from 'react-router-dom';
import AuthorProfileSection from './AuthorProfileSection';
import ArisGuideCard from './ArisGuideCard';
import MemoryCenterSection from './MemoryCenterSection';
import PendingLearningSection from './PendingLearningSection';
import PersonaHexagonSection from './PersonaHexagonSection';
import StoryLedgerSection from './StoryLedgerSection';
import ConnectorsSection from './ConnectorsSection';
import GrowthSection from './GrowthSection';
import { ARIS_ANCHORS, resolveArisSection, type ArisAnchor } from './settingsNav';
import { personaCenterApi, type LearningCandidate } from '@/api/personaCenter';

const { Text, Paragraph } = Typography;

function SectionHead({ title, desc, badge }: { title: string; desc: string; badge?: number }) {
  return (
    <div style={{ margin: '20px 0 10px' }}>
      <Space align="center" size={8}>
        <Text strong style={{ fontSize: 15 }}>{title}</Text>
        {badge ? <Badge count={badge} /> : null}
      </Space>
      <Paragraph type="secondary" style={{ margin: '2px 0 0', fontSize: 13 }}>{desc}</Paragraph>
    </div>
  );
}

function Fold({
  title, desc, open, onToggle, children,
}: {
  title: string;
  desc: string;
  open: boolean;
  onToggle: () => void;
  children: React.ReactNode;
}) {
  return (
    <Card size="small" style={{ marginTop: 16 }}>
      <Button
        type="text"
        onClick={onToggle}
        aria-expanded={open}
        style={{ padding: 0, height: 'auto', textAlign: 'left' }}
      >
        <Space align="center" size={8}>
          <Text strong style={{ fontSize: 14 }}>{title}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{open ? '收起' : '展开'}</Text>
        </Space>
      </Button>
      <Paragraph type="secondary" style={{ margin: '2px 0 0', fontSize: 13 }}>{desc}</Paragraph>
      {open ? <div style={{ marginTop: 14 }}>{children}</div> : null}
    </Card>
  );
}

export default function ArisSettingsSection({ initialSubTab }: { initialSubTab?: string }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawAris = searchParams.get('aris') ?? initialSubTab;
  const [obsidianOpen, setObsidianOpen] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [candidates, setCandidates] = useState<LearningCandidate[]>([]);
  const [candidatesError, setCandidatesError] = useState('');
  const [busyCandidate, setBusyCandidate] = useState('');
  const refs = useRef<Record<string, HTMLDivElement | null>>({});

  const pendingCount = 0; // 自适应：无待确认角标

  const loadCandidates = useCallback(async () => {
    try {
      const cand = await personaCenterApi.candidates();
      setCandidates(cand.candidates || []);
      setCandidatesError('');
    } catch (e) {
      setCandidatesError(e instanceof Error ? e.message : '最近学会的加载失败');
    }
  }, []);

  useEffect(() => { void loadCandidates(); }, [loadCandidates]);

  const decideCandidate = async (c: LearningCandidate, accept: boolean) => {
    setBusyCandidate(c.id);
    try {
      const res: any = accept
        ? await personaCenterApi.acceptCandidate(c.id)
        : await personaCenterApi.rejectCandidate(c.id);
      // 后端 ok:false（找不到/状态已变）不能报「已记住/已撤销」
      if (res?.ok === false) {
        await loadCandidates();
        message.error('这条状态已经变了，没有生效，请看最新列表');
        return;
      }
      await loadCandidates();
      message.success(accept ? '已记住' : '已撤销，不会再学这条');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusyCandidate('');
    }
  };

  const scrollTo = useCallback((id: string, retry = false) => {
    // 等折叠内容挂载后再滚；深链首进时各节数据陆续加载、高度变化，
    // 短时内反复对准（用户一滚就停），免得落点被上方长列表顶走
    const go = () => refs.current[id]?.scrollIntoView({ behavior: retry ? 'auto' : 'smooth', block: 'start' });
    window.setTimeout(go, 60);
    if (!retry) return;
    let stopped = false;
    const stop = () => { stopped = true; };
    window.addEventListener('wheel', stop, { once: true, passive: true });
    window.addEventListener('touchmove', stop, { once: true, passive: true });
    const started = Date.now();
    const timer = window.setInterval(() => {
      const el = refs.current[id];
      if (stopped || !el || Date.now() - started > 15000) {
        window.clearInterval(timer);
        return;
      }
      const top = el.getBoundingClientRect().top;
      if (top < 0 || top > 240) go();
    }, 500);
  }, []);

  /* 旧深链落点：展开对应折并定位到节 */
  useEffect(() => {
    const section = resolveArisSection(rawAris);
    if (!section || section === 'persona') return;
    if (section === 'obsidian') setObsidianOpen(true);
    if (section === 'advanced-ledger' || section === 'advanced-growth') setAdvancedOpen(true);
    scrollTo(section, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rawAris]);

  const goAnchor = (key: ArisAnchor) => {
    const next = new URLSearchParams(searchParams);
    next.set('tab', 'aris');
    next.set('aris', key);
    setSearchParams(next);
    scrollTo(key);
  };

  const refFor = (id: string) => (el: HTMLDivElement | null) => { refs.current[id] = el; };

  return (
    <div>
      <Paragraph type="secondary" style={{ marginTop: 0 }}>
        Aris 的性格、它记住的事、最近学会的偏好，都在这一页。
      </Paragraph>
      <ArisGuideCard />
      <Space wrap size={8}>
        {ARIS_ANCHORS.map((a) => (
          <Badge key={a.key} count={a.key === 'pending' ? pendingCount : 0} size="small">
            <Button size="small" onClick={() => goAnchor(a.key)}>{a.label}</Button>
          </Badge>
        ))}
      </Space>

      <div ref={refFor('persona')} style={{ scrollMarginTop: 16 }}>
        <SectionHead title="性格" desc="拖动调整 Aris 说话的风格；场景按当前页面自动判定，学习自动微调，学错可回滚。" />
        <PersonaHexagonSection />
      </div>

      <div ref={refFor('pending')} style={{ scrollMarginTop: 16 }}>
        <SectionHead title="最近学会的" desc="证据够了自动生效，不用你确认；学错了点撤销即可退回。" />
        <PendingLearningSection
          candidates={candidates}
          busyId={busyCandidate}
          error={candidatesError}
          onDecide={(c, accept) => void decideCandidate(c, accept)}
        />
      </div>

      <div ref={refFor('memory')} style={{ scrollMarginTop: 16 }}>
        <SectionHead title="记忆" desc="关于你，和 Aris 记住的事；停用的条目不再被使用。" />
        <AuthorProfileSection />
        <MemoryCenterSection />
      </div>

      <div ref={refFor('obsidian')} style={{ scrollMarginTop: 16 }}>
        <Fold
          title="连接 Obsidian"
          desc="把本地笔记接进来当资料库，只检索、不自动变成记忆。"
          open={obsidianOpen}
          onToggle={() => setObsidianOpen((v) => !v)}
        >
          <ConnectorsSection />
        </Fold>
      </div>

      <div style={{ scrollMarginTop: 16 }}>
        <Fold
          title="高级"
          desc="故事账与成长自检，日常写作不用管这里。"
          open={advancedOpen}
          onToggle={() => setAdvancedOpen((v) => !v)}
        >
          <div ref={refFor('advanced-ledger')} style={{ scrollMarginTop: 16 }}>
            <SectionHead title="故事账" desc="按作品看人物、伏笔与资源的状态，高风险变更确认后才入账。" />
            <StoryLedgerSection />
          </div>
          <div ref={refFor('advanced-growth')} style={{ scrollMarginTop: 16 }}>
            <SectionHead title="成长与自检" desc="自动整理合并重复、清理过期；拿不准的先问你，确认前不当事实。" />
            <GrowthSection />
          </div>
        </Fold>
      </div>
    </div>
  );
}
