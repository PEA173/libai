/**
 * FindInPageBar.tsx — 对标 Chrome / Edge 的网页内查找栏 (Ctrl+F)
 *
 * 浮动在网页右上角，支持关键词输入、回车下找、Shift+回车上找、ESC 关闭。
 */

import React, { useEffect, useRef, useState } from 'react';
import { DS_Z } from '@/design-system/tokens/layers';
import { Button, Input } from 'antd';
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  CloseOutlined,
  SearchOutlined,
} from '@ant-design/icons';

export interface FindInPageBarProps {
  open: boolean;
  onClose: () => void;
  onFind: (query: string, backwards?: boolean) => void;
}

export default function FindInPageBar({ open, onClose, onFind }: FindInPageBarProps) {
  const [query, setQuery] = useState('');
  const inputRef = useRef<any>(null);

  useEffect(() => {
    if (open) {
      setTimeout(() => {
        inputRef.current?.focus();
        inputRef.current?.select();
      }, 50);
    } else {
      setQuery('');
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [open, onClose]);

  if (!open) return null;

  const handleNext = () => {
    if (query.trim()) {
      onFind(query.trim(), false);
    }
  };

  const handlePrev = () => {
    if (query.trim()) {
      onFind(query.trim(), true);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing || (e as any).isComposing) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      if (e.shiftKey) {
        handlePrev();
      } else {
        handleNext();
      }
    }
  };

  return (
    <div
      style={{
        position: 'absolute',
        top: 8,
        right: 24,
        zIndex: DS_Z.panel,
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        background: 'var(--ds-surface)',
        padding: '4px 8px',
        borderRadius: 8,
        boxShadow: 'var(--ds-shadow-card)',
        border: '1px solid var(--ds-border)',
        animation: 'browser-fade-in 0.15s ease-out',
      }}
    >
      <Input
        ref={inputRef}
        size="small"
        prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }} />}
        placeholder="在网页中查找..."
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          if (e.target.value.trim()) {
            onFind(e.target.value.trim(), false);
          }
        }}
        onKeyDown={handleKeyDown}
        allowClear
        style={{ width: 180, fontSize: 12 }}
      />
      <Button
        type="text"
        size="small"
        icon={<ArrowUpOutlined style={{ fontSize: 11 }} />}
        onClick={handlePrev}
        disabled={!query.trim()}
        title="上一个 (Shift+Enter)"
        style={{ width: 24, height: 24, padding: 0 }}
      />
      <Button
        type="text"
        size="small"
        icon={<ArrowDownOutlined style={{ fontSize: 11 }} />}
        onClick={handleNext}
        disabled={!query.trim()}
        title="下一个 (Enter)"
        style={{ width: 24, height: 24, padding: 0 }}
      />
      <div style={{ width: 1, height: 14, background: 'var(--ds-border)', margin: '0 2px' }} />
      <Button
        type="text"
        size="small"
        icon={<CloseOutlined style={{ fontSize: 11 }} />}
        onClick={onClose}
        title="关闭 (Esc)"
        style={{ width: 24, height: 24, padding: 0 }}
      />
    </div>
  );
}
