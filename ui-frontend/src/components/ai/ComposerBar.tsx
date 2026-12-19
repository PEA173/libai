/**
 * ComposerBar —— 三处 AI 面板（全局 / 孵化 / 创作）**共用的输入卡**（T-363）。
 *
 * 用户原话：「孵化ai、创作ai，总是和全局ai不一样，每次让你修改全局ai时能不能顺带看一下孵化」。
 * 以前三个面板各写一套输入区：全局面板是「多行输入 + 附件 + 模型/强度 + 圆形发送」，
 * 孵化是一行 TextArea + 一颗没有 acaria 名的图标按钮，创作是 antd Button 竖排。
 * 这个文件把「输入卡长什么样、按 Enter 干什么」收成一份，面板只提供业务回调。
 *
 * 键盘语义（与 DSH 本体一致，三处由同一段代码保证）：
 *   - Enter           空闲 = 直接发；生成中 = **入队**（不丢字、不打断）
 *   - Ctrl/Cmd + Enter 空闲 = 直接发；生成中 = **也入队**（T-441 改口径）
 *     ── 本体的「插话」是 steer（塞进仍在跑的那一轮，submission-policy.ts:30-39），
 *     我们内核没有 steer 通道，所以只敢做「入队、不打断」；绝不假装打断
 *     （旧实现是 stop()+send()，按一下就把已经写出来的回答弄丢）。
 *   - Shift + Enter   换行（任何状态）
 *   - onInterrupt 缺省的面板，Ctrl+Enter 同样退化为入队。
 *   - IME 合成中（中文输入法选词）按 Enter 只是选词：一律不提交（T-375 起守卫在本文件，
 *     三处都受益；原来是全局面板自己写了一段、另外两处没有）。
 *
 * 「生成中 Enter 干什么」是**面板配置**（busyEnterAction），默认值只有一份
 * DEFAULT_BUSY_ENTER_ACTION = 'enqueue'。要「直接再发」必须显式传值并在调用点写明理由，
 * 否则不许有第二套语义 —— T-375 的 parity 测试逐个面板断言这个属性。
 *
 * 布局（T-402 按本体镜像，见 docs/audit/t402-composer-parity.md）：
 *   底行从左到右 = 附件 → 联网 →（弹性空隙）→ 模型 · 强度 → 发送，
 *   模型贴着发送放在**右侧**，与本体 InputBar.tsx:471-518 一致。
 *
 * 语音按钮**不在底行**（用户 2026-12-11 截图口径）：它贴在输入框内部右下角，
 * 识别文本边说边写进同一个输入框 —— 底行只放「发消息时会用到」的工具，
 * 麦克风属于输入行为本身，所以回到框里。
 *
 * 视觉纪律：颜色 / 间距 / 字号全走 var(--ds-*)；尺寸只读 AI_COMPOSER_METRICS 那一组
 * （附件 28 / 发送 32 / 图标 14·16 / 圆角胶囊），本文件不写第二份像素值。
 * 附件、联网、模型、发送是 AiPanelAnatomy 里的同一组零件，所以三处长得一模一样。
 */
import React from 'react';
import { Input, message } from 'antd';
import {
  AI_COMPOSER_METRICS,
  AiPanelAttachButton,
  AiPanelComposerRow,
  AiPanelModelBar,
  AiPanelSendButton,
} from './AiPanelAnatomy';
import {
  AI_PANEL_ATTACH,
  AI_PANEL_ATTACH_HINT,
  AI_PANEL_SEND,
  AI_PANEL_SEND_HINT,
  AI_PANEL_STOP,
  AI_PANEL_STOP_HINT,
  COMPOSER_HINT_INTERRUPT,
  COMPOSER_HINT_LONG_TEXT,
  COMPOSER_HINT_QUEUE_ONLY,
  COMPOSER_HINT_QUEUED,
} from '@/design-system/copy/plainCopy';
import { VoiceInputButton } from './VoiceInputButton';

