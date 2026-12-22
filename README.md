# OCS AI Answerer

在 Windows 上把你的 AI 服务接入 OCS 搜题（支持文字与图片题），免装 Python，也不用改配置文件。本程序**不是 OCS 官方产品**，不附带 OCS 脚本、共享密钥或免费额度。

**请先前往 [OCS 网课助手官网](https://docs.ocsjs.com/) 下载并安装 OCS 网课助手**，并准备好自己的 AI 服务 API 密钥。

[下载安装版 (.exe)](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/latest/download/OCS-AI-Answerer-Setup-x64.exe) · [下载便携版 (.zip)](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/latest/download/OCS-AI-Answerer-Portable-x64.zip) · [安装与升级](docs/installation.md) · [连接 OCS](docs/configuration.md) · [常见问题](docs/faq.md) · [反馈问题](https://github.com/FlyingPig278/OCS-AI-Answerer/issues/new/choose)

## 快速开始

### 1. 下载并运行

仅支持 **Windows 10 / 11（x64）**。二选一即可，勿下载 `Source code`（不含程序）：

- **安装版（推荐）**：下载安装 [OCS-AI-Answerer-Setup-x64.exe](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/latest/download/OCS-AI-Answerer-Setup-x64.exe)，在开始菜单打开「OCS AI 答题器」。
- **便携版（免安装）**：下载 [OCS-AI-Answerer-Portable-x64.zip](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/latest/download/OCS-AI-Answerer-Portable-x64.zip)，右键「全部解压」后运行 `OCS-AI-Answerer.exe`（勿在包内直接运行，勿删 `runtime`）。

校验文件请在 [最新 Release](https://github.com/FlyingPig278/OCS-AI-Answerer/releases/latest) 下载 `SHA256SUMS.txt`，详见[安装与升级](docs/installation.md)。

### 2. 配置并验证 AI 密钥

打开程序进入「模型设置」：

- **DeepSeek（默认）**：点「获取 API 密钥」前往 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys) 创建密钥并确认 API 有额度（与网页聊天分开计算）。默认快速模式，需要时可勾选「启用深度思考（较慢）」。
- **其他兼容服务**：勾选「使用自定义 OpenAI 兼容服务」，填入 Chat Completions 地址、模型 ID 和密钥（远程须 HTTPS）。

点「验证并启动」会发文字和图片示例题（**可能计费**），通过后自动保存并启动；仅支持文字的接口可选「仅用文字题」。

![模型设置界面](docs/images/setup.png)

### 3. 安装并连接 OCS

浏览器脚本的安装方法见 [OCS 官方教程](https://docs.ocsjs.com/docs/script#quick-install)。

1. 点击「复制题库配置」。
2. 打开课程页的 OCS「通用 → 全局设置 → 题库配置」，点「⋯ → 自定义题库」（无「⋯」时点「点击进入配置」），粘贴后将解析器选「默认」，点「保存配置 → 立即刷新」；脚本管理器仅允许 `127.0.0.1` 即可。
3. 在「通用 → 全局设置 → 高级设置」开启「图片题优化」（仅文字可略过），将「搜题最大耗时（秒）」设为 **120**，关闭「随机选择（仅超星）」和「随机填空（仅超星）」，图片题建议关闭 OCS「题库缓存功能」。
4. 在网课中**实际搜一次题**，桌面端收到请求后才会显示「OCS 已连接」。

只需导入一次，后续打开直接沿用；多题库写法与图文见[连接 OCS](docs/configuration.md)。

![连接 OCS 界面](docs/images/connect.png)

## 日常使用

- **托盘与启动**：最小化进托盘，双击图标或重开程序恢复；关闭窗口或托盘「退出并停止服务」才停止服务。可在「模型设置」勾选「登录 Windows 后在托盘启动」（默认关闭）。
- **概览、记录与缓存**：界面可看连接状态、今日统计、本次最近 100 次「答题记录」（含耗时与来源，重启清空）及「题库缓存」（搜索、单删或清空全部模型缓存）；缺图、无法识别或拒答会跳过且不缓存。
- **诊断与更新**：「诊断与帮助」提供免费「运行连接诊断」、按需计费的「测试 AI 能力」和手动「检查更新」。

## 资料、安全与使用限制

- **数据与缓存**：题目、选项和图片会发给所配 AI 服务商。设置、缓存与统计存于 `%LOCALAPPDATA%\OCS AI Answerer`；API 密钥由 Windows 账户加密，缓存内容为明文，按接口、模型、思考模式、题干、选项与图片缓存 30 天。
- **凭据与账单**：「题库配置」含本机凭据（不含 AI 密钥），**请勿分享**。界面 Token 统计仅累计返回值，不代表实际账单。
- **卸载与规范**：卸载或删便携目录不会移除数据目录，彻底清理见[数据与卸载](docs/installation.md#数据与卸载)。请遵守课程与平台规则，并自行核对答案。

## 文档、反馈与许可

- **相关文档**：[安装与升级](docs/installation.md) · [连接 OCS](docs/configuration.md) · [常见问题](docs/faq.md) · [版本记录](CHANGELOG.md) · [命令行与构建](docs/development.md) · [本地题库 API](docs/api.md)
- **问题反馈**：报错先查[常见问题](docs/faq.md)，记下「答题记录」的错误类型、上游状态与耗时后到 [GitHub Issues](https://github.com/FlyingPig278/OCS-AI-Answerer/issues/new/choose) 提交（遮盖个人信息，勿上传密钥、配置、本机凭据或缓存库）。
- **开源许可**：代码采用 [MIT 许可证](LICENSE)，随 Windows 版提供的 CPython 运行时遵循 `runtime/LICENSE.txt`。
