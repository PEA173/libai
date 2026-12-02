import React, { useState, useCallback } from 'react';
import { message as antdMessage } from 'antd';

export interface InputContextMenuState {
  x: number;
  y: number;
  selectionStart: number;
  selectionEnd: number;
}

export interface UseAssistantInputContextMenuProps {
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  updateInputValue: (text: string) => void;
}

export function useAssistantInputContextMenu({
  inputRef,
  updateInputValue,
}: UseAssistantInputContextMenuProps) {
  const [inputContextMenu, setInputContextMenu] = useState<InputContextMenuState | null>(null);

  const handleInputContextMenu = useCallback((e: React.MouseEvent<HTMLTextAreaElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const textarea = e.currentTarget;
    const menuWidth = 216;
    const menuHeight = 284;
    setInputContextMenu({
      x: Math.max(8, Math.min(e.clientX, window.innerWidth - menuWidth - 8)),
      y: Math.max(8, Math.min(e.clientY, window.innerHeight - menuHeight - 8)),
      selectionStart: textarea.selectionStart,
      selectionEnd: textarea.selectionEnd,
    });
  }, []);

  const closeInputContextMenu = useCallback(() => {
    setInputContextMenu(null);
  }, []);

  const handleInputContextMenuAction = useCallback(
    async (action: 'undo' | 'redo' | 'cut' | 'copy' | 'paste' | 'delete' | 'select-all') => {
      const menu = inputContextMenu;
      const textarea = inputRef.current;
      if (!menu || !textarea) return;

      const value = textarea.value;
      const start = Math.max(0, Math.min(menu.selectionStart, value.length));
      const end = Math.max(start, Math.min(menu.selectionEnd, value.length));
      const selectedText = value.slice(start, end);

      const restoreSelection = () => {
        textarea.focus({ preventScroll: true });
        textarea.setSelectionRange(start, end);
      };
      const placeCaret = (position: number) => {
        requestAnimationFrame(() => {
          const current = inputRef.current;
          if (!current) return;
          current.focus({ preventScroll: true });
          current.setSelectionRange(position, position);
        });
      };
      const replaceSelectedText = (insertText: string) => {
        const nextValue = value.slice(0, start) + insertText + value.slice(end);
        updateInputValue(nextValue);
        setInputContextMenu(null);
        placeCaret(start + insertText.length);
      };

      if (action === 'select-all') {
        textarea.focus({ preventScroll: true });
        textarea.select();
        setInputContextMenu(null);
        return;
      }

      if (action === 'undo' || action === 'redo') {
        restoreSelection();
        try {
          const applied = document.execCommand(action);
          if (!applied) {
            antdMessage.info(action === 'undo' ? '当前输入框没有可撤销的操作' : '当前输入框没有可重做的操作');
          }
        } catch {
          antdMessage.info('请使用 Ctrl+Z / Ctrl+Y 执行此操作');
        }
        setInputContextMenu(null);
        return;
      }

      if (action === 'copy' || action === 'cut') {
        if (!selectedText) return;
        try {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(selectedText);
          } else {
            restoreSelection();
            const copied = document.execCommand('copy');
            if (!copied) throw new Error('clipboard-write-unavailable');
          }
          if (action === 'cut') replaceSelectedText('');
          else setInputContextMenu(null);
        } catch {
          antdMessage.error('无法访问系统剪贴板，请检查应用剪贴板权限后重试。');
        }
        return;
      }

      if (action === 'delete') {
        if (start !== end) replaceSelectedText('');
        else setInputContextMenu(null);
        return;
      }

      try {
        if (!navigator.clipboard?.readText) throw new Error('clipboard-read-unavailable');
        const pastedText = await navigator.clipboard.readText();
        if (!pastedText) {
          setInputContextMenu(null);
          return;
        }
        replaceSelectedText(pastedText);
      } catch (err) {
        const denied =
          err instanceof DOMException &&
          (err.name === 'NotAllowedError' || err.name === 'SecurityError');
        setInputContextMenu(null);
        if (denied) {
          antdMessage.warning('剪贴板读取权限受限，请直接使用 Ctrl+V 粘贴。');
        } else {
          antdMessage.warning('没读到剪贴板内容，按 Ctrl+V 再试一次。');
        }
      }
    },
    [inputContextMenu, inputRef, updateInputValue]
  );

  return {
    inputContextMenu,
    handleInputContextMenu,
    closeInputContextMenu,
    handleInputContextMenuAction,
  };
}
