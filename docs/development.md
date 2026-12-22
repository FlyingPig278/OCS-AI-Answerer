# 命令行与 Windows 构建

只想使用桌面程序？请看[安装教程](installation.md)。这里是独立运行服务和贡献代码的说明。

## 独立运行

在项目根目录使用 Python 3.10+，无第三方 Python 依赖。首次运行前准备配置，已有文件不要覆盖：

```powershell
if (!(Test-Path ai-answerer.config.json)) {
    Copy-Item ai-answerer.config.example.json ai-answerer.config.json
}
```

填写 `ai.endpoint`、`ai.model`、`ai.api_key`，或使用环境变量 `AI_ENDPOINT`、`AI_MODEL`、`AI_API_KEY`。`AI_ANSWERER_HOST`、`AI_ANSWERER_PORT`、`AI_ANSWERER_CACHE_PATH` 可覆盖监听地址、端口和 SQLite 路径。

```powershell
python server.py
```

默认 `http://127.0.0.1:8765/answer`。命令行服务不使用桌面版连接凭据，请只监听本机回环地址。把 `ocs-answerer.example.json` 导入 OCS；**不要与桌面版混用**。如脚本管理器要求访问权限，只允许 `127.0.0.1` 或 `localhost`。图片相关选项见[连接步骤](configuration.md)。

`ai.timeout_seconds` 默认 90，已有显式值继续生效。官方 DeepSeek Flash 默认快速模式；需要深度思考可设 `ai.thinking: true`。不要把 OCS 等待上限设置得比服务端等待时间还短。默认提示词为 `prompts/default-system-prompt.md`；`ai.system_prompt_file` 相对于配置文件目录解析。若改用内联 `ai.system_prompt`，需清空 `system_prompt_file`。修改后重启服务。

[请求字段、响应及错误语义](api.md)

## 测试与打包

```powershell
python -m unittest discover -s tests
powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\build.ps1
```

在 Windows x64 上使用系统 .NET Framework 的 C# 编译器和 WPF。默认只生成 `dist/OCS-AI-Answerer-Portable-x64.zip`；加 `-Installer` 同时生成 `dist/OCS-AI-Answerer-Setup-x64.exe`。脚本会下载并校验嵌入式 CPython，构建安装器时还要用 NSIS。可用 `-PythonZip`、`-NsisZip` 指定离线包，或用 `-MakeNsisPath` 指定本机可信的编译器。

版本参数 `-Version` 采用 `主.次.补丁`。`-Repository` 使用 GitHub 的 `所有者/仓库名`，默认取 `GITHUB_REPOSITORY`。没有仓库信息的本地构建不展示在线更新和反馈入口，避免把用户指向其他仓库。

## 发布

合并前检查 Windows CI。在 `CHANGELOG.md` 中为本版添加二级标题（例如 `## 1.0.0`），下方正文即为发布说明，链接使用完整地址。确认测试、便携版和安装版后，由维护者推送对应的版本标签（例如 `v1.0.0`）。GitHub Actions 以当前仓库为更新源构建，从同一提交提取该版本的说明，并将安装器、便携包和 `SHA256SUMS.txt` 放入 GitHub Release。缺少本版说明时停止发布。普通分支和拉取请求不会发布。

不要提交或发布个人配置、密钥、数据库、`dist/` 或第三方 `ocs.js`。Windows 产物仅从构建清单生成；OCS 由用户独立获取。