/** 输入卡容器（三处同一个 testid，测试用它找整块） */
export const AI_COMPOSER_TESTID = 'ai-composer';
/** 输入框外壳（包住 textarea + 内嵌的语音按钮），语音按钮据此贴右下角 */
export const AI_COMPOSER_INPUT_SHELL_TESTID = 'ai-composer-input-shell';
/** 输入框本体 */
export const AI_COMPOSER_INPUT_TESTID = 'ai-composer-input';
/** 底部提示行 */
export const AI_COMPOSER_HINT_TESTID = 'ai-composer-hint';

/**
 * 超长输入的提示线：超过它**只在发送时**给一句中性提示，
 * 不拦、不截断、也不改写成附件（T-383：以前 500 字以上粘贴被转成附件，长提示词根本发不出去）。
 * 数字只是「值得提醒一句」的量级，不是限制 —— 任何长度都发得出去。
 */
export const LONG_INPUT_HINT_THRESHOLD = 50000;

/**
 * 输入框最多长几行（三处同一档）：本体正文区在 CSS 里封顶 14 行，
 * 我们的面板是贴在正文右侧的窄栏，14 行会把会话区挤没 —— 取 6 行，三处不许各写一份。
 */
export const AI_COMPOSER_MAX_ROWS = 6;

/** 一次按键在输入卡里的语义（纯函数：真跑单测，不靠挂载整个面板） */
export type ComposerKeyAction = 'ignore' | 'send' | 'enqueue' | 'interrupt';

/** 生成中按 Enter 干什么 —— 三处的默认值都在这里，不许各写一份 */
export type BusyEnterAction = 'enqueue' | 'send';

/** 默认：入队（不丢字、不打断当前这轮）。与 DSH 本体一致，也是用户明确要求过的排队 */
export const DEFAULT_BUSY_ENTER_ACTION: BusyEnterAction = 'enqueue';

/** 面板没显式配置时取默认值：这就是「键位单一真源」的那个真源 */
export function resolveBusyEnterAction(configured?: BusyEnterAction): BusyEnterAction {
  return configured ?? DEFAULT_BUSY_ENTER_ACTION;
}

/** 一次 Enter 能拿到「输入法是否在合成」的三种来源（React / nativeEvent / 老内核的 229） */
export interface ComposerKeyEventLike {
  key: string;
  shiftKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
  isComposing?: boolean;
  keyCode?: number;
  nativeEvent?: { isComposing?: boolean; keyCode?: number };
}

/** 输入法合成中（选词回车）：任何面板都不许把它当提交 */
export function isImeComposing(e: ComposerKeyEventLike): boolean {
  return (
    Boolean(e.isComposing) ||
    Boolean(e.nativeEvent?.isComposing) ||
    (e.keyCode ?? e.nativeEvent?.keyCode) === 229
  );
}

export function resolveComposerKey(
  e: ComposerKeyEventLike,
  busy: boolean,
  opts?: { busyEnterAction?: BusyEnterAction },
): ComposerKeyAction {
  // IME 守卫：中文输入法选词期间按 Enter 只是「选词」，一律不提交（三处同一段）
  if (isImeComposing(e)) return 'ignore';
  if (e.key !== 'Enter' && e.key !== 'NumpadEnter') return 'ignore';
  // Shift+Enter = 换行：不拦截，交给 textarea
  if (e.shiftKey) return 'ignore';
  if (e.ctrlKey || e.metaKey) return busy ? 'interrupt' : 'send';
  return busy ? resolveBusyEnterAction(opts?.busyEnterAction) : 'send';
}

/**
 * 把一段识别文本接到已有草稿后面。
 *
 * 前缀已经以空白或标点结尾时直接接上（「。今天继续」不再多一个空格）；
 * 否则补一个空格 —— 否则两段话会粘成一串（`旧稿` + `今天写第二章` 变成
 * `旧稿今天写第二章`，读起来像同一个词）。空草稿则原样返回。
 */
