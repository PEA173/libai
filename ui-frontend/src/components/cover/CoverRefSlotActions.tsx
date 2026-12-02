/**
 * CoverRefSlotActions —— 参考槽底部的「上传 / 排行榜」按钮行（T-230）
 *
 * 截图里第二个「排行榜」被裁掉一半：原先这一行是不换行的 flex，
 * 面板窄（280）时两个按钮的固有宽度加起来就超过槽宽，overflow 直接切掉。
 * 现在固定 flexWrap: wrap + minWidth: 0：窄面板下按钮整颗换到下一行，
 * 永远不会出现「半颗按钮」。抽成组件是为了让窄面板这条断言能真跑起来。
 */
import React from 'react';
import { Button, Upload } from 'antd';
import { UploadOutlined, ThunderboltOutlined } from '@ant-design/icons';

export interface CoverRefSlotActionsProps {
  beforeUpload: (file: File) => unknown;
  onOpenPicker: () => void;
}

export const CoverRefSlotActions: React.FC<CoverRefSlotActionsProps> = ({ beforeUpload, onOpenPicker }) => (
  <div
    data-testid="cover-ref-slot-actions"
    style={{
      display: 'flex',
      flexWrap: 'wrap',
      alignItems: 'center',
      gap: 6,
      marginTop: 6,
      minWidth: 0,
      maxWidth: '100%',
    }}
  >
    <Upload accept="image/*" showUploadList={false} beforeUpload={beforeUpload as never}>
      <Button size="small" icon={<UploadOutlined />} style={{ flexShrink: 0 }}>
        上传
      </Button>
    </Upload>
    <Button size="small" icon={<ThunderboltOutlined />} onClick={onOpenPicker} style={{ flexShrink: 0 }}>
      排行榜
    </Button>
  </div>
);

export default CoverRefSlotActions;
