<a name="文改图-gpt"></a><a name="用途"></a>

# 文改图 GPT · 在 Dify 中编辑一张图

给一张参考图和一句修改要求，取回图片后对照原图复核。插件 `oasisintwrite_image_editor` 版本 [0.0.7](manifest.yaml)。

**运行会把图片和指令发给外部模型服务。** 请先确认具备发送权限、了解数据去向和可能的费用。第一次使用请选自己绘制的公开示例图。

**已安装 [v0.0.7 附件](https://github.com/Tina-patentpro/oasisintwrite_image_editor/releases/tag/v0.0.7)？** 包里的报错仍写着结果图下载“默认关闭”。普通远程参考图默认关，远程结果图下载默认开。当前源码更正了提示，版本号和开关默认值保持不变。[核对管理员配置](#可选环境变量)

## 先试一处改动

1. 在 `reference_image` 放入一张有矩形外壳和两个圆孔的示意图。
2. 在 `prompt` 填写下面的指令。输出比例默认根据参考图推断。
3. 查看返回的 `files` 图片，逐项对照边框、圆孔数量和位置。若非目标区域发生变化，保留原图，暂缓使用结果。

```text
只把外壳的灰色填充改为白色。
保持轮廓、孔位和标号不变。
两个圆孔的大小不变。
```

这是输入示例。模型生成的图像可能改变细节，不能据此认定几何尺寸或技术结构。需要按图号管理多张图时，请看[专利附图工程预览](https://github.com/Tina-patentpro/oasis-patent-drawing-dify)。

<a name="参数"></a>

## 输入和输出

[工具参数](tools/oasisintwrite_edit_image.yaml) · [处理逻辑](tools/oasisintwrite_edit_image.py)

- 每次需要一张图和一段指令。默认图像上限为 20 MiB，另有像素数限制。优先使用 Dify 文件输入。
- 默认通过 Tu-Zi Chat Completions 调用 `gpt-image-2-vip`。成功时优先输出 Dify 图片文件，JSON 只含精简元信息。
- **普通远程参考图 URL 默认关闭，远程结果图 URL 下载默认开启。** 若环境禁止从结果链接取图，先按[源码默认值](tools/oasisintwrite_edit_image.py#L179-L197)检查部署配置，并要求上游返回 data URL 或 `b64_json`。
- 如果遇到 `remote_image_url_disabled`，请检查本次调用参数和环境配置是否关闭了结果图下载。可改用上述内嵌格式，无需开放远程参考图。

<details>
<summary><strong>可选尺寸和宽高比</strong></summary>

可在 `prompt` 中单独添加尺寸指令。

```text
size: 4K
```

或用中文。

```text
尺寸: 4K
```

支持`1K / 2K / 4K`，默认 `2K`。

可在 `prompt` 中单独添加比例指令，覆盖默认的参考图比例推断。

```text
aspect_ratio: 16:9
```

或用中文。

```text
比例: 16:9
```

支持`1:8 / 1:4 / 9:16 / 2:3 / 3:4 / 4:5 / 1:1 / 5:4 / 4:3 / 3:2 / 16:9 / 21:9 / 4:1 / 8:1`。

</details>

<a name="可选环境变量"></a>

<details>
<summary><strong>管理员配置与网络行为</strong></summary>

**普通远程参考图默认关。远程结果图下载默认开。** 下面每项先列用途和默认值，代码框可复制完整变量名。

**远程参考图**　默认关 `false`。

优先用 Dify 文件、base64 或 data URL。开启后只接受符合检查条件的公网 HTTPS 地址。

```text
OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_REFERENCE_URL
```

**下载远程结果图**　默认开 `true`。

关闭后请让上游返回 data URL 或 `b64_json`。输入端的开关可保持关闭。

```text
OASISINTWRITE_IMAGE_EDITOR_ALLOW_REMOTE_OUTPUT_URL
```

**Dify 签名预览**　默认开 `true`。

用于兼容 Dify 签名的本地 HTTP 文件预览链接，普通远程输入由第一个开关控制。

```text
OASISINTWRITE_IMAGE_EDITOR_ALLOW_HTTP_DIFY_FILE_REFERENCE_URL
```

**内部文件基址**　默认未指定。

仅用于已签名的 Dify 预览路径。未设置时依次尝试 `INTERNAL_FILES_URL`、`PLUGIN_DIFY_INNER_API_URL`，都未设置时为空。

```text
OASISINTWRITE_IMAGE_EDITOR_DIFY_INTERNAL_FILES_URL
```

**连接超时**　默认 30 秒 `30`。

```text
OASISINTWRITE_IMAGE_EDITOR_CONNECT_TIMEOUT_SECONDS
```

**读取超时**　默认 900 秒 `900`。

```text
OASISINTWRITE_IMAGE_EDITOR_READ_TIMEOUT_SECONDS
```

**下载总时长**　默认 60 秒 `60`。

限制一次远程图片下载占用的时间。

```text
OASISINTWRITE_IMAGE_EDITOR_MAX_DOWNLOAD_WALL_SECONDS
```

**单图体积**　默认 20 MiB `20971520`。

按字节设置。

```text
OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_BYTES
```

**单图像素上限**　默认 3300 万 `33000000`。

文件体积合规时仍会检查像素数。

```text
OASISINTWRITE_IMAGE_EDITOR_MAX_IMAGE_PIXELS
```

**请求格式**　默认 `image_config`。

默认使用 `gpt-image-2-vip` 路线的 `image_config`。若上游要求另一种字段格式，可设为 `quality`。

```text
OASISINTWRITE_IMAGE_EDITOR_PAYLOAD_STYLE
```

**备用模型**　默认 `gpt-image-2`。

仅在请求格式设为 `quality` 时使用。

```text
OASISINTWRITE_IMAGE_EDITOR_QUALITY_STYLE_MODEL_ID
```

- 插件会检查远程链接的协议、端口、DNS 解析、重定向和图片大小。部署时仍需考虑 DNS 重绑定风险，优先使用获准的文件输入。
- Tu-Zi 主调用对瞬时 `502/503/504` 做一次带退避的有限重试；远程下载重试同样带退避，避免无等待重试放大上游压力

</details>

<details>
<summary><strong>本地测试与打包</strong></summary>

## 本地测试

```cmd
python -m pytest -q
```

## 打包

```cmd
python -X utf8 tools\package_plugin.py
```

默认输出路径如下。

```text
dist\oasisintwrite_image_editor.clean.difypkg
```

</details>

<a name="当前验证边界"></a>

## 验证范围

本地静态检查、测试与打包不能证明目标 Dify 可用。实际运行需要在实例内配置 Tu-Zi 凭据并获准试用。请保留原图，先用虚构样例核对输出文件、比例和编辑范围。

[许可](LICENSE)

---

[绿洲慧写主页](https://github.com/Tina-patentpro) · [发明人练习](https://github.com/Tina-patentpro/oasis-patent-skills/blob/main/docs/inventor-handoff.md) · [反馈问题](https://github.com/Tina-patentpro/oasisintwrite_image_editor/issues)

公开反馈请只用虚构材料。不要上传未公开发明、客户文件、凭据或含个人信息的日志。
