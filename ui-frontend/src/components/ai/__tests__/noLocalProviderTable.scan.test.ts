/**
 * 防复发扫描（T-216）：前端 src/** 里不许再出现「本地供应商地址表 / 名称表」。
 *
 * 为什么要有这条：
 *   · T-195 删过一张 providerDefaultBaseUrl；后来又长回一张 PRESET_TEMPLATES（27 家地址）；
 *   · 同一时期 PROVIDER_LOGOS 一直兼着"供应商中文名"的活，ModelConfig 还有一张 28 家
 *     providerOptions 名字表——于是「后端改了目录，前端照旧显示旧地址/旧名字」，
 *     连带把 T-126R / T-123 两条用例撑成假绿（目录为空也能过）。
 *   一张表删一次不够，得有一条自动断言拦着它长回来。
 *
 * 扫描规则（只有规则 A 不需要知道"哪些是供应商"，因此新增供应商也不必改本文件）：
 *   A 地址表：同一文件里 ≥3 条形如 `key: { ... http(s):// ... }` 的字面量条目 ⇒ 红；
 *   B 名称表：同一文件里 ≥3 个以已知供应商标识为键、值里带 label/displayName 的条目 ⇒ 红；
 *   C 选项表：同一文件里 ≥3 个 `{ label: '某某', value: '<供应商标识>' }` 的字面量 ⇒ 红。
 * 「目录层」豁免：catalog 自己（api/providers.ts、components/ai/providerCatalog.ts）
 * 与测试用的目录快照（src/test/**）、以及所有测试文件本身。
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..', '..');

/**
 * 已知供应商标识。**不是**展示名表、也不是地址表：只有标识本身，用来识别
 * "这段代码在写某一家供应商"。规则 A（地址表）完全不依赖本表。
 */
const KNOWN_PROVIDER_IDS = [
  'openai', 'anthropic', 'google', 'nvidia', 'groq', 'mistral', 'cohere', 'grok', 'xai',
  'together', 'fireworks', 'cerebras', 'perplexity', 'deepinfra', 'cloudflare', 'lmstudio',
  'siliconflow', 'deepseek', 'zhipu', 'kimi', 'doubao', 'qianwen', 'mimo', 'meituan',
  'baichuan', 'minimax', 'wenxin', 'hunyuan', 'spark', 'stepfun', 'yi', '01-ai', 'agnes',
  'ollama', 'openrouter', 'local', 'custom', 'openai_compatible', 'self-hosted',
];

/** 目录层 + 测试层豁免：目录是只读真源，测试快照是它的镜像 */
const ALLOWED = [
  path.join('api', 'providers.ts'),
  path.join('components', 'ai', 'providerCatalog.ts'),
  path.join('test') + path.sep,
];

const isTestFile = (rel: string) => /__tests__[\\/]/.test(rel) || /\.test\.tsx?$/.test(rel);
const isAllowed = (rel: string) => ALLOWED.some((a) => rel.startsWith(a) || rel.includes(a));

export interface ScanHit {
  rule: 'A-address-table' | 'B-name-table' | 'C-option-table';
  keys: string[];
}

/** 纯函数：给一段源码，返回它命中的本地供应商表（空数组 = 干净） */
export function scanSource(source: string): ScanHit[] {
  const lines = source.split(/\r?\n/);
  const hits: ScanHit[] = [];
  const addressKeys = new Set<string>();
  const nameKeys = new Set<string>();
  const optionKeys = new Set<string>();

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    // A：以标识为键的字面量条目，值里带地址（可跨几行，最多看 6 行）
    const entry = line.match(/^\s{0,8}['"]?([A-Za-z][\w.-]{1,23})['"]?\s*:\s*\{(.*)$/);
    if (entry) {
      let body = entry[2];
      for (let j = i; j < Math.min(lines.length - 1, i + 6) && !/\}\s*,?\s*$/.test(body); j += 1) {
        body += ' ' + lines[j + 1].trim();
      }
      if (/https?:\/\//.test(body)) {
        addressKeys.add(entry[1]);
      } else if (KNOWN_PROVIDER_IDS.includes(entry[1]) && /\b(label|displayName)\s*:/.test(body)) {
        nameKeys.add(entry[1]);
      }
    }

    // C：{ label: '某某', value: '<供应商标识>' }
    const option = line.match(/\{\s*label\s*:\s*'[^']*'\s*,\s*value\s*:\s*'([\w.-]+)'/);
    if (option && KNOWN_PROVIDER_IDS.includes(option[1])) optionKeys.add(option[1]);
  }

  if (addressKeys.size >= 3) hits.push({ rule: 'A-address-table', keys: [...addressKeys] });
  if (nameKeys.size >= 3) hits.push({ rule: 'B-name-table', keys: [...nameKeys] });
  if (optionKeys.size >= 3) hits.push({ rule: 'C-option-table', keys: [...optionKeys] });
  return hits;
}

function walk(dir: string, out: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (e.name === 'node_modules' || e.name === '__tests__') continue;
      walk(full, out);
    } else if (/\.(ts|tsx)$/.test(e.name) && !/\.test\.tsx?$/.test(e.name)) {
      out.push(full);
    }
  }
  return out;
}

describe('T-216 防复发：src/** 不许有本地供应商地址表 / 名称表', () => {
  it('扫描器自己不是空气：三种表都能被认出来', () => {
    const addressTable = `
      const PRESET_TEMPLATES = {
        deepseek: { baseUrl: 'https://api.deepseek.com/v1', modelId: 'x' },
        openai: { baseUrl: 'https://api.openai.com/v1', modelId: 'y' },
        kimi: { baseUrl: 'https://api.moonshot.cn/v1', modelId: 'z' },
      };`;
    expect(scanSource(addressTable).map((h) => h.rule)).toContain('A-address-table');

    const nameTable = `
      const PROVIDER_LOGOS = {
        openai: { emoji: 'x', label: 'OpenAI' },
        deepseek: { emoji: 'y', label: 'DeepSeek' },
        kimi: { emoji: 'z', label: 'Kimi' },
      };`;
    expect(scanSource(nameTable).map((h) => h.rule)).toContain('B-name-table');

    const optionTable = `
      const providerOptions = [
        { label: 'OpenAI', value: 'openai' },
        { label: 'DeepSeek', value: 'deepseek' },
        { label: 'Kimi', value: 'kimi' },
      ];`;
    expect(scanSource(optionTable).map((h) => h.rule)).toContain('C-option-table');

    // 反例：只是普通配置 / 单点地址，不算"表"，不许误报
    const clean = `
      const POLL_INTERVAL = 3000;
      const OLLAMA_URL = 'http://127.0.0.1:11434';
      const mode = { label: '极速', value: 'fast' };
      const { openai } = useProviderCatalog();`;
    expect(scanSource(clean)).toEqual([]);
  });

  it('src/** 全量扫描：0 命中（目录层与测试层除外）', () => {
    const offenders: string[] = [];
    for (const file of walk(SRC_ROOT)) {
      const rel = path.relative(SRC_ROOT, file);
      if (isTestFile(rel) || isAllowed(rel)) continue;
      const hits = scanSource(fs.readFileSync(file, 'utf8'));
      if (hits.length > 0) {
        offenders.push(`${rel} → ${hits.map((h) => `${h.rule}[${h.keys.join(',')}]`).join(' ')}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});
