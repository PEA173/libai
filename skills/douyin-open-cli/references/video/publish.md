# 视频上传与投稿

- [video upload](#video-upload)
- [video upload-image](#video-upload-image)
- [video publish](#video-publish)

## 原始输入与结果约定

本文件包含各命令的用法、快捷参数、完整请求字段及结果处理。`--data` 支持 JSON、`@文件`、`-` stdin：单个 UTF-8 对象，最大 1 MiB，不允许重复键；使用真实 wire 字段名，保留嵌套结构与整数精度，不补快捷默认值。与业务字段 flags 互斥；认证配置由 CLI 管理，header/cookie/path 表是契约说明，不是原始 JSON 字段。隐藏字段及子树、隐藏枚举已排除，未隐藏不代表已获权。

`--dry-run` 只做本地预览，不证明远端成功。写入前确认真实目标及内容，再加 `--yes`；失败也检查服务端 `data`、详细错误及 LogID。超时或结果不确定不能自动重试写入。

## video upload

上传视频。

```sh
douyin-open-cli video upload --file PATH --yes
douyin-open-cli video upload --data '{"video":"/absolute/path/video.mov"}' --yes
```

上传是远端写操作，先核实用户选择的实际文件并取得上传确认。只上传时不要顺带投稿。`--file` 读取本地普通媒体文件；原始参数只接受 `video` 本地路径，不能与 `--file` 混用。CLI 发送 multipart 文件内容，不把 JSON 或路径字符串当视频二进制。

`--retries` 范围 0-3、默认 2，只重试尚未传输请求的失败；发送后超时或结果不确定不能盲目重传。预览只检查本地文件，不证明远端可接受大小、格式或权限。

成功返回加密的 `video_id`，用于 [video publish](#video-publish)，不是作品 ID。说“上传成功”，不要误说已投稿。失败读取服务端原文和 LogID，超时读取具体诊断并先确认是否已上传。

<!-- BEGIN GENERATED PARAMETERS video.upload -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--file` | `string` | 空字符串 | Video file |
| `--retries` | `integer` | 2 | Upload retries before transmission (0-3) |
| `--debug` | `boolean` | false | Print redacted request diagnostics |
| `--data` | `string` | 空字符串 | OpenAPI parameters (JSON, @FILE or -) |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /api/douyin/v1/video/upload_video/`；CLI scope：`video.create`。

接口可用性以实际授权为准。

`--data '{"video":"/absolute/path/video.mov"}'`：`video` 为本地文件路径，CLI 读取文件并发送 multipart，不把路径字符串当作服务端二进制内容。仍支持 `--file`，两者不可混用。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `video` | `binary` | 必填 | 公开 | 视频文件 |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `Content-Type` | `string` | 必填 | 公开 | 固定值"multipart/form-data" |

<!-- END GENERATED PARAMETERS video.upload -->

## video upload-image

上传图片，用于视频自定义封面。用户确认实际图片后执行：

```sh
douyin-open-cli video upload-image --file /absolute/path/cover.webp --yes
douyin-open-cli video upload-image --data '{"image":"/absolute/path/cover.webp"}' --yes
```

支持 `--file`、`--data JSON|@FILE|-`、`--debug`、`--dry-run`、`--output json`、`--yes`。`--file` 与 `--data` 互斥，原始 JSON 只接受 `image` 本地文件路径。CLI 流式发送 multipart 文件内容，不发送路径文本；文件必须非空且不超过 300 MiB，实际图片格式及审核由服务端校验。不会自动重试图片上传。

成功返回 `image_id`、`width`、`height`；完整服务端回复和 LogID 保留在 `data.http_responses`。图片上传成功不代表视频已发布。失败或响应不完整时保留服务端内容，不盲目重传。

<!-- BEGIN GENERATED PARAMETERS video.upload-image -->

### 命令参数

| 参数 | 类型 | 默认值 | 用途 |
| --- | --- | --- | --- |
| `--file` | string | 空 | 本地图片路径 |
| `--data` | string | 空 | 完整参数 JSON、@FILE 或 -；只接受 image 字段 |
| `--debug` | boolean | false | 脱敏请求诊断 |
| `--dry-run` | boolean | false | 本地预览，不上传 |
| `--yes` | boolean | false | 确认真实上传 |
| `--output` | string | json | JSON 输出 |

### 完整公开请求字段

`POST /api/douyin/v1/video/upload_image/`；CLI scope 为 `video.create`。

| 位置 | 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- | --- |
| body | `image` | binary | 必填 | 图片文件的 multipart 二进制内容 |
| header | `Content-Type` | string | 必填 | multipart/form-data，boundary 由 CLI 生成 |
| query | `open_id` | string | 自动处理 | CLI 使用登录身份，无需用户传入；实际调用以接口响应为准 |

响应 `data.image` 包含 `image_id:string`、`width:i32`、`height:i32`。

<!-- END GENERATED PARAMETERS video.upload-image -->

封面投稿需先上传图片和视频，再使用真实返回值：

```sh
douyin-open-cli video publish --data '{"video_id":"上传返回的媒体ID","text":"用户确认的标题","custom_cover_image_url":"图片上传返回的image_id"}' --yes
```

`custom_cover_image_url` 不接受普通图片 URL 或本地路径。上传图片、视频和正式投稿均为独立写入步骤，用户必须确认素材、标题和封面；任何一步结果不确定时停止后续投稿并保留已获得的 ID。

## video publish

投稿。

```sh
douyin-open-cli video publish --file PATH --title '用户确认的最终文案' --yes
douyin-open-cli video publish --video-id VIDEO_ID --title '用户确认的最终文案' --yes
douyin-open-cli video publish --data @publish.json --yes
```

### 先展示方案，再等待确认

用户指定附件时只使用该文件。投稿前列出实际文件名、大小、可核验的时长或缩略图、目标授权账号、最终完整文案、封面和可见范围，以及是否已知重复。无法核验的内容明确说明，不能编造昵称、自动封面或排重结果。

展示后问“确认按以上方案投稿吗？”。笼统的“帮我投稿”只授权准备方案；用户必须看过最终文案。变更文件、标题、封面或话题后重新确认；已经明确确认同一方案时直接执行。确认前不得提前上传，`--yes` 不代替用户确认。

### 两种输入方式

快捷参数中 `--file` 与 `--video-id` 二选一，必须有非空 `--title`；文件方式先上传再投稿。上传媒体 ID 不等于发布后的作品 ID。

原始方式使用已上传的加密媒体 ID，不能与文件、媒体 ID 或标题 flags 混用。例如用户确认以下方案后提交：

```json
{
  "video_id": "上传返回的加密媒体ID",
  "text": "用户确认的标题 #话题",
  "cover_tsp": 2.3,
  "private_status": 1,
  "publish_way": 0
}
```

`text` 是标题；封面帧 `cover_tsp` 单位为秒。自定义封面字段 `custom_cover_image_url` 要求 `video upload-image` 返回的 image_id，不是普通 URL，不能直接传本地封面文件。`publish_clip` 是 slide 投稿结构，可选且非普通视频必填，不因存在字段就承诺支持所有投稿类型。

### 返回与恢复

明确成功时说“运行成功，投稿已提交”，提供实际作品 ID 或链接；只有真实状态证明可见时才说已发布或已出现在列表。已上传但发布失败时保留媒体 ID，先核实，不重复上传或投稿。

读取错误中的 `data`、`http_responses` 和 LogID，区分上传成功和后续发布失败。超时检查 `error.details` 的原始原因、阶段和时间；结果不确定先核对作品列表，不自动重试。例行验证只跑 mock 或只读，不发真实作品。

<!-- BEGIN GENERATED PARAMETERS video.publish -->

### 命令参数

| 参数 | 类型 | 默认值 | 要求与用途 |
| --- | --- | --- | --- |
| `--output` | `string` | json | Output format (json) |
| `--dry-run` | `boolean` | false | Preview without sending |
| `--yes` | `boolean` | false | Confirm write operation |
| `--file` | `string` | 空字符串 | Video file |
| `--retries` | `integer` | 2 | Upload retries before transmission (0-3) |
| `--debug` | `boolean` | false | Print redacted request diagnostics |
| `--data` | `string` | 空字符串 | OpenAPI parameters (JSON, @FILE or -) |
| `--video-id` | `string` | 空字符串 | Uploaded encrypted video ID |
| `--title` | `string` | 空字符串 | Video title |

### 完整公开请求字段

字段可用性以实际授权及接口响应为准。

`POST /api/douyin/v1/video/create_video/`；CLI scope：`video.create`。

接口可用性以实际授权为准。

投稿标题使用 `text`；`cover_tsp` 为秒数，`custom_cover_image_url` 填写 `video upload-image` 返回的 image_id，不是任意图片 URL 或本地路径。`private_status`：0 全部、1 自己、2 好友。原始参数需已经上传得到的 `video_id`，不能与 `--file` 混用。

#### body

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `agent_client_key` | `string` | 可选 | 公开 | 撮合中介ClientKey |
| `at_users` | `list` | 可选 | 公开 | 如果需要at其他用户。将text中@nickname对应的open_id放到这里。 |
| `at_users[]` | `string` | 必填 | 公开 |  |
| `cover_tsp` | `double` | 可选 | 公开 | 将传入的指定时间点对应帧设置为视频封面（单位：秒） |
| `custom_cover_image_url` | `string` | 可选 | 公开 | 自定义封面图片，参数为 图片上传接口 返回的 image_id |
| `download_type` | `i32` | 可选 | 公开 | 是否可以下载，0可以下载，1作者不允许下载 |
| `micro_app_id` | `string` | 可选 | 公开 | 小程序id |
| `micro_app_title` | `string` | 可选 | 公开 | 小程序锚点标题 |
| `micro_app_url` | `string` | 可选 | 公开 | 开发者在小程序中生成该页面时写的path地址 |
| `music_begin_time` | `i32` | 可选 | 公开 | 音乐开始时间 单位：毫秒 |
| `music_end_time` | `i32` | 可选 | 公开 | 音乐结束时间 单位：毫秒 |
| `music_id` | `i64` | 可选 | 公开 | 音乐id |
| `music_volume` | `i32` | 可选 | 公开 | 音乐音量 |
| `poi_commerce` | `bool` | 可选 | 公开 | 是否开启POI门店推广能力 |
| `poi_id` | `string` | 可选 | 公开 | 地理位置 id，poi_id 可通过" 查询视频携带的地点信息 "能力获取 |
| `private_status` | `i32` | 可选 | 公开 | 可见范围控制， 0代表全部人可见，1代表自见，2代表好友可见 |
| `publish_clip` | `object` | 可选 | 公开 | slide投稿参数 |
| `publish_clip.clips` | `list` | 可选 | 公开 | slide投稿具体信息 |
| `publish_clip.clips[]` | `object` | 必填 | 公开 |  |
| `publish_clip.clips[].cover_tsp` | `double` | 可选 | 公开 |  |
| `publish_clip.clips[].cover_uri` | `string` | 可选 | 公开 | 主页图片 |
| `publish_clip.clips[].height` | `i32` | 可选 | 公开 |  |
| `publish_clip.clips[].image_id` | `string` | 可选 | 公开 | 图片id |
| `publish_clip.clips[].is_cover` | `bool` | 可选 | 公开 |  |
| `publish_clip.clips[].slides_clip_type` | `integer` | 可选 | 公开 | slide具体资源类型 1=SlidesStickerImageClip（不会使用到） 2=SlidesImageClip（图片） 3=SlidesLivePhotoClip（动图 live photo） 4=SlidesVideoClip（视频） |
| `publish_clip.clips[].video_id` | `string` | 可选 | 公开 | 视频id |
| `publish_clip.clips[].width` | `i32` | 可选 | 公开 |  |
| `publish_clip.music_beats` | `list` | 可选 | 公开 | 暂时不需要传 |
| `publish_clip.music_beats[]` | `i32` | 必填 | 公开 |  |
| `publish_clip.slides_duration` | `object` | 可选 | 公开 | 对齐轻颜接入时的传值2 |
| `publish_clip.slides_duration.auto_slide_duration` | `double` | 可选 | 公开 | 固定传2 |
| `publish_clip.slides_duration.total_duration` | `double` | 可选 | 公开 |  |
| `publish_way` | `integer` | 可选 | 公开 | 视频投稿类型 0=NormalVideoCreate（普通视频投稿） 1=Slides（slide投稿） 2=LivePhoto（live photo） |
| `task_id` | `i64` | 可选 | 公开 | 小程序推广计划的 任务ID |
| `text` | `string` | 可选 | 公开 | 视频标题。可以带话题，@用户。总字数不能超过1000。 注意：话题审核依旧遵循抖音的审核逻辑，强烈建议第三方谨慎拟定话题名称，避免强导流行为。 max_len=1000 |
| `video_id` | `string` | 必填 | 公开 | 必须上传加密的 video_id。加密的 video_id 通过调用 /api/douyin/v1/video/upload_video/ 接口可以得到。 |
| `vr_transcode_extra_params` | `object` | 可选 | 公开 | 全景视频参数，非全景视频不用传 |
| `vr_transcode_extra_params.video_style` | `object` | 必填 | 公开 | 目前全景视频分4种情况，对应参数如下： projection_model和vstyle均填1 360度 2D view_size: 360 demention: 0 360度 3D view_size: 360 demention: 1 180度 2D view_size: 180 demention: 0 180度 3D view_size: 180 demention: 2 |
| `vr_transcode_extra_params.video_style.dimention` | `integer` | 必填 | 公开 | 维度 0=DimentionFlat（平面视频） 1=Dimention3DUpDown（上下3d） 2=Dimention3DLeftRight（左右3d） |
| `vr_transcode_extra_params.video_style.projection_model` | `integer` | 必填 | 公开 | 投影模式。 只能填1。 0=CommonForm（空间视频） 1=ERP（全景视频的等距柱状投影格式） |
| `vr_transcode_extra_params.video_style.view_size` | `integer` | 必填 | 公开 | 视野范围可选180 和 360。 0=CommonSize（空间视频） 180=ViewSize180（全景视频180度视频） 360=ViewSize360（全景视频360度视频） |
| `vr_transcode_extra_params.video_style.vstyle` | `integer` | 必填 | 公开 | 只能填1 1=VR（等距柱状投影格式） |

#### header

| 字段路径 | 类型 | 要求 | 开放状态 | 说明 |
| --- | --- | --- | --- | --- |
| `X-TT-REVIEW-TEST` | `string` | 可选 | 公开 |  |
| `content-type` | `string` | 必填 | 公开 | 固定值"application/json" |

<!-- END GENERATED PARAMETERS video.publish -->
