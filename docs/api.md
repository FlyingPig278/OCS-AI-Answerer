# 本地题库 API

[启动服务](development.md) · [排查错误](faq.md)

默认地址 `http://127.0.0.1:8765`。桌面版首次配置时若端口已占用会选择并保存其他端口，以导出的地址为准。`GET /health` 用于检查进程，不代表 AI 可用或 OCS 已连接。桌面版的搜题请求须携带导出配置中的 `X-OCS-Token`；不要把 AI 密钥传给浏览器脚本。

## 搜题

`POST /answer` 接受 JSON。`/search` 也是可用路径。纯文本可用 `GET /answer?title=1%2B1%3D%3F&type=single&options=A.%201%0AB.%202`，但浏览器历史和代理可能记录查询串，推荐 POST。

```json
{
  "title": "1+1=?",
  "type": "single",
  "options": "A. 1\nB. 2"
}
```

- `title`：必填题干；`type` 可为 `single`、`multiple`、`judgement`、`completion` 等；`options` 是换行分隔的选项。
- 图片题通过 POST 补充 `images`（Base64 Data URL **数组**，PNG、JPEG、GIF、WebP）、`suggestion_title` 与 `suggestion_options`（带 `[图片1]` 等位置标记的题干与选项）。题干与选项共享编号，从 1 开始。保留原始题干与选项。数组必须使用字段解析器，见 `ocs-answerer.example.json`。
- 图片作为 OpenAI 兼容的 `image_url` 内容块发送，不代为下载远程链接。缺图、损坏、图片编号越界、图片题仍含未转换链接或明确引用图片但没有收到图片时跳过。若脚本已丢弃全部图片标记，服务可能无法识别漏图。

成功示例（HTTP 200）：

```json
{"code":1,"question":"1+1=?","answer":"B","source":"ai","cached":false}
```

缓存命中时 `source` 是 `cache`，`cached` 是 `true`。默认提示词要求单选大写字母，多选和多空用 `#` 分隔，判断题为「正确」或「错误」。上游答案默认读 `choices.0.message.content`，自定义结构可改 `ai.response_path`，例如 `data.answer`。

无答案示例（HTTP 200）：

```json
{"code":0,"msg":"题目引用的图片缺失，已跳过本题"}
```

空答案和模型的 `[[NO_ANSWER]]` 也按无答案处理，不返回 `answer` 字段。示例配置将无答案映射为 `[提示信息, undefined]`。请求格式有误返回 400，本机连接凭据不符返回 403。服务异常可能返回 429、500、502、503 或 504，详见[诊断表](faq.md)。失败、跳过和拒答不写入答案缓存。

缓存默认 30 天，按服务地址、模型、思考模式、题干、选项及图片内容和顺序区分。缓存管理及历史记录仅通过桌面程序使用，不是公开的 HTTP 管理接口。
