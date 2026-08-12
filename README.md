# 文改图-GPT

`oasisintwrite_image_editor` 是一个独立的 Dify 工具插件，当前版本为 `0.0.7`。

## 用途

- 每次只处理 **一张参考图**
- 每次只接收 **一段修改指令**
- 通过 Tu-Zi Chat Completions 调用 `gpt-image-2-vip`
- 成功时优先输出 Dify 标准图片文件 `files`
- JSON 只保留精简元信息，不承载完整 base64 图片
- 默认图片大小上限为 20MB，可通过环境变量 `OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_BYTES` 调整
- 默认按参考图宽高自动推断最接近支持列表的输出比例；也可在 `prompt` 中显式指定比例
- 默认关闭普通远程参考图 URL；推荐通过 Dify file/base64/data URL 传入参考图。确需兼容远程 HTTPS URL 时，可显式开启环境变量，插件会校验协议、端口、DNS 解析、重定向与图片大小
- 对 Dify 签名的本地文件预览 HTTP URL，可配置内部文件访问基址，避免插件容器访问同机公网 IP 时发生回环超时
- 为降低非预期外联风险，默认不下载上游返回的远程输出图 URL；请优先让上游返回 data URL 或 `b64_json`
- Tu-Zi 主调用对瞬时 `502/503/504` 做一次带退避的有限重试；远程下载重试同样带退避，避免无等待重试放大上游压力

## 可选环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `OASISINTWRITE_IMAGE_EDITOR_CONNECT_TIMEOUT_SECONDS` | `30` | 连接超时 |
| `OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS` | `900` | 读取超时 |
| `OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_BYTES` | `20971520` | 单张图片最大字节数 |
| `OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_PIXELS` | `33000000` | 单张图片最大像素数，用于拦截小体积高像素的解压炸弹 |
| `OASISINTWRITE_IMAGE_EDITOR_MAX_DOWNLOAD_WALL_SECONDS` | `60` | 远程图片下载总时长上限，防止 slow-drip 长连接占用 worker |
| `OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL` | `false` | 是否允许普通参考图使用远程 URL；默认关闭。开启后只允许安全的 `https` 公网地址，并会校验重定向与 DNS 解析结果；仍存在 DNS rebinding 类架构风险，生产环境优先使用 Dify file/base64/data URL |
| `OASISINTWRITE_IMAGE_EDITOR_ALLOW_HTTP_DIFY_FILE_REFERENCE_URL` | `true` | 是否允许 Dify 本地文件预览的签名 HTTP URL 作为参考图兼容入口 |
| `OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL` | 空 | 可选内部抓取基址，例如 `http://api:5001`；仅在输入已经是 Dify 签名 `/files/<id>/file-preview?...` URL 时使用 |
| `OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_OUTPUT_URL` | `true` | 是否允许下载上游返回的远程输出图 URL；默认开启，下载前仍会校验重定向与 DNS 解析结果 |
| `OASISINTWRITE_IMAGE_EDITOR_PAYLOAD_STYLE` | `image_config` | 请求体字段风格。默认沿用本地 `gpt-image-2-vip` 路线的 `image_config`；若真实 Tu-Zi 运行返回字段不兼容，可设为 `quality` 切换到文档形态 |
| `OASISINTWRITE_IMAGE_EDITOR_QUALITY_STYLE_MODEL_ID` | `gpt-image-2` | `PAYLOAD_STYLE=quality` 时使用的模型名 |

## 参数

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `reference_image` | `file` | 是 | 需要编辑的参考图 |
| `prompt` | `string` | 是 | 修改指令 |

可在 `prompt` 中单独添加尺寸指令：

```text
size: 4K
```

或：

```text
尺寸: 4K
```

支持值：`1K / 2K / 4K`，默认 `2K`。

可在 `prompt` 中单独添加比例指令，覆盖默认的参考图比例推断：

```text
aspect_ratio: 16:9
```

或：

```text
比例: 16:9
```

支持值：`1:8 / 1:4 / 9:16 / 2:3 / 3:4 / 4:5 / 1:1 / 5:4 / 4:3 / 3:2 / 16:9 / 21:9 / 4:1 / 8:1`。

## 本地测试

```cmd
python -m pytest -q
```

## 打包

```cmd
python -X utf8 tools\package_plugin.py
```

默认输出：

```text
dist\oasisintwrite_image_editor.clean.difypkg
```

## 当前验证边界

本项目可在本地完成静态测试、编译、打包和包内容检查。真实运行是否可用，需要在 Dify 中配置真实 Tu-Zi API Key 后执行一次参考图改图来确认。普通远程参考图 URL 默认关闭；如业务必须启用，建议在受控网络中使用，并优先改造为 Dify file 输入以规避 DNS rebinding 风险。
