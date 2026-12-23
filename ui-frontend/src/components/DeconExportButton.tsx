/**
 * DeconExportButton —— 拆书包导出单一入口（共享实现）
 *
 * 旧入口在 RankingSourceLink 拆书详情弹窗，该组件随创作来源选择器
 * 下线后已无挂载，用户点不到导出。现接到现役扫榜拆书解构结果
 * 详情（Ranking 作品详情弹窗 + RankingSearchPage 结果弹窗共用本组件，
 * 一套实现不重复）。导出为拆书包文件夹：00_索引与范围清单 /
 * 01_总报告 / 02_黄金三章 / 03_剧情节奏 / 04_人物设定 / 05_文风 /
 * 章纲约 150 章一卷 / 番外单列（buildDeconExportBundle）。
 */
import React, { useState } from 'react';
import { Button, Dropdown, message } from 'antd';
import { DownloadOutlined, FolderOpenOutlined } from '@ant-design/icons';
import { buildDeconExportBundle, type DeconExportFormat } from '@/lib/deconExport';
import { exportDeconDetail, openDeconExportDir } from '@/api/inspiration';

export interface DeconExportSource {
  title: string;
  cov?: Record<string, unknown> | null;
  genes?: Record<string, unknown> | null;
}

const FORMAT_LABEL: Record<DeconExportFormat, string> = {
  md: '导出拆书包（Markdown）',
  txt: '导出拆书包（TXT）',
  html: '导出拆书包（HTML）',
};

export const DeconExportButton: React.FC<{ source: DeconExportSource | null }> = ({ source }) => {
  const [exporting, setExporting] = useState(false);
  const [lastPath, setLastPath] = useState('');

  if (!source || (!source.cov && !source.genes)) return null;

  const doExport = async (format: DeconExportFormat) => {
    setExporting(true);
    try {
      const files = buildDeconExportBundle(
        { title: source.title, cov: source.cov, genes: source.genes },
        format,
      );
      if (!files.length) {
        message.warning('本书拆书结果为空，没有可导出的内容');
        return;
      }
      const savedDir = localStorage.getItem('decon_export_dir_v1') || undefined;
      const res = await exportDeconDetail({
        filename: `《${source.title}》拆书包`,
        files,
        format,
        output_dir: savedDir,
      });
      setLastPath(res.filepath);
      const kb = res.size_bytes / 1024;
      message.success(
        `拆书包已导出：${res.files?.length ?? files.length} 个文件（${kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${kb.toFixed(1)} KB`}）→ ${res.filepath}`,
      );
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string };
      message.error(err?.response?.data?.detail || err?.message || '拆书包导出失败');
    } finally {
      setExporting(false);
    }
  };

  const openDir = async () => {
    if (!lastPath) return;
    try {
      const r = await openDeconExportDir(lastPath);
      if (!r.opened) message.info('导出目录打开失败，可手动打开：' + lastPath);
    } catch {
      message.info('导出目录打开失败，可手动打开：' + lastPath);
    }
  };

  return (
    <>
      <Dropdown
        trigger={['click']}
        menu={{
          items: (Object.keys(FORMAT_LABEL) as DeconExportFormat[]).map((f) => ({
            key: f,
            label: FORMAT_LABEL[f],
          })),
          onClick: ({ key }) => void doExport(key as DeconExportFormat),
        }}
      >
        <Button size="small" icon={<DownloadOutlined />} loading={exporting}>
          导出拆书包
        </Button>
      </Dropdown>
      {lastPath && (
        <Button size="small" icon={<FolderOpenOutlined />} onClick={() => void openDir()}>
          打开导出目录
        </Button>
      )}
    </>
  );
};

export default DeconExportButton;
