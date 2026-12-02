import React from 'react';

export interface JarvisCognitiveBarProps {
  activeIntention: string;
  isStreaming: boolean;
}

export const JarvisCognitiveBar: React.FC<JarvisCognitiveBarProps> = ({
  activeIntention,
  isStreaming,
}) => {
  return (
    <div className="ai-cognitive-bar">
      <span
        className="ai-cognitive-bar-dot"
        style={{
          background: isStreaming ? 'var(--ds-interactive-bg)' : 'var(--ds-status-success-fg)',
          boxShadow: `0 0 4px ${isStreaming ? 'var(--ds-interactive-bg)' : 'var(--ds-status-success-fg)'}`,
        }}
      />
      <span className="ai-cognitive-bar-text">{activeIntention}</span>
    </div>
  );
};
