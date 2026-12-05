# 评论查询、创建与回复

- [comment list](#comment-list)
- [comment reply-list](#comment-reply-list)
- [comment create](#comment-create)
- [comment reply](#comment-reply)

## 原始输入与结果约定

本文件包含各命令的用法、快捷参数、完整请求字段及结果处理。`--data` 支持 JSON、`@文件`、`-` stdin：单个 UTF-8 对象，最大 1 MiB，不允许重复键；使用真实 wire 字段名，保留嵌套结构与整数精度，不补快捷默认值。与业务字段 flags 互斥；认证配置由 CLI 管理，header/cookie/path 表是契约说明，不是原始 JSON 字段。隐藏字段及子树、隐藏枚举已排除，未隐藏不代表已获权。

`--dry-run` 只做本地预览，不证明远端成功。写入前确认真实目标及内容，再加 `--yes`；失败也检查服务端 `data`、详细错误及 LogID。超时或结果不确定不能自动重试写入。

## comment list

查询作品评论。

```sh
douyin-open-cli comment list --video-id ID --page-size 20 --page-token 0
```

页大小 1-50，游标是非负数字字符串。使用实际作品 ID，不根据昵称或相似文案猜测目标。串行翻页，仅获取完成任务所需结果；保留实际评论 ID、正文及回复关系供后续确认。

这是查询，不发布评论。空列表不代表未授权；错误按服务端原文与 LogID 处理，不自动重登。原始 JSON 字段及完整结构见本文件下方。

<!-- BEGIN GENERATED PARAMETERS comment.list -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--video-id` | `string` | 空字符串 | Video ID |
| `--data` | `string` | 空字符串 | Complete OpenAPI parameters (JSON, @FILE or -) |
| `--page-size` | `integer` | 20 | Items per page (1-50) |
| `--page-token` | `string` | 0 | Numeric pagination cursor |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/comment/comment_list/`；CLI scope：`user.video.list.info`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Count` | `i64` | 必填 | 公开 | 获取条数（一次不能超过50条 |
| `Cursor` | `i64` | 必填 | 公开 | 偏移 |
| `ItemId` | `i64` | 必填 | 公开 | 视频id |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS comment.list -->

## comment reply-list

查询评论的回复。

```sh
douyin-open-cli comment reply-list --video-id ID --comment-id ID --page-size 20 --page-token 0
```

作品和父评论必须来自真实查询或用户明确提供的信息，不猜 ID。页大小 1-50，游标为非负数字字符串，按返回分页。向用户展示相关回复及层级，不擅自发布或回复。

<!-- BEGIN GENERATED PARAMETERS comment.reply-list -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--video-id` | `string` | 空字符串 | Video ID |
| `--data` | `string` | 空字符串 | Complete OpenAPI parameters (JSON, @FILE or -) |
| `--comment-id` | `string` | 空字符串 | Comment ID |
| `--page-size` | `integer` | 20 | Items per page (1-50) |
| `--page-token` | `string` | 0 | Numeric pagination cursor |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/v1/doubao/comment/reply_list/`；CLI scope：`user.video.list.info`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `CommentId` | `i64` | 必填 | 公开 | CommentId |
| `Count` | `i64` | 必填 | 公开 |  |
| `Cursor` | `i64` | 必填 | 公开 |  |
| `ItemId` | `i64` | 必填 | 公开 | ItemId |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS comment.reply-list -->

## comment create

创建评论。

```sh
douyin-open-cli comment create --video-id ID --text '用户确认的评论' --yes
douyin-open-cli comment create --video-id ID --text-file PATH --yes
douyin-open-cli comment create --data @comment.json --yes
```

创建前展示实际作品和最终正文，取得用户对这份内容的确认。只是代拟评论时不能发送。`--text` 与 `--text-file` 互斥，后者支持 `-` stdin；原始输入不能与业务字段混用。

快捷 create 创建一级评论；回复已有评论用 comment reply，不能臆造不存在的 comment-id flag。原始请求的 ReplyId / ReplyToReplyId 按真实回复关系填写，不猜 ID。AI 分身评论是另一组命令，不与普通评论混用。

纯文本评论优先使用 `--text` 或 `--text-file`，无需构造 `TextExtras`。缺少必填字段时先修正参数，不重复发送写请求。

明确成功说“运行成功，已为你提交评论”，可复述实际正文；响应未给 ID 时不编造。提交成功不等于评论已通过审核或公开可见。失败检查服务端 data 与 LogID；超时或 WRITE_OUTCOME_UNKNOWN 先核对实际评论，不自动重复发布。

<!-- BEGIN GENERATED PARAMETERS comment.create -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--video-id` | `string` | 空字符串 | Video ID |
| `--data` | `string` | 空字符串 | Complete OpenAPI parameters (JSON, @FILE or -) |
| `--text` | `string` | 空字符串 | Comment text |
| `--text-file` | `string` | 空字符串 | UTF-8 text file or - for stdin |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/aweme/v1/comment/publish/`；CLI scope：`douyin_comment_write`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `ItemId` | `i64` | 必填 | 公开 |  |
| `ReplyId` | `i64` | 可选 | 公开 | 如果发布的是一条回复, 则这里填被回复的一级评论id |
| `ReplyToReplyId` | `i64` | 可选 | 公开 | 如果发布的回复的回复, 则这里填被回复的回复id |
| `Text` | `string` | 可选 | 公开 |  |
| `TextExtras` | `list` | 可选 | 公开 | 富文本 |
| `TextExtras[]` | `object` | 必填 | 公开 |  |
| `TextExtras[].AwemeId` | `string` | 可选 | 公开 |  |
| `TextExtras[].ConversationId` | `string` | 可选 | 公开 |  |
| `TextExtras[].DrawId` | `i64` | 可选 | 公开 |  |
| `TextExtras[].End` | `i32` | 必填 | 公开 |  |
| `TextExtras[].HashtagId` | `string` | 必填 | 公开 |  |
| `TextExtras[].HashtagName` | `string` | 必填 | 公开 |  |
| `TextExtras[].IsCommerce` | `bool` | 必填 | 公开 |  |
| `TextExtras[].MusicId` | `i64` | 可选 | 公开 |  |
| `TextExtras[].SecUid` | `string` | 可选 | 公开 |  |
| `TextExtras[].Start` | `i32` | 必填 | 公开 |  |
| `TextExtras[].SubType` | `i32` | 可选 | 公开 |  |
| `TextExtras[].Type` | `integer` | 必填 | 公开 |  0=UserText（） 1=ChallengeText（） 2=ForwardUserText（） 3=ReplyUserText（） 4=StickerText（） 5=SearchText（） 6=MusicText（） 9=DrawText（） 10=DrawFinish（） 16=GroupText（） 18=TimeText（） |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS comment.create -->

## comment reply

回复评论。

```sh
douyin-open-cli comment reply --video-id ID --comment-id ID --text '用户确认的回复' --yes
douyin-open-cli comment reply --video-id ID --comment-id ID --text-file PATH --yes
douyin-open-cli comment reply --data @reply.json --yes
```

先核实作品、目标评论和层级，向用户展示实际回复正文，获得确认再发。不能只根据昵称猜评论 ID。`--text` 和 `--text-file` 互斥，文件参数支持 stdin；原始 JSON 与快捷业务字段互斥。

一级评论回复用真实 ReplyId；回复评论的回复时按接口的 ReplyToReplyId 关系填写完整原始请求，不把父评论和子回复混为一谈。AI 分身回评不使用这个命令。

明确成功说“运行成功，已为你提交回复”，可复述实际正文和回复目标，不编造缺失的评论 ID。提交成功不等于回复已通过审核或公开可见。错误读取服务端响应和 LogID；超时或结果不确定先核对，不自动重复回复。

<!-- BEGIN GENERATED PARAMETERS comment.reply -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--video-id` | `string` | 空字符串 | Video ID |
| `--data` | `string` | 空字符串 | Complete OpenAPI parameters (JSON, @FILE or -) |
| `--comment-id` | `string` | 空字符串 | Comment ID |
| `--text` | `string` | 空字符串 | Comment text |
| `--text-file` | `string` | 空字符串 | UTF-8 text file or - for stdin |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /dy_open_api/aweme/v1/comment/publish/`；CLI scope：`douyin_comment_write`。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `ItemId` | `i64` | 必填 | 公开 |  |
| `ReplyId` | `i64` | 可选 | 公开 | 如果发布的是一条回复, 则这里填被回复的一级评论id |
| `ReplyToReplyId` | `i64` | 可选 | 公开 | 如果发布的回复的回复, 则这里填被回复的回复id |
| `Text` | `string` | 可选 | 公开 |  |
| `TextExtras` | `list` | 可选 | 公开 | 富文本 |
| `TextExtras[]` | `object` | 必填 | 公开 |  |
| `TextExtras[].AwemeId` | `string` | 可选 | 公开 |  |
| `TextExtras[].ConversationId` | `string` | 可选 | 公开 |  |
| `TextExtras[].DrawId` | `i64` | 可选 | 公开 |  |
| `TextExtras[].End` | `i32` | 必填 | 公开 |  |
| `TextExtras[].HashtagId` | `string` | 必填 | 公开 |  |
| `TextExtras[].HashtagName` | `string` | 必填 | 公开 |  |
| `TextExtras[].IsCommerce` | `bool` | 必填 | 公开 |  |
| `TextExtras[].MusicId` | `i64` | 可选 | 公开 |  |
| `TextExtras[].SecUid` | `string` | 可选 | 公开 |  |
| `TextExtras[].Start` | `i32` | 必填 | 公开 |  |
| `TextExtras[].SubType` | `i32` | 可选 | 公开 |  |
| `TextExtras[].Type` | `integer` | 必填 | 公开 |  0=UserText（） 1=ChallengeText（） 2=ForwardUserText（） 3=ReplyUserText（） 4=StickerText（） 5=SearchText（） 6=MusicText（） 9=DrawText（） 10=DrawFinish（） 16=GroupText（） 18=TimeText（） |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS comment.reply -->
