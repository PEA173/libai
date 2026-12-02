import { Icon } from '@/design-system/icons';
import { UNVERIFIED_ANSWER_HINT, UNVERIFIED_ANSWER_HINT_TITLE } from '@/design-system/copy/plainCopy';

/**
 * T-390：这一轮**一条工具都没调到**，正文里却出现了链接或「已打开/已检索」字样。
 *
 * 只做一件事：在该条答复下方补一行中性提示（事实陈述，不下"撒谎"的判语），
 * 正文原样显示 —— 不拦截、不改写、不追加免责声明样式的大块警告。
 * 真调过工具的回答不会渲染它，所以"有这一行"本身就等于"这轮没调工具"。
 */
export function UnverifiedAnswerHint({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <div
      title={UNVERIFIED_ANSWER_HINT_TITLE}
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        marginTop: 4,
        fontSize: 11,
        lineHeight: '18px',
        color: 'var(--ds-text-tertiary)',
      }}
    >
      <Icon name="info" size={11} />
      {UNVERIFIED_ANSWER_HINT}
    </div>
  );
}
