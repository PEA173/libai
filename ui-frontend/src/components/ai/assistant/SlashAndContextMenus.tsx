import React from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';
import { HighlightMatch } from '@/design-system/primitives/HighlightMatch';
import type { RankedMatch } from '@/utils/commandRanking';

export interface SlashAndContextMenusProps {
  slashMenuPos: { top: number; left: number; width: number } | null;
  // 斜杠命令菜单
  showSlashMenu: boolean;
  slashSelectedIdx: number;
  filteredCommands: RankedMatch<any>[];
  filteredCustomCmds: RankedMatch<any>[];
  onOpenManageCommands: () => void;
  onSelectSlashIdx: (idx: number) => void;
  onExecuteSlashCommand: (name: string) => void;
  onSelectCustomCommand: (prompt: string) => void;

  // @ 标签页共享菜单（专家角色已下线）
  showMentionMenu: boolean;
  mentionIdx: number;
  mentionOptions: Array<{
    id: string;
    name: string;
    desc: string;
    icon: string;
    kind?: 'tab';
    tabKey?: string;
    isCurrent?: boolean;
    alreadyShared?: boolean;
  }>;
  onSelectMentionIdx: (idx: number) => void;
  onSelectMentionItem: (item: any) => void;
}

export const SlashAndContextMenus: React.FC<SlashAndContextMenusProps> = ({
  slashMenuPos,
  showSlashMenu,
  slashSelectedIdx,
  filteredCommands,
  filteredCustomCmds,
  onOpenManageCommands,
  onSelectSlashIdx,
  onExecuteSlashCommand,
  onSelectCustomCommand,
  showMentionMenu,
  mentionIdx,
  mentionOptions,
  onSelectMentionIdx,
  onSelectMentionItem,
}) => {
  if (!slashMenuPos) return null;

  return (
    <>
      {/* 斜杠命令菜单 - 使用 Portal 渲染到 body 避免 overflow 裁剪 */}
      {showSlashMenu &&
        createPortal(
          <div
            className="ai-slash-menu-portal"
            style={{
              position: 'fixed',
              bottom: window.innerHeight - slashMenuPos.top + 8,
              left: slashMenuPos.left,
              width: Math.min(slashMenuPos.width, 380),
              zIndex: DS_Z.slashMenu,
            }}
          >
            <div className="ai-slash-menu">
              <div className="ai-slash-menu-title">
                <span>
                  控制指令{' '}
                  <span style={{ fontWeight: 400, opacity: 0.5 }}>
                    ↑↓ 选择 · Enter 执行 · Esc 关闭
                  </span>
                </span>
              </div>
              {filteredCommands.map(({ item: cmd, ranges, field }, idx) => (
                <div
                  key={cmd.name}
                  className={`ai-slash-menu-item ${idx === slashSelectedIdx ? 'ai-slash-menu-item-active' : ''}`}
                  onMouseEnter={() => onSelectSlashIdx(idx)}
                  onClick={() => onExecuteSlashCommand(cmd.name)}
                >
                  <span className="ai-slash-menu-icon">{cmd.icon}</span>
                  <div className="ai-slash-menu-text">
                    <span className="ai-slash-menu-name">
                      /<HighlightMatch text={cmd.name} ranges={field === 'name' ? ranges : undefined} />
                    </span>
                    <span className="ai-slash-menu-desc">
                      <HighlightMatch text={cmd.description} ranges={field === 'alias' ? ranges : undefined} />
                    </span>
                  </div>
                </div>
              ))}
              {filteredCustomCmds.length > 0 && (
                <>
                  {filteredCommands.length > 0 && <div className="ai-slash-menu-divider" />}
                  <div className="ai-slash-menu-title" style={{ paddingTop: 4, paddingBottom: 2, fontSize: 11, opacity: 0.7 }}>
                    <span>我的模板</span>
                  </div>
                </>
              )}
              {filteredCustomCmds.map(({ item: cmd, ranges, field }, idx) => {
                const globalIdx = filteredCommands.length + idx;
                return (
                  <div
                    key={`custom-${cmd.key}`}
                    className={`ai-slash-menu-item ${globalIdx === slashSelectedIdx ? 'ai-slash-menu-item-active' : ''}`}
                    onMouseEnter={() => onSelectSlashIdx(globalIdx)}
                    onClick={() => onSelectCustomCommand(cmd.prompt)}
                  >
                    <span className="ai-slash-menu-icon">⚡</span>
                    <div className="ai-slash-menu-text">
                      <span className="ai-slash-menu-name">
                        /<HighlightMatch text={cmd.label} ranges={field === 'name' ? ranges : undefined} />
                      </span>
                      <span className="ai-slash-menu-desc">
                        <HighlightMatch text={cmd.desc} ranges={field === 'alias' ? ranges : undefined} />
                      </span>
                    </div>
                  </div>
                );
              })}
              {filteredCommands.length === 0 && filteredCustomCmds.length === 0 && (
                <div className="ai-slash-menu-empty">没有匹配的命令</div>
              )}
              <div className="ai-slash-menu-divider" />
              <div
                className="ai-slash-menu-item"
                data-testid="slash-manage-custom-commands"
                onClick={onOpenManageCommands}
              >
                <span className="ai-slash-menu-icon">⚙</span>
                <div className="ai-slash-menu-text">
                  <span className="ai-slash-menu-name">管理我的模板</span>
                  <span className="ai-slash-menu-desc">新建、编辑或删除自定义指令</span>
                </div>
              </div>
            </div>
          </div>,
          document.body
        )}

      {/* @ 添加打开的标签页菜单 - 使用 Portal 渲染 */}
      {showMentionMenu &&
        createPortal(
          <div
            className="ai-slash-menu-portal"
            style={{
              position: 'fixed',
              bottom: window.innerHeight - slashMenuPos.top + 8,
              left: slashMenuPos.left,
              width: Math.min(slashMenuPos.width, 380),
              zIndex: DS_Z.slashMenu,
            }}
          >
            <div className="ai-slash-menu">
              <div className="ai-slash-menu-title">
                <span>
                  📑 添加标签页{' '}
                  <span style={{ fontWeight: 400, opacity: 0.5 }}>
                    ↑↓ 导航 · Enter 选择 · Esc 关闭
                  </span>
                </span>
              </div>
              {mentionOptions.map((opt, idx) => {
                const prevOpt = idx > 0 ? mentionOptions[idx - 1] : null;
                const showTabHeader = opt.kind === 'tab' && (!prevOpt || prevOpt.kind !== 'tab');
                return (
                  <React.Fragment key={opt.id}>
                    {showTabHeader && (
                      <div
                        style={{
                          padding: '4px 10px 2px',
                          fontSize: 10,
                          fontWeight: 600,
                          color: 'var(--ds-text-tertiary)',
                        }}
                      >
                        打开的标签页（点击分享到对话）
                      </div>
                    )}
                    <div
                      className={`ai-slash-menu-item ${idx === mentionIdx ? 'ai-slash-menu-item-active' : ''}`}
                      onMouseEnter={() => onSelectMentionIdx(idx)}
                      onClick={() => onSelectMentionItem(opt)}
                    >
                      <span className="ai-slash-menu-icon">{opt.icon}</span>
                      <div className="ai-slash-menu-text">
                        <span className="ai-slash-menu-name">
                          {opt.name}
                        </span>
                        <span className="ai-slash-menu-desc">{opt.desc}</span>
                      </div>
                      {opt.kind === 'tab' && (
                        <span
                          style={{
                            fontSize: 10,
                            padding: '1px 6px',
                            borderRadius: 999,
                            background: opt.alreadyShared ? 'var(--ds-surface-selected)' : 'var(--ds-surface-hover)',
                            color: opt.alreadyShared ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
                            flexShrink: 0,
                          }}
                        >
                          {opt.alreadyShared ? '已分享' : '+ 添加'}
                        </span>
                      )}
                    </div>
                  </React.Fragment>
                );
              })}
              {mentionOptions.length === 0 && (
                <div className="ai-slash-menu-empty">没有匹配的标签页</div>
              )}
            </div>
          </div>,
          document.body
        )}
    </>
  );
};
