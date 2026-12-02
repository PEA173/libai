/**
 * T-181 静态约束（对应验收里的 grep 检查）：
 *   i. 相关文件里 0 处 3080 / iframe / 127.0.0.1（不把别人的网页界面搬进来）
 *   j. 会话读写锚在软件目录内的库文件上，不写 %APPDATA% / 临时目录 / 用户主目录
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

/** __dirname 在 ui-frontend/src/views/history/__tests__ → 上跳 5 级到仓库根 */
const ROOT = resolve(__dirname, '../../../../..');
const read = (rel: string) => readFileSync(resolve(ROOT, rel), 'utf-8');

const FRONT_FILES = [
  'ui-frontend/src/views/history/HistoryConsole.tsx',
  'ui-frontend/src/views/settings/AssistantModeSettings.tsx',
  'ui-frontend/src/api/assistantHub.ts',
  'ui-frontend/src/views/plugins/Plugins.tsx',
];

describe('i. 不嵌入别人的网页界面', () => {
  it('相关文件里 0 处 3080 / iframe / 127.0.0.1', () => {
    const hits: string[] = [];
    for (const file of FRONT_FILES) {
      const text = read(file);
      for (const token of ['3080', 'iframe', '127.0.0.1']) {
        if (text.includes(token)) hits.push(file + ' -> ' + token);
      }
    }
    expect(hits).toEqual([]);
  });

  it('界面文案里零厂商包名与框架名', () => {
    const banned = ['@deepseek-ai', 'DSH', 'cordis', 'profile', 'bundle'];
    const hits: string[] = [];
    for (const file of FRONT_FILES) {
      const text = read(file);
      for (const token of banned) {
        if (text.includes(token)) hits.push(file + ' -> ' + token);
      }
    }
    expect(hits).toEqual([]);
  });
});

describe('j. 会话数据的落点在软件目录内', () => {
  it('存储层锚的是软件目录内的库文件与数据目录', () => {
    const src = read('backend/app/services/assistant_hub.py');
    expect(src).toContain('from app.core.paths import DATABASE_PATH, DATA_DIR');
    expect(src).toContain('"db_path": str(DATABASE_PATH)');
    expect(src).toContain('assistant_chat_sessions');
    // 不许落到用户目录 / 临时目录 / 应用数据目录
    ['APPDATA', 'tempfile', 'gettempdir', 'expanduser', 'LOCALAPPDATA'].forEach((token) => {
      expect(src).not.toContain(token);
    });
  });

  it('内核侧会话文件只读：只有解压读取，没有任何写回调用', () => {
    const src = read('backend/app/services/assistant_hub.py');
    ['write_bytes', 'write_text', '.unlink(', 'shutil.move', 'shutil.copy'].forEach((token) => {
      expect(src).not.toContain(token);
    });
    // 真的只做读取：路径来自配置、内容用 read_bytes 解压进内存
    expect(src).toContain('path.read_bytes()');
    expect(src).toContain('rglob(KERNEL_SESSION_GLOB)');
  });

  it('前端只跟自己的会话端点打交道，不直连别的服务', () => {
    const src = read('ui-frontend/src/api/assistantHub.ts');
    expect(src).toContain("'/assistant-hub/sessions'");
    expect(src).toContain("'/assistant-hub/modes'");
    expect(src).not.toContain('http://');
  });
});
