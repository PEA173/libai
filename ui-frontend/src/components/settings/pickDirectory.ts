/**
 * 目录选择器（T-367 唯一入口）。
 *
 * 桌面壳 / 宿主若提供原生选择框，就调它把绝对路径带回来；
 * 拿不到路径时返回 null —— 调用方退化成「让这个输入框直接可编辑」，
 * **不画一个按了没反应的按钮**（界面纪律：能用才展示，不放假按钮）。
 */
interface DirectoryHandleLike {
  /** 部分宿主（桌面壳）会在句柄上带真实路径；浏览器标准里没有这个字段 */
  path?: string;
  name?: string;
}

interface DirectoryPickerHost {
  showDirectoryPicker?: (options?: { mode?: 'read' | 'readwrite' }) => Promise<DirectoryHandleLike>;
  __LIZUI_SHELL__?: { pickDirectory?: () => Promise<string | null> };
}

function host(): DirectoryPickerHost | undefined {
  return typeof window === 'undefined' ? undefined : (window as unknown as DirectoryPickerHost);
}

export async function pickDirectory(): Promise<string | null> {
  const scope = host();
  if (!scope) return null;

  const shellPick = scope.__LIZUI_SHELL__?.pickDirectory;
  if (typeof shellPick === 'function') {
    const picked = await shellPick();
    return typeof picked === 'string' && picked.trim() ? picked : null;
  }

  const picker = scope.showDirectoryPicker;
  if (typeof picker !== 'function') return null;
  try {
    const handle = await picker({ mode: 'readwrite' });
    const picked = typeof handle?.path === 'string' ? handle.path : '';
    return picked.trim() ? picked : null;
  } catch {
    // 用户取消了选择：不是错误，界面保持原值
    return null;
  }
}

export default pickDirectory;
