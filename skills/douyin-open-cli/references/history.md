# 观看与互动历史

- [history video](#history-video)
- [history live](#history-live)
- [history comment](#history-comment)
- [history search](#history-search)

## 原始输入与结果约定

本文件包含各命令的用法、快捷参数、完整请求字段及结果处理。`--data` 支持 JSON、`@文件`、`-` stdin：单个 UTF-8 对象，最大 1 MiB，不允许重复键；使用真实 wire 字段名，保留嵌套结构与整数精度，不补快捷默认值。与业务字段 flags 互斥；认证配置由 CLI 管理，header/cookie/path 表是契约说明，不是原始 JSON 字段。隐藏字段及子树、隐藏枚举已排除，未隐藏不代表已获权。

`--dry-run` 只做本地预览，不证明远端成功。写入前确认真实目标及内容，再加 `--yes`；失败也检查服务端 `data`、详细错误及 LogID。超时或结果不确定不能自动重试写入。

## history video

查询视频观看历史。

```sh
douyin-open-cli history video --count 20
```

时间单位毫秒，范围 `[MinTime, MaxTime)`，Count 范围 1-30。保留相同下界和服务端游标串行分页，只读取当前任务需要的页；不得请求超上限后因参数错误重新授权。

需要 user.video.engagement.records；有效票据已覆盖时直接查询，不因缺分身或投稿范围请码。结果为空不代表未登录。历史及用户标识是个人数据，只展示相关摘要。

<!-- BEGIN GENERATED PARAMETERS history.video -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 20 | count；最小值 1；最大值 30 |
| `--min-time` | `integer` | 0 | Inclusive lower timestamp；最小值 0；最大值 9223372036854775807 |
| `--max-time` | `integer` | 0 | Exclusive upper timestamp (defaults to now)；最小值 0；最大值 9223372036854775807 |
| `--extra` | `string` | 空字符串 | extra |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/video/view_list/`；CLI scope：`user.video.engagement.records`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Count` | `i32` | 必填 | 公开 | 1–30；过滤后可能少于 Count，不自动补齐 |
| `Extra` | `string` | 可选 | 公开 | 业务扩展字符串，缺省保持原行为 |
| `MaxTime` | `i64` | 必填 | 公开 | 观看行为时间上界，Unix 毫秒（ms），包含；必须大于实际下界 |
| `MinTime` | `i64` | 可选 | 公开 | 观看行为时间下界，Unix 毫秒（ms），不包含；不传或传 0 表示不限制下界 实际范围仍受观看历史权限变更时间、清空时间约束 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS history.video -->

## history live

查询直播观看历史。

```sh
douyin-open-cli history live --count 20 --cursor 0
```

Count 范围 1-20，cursor 为非负 int64；按实际返回游标串行分页，不编造直播间 ID 或已观看事实。仅查询用户需要的记录，直播观看历史不能公开传播。错误检查原始响应和 LogID，超范围是参数问题，不自动重新登录。

<!-- BEGIN GENERATED PARAMETERS history.live -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 20 | count；最小值 1；最大值 20 |
| `--cursor` | `integer` | 0 | cursor；最小值 0；最大值 9223372036854775807 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/live/watch_record/`；CLI scope：`user.live.view.history`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `AfterCursor` | `i64` | 可选 | 公开 | 查询 cursor 以后的记录 |
| `AppContext` | `object` | 可选 | 公开 |  |
| `AppContext.DevicePlatform` | `string` | 可选 | 公开 | 取值 android/iphone/openHarmony 等 |
| `AppContext.From` | `string` | 可选 | 公开 | 标识流量来源，小花是 xiaohua |
| `AppContext.VersionCode` | `i64` | 可选 | 公开 |  |
| `Count` | `i64` | 必填 | 公开 | 需要几条记录，最大值 20 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS history.live -->

## history comment

查询评论历史。

```sh
douyin-open-cli history comment --start-time T --end-time T
```

快捷方式需要非负起止时间，结束必须大于开始。时间单位尚待接口负责人确认，不能按其它历史接口的秒或毫秒自行推断。下方是字段类型清单，不证明所有时间参数语义都已验证。

按实际评论记录整理作品与正文，不默认全量导出用户历史。使用范围应以当前授权和真实返回为准。错误展示原因和 LogID，不把空记录当未登录。

<!-- BEGIN GENERATED PARAMETERS history.comment -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 20 | count；最小值 1；最大值 2147483647 |
| `--start-time` | `integer` | 0 | start-time；最小值 0；最大值 9223372036854775807 |
| `--end-time` | `integer` | 0 | end-time；最小值 0；最大值 9223372036854775807 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/video/comment_list/`；CLI scope：`user.video.engagement.records`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `AbParam` | `object` | 可选 | 公开 |  |
| `AbParam.AbVer` | `object` | 必填 | 公开 |  0=V1（） 1=V2（） 3=V3（该版本不存在，预留） |
| `AbParam.ClientParameters` | `string` | 可选 | 公开 |  |
| `AbParam.ClientVersionNames` | `string` | 可选 | 公开 |  |
| `AbParam.NsClientParameters` | `map` | 可选 | 公开 |  |
| `AbParam.NsClientParameters._key` | `string` | 必填 | 公开 |  |
| `AbParam.NsClientParameters._val` | `binary` | 必填 | 公开 |  |
| `AbParam.NsParameters` | `map` | 可选 | 公开 |  |
| `AbParam.NsParameters._key` | `string` | 必填 | 公开 |  |
| `AbParam.NsParameters._val` | `binary` | 必填 | 公开 |  |
| `AbParam.Parameters` | `string` | 可选 | 公开 |  |
| `AbParam.RequestData` | `binary` | 可选 | 公开 | 内部保留字段，业务伙伴请勿使用； 用于向未来拓展更多可能的优化方案，包括但不限于：透传 request 和 vidList 等信息； |
| `AbParam.ReservedWord` | `i64` | 可选 | 公开 | 保留字，SDK 会以 const 的模式约束这个值的具体含义 在满足兼容性和上下一致性的同时，可以表达 63 种状态值 |
| `AbParam.TranClientParameters` | `map` | 可选 | 公开 |  |
| `AbParam.TranClientParameters._key` | `string` | 必填 | 公开 |  |
| `AbParam.TranClientParameters._val` | `binary` | 必填 | 公开 |  |
| `AbParam.TranParameters` | `map` | 可选 | 公开 | 过渡期参数； 用来解决 old abparam 大多数情况必然被 unmarshal 的性能问题 |
| `AbParam.TranParameters._key` | `string` | 必填 | 公开 |  |
| `AbParam.TranParameters._val` | `binary` | 必填 | 公开 |  |
| `AbParam.VersionNames` | `string` | 可选 | 公开 | 强烈不建议使用的参数 只是为了兼容可能存在的业务正好使用了 vid 并且还接入 SDK 的服务； 在 SDK 内部会通过一些监控手段做到耕细粒度的监控； |
| `Count` | `i32` | 必填 | 公开 |  |
| `EndTime` | `i64` | 必填 | 公开 |  |
| `StartTime` | `i64` | 必填 | 公开 |  |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS history.comment -->

## history search

查询搜索历史词。

```sh
douyin-open-cli history search --start-time SEC --end-time SEC
```

这是当前授权账号的搜索历史，不是综合搜索。起止时间单位秒，结束必须大于开始。

例如查询最近七天时，在 macOS/Linux shell 中用当前时间计算同一范围，不要把毫秒时间戳直接传入：

```sh
end=$(date +%s)
start=$((end - 7 * 24 * 60 * 60))
douyin-open-cli history search --start-time "$start" --end-time "$end"
```

Windows PowerShell 可用 `$end = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()`，再以 `$start = $end - 7 * 24 * 60 * 60` 计算。用户指定日期时按用户时区转换，确保结束时间晚于开始时间；参数错误先检查范围和单位，不重新登录。

读取 user_history_words / next_cursor / has_more，仅展示完成任务需要的词和时间，不传播用户完整搜索历史。按服务端真实 code 判断结果和 LogID，不因一般参数错误重新授权。

<!-- BEGIN GENERATED PARAMETERS history.search -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 20 | count；最小值 1；最大值 2147483647 |
| `--start-time` | `integer` | 0 | start-time；最小值 0；最大值 9223372036854775807 |
| `--end-time` | `integer` | 0 | end-time；最小值 0；最大值 9223372036854775807 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/search/query_list/`；CLI scope：`user.serach.history_words`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `caller` | `string` | 可选 | 公开 |  |
| `cursor` | `map` | 可选 | 公开 |  |
| `cursor._key` | `i64` | 必填 | 公开 |  |
| `cursor._val` | `i64` | 必填 | 公开 |  |
| `end_time_sec` | `i64` | 必填 | 公开 | 查询结束时间，Unix 秒级时间戳，闭区间。 |
| `limit_per_user` | `i32` | 可选 | 公开 |  |
| `query_reason` | `string` | 可选 | 公开 |  |
| `start_time_sec` | `i64` | 必填 | 公开 | 查询起始时间，Unix 秒级时间戳，闭区间。 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS history.search -->
