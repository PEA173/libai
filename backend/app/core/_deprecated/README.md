# 归档代码

本目录不参与运行时导入。

## streaming_executor.py

- 原路径：`backend/app/core/streaming_executor.py`
- 状态：**未接线**。`initialize_streaming_tools()` 没有调用点，主链路也没有使用 `StreamingToolExecutor`。
- 归档原因：P1-10 要求“接入或删除”，避免 UI/文档误以为已经支持“边流边执行”。
- 恢复方式：先在 `main.py` 或 assistant loop 明确接线，并补一条“工具在流式解析中执行”的集成测试；不要只把文件移回来。