export function joinDictation(base: string, spoken: string): string {
  if (!base) return spoken;
  if (!spoken) return base;
  if (/\s$/.test(base)) return base + spoken;
  if (/[，。！？；：、,.!?;:）)】」』"'”’]$/.test(base)) return base + spoken;
  return `${base} ${spoken}`;
}

export interface ComposerBarProps {
  /** 输入内容（受控） */
  value: string;
  onChange: (value: string) => void;
  /** 空闲时 Enter / 点发送：直接发 */
  onSend: (text: string) => void;
  /** 生成中 Enter / 点发送：入队（面板负责清空草稿） */
  onEnqueue: (text: string) => void;
  /**
   * Ctrl/Cmd+Enter：插话。
   * T-442 口径：内核没有 steer 通道，所以面板接过来的是「**只入队、不停止**」
   * （见 GlobalAIAssistant.queue.tsx 的 runInterruptSend）；缺省时同样退化为入队。
   */
  onInterrupt?: (text: string) => void;
  /** 停止当前这一轮（有停止通道才传；传了发送按钮在生成中显示「停止生成」） */
  onStop?: () => void;
  /** 正在生成 */
  busy?: boolean;
  /** 整个输入卡禁用（例如只读态） */
  disabled?: boolean;
  placeholder: string;
  isDark: boolean;
  /**
   * 生成中按 Enter 干什么：'enqueue'（默认，入队）| 'send'（直接再发）。
   * 默认值来自 DEFAULT_BUSY_ENTER_ACTION；传 'send' 必须在调用点写明理由。
   */
  busyEnterAction?: BusyEnterAction;
  /** 模型 + 思考强度（与全局面板同一个控件） */
  modelId?: string | null;
  onModelChange?: (modelId: string) => void;
  /** 附件：**不传就不渲染**（没有附件通道的面板不许放空按钮） */
  onAttach?: () => void;
  attachDisabled?: boolean;
  /**
   * 附件右侧的共享件（T-364：「联网」开关）。
   * 固定顺序 📎 → 联网 → 模型 · 强度 → 发送，所以它有自己的槽位，不塞进 extras。
   */
  afterAttach?: React.ReactNode;
  /** 业务差异节点（合并进同一行左侧，例如 @锚定 / 联网开关），不是第二套输入卡 */
  extras?: React.ReactNode;
  /** 显示字数（全局面板有，另外两处不需要） */
  showCount?: boolean;
  /**
   * 语音输入（本地流式识别）。传了按钮就**常驻**：后端能力缺失时灰显+点按明示
   * 缺什么并一键补齐，绝不静默消失（2026-12-19 口径）。不传才不渲染。
   *
   * 位置口径（用户 2026-12-11 截图）：按钮**嵌在输入框内部右下角**，不进底行工具条；
   * 识别出的文字边说边写进同一个输入框（部分结果 + 最终结果都走同一个 onChange，
   * 不绕过受控、不另存一份文本）。起录时记下当时的草稿当前缀，最终文本替换掉部分结果。
   */
  enableVoice?: boolean;
  /** 覆盖默认提示行；不传按当前状态自动给 */
  hint?: string;
  /** 提示行右侧附属内容（如上下文用量），与提示语合并为同一紧凑底行，避免底部多占一行空白 */
  footerRight?: React.ReactNode;
  /**
   * 紧凑档（Aris 面板优化 P0-5）：删页脚提示行——快捷键提示进输入框 title，
   * footerRight（上下文用量）改挂工具行模型胶囊旁作角标。输入区收敛到 ≤3 层。
   */
  compact?: boolean;
  /** 分享/引用胶囊：内嵌输入框顶部（与输入框同一外框），不再独占一行 */
  capsuleSlot?: React.ReactNode;
  minRows?: number;
  maxRows?: number;
  /**
   * 面板私有按键（顶层的 / # @ 菜单导航、Esc 等）：返回 true 表示这块按键已由面板消费，
   * 输入卡不再按 Enter 语义处理。IME 合成中不会被调用（守卫优先）。
   */
  onKeyDownIntercept?: (e: React.KeyboardEvent<HTMLTextAreaElement>) => boolean;
  /**
   * 输入框右键菜单（全局面板自带的编辑菜单）。
   * 粘贴**没有**可插手的口子：三处一律走浏览器原生粘贴，落成文本 —— 不转附件、不拦（T-383）。
   */
  onInputContextMenu?: React.MouseEventHandler<HTMLTextAreaElement>;
  /** 取到真实 textarea DOM 节点（全局面板：斜杠菜单按它的位置定位）。必须是稳定引用 */
  onInputElement?: (el: HTMLTextAreaElement | null) => void;
  testId?: string;
  inputTestId?: string;
  sendTestId?: string;
  attachTestId?: string;
}

export const ComposerBar: React.FC<ComposerBarProps> = ({
  value,
  onChange,
  onSend,
  onEnqueue,
  onInterrupt,
  onStop,
  busy = false,
  disabled = false,
  placeholder,
  isDark,
  busyEnterAction,
  onKeyDownIntercept,
  onInputContextMenu,
  onInputElement,
  modelId,
  onModelChange,
  onAttach,
  attachDisabled,
  afterAttach,
  extras,
  showCount = false,
  enableVoice = false,
  hint,
  footerRight,
  compact = false,
  capsuleSlot,
  minRows = 1,
  maxRows = AI_COMPOSER_MAX_ROWS,
  testId = AI_COMPOSER_TESTID,
  inputTestId = AI_COMPOSER_INPUT_TESTID,
  sendTestId,
  attachTestId,
}) => {
  const canInterrupt = typeof onInterrupt === 'function';
  const canStop = typeof onStop === 'function';
  const trimmed = value.trim();
  /** 生效的「生成中 Enter」语义（三处默认同值，配置错误也只可能来自显式传参） */
  const busyEnterMode = resolveBusyEnterAction(busyEnterAction);

  /**
   * antd 的 TextArea 给的是 TextAreaRef，不是 DOM 节点。用稳定 callback 把里面的
   * textarea 交出去（全局面板要按它的位置摆 / # @ 菜单）。比较后赋值，避免每帧都回调。
   */
  const textAreaEl = React.useRef<HTMLTextAreaElement | null>(null);
  const attachTextArea = React.useCallback(
    (inst: any) => {
      const el: HTMLTextAreaElement | null = inst?.resizableTextArea?.textArea ?? null;
      if (el === textAreaEl.current) return;
      textAreaEl.current = el;
      onInputElement?.(el);
    },
    [onInputElement],
  );

  /** 长内容：只在真要发的时候提醒一句，绝不拦着不让发 */
  const notifyIfLong = (text: string) => {
    if (text.length > LONG_INPUT_HINT_THRESHOLD) message.info(COMPOSER_HINT_LONG_TEXT);
  };

  /**
   * 语音输入：识别文本直接写回输入框（边说边出）。
   *
   *  - `voiceBaseRef` = 起录那一刻的草稿，识别结果接在它后面；
   *  - 外部把草稿清掉/改写（发送后清空）时，旧前缀不能把文字「变回来」，
   *    所以一旦发现当前值不再以前缀开头，就以前缀之后的当前值为准；
   *  - 每次都走同一份受控 onChange，不维护第二份文本。
   */
  const voiceBaseRef = React.useRef('');
  const valueRef = React.useRef(value);
  valueRef.current = value;

  const applyDictation = React.useCallback(
    (spokenRaw: string) => {
      const spoken = spokenRaw.trim();
      const current = valueRef.current;
      let base = voiceBaseRef.current;
      if (base && !current.startsWith(base)) {
        voiceBaseRef.current = current;
        base = current;
      }
      const next = joinDictation(base, spoken);
      if (next !== current) onChange(next);
    },
    [onChange],
  );

  const takeVoiceBase = React.useCallback(() => {
    voiceBaseRef.current = valueRef.current;
  }, []);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // 面板私有按键优先（菜单导航）；IME 合成中一律不拦，交回输入法
    if (!isImeComposing(e) && onKeyDownIntercept?.(e)) return;
    const action = resolveComposerKey(e, busy, { busyEnterAction });
    if (action === 'ignore') return;
    e.preventDefault();
    if (!trimmed) return;
    notifyIfLong(trimmed);
    if (action === 'interrupt') {
      // 没有插话通道时宁可排队，也不假装打断过
      (onInterrupt ?? onEnqueue)(trimmed);
      return;
    }
    if (action === 'enqueue') {
      onEnqueue(trimmed);
      return;
    }
    onSend(trimmed);
  };

  const handleSendClick = () => {
    if (busy && canStop) {
      onStop!();
      return;
    }
    if (!trimmed) return;
    notifyIfLong(trimmed);
    if (busy) {
      onEnqueue(trimmed);
      return;
    }
    onSend(trimmed);
  };

  const defaultHint = busy
    ? canInterrupt
      ? COMPOSER_HINT_QUEUED
      : COMPOSER_HINT_QUEUE_ONLY
    : canInterrupt
      ? COMPOSER_HINT_INTERRUPT
      : COMPOSER_HINT_QUEUE_ONLY;

  return (
    <div
      data-testid={testId}
      data-ai-capability="composer"
      data-busy={busy ? '1' : '0'}
      data-enter-mode={busy ? busyEnterMode : 'send'}
      data-interrupt={canInterrupt ? 'ctrl-enter' : 'none'}
      data-stop={canStop ? '1' : '0'}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: AI_COMPOSER_METRICS.itemGap,
        flexShrink: 0,
        minWidth: 0,
      }}
    >
      {/* 输入框外壳：语音按钮贴在**框内右下角**（用户 2026-12-11 口径：
          不要挪进底行工具条，识别出的字直接写进这个框）。 */}
      <div
        data-testid={AI_COMPOSER_INPUT_SHELL_TESTID}
        data-composer-input-shell="1"
        className={capsuleSlot != null ? 'ds-composer-shell--capsule' : undefined}
        style={
          capsuleSlot != null
            ? {
                position: 'relative',
                display: 'block',
                minWidth: 0,
                border: '1px solid var(--ds-border)',
                borderRadius: 10,
                background: 'var(--ds-surface)',
                boxShadow: 'var(--ds-shadow-xs)',
                // 有语音按钮时底部留够按钮内缩：按钮按外壳定位，底 padding 太小
                // 会让它贴着外框底边（与内层 textarea 边框叠在一起更显压边）
                padding: enableVoice ? '6px 8px 6px' : '6px 8px 2px',
              }
            : { position: 'relative', display: 'block', minWidth: 0 }
        }
      >
        {capsuleSlot != null && (
          <div
            data-testid="ai-composer-capsules"
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              gap: 6,
              padding: '0 2px 4px',
              minWidth: 0,
            }}
          >
            {capsuleSlot}
          </div>
        )}
        <Input.TextArea
          ref={attachTextArea}
          data-testid={inputTestId}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={handleKeyDown}
          onContextMenu={onInputContextMenu}
          placeholder={placeholder}
          title={compact ? hint ?? defaultHint : undefined}
          disabled={disabled}
          autoSize={{ minRows, maxRows }}
          data-composer-input="1"
          className={
            capsuleSlot != null
              ? 'ds-composer-textarea ds-composer-textarea--capsule'
              : 'ds-composer-textarea'
          }
          style={{
            fontSize: AI_COMPOSER_METRICS.inputFont,
            background: capsuleSlot != null ? 'transparent' : 'var(--ds-surface)',
            borderColor: capsuleSlot != null ? 'transparent' : 'var(--ds-border)',
            color: 'var(--ds-text-primary)',
            borderRadius: 10,
            // 胶囊模式：外壳是唯一的框，内层 textarea 不许再自带边框（CSS 里
            // --capsule 修饰类压掉 components.css 的 !important 边框，否则双框，
            // 语音按钮正好跨在内框右下角上——用户 2026-12-19 截图）。
            // 有语音时上下 padding 凑够单行框高，按钮上下都不贴边。
            padding:
              capsuleSlot != null
                ? enableVoice
                  ? '4px 4px 2px'
                  : '2px 4px 6px'
                : enableVoice
                  ? '10px 12px'
                  : '8px 12px',
            // 有语音按钮时右侧留出它的位置：最后一行文字不许被按钮压住
            paddingRight:
              (capsuleSlot != null ? 4 : 12) +
              (enableVoice ? AI_COMPOSER_METRICS.controlSize + 8 : 0),
            lineHeight: 1.6,
            boxShadow: capsuleSlot != null ? 'none' : 'var(--ds-shadow-xs)',
          }}
        />
        {enableVoice && (
          <div
            data-composer-voice-slot="1"
            style={{
              position: 'absolute',
              right: AI_COMPOSER_METRICS.voiceInset,
              bottom: AI_COMPOSER_METRICS.voiceInset,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            <VoiceInputButton
              disabled={disabled}
              onRecordingStart={takeVoiceBase}
              onPartial={applyDictation}
              onText={applyDictation}
              onError={(msg) => message.warning(msg)}
            />
          </div>
        )}
      </div>
      <AiPanelComposerRow
        left={
          <>
            {onAttach && (
              <AiPanelAttachButton
                testId={attachTestId}
                label={AI_PANEL_ATTACH}
                hint={AI_PANEL_ATTACH_HINT}
                disabled={attachDisabled ?? disabled}
                onClick={onAttach}
              />
            )}
            {afterAttach}
            {showCount && value.length > 0 ? (
              <span
                data-testid="ai-composer-count"
                style={{
                  fontSize: AI_COMPOSER_METRICS.hintFont,
                  color: 'var(--ds-text-tertiary)',
                  flexShrink: 0,
                }}
              >
                {value.length} 字
              </span>
            ) : null}
            {extras}
          </>
        }
        right={
          <>
            {/* 紧凑档：上下文用量作模型胶囊角标挂工具行，不再独占页脚行 */}
            {compact && footerRight != null && (
              <span
                data-testid="ai-composer-context-badge"
                style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0, minWidth: 0 }}
              >
                {footerRight}
              </span>
            )}
            {/* T-402：模型 + 强度在**右侧、紧贴发送**（本体 InputBar.tsx:476）。
                T-343 曾把它放左下，理由是窄面板贴附件更省地方 —— 用户拍板按本体对齐。 */}
            {onModelChange ? (
              <AiPanelModelBar
                isDark={isDark}
                modelId={modelId}
                onChange={onModelChange}
                showStatus={false}
                composer
              />
            ) : null}
            <AiPanelSendButton
              testId={sendTestId}
              streaming={busy && canStop}
              disabled={busy && canStop ? false : !trimmed || disabled}
              onClick={handleSendClick}
              sendLabel={AI_PANEL_SEND}
              stopLabel={AI_PANEL_STOP}
              sendHint={AI_PANEL_SEND_HINT}
              stopHint={AI_PANEL_STOP_HINT}
            />
          </>
        }
      />
      {!compact && (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          minWidth: 0,
          lineHeight: 1.3,
        }}
      >
        <div
          data-testid={AI_COMPOSER_HINT_TESTID}
          style={{
            fontSize: AI_COMPOSER_METRICS.hintFont,
            color: 'var(--ds-text-tertiary)',
            minWidth: 0,
            flex: '1 1 auto',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {hint ?? defaultHint}
        </div>
        {footerRight != null && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0, minWidth: 0 }}>
            {footerRight}
          </div>
        )}
      </div>
      )}
    </div>
  );
};

export default ComposerBar;
