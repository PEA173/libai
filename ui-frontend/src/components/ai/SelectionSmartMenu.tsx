import React from 'react';
import { SELECTION_ACTIONS, type SelectionAction } from '../GlobalAIAssistant.types';

export interface SelectionPopupState {
  visible: boolean;
  x: number;
  y: number;
  flipY?: boolean;
}

export interface SelectionSmartMenuProps {
  selectionPopup?: SelectionPopupState | null;
  onSelectAction: (action: SelectionAction) => void;
}

export const SelectionSmartMenu: React.FC<SelectionSmartMenuProps> = ({
  selectionPopup,
  onSelectAction,
}) => {
  if (!selectionPopup?.visible) {
    return null;
  }

  return (
    <div
      className={`selection-popup ${selectionPopup.flipY ? 'flip-down' : ''}`}
      style={{
        left: selectionPopup.x,
        top: selectionPopup.y,
      }}
    >
      {SELECTION_ACTIONS.map((action) => (
        <button
          key={action.label}
          className={`selection-popup-item ${action.action === 'lock' ? 'lock-action' : ''}`}
          onClick={() => onSelectAction(action)}
        >
          <span>{action.icon}</span>
          <span>{action.label}</span>
        </button>
      ))}
    </div>
  );
};

export default SelectionSmartMenu;
