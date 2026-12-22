# 版本记录

## 1.0.0

这是面向 **Windows 10 / 11（x64）** 的首个桌面正式版，将你的 AI 服务接入 OCS（支持文字与图片题），自带运行环境，免装 Python。非 OCS 官方产品，不附带脚本、共享密钥或免费额度。

- **安装版（推荐）**：[OCS-AI-Answerer-Setup-x64.exe](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/download/v1.0.0/OCS-AI-Answerer-Setup-x64.exe)（双击安装，开始菜单打开「OCS AI 答题器」）
- **便携版（免安装）**：[OCS-AI-Answerer-Portable-x64.zip](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/download/v1.0.0/OCS-AI-Answerer-Portable-x64.zip)（右键「全部解压」后运行 `OCS-AI-Answerer.exe`，勿删 `runtime`）
- **校验文件**：[SHA256SUMS.txt](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/download/v1.0.0/SHA256SUMS.txt)（方法见[安装说明](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/installation.md)）；勿下载 `Source code`（无程序）。

### 首次上手

1. 请先前往 [OCS 网课助手官网](https://docs.ocsjs.com/) 下载并安装 OCS 网课助手。在本程序「模型设置」点「获取 API 密钥」到 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys) 创建密钥，或改用自定义 OpenAI 兼容 HTTPS 服务。
2. 点「验证并启动」后点「复制题库配置」，按[连接教程](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/configuration.md)导入 OCS（仅允许 `127.0.0.1`），实际搜题后显示「OCS 已连接」。

### 关键功能与改进

- **界面与模式**：提供配置引导、托盘驻留与登录自启动、运行概览、「答题记录」及 30 天本机缓存；支持 DeepSeek 快速模式、「启用深度思考（较慢）」及「仅用文字题」。
- **超时与诊断**：改善旧版将超时等异常笼统报为 502 的情况，区分超时、限流与上游异常并在「答题记录」显示耗时与常见原因（网络或服务商波动仍可能出现 502）；等待超时不会重发计费请求。另有免费「运行连接诊断」，首次配置时若 8765 端口被占用，会自动改用并记住可用端口。

### 提醒与入口

- **计费与凭据**：DeepSeek 网页与 API 额度分开；「验证并启动」和「测试 AI 能力」会发示例题并可能计费；Token 统计非实际账单。密钥本机加密，缓存明文；复制的题库配置含本机凭据，勿分享。
- **旧版切换**：升级或从命令行切换前先退出旧程序（关闭窗口或托盘「退出并停止服务」）；勿把 `ocs-answerer.example.json` 用于桌面版，须重新复制配置；原 `%LOCALAPPDATA%\OCS AI Answerer` 数据可沿用。
- **文档与反馈**：[安装与升级](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/installation.md) · [连接 OCS](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/configuration.md) · [常见问题](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/faq.md) · [命令行与构建](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/development.md) · [本地 API](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/docs/api.md) · [MIT 许可证](https://github.com/FlyingPig278/OCS-AI-Answerer/blob/v1.0.0/LICENSE) · [反馈问题](https://github.com/FlyingPig278/OCS-AI-Answerer/issues/new/choose)（附错误类型、上游状态与耗时，勿传密钥、配置或缓存库）。
