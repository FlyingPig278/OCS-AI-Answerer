# 安装与升级

[返回首页](../README.md) · [下一步：连接 OCS](configuration.md)

需要 Windows 10 或 11（x64）、能使用 OCS 的浏览器，以及自己的 AI 服务账户。程序自带 Python 运行时。

## 先安装 OCS 网课助手

请前往 [OCS 网课助手官网](https://docs.ocsjs.com/) 下载并安装 OCS 网课助手。使用浏览器脚本时，可直接查看[官方安装教程](https://docs.ocsjs.com/docs/script#quick-install)。如果已经安装 OCS，跳过这一步即可。

本项目只为 OCS 提供本地 AI 题库，不是 OCS 官方产品，安装包和便携包都不包含 OCS 网课助手。

## 下载哪个文件？

在仓库首页打开 **Releases → Latest → Assets**。只需选择一个：

| 文件 | 用法 |
| --- | --- |
| `OCS-AI-Answerer-Setup-x64.exe` | 推荐。双击安装到当前账户，在开始菜单打开「OCS AI 答题器」。 |
| `OCS-AI-Answerer-Portable-x64.zip` | 免安装。右键选择「全部解压」，再打开 `OCS-AI-Answerer.exe`。不能只取出 EXE，也不要删除旁边的 `runtime`。 |
| `SHA256SUMS.txt` | 用于核对下载文件，不是程序。 |
| `Source code` | GitHub 自动生成的源码，不含可执行程序。 |

建议只从本项目的 Releases 下载。需要校验时，在文件所在目录打开 PowerShell，执行 `Get-FileHash .\OCS-AI-Answerer-Setup-x64.exe -Algorithm SHA256`，将结果与同一版本 `SHA256SUMS.txt` 对应行逐字比较。若不一致，请勿运行。

## 第一次打开

点「获取 API 密钥」，登录 [DeepSeek 开放平台](https://platform.deepseek.com/api_keys)，创建密钥并确认 API 账户有可用额度。网页聊天账户和 API 额度不是一回事。将密钥粘贴进程序，点「验证并启动」。

- 默认使用 DeepSeek Flash 快速模式。复杂问题可以勾选「启用深度思考」，但可能更慢。
- 使用其他服务时，勾选「使用自定义 OpenAI 兼容服务」，填入完整的 Chat Completions 地址、模型 ID 和该服务的密钥。远程地址须为 HTTPS，本机回环地址可用 HTTP。修改地址时会清空自定义密钥。
- 文字题通过而图片题失败，可以选「仅用文字题」。此时图片题会跳过，不会发送给 AI，也不会复用图片缓存。

验证会实际发送示例题，不会读取或写入题库缓存。验证后按[连接步骤](configuration.md)操作。

## 下次使用与升级

再次打开会直接按保存的设置启动。最小化到托盘后双击图标或再次打开程序即可恢复。关闭窗口或使用托盘的「退出并停止服务」会停止服务。登录自启动默认关闭，按需在「模型设置」中勾选。

在「诊断与帮助」中点「检查更新」可查询正式版。安装新版前，先从托盘**退出**旧程序。安装版直接运行新版安装器；便携版解压至新文件夹，不要混用两版的 `runtime`。移动便携版后请重新启用登录自启动。

## 数据与卸载

卸载安装版或删除便携版不会删除 `%LOCALAPPDATA%\OCS AI Answerer`。密钥使用当前 Windows 账户加密；本地缓存中的题目与答案是明文。最近答题记录只在本次服务运行期间保留，每日统计保存在本机。

仅需清理答案时，用「题库缓存」清理，注意清空会影响**所有模型**。要移除全部本机数据，请先取消登录自启动，退出应用，确认不再需要数据后再删除上述数据目录。再次设置后须重新复制 OCS 配置。OCS 自己保存的题库配置和缓存需在 OCS 中单独移除。
