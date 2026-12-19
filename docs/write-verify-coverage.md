# 写验覆盖清单（P1-6，2026-12-18）

写后重读核对入口：`backend/app/core/agent_runtime.py` `_verify_write_result`，
仅 WRITE/DELETE/SYSTEM 档工具执行后调用。

## 已映射（真验证）

- 技能文件：`skill.*` / `skill_*`，重读确认文件落盘。
- 实体表 11 类：character / outline / foreshadowing / world_setting /
  timeline / relationship 的 create/update，重读确认记录存在。
- 文件类写：参数带 `path`/`file_path` + `content`/`text` 时，
  写后重读算 sha256 与预期内容比对（CRLF/LF 归一后复比），
  未落盘或哈希不符报验证失败。

## 未映射（明示未验证）

其余写工具返回 `verify_unmapped`：执行成功保留，但结果
`verified=False`、`verification_error` 明示「未验证」，并落
统一事件流 `agent_events`（type=verify_unmapped）审计。
不许静默放行当已验证。

## 逐步补映射

按 verify_unmapped 审计里出现频次排序，逐个补重读核对映射后
从未映射清单移出；补一个、测一个（制造失败能检出）。
