# V3 内容与用户搜索

- [search all](#search-all)
- [search video](#search-video)
- [search image-text](#search-image-text)
- [search users](#search-users)
- [search vision](#search-vision)

使用当前 CLI 的设备票据和共享签名，不另要求用户填写 token。登记 scope 不代表获得服务端准入；当前线路仍需真实验证，不能把 client_token 文档直接套成设备票据已可用的证明。

每次只取所需页数。后续页使用响应的 `cursor` 和首刷的 `search_id`，以 `has_more` 判断是否继续。`count` 在线契约为 i32，实际条数上限由服务端决定，不声明未经确认的 30 条上限。

`--data` 使用真实 query 字段名；不补快捷默认值，需显式给 `keyword` 和 `count`，图文还需 `content_type:2`。支持内联 JSON、文件与 stdin，不能与快捷字段参数混用；登录用户身份和设备标识由 CLI 自动提供，不从业务 JSON 传入。图搜的其他公开设备属性必须提供真实值。`--dry-run` 不代表业务成功。

## search all

综合搜索（仅 V3）。

```sh
douyin-open-cli search all --keyword 美食 --count 5
douyin-open-cli search all --keyword 美食 --publish-time 7 --sort-type 1
```

返回 `result`，其中可能含作品及直播信息，保留各项真实 `type`，不当作全部视频。排序和时间窗口的值见参数说明；时长筛选使用 `--duration '1~5'` 等服务端原值。

检查服务端业务错误与分页字段；无更多结果时，响应可省略 `result`，不制造虚假作品。原始响应及大整数由共享输出保留。

<!-- BEGIN GENERATED PARAMETERS search.all -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--keyword` | `string` | - | 必填（使用字段参数时）；Search keyword |
| `--count` | `integer` | 5 | Maximum results per page; actual limit is set by the service；最小值 1；最大值 2147483647 |
| `--cursor` | `integer` | 0 | Next cursor returned by the previous page；最小值 0；最大值 9223372036854775807 |
| `--search-id` | `string` | 空字符串 | Search ID returned by the first page; required for subsequent pages |
| `--sort-type` | `integer` | 0 | Sort order: 0=relevance, 1=likes, 2=newest；最小值 0；最大值 2 |
| `--publish-time` | `integer` | 0 | Publish window: 0=any, 1=one day, 7=seven days, 180=half a year；最小值 0；最大值 180 |
| `--duration` | `string` | 空字符串 | Duration filter: empty=any, 0=under one minute, 1~5=one to five minutes, 5~10000=over five minutes |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /dy_open_api/v3/search/dy/`；CLI scope：`aweme.dy.search_v3`。

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `count` | `i32` | 必填 | 公开 | 每页数量 |
| `cursor` | `i64` | 可选 | 公开 | 分页游标, 第一页请求cursor是0, response中会返回下一页请求用到的cursor, 同时response还会返回has_more来表明是否有更多的数据。 |
| `filter_duration` | `string` | 可选 | 公开 | 视频时长：空字符串=不限；0=一分钟以内；1~5=一分钟到五分钟；5~10000=5分钟以上 |
| `keyword` | `string` | 必填 | 公开 | 关键词 |
| `publish_time` | `i32` | 可选 | 公开 | 发布时间：0=不限；1=一天内；7=七天内；180=半年内 |
| `search_id` | `string` | 可选 | 公开 | 首刷不需要，但是往下滑触发loadmore需要带上第一刷返回的search_id |
| `sort_type` | `i32` | 可选 | 公开 | 排序方式：0=综合排序；1=最多点赞；2=最新发布 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS search.all -->

## search video

视频搜索（仅 V3），与产品的视频内容文本场景共用同一接口。

```sh
douyin-open-cli search video --keyword 美食 --count 5
douyin-open-cli search video --keyword 美食 --publish-time 7 --sort-type 2
```

设备身份由共享请求流程读取当前 PC SDK 的有效身份，不恢复历史固定值，也不开放身份覆盖 flag。预览只显示占位符；实际请求前解析，SDK 身份不可用时不发送搜索请求，不以本地预览证明远端接受。

返回 `video_list` 和分页字段，`high_quality_text` 原样保留；作品 ID、标题、封面、发布时间、作者及互动数据以真实响应为准，不补造缺失计数。该 V3 请求契约不支持时长筛选，不借用综合搜索的 `filter_duration`。

需要作品文本时，先检查结果是否已有可用的 `high_quality_text`，不为已返回文本的作品重复调用 `video text`。按实际需求使用较小的 `count`，例如 5；服务端返回 `invalid count` 时记录 LogID 并检查输入，不猜测服务端上限或原样重复请求。

<!-- BEGIN GENERATED PARAMETERS search.video -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--keyword` | `string` | - | 必填（使用字段参数时）；Search keyword |
| `--count` | `integer` | 5 | Maximum results per page; actual limit is set by the service；最小值 1；最大值 2147483647 |
| `--cursor` | `integer` | 0 | Next cursor returned by the previous page；最小值 0；最大值 9223372036854775807 |
| `--search-id` | `string` | 空字符串 | Search ID returned by the first page; required for subsequent pages |
| `--sort-type` | `integer` | 0 | Sort order: 0=relevance, 1=likes, 2=newest；最小值 0；最大值 2 |
| `--publish-time` | `integer` | 0 | Publish window: 0=any, 1=one day, 7=seven days, 180=half a year；最小值 0；最大值 180 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /dy_open_api/v3/search/video/`；CLI scope：`aweme.dy.video_search_v3`。

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `count` | `i32` | 必填 | 公开 | 每页数量 |
| `cursor` | `i64` | 可选 | 公开 | 分页游标, 第一页请求cursor是0, response中会返回下一页请求用到的cursor, 同时response还会返回has_more来表明是否有更多的数据。 |
| `keyword` | `string` | 必填 | 公开 | 关键词 |
| `publish_time` | `i32` | 可选 | 公开 | 发布时间：0=不限；1=一天内；7=七天内；180=半年内 |
| `search_id` | `string` | 可选 | 公开 | 首刷不需要，但是往下滑触发loadmore需要带上第一刷返回的search_id |
| `sort_type` | `i32` | 可选 | 公开 | 排序方式：0=综合排序；1=最多点赞；2=最新发布 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS search.video -->

## search image-text

搜索图文作品（V3 experience），快捷参数默认 `content_type=2`，只接受 2。

```sh
douyin-open-cli search image-text --keyword 美食 --count 5
douyin-open-cli search image-text --data '{"keyword":"美食","count":5,"content_type":2}'
```

返回搜索结果数组 `data` 和分页字段。`high_quality_text` 是服务端提供的内容文本，不是 CLI 另行生成的总结。在线契约没有发布时间、头像和完整互动计数，不能称为已完整满足产品的图文总结场景；本命令仅映射普通图文搜索。

该接口未声明发布时间或时长筛选，不借用综合搜索参数。设备字段由 CLI 管理，不暴露配置覆盖。

<!-- BEGIN GENERATED PARAMETERS search.image-text -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--keyword` | `string` | - | 必填（使用字段参数时）；Search keyword |
| `--count` | `integer` | 5 | Maximum results per page; actual limit is set by the service；最小值 1；最大值 2147483647 |
| `--cursor` | `integer` | 0 | Next cursor returned by the previous page；最小值 0；最大值 9223372036854775807 |
| `--search-id` | `string` | 空字符串 | Search ID returned by the first page; required for subsequent pages |
| `--sort-type` | `integer` | 0 | Sort order: 0=relevance, 1=likes, 2=newest；最小值 0；最大值 2 |
| `--content-type` | `integer` | 2 | Image-text posts only (fixed at 2)；最小值 2；最大值 2 |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /dy_open_api/v3/search/experience/`；CLI scope：`aweme.experience.search_v3`。

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content_type` | `i32` | 可选 | 公开 | 内容体裁：1=视频；2=图文 |
| `count` | `i32` | 必填 | 公开 | 每页最大数量 |
| `cursor` | `i64` | 可选 | 公开 | 分页游标, 第一页请求cursor是0, response中会返回下一页请求用到的cursor, 同时response还会返回has_more来表明是否有更多的数据。 |
| `keyword` | `string` | 必填 | 公开 | 关键词 |
| `search_id` | `string` | 可选 | 公开 | 搜索ID，首刷不需要，但是往下滑触发loadmore需要带上第一刷返回的search_id |
| `sort_type` | `i32` | 可选 | 公开 | 排序方式：0=综合排序；1=最多点赞；2=最新发布 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS search.image-text -->

## search users

搜索用户（仅 V3）。

```sh
douyin-open-cli search users --keyword 抖音开放平台 --count 5
```

返回 `result` 和分页信息，昵称、头像、简介和计数以真实响应为准。`--filter` 原样传入服务定义的 `search_filter_value`；未确认筛选字符串语法，不制造年龄、地域等快捷过滤。

API/Scope 在线不等于能力绑定已准入；权限错误需要实际开通，不回退旧版、不绕过 scope。查询结果可能包含个人信息，默认不在对话中粘贴整段用户列表。

<!-- BEGIN GENERATED PARAMETERS search.users -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--keyword` | `string` | - | 必填（使用字段参数时）；Search keyword |
| `--count` | `integer` | 5 | Maximum results per page; actual limit is set by the service；最小值 1；最大值 2147483647 |
| `--cursor` | `integer` | 0 | Next cursor returned by the previous page；最小值 0；最大值 9223372036854775807 |
| `--search-id` | `string` | 空字符串 | Search ID returned by the first page; required for subsequent pages |
| `--filter` | `string` | 空字符串 | Service-defined user search filter string |
| `--data` | `string` | 空字符串 | 完整业务参数：JSON、@FILE 或 -；与字段参数互斥 |
| `--output` | `string` | json | 输出格式，只支持 json |
| `--dry-run` | `boolean` | false | 本地预览，不发送请求 |
| `--debug` | `boolean` | false | 输出脱敏 curl |
| `--yes` | `boolean` | false | 确认写操作 |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /dy_open_api/v3/search/discover/`；CLI scope：`aweme.discover.search_v3`。

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `count` | `i32` | 必填 | 公开 | 每页数量 |
| `cursor` | `i64` | 可选 | 公开 | 分页游标, 第一页请求cursor是0, response中会返回下一页请求用到的cursor, 同时response还会返回has_more来表明是否有更多的数据。 |
| `keyword` | `string` | 必填 | 公开 | 关键词 |
| `search_filter_value` | `string` | 可选 | 公开 |  |
| `search_id` | `string` | 可选 | 公开 | 首刷不需要，但是往下滑触发loadmore需要带上第一刷返回的search_id |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS search.users -->

## search vision

使用图片进行 V3 搜索，请求使用 GET 和 multipart。

```sh
douyin-open-cli search vision --image /absolute/path/image.png --device-context REAL_DEVICE_CONTEXT_JSON
```

`--device-context` 是真实移动设备公开属性的 JSON 对象，支持内联、文件或 stdin。必须提供参数表中的 `device_brand`、`ac`、`host_abi`、`device_type`、`is_android_fold`、`os_version`、`os_api`、`resolution`、`is_android_pad`、`language`、`os`、`cpu_support64`、`device_platform`、`dpi`。不要套用 Mac 信息、示例机型或猜值；缺少时命令报错，不发送图片。

设备身份由 CLI 自动读取当前 PC SDK；`ts`、`_rticket` 缺省取本次请求真实秒／毫秒时间戳。它们与签名时间戳不是同一字段。真实移动设备上下文与 PC 身份的组合是否被接口接受仍待联调，不能保证只申请 scope 就足够。

先确认用户确有可使用的真实移动设备上下文和本地图片；缺任一条件时说明当前无法执行，不推测设备字段、不重复尝试同一无效参数，也不声称图片搜索已经可用。

`--data` 是单个对象：`image` 填本地文件路径，其他字段使用真实公开 query 名，不能与 `--image` 或 `--device-context` 混用。CLI 读取文件流作为 multipart 的 image 二进制，不将路径字符串发给服务端。图片须为非空普通文件，大小上限与服务端一致为 5 MiB。

复用共享路由限制、scope 检查、签名、错误诊断和响应捕获。默认读取，不发布图片或作品；没有实际授权时不进行真实图搜测试。结果为 `business_data` 及 `log` 等字段，原始业务数据和搜索 ID 不改写，空数组可有效，只有空对象不能算成功。

<!-- BEGIN GENERATED PARAMETERS search.vision -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--image` | `string` | 空字符串 | Local image file |
| `--device-context` | `string` | 空字符串 | JSON object of real mobile device fields (JSON, @FILE or -) |
| `--data` | `string` | 空字符串 | Complete public fields, with image as a local path (JSON, @FILE or -) |
| `--debug` | `boolean` | false | Print redacted request diagnostics |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`GET /api/douyin/v3/search/vision_geneal/`；CLI scope：`vision.search_v3`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `image` | `binary` | 必填 | 公开 | 上传要搜索的图片 |

#### query

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `_rticket` | `string` | 必填 | 公开 | 请求后处理能通参数的时间戳 13位时间戳 |
| `ac` | `string` | 必填 | 公开 | 网络类型,3g,4g,5g,wifi |
| `cpu_support64` | `string` | 必填 | 公开 | 是否支持64位so， TRUE,FALSE |
| `device_brand` | `string` | 必填 | 公开 | 设备品牌，oppo |
| `device_platform` | `string` | 必填 | 公开 | 平台 android, ios |
| `device_type` | `string` | 必填 | 公开 | 设备类型,机型，V2309A |
| `dpi` | `string` | 必填 | 公开 | 屏幕密度 |
| `host_abi` | `string` | 必填 | 公开 | abi信息，arm64-v8a |
| `is_android_fold` | `string` | 必填 | 公开 | 是否是折叠屏 0，1 |
| `is_android_pad` | `string` | 必填 | 公开 | 是否是安卓平板0，1 |
| `language` | `string` | 必填 | 公开 | 手机语言 zh |
| `os` | `string` | 必填 | 公开 | 操作系统android, ios |
| `os_api` | `string` | 必填 | 公开 | 手机SDK版本 |
| `os_version` | `string` | 必填 | 公开 | 用户可视的手机版本 |
| `resolution` | `string` | 必填 | 公开 | 屏幕分辨率 1260*2680 |
| `ts` | `string` | 必填 | 公开 | 时间戳 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Content-Type` | `string` | 必填 | 公开 | 固定值"multipart/form-data" |

<!-- END GENERATED PARAMETERS search.vision -->
