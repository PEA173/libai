import React, { useState, useEffect } from 'react';
import {
  Button,
  Tag,
  Space,
  Spin,
  Tabs,
  Timeline,
  Alert,
  message,
} from 'antd';
import {
  BranchesOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
  CopyOutlined,
  ToolOutlined,
  CheckCircleOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { client } from '@/api/client';
import EditorBottomDock from './components/EditorBottomDock';
import { writeClipboardText } from '@/components/ai/messageClipboard';
import { ChapterLedgerSettlePanel } from './AnnotationThreeWaysModal';

/** 状态账一账两页签：check=伤势与物品（查账）/ settle=写完结算（写账） */
export type StateLedgerTab = 'check' | 'settle';

export interface StateDeltaDrawerProps {
  open: boolean;
  onClose: () => void;
  /** 打开时落到的页签（工具菜单两个入口分别直达） */
  initialTab?: StateLedgerTab;
  novelId: string;
  currentChapterNo: number;
  chapterTitle?: string;
  chapterContent: string;
}

export const StateDeltaDrawer: React.FC<StateDeltaDrawerProps> = ({
  open,
  onClose,
  initialTab = 'check',
  novelId,
  currentChapterNo,
  chapterTitle,
  chapterContent,
}) => {
  const [activeTab, setActiveTab] = useState<StateLedgerTab>(initialTab);
  const [loading, setLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [verifying, setVerifying] = useState(false);

  const [patches, setPatches] = useState<any[]>([]);
  const [accumulated, setAccumulated] = useState<any>(null);
  const [verifyReport, setVerifyReport] = useState<any>(null);

  const fetchData = async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const [tRes, aRes]: any[] = await Promise.all([
        client.get(`/creative/state-delta/timeline/${novelId}`),
        client.get(`/creative/state-delta/accumulated/${novelId}?chapter_no=${currentChapterNo - 1}`),
      ]);
      if (tRes?.code === 0 || tRes?.data?.code === 0) {
        setPatches(tRes?.data?.data ?? tRes?.data ?? []);
      }
      if (aRes?.code === 0 || aRes?.data?.code === 0) {
        setAccumulated(aRes?.data?.data ?? aRes?.data ?? null);
      }
    } catch (err) {
      console.error('[StateDeltaDrawer] 获取时间轴失败:', err);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      setActiveTab(initialTab);
      fetchData();
      setVerifyReport(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, novelId, currentChapterNo]);

  // 1. 物理连续性刚性核验
  const handleVerifyConsistency = async () => {
    if (!chapterContent || !chapterContent.trim()) {
      message.info('当前章节正文为空，请先录入或生成正文');
      return;
    }
    setVerifying(true);
    try {
      const res: any = await client.post('/creative/state-delta/verify-physical', {
        novel_id: novelId,
        chapter_no: currentChapterNo,
        content: chapterContent,
      });
      const report = res?.data?.data ?? res?.data;
      if ((res?.code === 0 || res?.data?.code === 0) && report) {
        setVerifyReport(report);
        if (report?.passed) {
          message.success('物理前置法则核验全绿通过！无吃书矛盾！');
        } else {
          message.warning(`拦截到 ${report?.violations_count ?? 0} 处物理法则违规吃书！`);
        }
      }
    } catch (err) {
      console.error('[StateDeltaDrawer] 物理核验失败:', err);
      message.error('物理核验请求失败');
    } finally {
      setVerifying(false);
    }
  };

  // 2. 提取并落盘本章增量
  const handleExtractAndSave = async () => {
    if (!chapterContent || !chapterContent.trim()) {
      message.info('当前章节正文为空');
      return;
    }
    setExtracting(true);
    try {
      const extRes: any = await client.post('/creative/state-delta/extract', {
        novel_id: novelId,
        chapter_no: currentChapterNo,
        content: chapterContent,
        chapter_title: chapterTitle || `第${currentChapterNo}章`,
      });
      const patch = extRes?.data?.data ?? extRes?.data;
      if ((extRes?.code === 0 || extRes?.data?.code === 0) && patch) {
        await client.post('/creative/state-delta/save', patch);
        message.success(`已沉淀第 ${currentChapterNo} 章物理状态增量快照！`);
        fetchData();
      }
    } catch (err) {
      console.error('[StateDeltaDrawer] 提取保存增量失败:', err);
      message.error('提取增量失败');
    } finally {
      setExtracting(false);
    }
  };

  // 3. 复制约束提示词
  const handleCopyPrompt = async () => {
    try {
      const res: any = await client.get(`/creative/state-delta/prompt-injection/${novelId}?next_chapter_no=${currentChapterNo}`);
      const text = res?.data?.injection ?? res?.data?.data?.injection ?? '';
      if (text) {
        if (await writeClipboardText(text)) message.success('已复制物理法则约束提示词，可直接注入 AI 上下文！');
        else message.error('复制失败，请手动选中提示词复制');
      } else {
        message.info('当前暂无物理法则约束');
      }
    } catch (err) {
      console.error('[StateDeltaDrawer] 复制提示词失败:', err);
    }
  };

  return (
    <EditorBottomDock
      dockId="state-delta"
      title={
        <Space>
          <BranchesOutlined style={{ color: 'var(--ds-primary)' }} />
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)' }}>
            状态账
          </span>
          <Tag color="purple">防物理吃书</Tag>
        </Space>
      }
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined />}
          loading={loading}
          onClick={fetchData}
        >
          刷新
        </Button>
      }
      open={open}
      onClose={onClose}
      defaultHeight={380}
      bodyPadding="16px 20px"
    >
      <Tabs
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as StateLedgerTab)}
        items={[
          {
            key: 'check',
            label: '伤势与物品',
            children: (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* 操作快捷工具条 */}
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <Button
            type="primary"
            icon={<SafetyCertificateOutlined />}
            loading={verifying}
            onClick={handleVerifyConsistency}
          >
            刚性物理法则核验（本章）
          </Button>
          <Button
            icon={<ThunderboltOutlined />}
            loading={extracting}
            onClick={handleExtractAndSave}
          >
            抽取并固化本章增量
          </Button>
          <Button icon={<CopyOutlined />} onClick={handleCopyPrompt}>
            复制物理法则约束词
          </Button>
        </div>

        {/* 物理核验报告 Alert */}
        {verifyReport && (
          <div>
            {verifyReport.passed ? (
              <Alert
                message="物理法则核验通过"
                description="本章未违背截至上一章的境界锚点、道具库存或身体重伤负荷，逻辑连续！"
                type="success"
                showIcon
                icon={<CheckCircleOutlined />}
              />
            ) : (
              <Alert
                message={`拦截到 ${verifyReport.violations_count} 处物理法则吃书逻辑违规！`}
                description={
                  <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {verifyReport.violations.map((v: any, idx: number) => (
                      <div key={idx} style={{ fontSize: 12, padding: '6px 8px', borderRadius: 4, backgroundColor: 'var(--ds-bg-container)' }}>
                        <div style={{ fontWeight: 600, color: 'var(--ds-error)' }}>
                          • [{v.type === 'item_resurrection' ? '道具凭空复活' : '重伤瞬间秒愈'}] {v.message}
                        </div>
                        <div style={{ color: 'var(--ds-text-secondary)', marginTop: 2 }}>
                          建议：{v.suggestion}
                        </div>
                      </div>
                    ))}
                  </div>
                }
                type="error"
                showIcon
                icon={<WarningOutlined />}
              />
            )}
          </div>
        )}

        {/* 截至本章前夕的世界物理快照卡片 */}
        <div
          style={{
            padding: '14px 16px',
            borderRadius: 8,
            backgroundColor: 'var(--ds-bg-elevated)',
            border: '1px solid var(--ds-border-subtle)',
          }}
        >
          <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: 'var(--ds-primary)', display: 'flex', alignItems: 'center', gap: 6 }}>
            <ToolOutlined />
            进入第 {currentChapterNo} 章时的物理法则快照 (截至第 {currentChapterNo - 1} 章)
          </div>

          {!accumulated ? (
            <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              暂无历史章节物理增量，从本章开始抽取沉淀即可构建完整物理链。
            </div>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12 }}>
              {/* 境界 */}
              <div style={{ padding: '8px 10px', borderRadius: 6, backgroundColor: 'var(--ds-bg-layout)' }}>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>当前修为境界锚点</div>
                <div style={{ fontSize: 13, fontWeight: 600, marginTop: 2 }}>
                  {Object.keys(accumulated.current_realms || {}).length > 0
                    ? Object.entries(accumulated.current_realms).map(([k, v]: any) => `${k}: ${v}`).join('; ')
                    : '未记录境界突破'}
                </div>
              </div>

              {/* 伤势 */}
              <div style={{ padding: '8px 10px', borderRadius: 6, backgroundColor: 'var(--ds-bg-layout)' }}>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>未愈身体伤势</div>
                <div style={{ fontSize: 12, fontWeight: 500, color: accumulated.active_injuries?.length > 0 ? 'var(--ds-error)' : 'var(--ds-text-tertiary)', marginTop: 2 }}>
                  {accumulated.active_injuries?.length > 0
                    ? accumulated.active_injuries.map((i: any) => `第${i.from_chapter}章: ${i.injury}`).join('; ')
                    : '暂无未愈伤势记录'}
                </div>
              </div>

              {/* 道具消耗 */}
              <div style={{ padding: '8px 10px', borderRadius: 6, backgroundColor: 'var(--ds-bg-layout)', gridColumn: 'span 2' }}>
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>关键道具物理状态账本</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 4 }}>
                  {Object.entries(accumulated.inventory_ledger || {}).map(([name, info]: any) => (
                    <Tag key={name} color={info.status === 'consumed' ? 'default' : 'green'}>
                      {name}: {info.status === 'consumed' ? '❌ 已损毁/耗尽' : '✅ 随身持有'}
                    </Tag>
                  ))}
                  {Object.keys(accumulated.inventory_ledger || {}).length === 0 && (
                    <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>暂无道具变动记录</span>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>

        {/* 章节物理增量时间轴 */}
        <div>
          <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 12, color: 'var(--ds-text-primary)' }}>
            全书章节物理增量 Diff 时间轴（{patches.length} 份补丁）
          </div>

          {loading ? (
            <div style={{ textAlign: 'center', padding: '30px 0' }}>
              <Spin />
            </div>
          ) : patches.length === 0 ? (
            <div style={{ textAlign: 'center', padding: '20px 0', color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
              暂未固化任何章节补丁。点击上方「抽取并固化本章增量」即可开启版本链！
            </div>
          ) : (
            <Timeline
              items={patches.map((p) => ({
                color: p.chapter_no === currentChapterNo ? 'blue' : 'gray',
                children: (
                  <div
                    style={{
                      padding: '8px 12px',
                      borderRadius: 6,
                      backgroundColor: 'var(--ds-bg-elevated)',
                      border: p.chapter_no === currentChapterNo ? '1px solid var(--ds-primary)' : '1px solid var(--ds-border-subtle)',
                      marginBottom: 8,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <span style={{ fontWeight: 600, fontSize: 13, color: 'var(--ds-text-primary)' }}>
                        第 {p.chapter_no} 章 · {p.chapter_title || '未命名'}
                      </span>
                      <Tag color="cyan">{p.created_at}</Tag>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 4 }}>
                      {p.summary}
                    </div>
                  </div>
                ),
              }))}
            />
          )}
        </div>
      </div>
            ),
          },
          {
            key: 'settle',
            label: '写完结算',
            children: (
              <ChapterLedgerSettlePanel
                active={open && activeTab === 'settle'}
                chapterTitle={chapterTitle || ''}
                chapterContent={chapterContent}
                novelId={novelId}
              />
            ),
          },
        ]}
      />
    </EditorBottomDock>
  );
};
