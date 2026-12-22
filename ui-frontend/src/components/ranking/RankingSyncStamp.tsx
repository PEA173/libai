import { useState } from 'react';
import { Alert, Button, Space, Tag, Tooltip, Typography } from 'antd';
import { useRankingStore } from '../../stores/useRankingStore';
import {
  AGE_NEVER_RECORDED,
  AGE_UNREADABLE,
  DATA_TIME_UNKNOWN,
  DATA_TIME_UNREADABLE,
  SYNC_STATUS_PENDING,
  SYNC_STATUS_UNREADABLE,
} from '../../design-system/copy/plainCopy';
import { useRankingSyncStatus, type SyncStatusPhase } from './useRankingSyncStatus';

const { Text } = Typography;

/** 把 ISO 时间渲染成"3 分钟前 / 2 小时前 / 3 天前"；解析不了返回空串（不编时间）。 */
export function formatAge(iso?: string | null, now: number = Date.now()): string {
  if (!iso) return '';
  const ts = new Date(iso).getTime();
  if (!Number.isFinite(ts)) return '';
  const diff = Math.max(now - ts, 0);
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

/**
 * T-225：一个时间戳有**三种**状态，不能都塌成一句「暂无记录」。
 *  - none：真的没有这条记录；
 *  - unreadable：有记录，但时间解析不出来（这是读不懂，不是"没记录"）；
 *  - age：读得懂，给出真实时距。
 * 老实现 formatAge 对后两种都返回空串，界面于是把"解析失败"说成"暂无记录"。
 */
export type AgeReadout =
  | { kind: 'none' }
  | { kind: 'unreadable' }
  | { kind: 'age'; text: string };

export function describeAge(iso?: string | null, now: number = Date.now()): AgeReadout {
  const raw = String(iso ?? '').trim();
  if (!raw) return { kind: 'none' };
  const ts = new Date(raw).getTime();
  if (!Number.isFinite(ts)) return { kind: 'unreadable' };
  return { kind: 'age', text: formatAge(raw, now) };
}

/** 三态 → 一句人话（"没有记录" / "时间读不出来" / 真实时距） */
export function syncAgeText(readout: AgeReadout): string {
  if (readout.kind === 'age') return readout.text;
  return readout.kind === 'unreadable' ? AGE_UNREADABLE : AGE_NEVER_RECORDED;
}

/** 数据时间三态 → 一句人话（过期档/陈旧档都不许说"较早之前"这种具体时距） */
export function dataAgeText(readout: AgeReadout): string {
  if (readout.kind === 'age') return readout.text;
  return readout.kind === 'unreadable' ? DATA_TIME_UNREADABLE : DATA_TIME_UNKNOWN;
}

/**
 * T-242：同步状态有**第四种**情况——首屏请求还没回来，或这次没拉到。
 * 「还没拉到」不是「没有记录」：前者只许给不确定态（省略号），后者才敢说"没记录"。
 * 返回 null 表示这一行整个不渲染（读不到 + 没有任何可用信息时，
 * 别把"暂无记录"和"暂时读不到"同时挂在界面上自相矛盾）。
 */
export function syncAgeDisplay(phase: SyncStatusPhase, readout: AgeReadout): string | null {
  if (readout.kind === 'age') return readout.text;
  if (readout.kind === 'unreadable') return syncAgeText(readout);
  if (phase === 'ready') return AGE_NEVER_RECORDED;
  return phase === 'pending' ? SYNC_STATUS_PENDING : null;
}

/**
 * 榜单数据新鲜度 / 同步状态条（T-203）。
 *
 * 三档口径与 store 一致：
 *  - 新鲜：不打任何标记（只有一行淡淡的同步状态，回答"上次同步是什么时候"）
 *  - 陈旧（30 分钟–24 小时）：打"数据来自 X 前"，并自动后台刷新
 *  - 过期（>24 小时或后端 stale=true）：不许当正常数据渲染，明确说"数据已过期（无法更新）"+ 重试
 * 刷新失败另算一档可见性：失败保留旧数据，但必须挂"更新失败"；连续 3 次换成中性提示。
 */
export default function RankingSyncStamp({
  onRetryTrend,
}: {
  /**
   * 本条只嵌在风向标卡内：过期横幅的「重试」在用户眼里就是重试风向标。
   * 只刷榜单书籍、风向标纹丝不动会被当成刷错对象（2026-12-22 用户实测）。
   * 所以重试 = 先刷新榜单快照，再由父组件强制重新生成风向标。
   */
  onRetryTrend?: () => Promise<unknown>;
} = {}) {
  const dataTier = useRankingStore((s) => s.dataTier);
  const dataAsOf = useRankingStore((s) => s.dataAsOf);
  const fetchedAt = useRankingStore((s) => s.fetchedAt);
  const lastSyncTime = useRankingStore((s) => s.lastSyncTime);
  const lastFullSyncAt = useRankingStore((s) => s.lastFullSyncAt);
  const lastSyncError = useRankingStore((s) => s.lastSyncError);
  const consecutiveSyncFailures = useRankingStore((s) => s.consecutiveSyncFailures);
  const consecutiveFetchFailures = useRankingStore((s) => s.consecutiveFetchFailures);
  const isBackgroundRefreshing = useRankingStore((s) => s.isBackgroundRefreshing);
  const lastError = useRankingStore((s) => s.lastError);
  const selectedPlatform = useRankingStore((s) => s.selectedPlatform);
  const selectedChannel = useRankingStore((s) => s.selectedChannel);
  const fetchRankingData = useRankingStore((s) => s.fetchRankingData);
  // T-242：同步状态由共享轮询器提供（进页面立即拉一次 + 30 秒一轮 + 切回来补拉）；
  // phase 用来区分「还没拉到 / 读不到 / 真读到了」，别把不确定说成"没有记录"。
  const { phase: syncStatusPhase } = useRankingSyncStatus();

  const [retrying, setRetrying] = useState(false);
  const retry = async () => {
    if (retrying) return;
    setRetrying(true);
    try {
      await fetchRankingData(selectedPlatform, selectedChannel, true);
      // 榜单刷完必须接着重新生成风向标，否则过期横幅里的重试刷的是榜单书籍，
      // 风向标本身还是旧的——正是用户报的「点击重试后刷新的是榜单书籍」。
      await onRetryTrend?.();
    } finally {
      setRetrying(false);
    }
  };

  // 数据时间优先用后端给的 dataAsOf（真·采集时间），没有才退回"取回来的时刻"
  const dataAgeInfo = describeAge(dataAsOf || lastSyncTime || fetchedAt);
  const dataAge = dataAgeInfo.kind === 'age' ? dataAgeInfo.text : '';
  // T-225：有记录但解析失败 ≠ 没有记录，两句必须分开
  const syncAgeInfo = describeAge(lastFullSyncAt);
  // T-242：第四种情况——首屏还没拉回来 / 这次没拉到
  const syncAgeLabel = syncAgeDisplay(syncStatusPhase, syncAgeInfo);
  // 读不到的时候，"连续失败 N 次"是上一轮的旧账，和"暂时读不到"摆一起会自相矛盾
  const showSyncFailureCount = consecutiveSyncFailures > 0 && syncStatusPhase !== 'error';
  /**
   * 「需要登录」不是「更新失败」：红果短剧这类需要创作者账号的榜单，
   * 未连接时拉不到数据是预期状态。此时给中性提示 + 去连接入口，不挂红字失败。
   */
  const authHintRequired = /登录|创作者|Cookie/i.test(String(lastError || ''));

  // 红果是短剧信号（独立快照表），小说榜的同步时间/数据年龄不适用于它：
  // 曾把小说榜「上次同步 10 天前」套到红果页冒充红果数据时间。红果页不渲染本条，
  // 连接入口只留顶栏主按钮，状态看信号面板。
  if (selectedPlatform === 'hongguo') return null;

  return (
    <Space direction="vertical" size={6} style={{ width: '100%', marginTop: 8 }}>
      {dataTier === 'expired' && (
        <Alert
          type="error"
          showIcon
          description={
            <Space size={8} wrap>
              <span>数据已过期（无法更新）</span>
              <Text type="secondary">最后一份数据来自 {dataAgeText(dataAgeInfo)}</Text>
              <Button size="small" loading={retrying} onClick={() => void retry()}>重试</Button>
            </Space>
          }
        />
      )}

      {dataTier === 'stale' && (
        <Space size={8} wrap>
          {dataAgeInfo.kind === 'age'
            ? <Tag color="orange">数据来自 {dataAgeInfo.text}</Tag>
            : <Tag color="orange">{dataAgeText(dataAgeInfo)}</Tag>}
          {isBackgroundRefreshing && <Text type="secondary">正在自动更新…</Text>}
        </Space>
      )}

      {dataTier !== 'expired' && consecutiveFetchFailures > 0 && (
        authHintRequired ? (
          <Space size={8} wrap>
            <Tag color="blue">需要连接账号</Tag>
            <Text type="secondary">
              连接红果短剧创作者账号后会自动同步；当前显示的是{dataAge ? ` ${dataAge} ` : '上次'}取到的数据
            </Text>
            <Text type="secondary">连接入口在页面顶栏</Text>
            <Button size="small" type="link" loading={retrying} onClick={() => void retry()}>重试</Button>
          </Space>
        ) : consecutiveFetchFailures >= 3 ? (
          <Alert
            type="warning"
            showIcon
            description={
              <Space size={8} wrap>
                <span>榜单数据多次更新失败，界面显示的是上次成功取到的数据，请稍后再试。</span>
                <Button size="small" loading={retrying} onClick={() => void retry()}>重试</Button>
              </Space>
            }
          />
        ) : (
          <Space size={8} wrap>
            <Tag color="volcano">更新失败</Tag>
            <Text type="secondary">
              显示的是{dataAge ? ` ${dataAge} ` : '上次'}取到的数据
            </Text>
            <Button size="small" type="link" loading={retrying} onClick={() => void retry()}>重试</Button>
          </Space>
        )
      )}

      {syncStatusPhase === 'error' && (
        <Alert
          type="warning"
          showIcon
          description={SYNC_STATUS_UNREADABLE}
        />
      )}

      <Space size={8} wrap>
        {syncAgeLabel !== null && (
          <Text type="secondary" style={{ fontSize: 12 }}>
            上次同步：{syncAgeLabel}
          </Text>
        )}
        {showSyncFailureCount && (
          <Tooltip title={lastSyncError || '请稍后再试'}>
            <Tag color="volcano" style={{ margin: 0 }}>
              连续失败 {consecutiveSyncFailures} 次
            </Tag>
          </Tooltip>
        )}
      </Space>
    </Space>
  );
}
