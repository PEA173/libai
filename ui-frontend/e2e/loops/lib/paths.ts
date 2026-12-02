/**
 * T-446 功能闭环：路径与开关的唯一真源。
 *
 * 闭环要同时摸三层东西：界面（闭环栈自己起的 dev server）、后端接口（闭环栈自己的后端）、
 * 落库（那套栈自己的 SQLite 文件）。三个地址都在这里，别处不写字面量。
 *
 * 为什么用闭环栈而不是在跑的 8000/5200：见 stack.ts 的文件头（污染 + 后端会挂 + 连跑两次要一致）。
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));

/**
 * ui-frontend 根。
 * 本文件在 ui-frontend/e2e/loops/lib/ 下，所以要退三级（lib → loops → e2e → ui-frontend）。
 * 上一版只退两级，REPO_ROOT 于是变成 ui-frontend 本身，
 * 报告被写到 ui-frontend/docs/audit/loops-report.md（实测：仓库根的 docs/audit 里一直没有文件）。
 */
export const FRONTEND_ROOT = path.resolve(HERE, '..', '..', '..');
/** 仓库根 */
export const REPO_ROOT = path.resolve(FRONTEND_ROOT, '..');
export const BACKEND_ROOT = path.join(REPO_ROOT, 'backend');
export const BACKEND_DATA = path.join(BACKEND_ROOT, 'data');

/** 本单产物目录（证据 JSON / 后端日志 / 截图），不提交 */
export const ARTIFACT_DIR = path.join(HERE, '..', '.artifacts');
export const EVIDENCE_DIR = path.join(ARTIFACT_DIR, 'evidence');
export const BACKEND_LOG = path.join(ARTIFACT_DIR, 'backend.log');
/** 自动生成的报告落地位置 */
export const REPORT_PATH = path.join(REPO_ROOT, 'docs', 'audit', 'loops-report.md');
const ACTIVE_DATA_DIR_FILE = path.join(ARTIFACT_DIR, 'active-datadir.txt');

/**
 * 闭环栈的端口：8103 / 5303（T-450 工单指定）。
 * 与用户正在用的 8000 / 5200 完全错开，也与主 e2e 隔离栈（8123/5300）错开。
 */
export const FRONT_PORT = Number(process.env.LOOPS_FRONT_PORT || 5303);
export const BACKEND_PORT = Number(process.env.LOOPS_BACKEND_PORT || 8103);

/**
 * 临时数据根目录：%TEMP%\lzh-e2e（工单「磁盘纪律」原文）。
 * 用完连根删掉；仓库里只留报告与 ≤3 张截图。
 */
export const TMP_ROOT = process.env.LOOPS_TMP_DIR || path.join(os.tmpdir(), 'lzh-e2e');

/** 界面地址 */
export const BASE_URL = process.env.LOOPS_BASE_URL || 'http://127.0.0.1:' + FRONT_PORT;
/** 后端地址 */
export const API_URL = process.env.LOOPS_API_URL || 'http://127.0.0.1:' + BACKEND_PORT;

/** 闭环栈本次使用的数据目录（globalSetup 写在 .artifacts/active-datadir.txt） */
export const DATA_DIR = (() => {
  try {
    const p = fs.readFileSync(ACTIVE_DATA_DIR_FILE, 'utf8').trim();
    if (p && fs.existsSync(p)) return p;
  } catch {
    /* 还没起栈：退回开发数据目录，调用方会因文件不存在而报错，不会静默通过 */
  }
  return BACKEND_DATA;
})();

export const APP_DB = path.join(DATA_DIR, 'app.db');
export const INCUBATION_DB = path.join(DATA_DIR, 'incubation.db');
export const EPISODIC_MEMORY_DB = path.join(DATA_DIR, 'episodic_memory.db');
export const CRAWLER_DB = path.join(DATA_DIR, 'crawler.db');

/**
 * 模型边界怎么处理（T-450 修正过的口径）：
 *   · real（默认）—— 浏览器照常打**我们自己的后端** /api/ai/chat/stream，
 *     后端按模型配置去调上游；上游是本机 8871 的桩（一份真的会分片吐流的 HTTP 服务）。
 *     于是「界面 → 后端接口 → 模型上游 → 后端 → 界面 → 落库」这条链是真跑通的，
 *     后端 access log 里能看到 POST /api/ai/chat/stream 的原始请求行。
 *   · stub —— 浏览器把流式对话请求直接改道到桩（**跳过后端**）。只在必须注入
 *     产品自己不会产出的帧形状时使用（L2 的工具行），其余用例一律 real。
 * 上一版默认 stub，等于链路里少了后端这一跳，报告里"后端接口"那一段就站不住。
 */
export const LOOPS_LLM = (process.env.LOOPS_LLM || 'real').toLowerCase();

/** 桩服务端口 */
export const STUB_PORT = Number(process.env.LOOPS_STUB_PORT || 8871);

/**
 * 桩的对外主机名：取本机第一个非回环 IPv4（可用 LOOPS_STUB_HOST 覆盖）。
 *
 * 为什么不能用 127.0.0.1：后端会把回环地址的模型归一成「本地端点、无需密钥」
 * （GET /api/ai/model-config 回来 apiKeys=[]），前端 lib/modelReadyGuard.ts:80 随即把
 * 发送挡成「密钥未配置」。用局域网地址既能过这道门禁，又真的指回本机的桩。
 */
export const STUB_HOST = (() => {
  if (process.env.LOOPS_STUB_HOST) return process.env.LOOPS_STUB_HOST;
  const nets = os.networkInterfaces();
  for (const name of Object.keys(nets)) {
    for (const addr of nets[name] || []) {
      if (addr.family === 'IPv4' && !addr.internal) return addr.address;
    }
  }
  return '127.0.0.1';
})();

/** 桩的根地址（后端 / 浏览器都用它填模型的 baseUrl） */
export const STUB_BASE_URL = 'http://' + STUB_HOST + ':' + STUB_PORT + '/v1';

if (!BASE_URL.startsWith('http')) throw new Error('LOOPS_BASE_URL 不合法：' + BASE_URL);