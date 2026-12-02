/**
 * ChatTransportSettings —— 对话流传输方式的设置项（T-449）。
 *
 * 三态：自动 / 标准 / 备用通道（= auto / sse / ws，映射在 aiWs.ts 里）。
 * 为什么默认「自动」：本机走标准通道最快也最成熟；只在「出字被卡住」时才需要换通道，
 * 而这件事用户判断不了、也不该判断 —— 所以默认交给自动判定，这三态只是给测试者留的手动开关。
 *
 * 文案纪律：界面不出现 SSE / WebSocket / 端点名 / 任务号（用户明确要求），
 * 只说该不该动它；技术对应关系写在 aiWs.ts 的注释与 docs/T-449-对话流WebSocket.md。
 */
import { useSyncExternalStore } from 'react';
import { Segmented, Space, Typography } from 'antd';
import {
  CHAT_TRANSPORT_TESTID,
  readChatTransportMode,
  subscribeChatTransportMode,
  writeChatTransportMode,
  type ChatTransportMode,
} from '@/api/aiWs';
import {
  CHAT_TRANSPORT_HINT,
  CHAT_TRANSPORT_OPTION_AUTO,
  CHAT_TRANSPORT_OPTION_SSE,
  CHAT_TRANSPORT_OPTION_WS,
  CHAT_TRANSPORT_TITLE,
} from '@/design-system/copy/plainCopy';

const { Text } = Typography;

/** 三态与内部取值的映射（唯一真源：面板与测试都读这里） */
export const CHAT_TRANSPORT_OPTIONS: Array<{ value: ChatTransportMode; label: string }> = [
  { value: 'auto', label: CHAT_TRANSPORT_OPTION_AUTO },
  { value: 'sse', label: CHAT_TRANSPORT_OPTION_SSE },
  { value: 'ws', label: CHAT_TRANSPORT_OPTION_WS },
];

export function ChatTransportSettings() {
  const mode = useSyncExternalStore(
    subscribeChatTransportMode,
    readChatTransportMode,
    readChatTransportMode,
  );

  return (
    <Space size={12} align="center" data-testid={CHAT_TRANSPORT_TESTID}>
      <Text>{CHAT_TRANSPORT_TITLE}</Text>
      <Segmented
        value={mode}
        options={CHAT_TRANSPORT_OPTIONS}
        onChange={(next) => writeChatTransportMode(next as ChatTransportMode)}
        aria-label={CHAT_TRANSPORT_TITLE}
      />
      <Text type="secondary" style={{ fontSize: 12 }}>
        {CHAT_TRANSPORT_HINT}
      </Text>
    </Space>
  );
}

export default ChatTransportSettings;
