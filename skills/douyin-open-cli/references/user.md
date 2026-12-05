# 用户资料、收藏与喜欢

- [user profile](#user-profile)
- [user likes](#user-likes)
- [user favorites](#user-favorites)
- [user mutuals](#user-mutuals)
- [user following](#user-following)
- [user follower-count](#user-follower-count)

## 原始输入与结果约定

本文件包含各命令的用法、快捷参数、完整请求字段及结果处理。`--data` 支持 JSON、`@文件`、`-` stdin：单个 UTF-8 对象，最大 1 MiB，不允许重复键；使用真实 wire 字段名，保留嵌套结构与整数精度，不补快捷默认值。与业务字段 flags 互斥；认证配置由 CLI 管理，header/cookie/path 表是契约说明，不是原始 JSON 字段。隐藏字段及子树、隐藏枚举已排除，未隐藏不代表已获权。

`--dry-run` 只做本地预览，不证明远端成功。写入前确认真实目标及内容，再加 `--yes`；失败也检查服务端 `data`、详细错误及 LogID。超时或结果不确定不能自动重试写入。

## user profile

查询用户资料。

```sh
douyin-open-cli user profile
douyin-open-cli user profile --data '{}'
```

默认发送空业务 body，查询当前授权账号的资料。

复用有效登录。根据真实 UserInfo / user_info 展示相关昵称和资料，不编造身份，不公开整个原始响应或凭据。

<!-- BEGIN GENERATED PARAMETERS user.profile -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--extra` | `string` | 空字符串 | extra |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/user/pack/`；CLI scope：`user.video.list.info`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Extra` | `string` | 可选 | 公开 | 业务扩展字符串 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.profile -->

## user likes

查询喜欢的作品。

```sh
douyin-open-cli user likes --count 10
```

时间单位毫秒，范围 `[MinTime, MaxTime)`，快捷最大时间默认当前时间，Count 范围 1-30。按服务端 Cursor 串行分页，只查询任务需要的页。原始参数不补默认值，应自行提供必要字段。

收藏不是点赞，不能混淆两个列表。有效票据覆盖本次 scope 时直接使用，不因缺无关写权限重新登录。整理实际作品，不公开用户的全部互动记录。

<!-- BEGIN GENERATED PARAMETERS user.likes -->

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

`POST /dy_open_api/v1/doubao/video/like_list/`；CLI scope：`user.video.engagement.records`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Count` | `i32` | 必填 | 公开 | 1–30；过滤后可能少于 Count，不自动补齐 |
| `Extra` | `string` | 可选 | 公开 | 业务扩展字符串 |
| `MaxTime` | `i64` | 必填 | 公开 | 点赞行为时间上界，Unix 毫秒（ms），不包含；须大于实际下界 |
| `MinTime` | `i64` | 可选 | 公开 | 点赞行为时间下界，Unix 毫秒（ms），包含；不传或 0 表示不限制下界 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.likes -->

## user favorites

查询收藏的作品。

```sh
douyin-open-cli user favorites --count 10
```

时间单位微秒，与喜欢列表的毫秒不同；范围 `[MinTime, MaxTime)`，Count 范围 1-30。保持相同单位与范围串行分页。原始参数不补快捷默认值，须提供必要时间和 Count。

展示实际收藏作品，不误称点赞，不默认抓取用户全部收藏。空列表不代表未登录，错误按实际返回和 LogID 解释。

<!-- BEGIN GENERATED PARAMETERS user.favorites -->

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

`POST /dy_open_api/v1/doubao/video/collect_list/`；CLI scope：`user.video.engagement.records`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Count` | `i32` | 必填 | 公开 | 1–30；过滤后可能少于 Count，不自动补齐 |
| `Extra` | `string` | 可选 | 公开 | 业务扩展字符串，缺省保持原行为 |
| `MaxTime` | `i64` | 必填 | 公开 | 收藏行为时间上界，Unix 微秒（µs），包含；必须大于实际下界 |
| `MinTime` | `i64` | 可选 | 公开 | 收藏行为时间下界，Unix 微秒（µs），不包含；不传或传 0 表示不限制下界 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.favorites -->

## user mutuals

查询授权用户的双向关注列表。

```sh
douyin-open-cli user mutuals --count 5 --offset 0
```

只查询本次任务需要的页。使用服务端 `has_more`、`total` 和分页口径判断后续读取，不把请求条数当作实际返回条数。不展示用户的完整关系链。

复用现有设备票据和签名，要求 `friend.list`。CLI 网关方案说明旧接口可从鉴权身份补齐 `open_id`；命令不允许覆盖该身份，不另读取凭据或猜测 open_id。服务端只会返回也授权了同一 `clientKey + friend.list` 的用户；未授权的互关用户会以空对象占位，占总数的部分可能不计入实际可见用户。这是隐私控制，不应绕过。

<!-- BEGIN GENERATED PARAMETERS user.mutuals -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 5 | Maximum users per page (server default 5)；最小值 1；最大值 100000000 |
| `--offset` | `integer` | 0 | Pagination offset；最小值 0 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /friend/list/`；CLI scope：`friend.list`。

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `count` | `i64` | 可选 | 公开 | 每页数量，默认5 max_value=100000000 min_value=1 |
| `offset` | `i64` | 可选 | 公开 | 偏移, 默认0 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.mutuals -->

结果为 `data.list`，同时读取 `data.has_more`、`data.total`。在线 FriendListData 不要求 `data.error_code`；若网关返回该字段或 `extra.error_code`，均检查其值。空列表可有效，HTTP 200 本身不代表成功。服务端原始响应和大整数精度由共享输出保留。

## user following

查询当前授权用户的关注列表。

```sh
douyin-open-cli user following --count 5
douyin-open-cli user following --max-time 1795708800 --min-time 1795622400 --count 5
```

时间窗口为 Unix **秒**：`MaxTime` 上界包含，0 由服务端使用当前时间；`MinTime` 下界不包含，0 表示不限下界。不能套用其他历史接口的毫秒／微秒 Timeline。下一页以返回 `Cursor` 原样作为 `--max-time`，`--min-time` 保持不变，以 `HasMore` 判断是否继续。

查询当前授权账号的关注列表。`--data` 至少给 `Count`、`MaxTime`，可选 `MinTime`、`Extra`；不补快捷默认值。结果 `Users`、`CreateTimeList` 同序，Cursor 为秒，保留原始用户信息与大整数，但不公开完整关系链。

这仅实现列表读取，未实现通知订阅或未经确认的关注类型筛选，不称为完整的“列表及推送通知”工作流。Scope 为 `user.following.list`，真实准入待批量开通后验证。

<!-- BEGIN GENERATED PARAMETERS user.following -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--count` | `integer` | 5 | count；最小值 1；最大值 9223372036854775807 |
| `--max-time` | `integer` | 0 | max-time；最小值 0；最大值 9223372036854775806 |
| `--min-time` | `integer` | 0 | min-time；最小值 0；最大值 9223372036854775806 |
| `--extra` | `string` | 空字符串 | extra |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/user/following_list/`；CLI scope：`user.following.list`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Count` | `i64` | 必填 | 公开 |  |
| `Extra` | `string` | 可选 | 公开 | 业务扩展字符串，缺省保持原行为 |
| `MaxTime` | `i64` | 必填 | 公开 | 关注时间上界，Unix 秒（s），包含；0 使用当前时间；须小于 i64 最大值且大于 MinTime |
| `MinTime` | `i64` | 可选 | 公开 | 关注时间下界，Unix 秒（s），不包含；不传或 0 表示不限制下界 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.following -->

## user follower-count

查询当前授权用户的当前公开粉丝数。

```sh
douyin-open-cli user follower-count
```

不接受日期或目标用户字段；这是当前计数，不是指定日期的历史统计。`--data` 仅接受空对象。结果 `follower_count` 为非负 Int64，0 可有效，不把缺失、null、字符串或业务错误当作 0。Scope 为 `follower.count`，保留原 JSON 精度，真实结果待批量授权后核验。

<!-- BEGIN GENERATED PARAMETERS user.follower-count -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /data/external/user/follower_count/`；CLI scope：`follower.count`。

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS user.follower-count -->
