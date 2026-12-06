import { describe, expect, it } from 'vitest';
import { COVER_PLATFORMS } from '../coverPlatformSpecs';
import { runMultiPlatformCoverExport, type CoverExportIo } from '../coverExportDownload';

function makeFakeDataUrl(byteSize: number, mime: string): string {
  // base64 长度约 4/3 * bytes
  const b64Len = Math.ceil((byteSize * 4) / 3);
  return `data:${mime};base64,${'A'.repeat(b64Len)}`;
}

describe('P2 · 7 平台严格按各平台尺寸与体积上限一键导出', () => {
  it('一次性导出全部 7 个平台，各自匹配目标尺寸并按 maxBytes 触发独立压缩梯队', async () => {
    const saved: Array<{ fileName: string; width: number; height: number; mime: string }> = [];
    const createdSizes: Array<[number, number]> = [];

    const stubIo: CoverExportIo = {
      async load() {
        return { width: 900, height: 1200, element: {} as CanvasImageSource };
      },
      createCanvas(width, height) {
        createdSizes.push([width, height]);
        return {
          ctx: {
            drawImage: () => {},
          } as unknown as CanvasRenderingContext2D,
          toDataUrl(mime, quality) {
            // PNG 模拟 180KB（大于 17K 40KB、纵横/飞卢 100KB；小于起点/番茄/七猫 5MB、晋江 500KB）
            if (mime === 'image/png') return makeFakeDataUrl(180 * 1024, mime);
            // JPEG 随 quality 线性缩小：0.9→120KB, 0.26→28KB
            const q = typeof quality === 'number' ? quality : 0.85;
            const bytes = Math.round(135 * 1024 * q);
            return makeFakeDataUrl(bytes, mime);
          },
        };
      },
      save(dataUrl, fileName) {
        const [w, h] = createdSizes[createdSizes.length - 1];
        const mime = dataUrl.startsWith('data:image/jpeg') ? 'image/jpeg' : 'image/png';
        saved.push({ fileName, width: w, height: h, mime });
      },
    };

    const results = await runMultiPlatformCoverExport(
      {
        imageUrl: 'data:image/png;base64,AAAA',
        fileBaseName: 'testbook',
        platforms: COVER_PLATFORMS.map((p) => p.id),
      },
      stubIo,
    );

    expect(results).toHaveLength(7);
    expect(results.map((r) => [r.platform, r.width, r.height])).toEqual([
      ['qidian', 600, 800],
      ['fanqie', 600, 800],
      ['qimao', 600, 800],
      ['jinjiang', 200, 280],
      ['17k', 188, 270],
      ['zongheng', 210, 280],
      ['feilu', 500, 700],
    ]);

    // 所有平台最终都压进各自 maxBytes 以内
    for (const r of results) {
      expect(r.stillOver, `${r.platform} 超过体积上限`).toBe(false);
      expect(r.bytes).toBeLessThanOrEqual(r.maxBytes);
    }

    // 紧限额平台（17K 40KB、纵横 100KB、飞卢 100KB）确实走了 JPEG 压缩，高限额平台保留 PNG
    const byPlatform = Object.fromEntries(saved.map((s, idx) => [results[idx].platform, s]));
    expect(byPlatform['17k'].mime).toBe('image/jpeg');
    expect(byPlatform['zongheng'].mime).toBe('image/jpeg');
    expect(byPlatform['feilu'].mime).toBe('image/jpeg');
    expect(byPlatform['qidian'].mime).toBe('image/png');
    expect(byPlatform['fanqie'].mime).toBe('image/png');
  });
});
