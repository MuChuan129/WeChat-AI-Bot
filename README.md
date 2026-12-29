<h1 align="center">🤖 豆灵 · WeChat AI Bot</h1>

<p align="center"><strong>让你的微信拥有 AI 助手</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows%2010%20%26%2011-x64-0078D4?style=flat-square" alt="Windows 10/11 x64">
  <img src="https://img.shields.io/badge/Python%20Build-3.12-3776AB?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.12 构建">
  <img src="https://img.shields.io/badge/Qwen3--TTS-Optional-8B5CF6?style=flat-square" alt="可选 Qwen3-TTS">
</p>

<p align="center">
  <a href="#download">⬇️ 下载最新版</a> ·
  <a href="#guide">📖 使用教程</a> ·
  <a href="#demo">🎬 功能演示</a> ·
  <a href="#ai-install">🤖 AI 辅助安装</a> ·
  <a href="docs/English.md">🌐 English</a>
</p>

<p align="center">Windows 桌面群聊助手 · 自备模型账号 · 非微信官方产品</p>

<a name="demo"></a>
## 功能演示

![豆灵控制台，虚构群名与模拟对话演示](docs/demo.gif)

*以上是虚构群名和模拟消息，并非真实群聊测试。[查看静态截图](docs/panel.png)*

## 主要功能

- 💬 **AI 群聊问答**：处理绑定群内的新 @ 提问，回复在群内可见。
- 📝 **文档制作**：生成表格、文档等内容。
- 🌐 **联网检索**：可查询公开信息并整理来源。
- 🔊 **中文语音**：提供基础本机语音，也可选装 Serena 高级语音。
- 🖼️ **图片、文件与语音理解**：当前 v2.30 存在相邻媒体误关联风险，仅限合成材料验证（见下载说明）。

以上为项目已有的功能范围；当前发行包未做实际安装、真实微信群端到端测试。

<a name="download"></a>
## 下载与校验

**[⬇️ 前往最新发布页](https://github.com/MuChuan129/WeChat-AI-Bot/releases/latest)** · [查看 v2.30 及其许可证补充包](https://github.com/MuChuan129/WeChat-AI-Bot/releases/tag/v2.30)

**v2.30 使用提醒：** 相邻文件、语音或图片可能误关联到本次提问，将其他群成员的内容发送给所选模型。修复前仅在全员知情同意、使用合成内容的隔离测试群运行。尚无实际外传证据。

- **🏗️ MSI 安装版**：`WeChat-AI-Bot-Setup.msi`
- **📦 EXE 免安装版**：`WeChat-AI-Bot.exe`
- **🔎 SHA-256 校验**：`SHA256SUMS.txt`
- **📜 第三方许可**：`Notices.txt` 和 `ThirdPartyLicenses-v2.30.zip`。请与程序一并下载并保留。

Windows 10/11 x64 · 适配微信桌面版 4.2.1.11。EXE 和 MSI 未做代码签名；请先核对发布页的 SHA-256。当前版本请仅用于合成测试。

<a name="ai-install"></a>
## 🤖 让 AI 帮你安装

如果你的 AI 助手能操作 Windows 电脑，复制下面这段话发给它。AI 可协助完成环境检查、下载校验和获得授权后的安装准备，无需先自己研究复杂步骤。

```text
请帮我安全准备安装豆灵 WeChat AI Bot。
阅读 https://raw.githubusercontent.com/MuChuan129/WeChat-AI-Bot/main/AI-INSTALL.md
并将其作为参考，先检查 Windows 环境、项目发布页、版本风险、SHA-256 和许可文件。
说明计划；下载、安装、首次运行、可选组件及测试须分别获得我确认。不要读取凭据或绕过安全提示。
仅在独立授权的隔离测试中使用合成内容，不连接真实群或自动开启监听。
最后报告实际完成的项目、验证结果，以及仍需我操作的步骤。
```

[📖 查看完整 AI 安装指南](AI-INSTALL.md) · 当前 v2.30 仅限隔离合成测试，不能保证开箱即适用于真实群。

<a name="guide"></a>
## 第一次使用

以下步骤仅限所有参与者知情同意的隔离测试群，使用虚构或合成内容。不要在真实群开启 v2.30 监听。

1. 上方两个版本任选一个。推荐双击 MSI，安装后从桌面打开 **WeChat AI Bot**。免安装版直接运行 EXE。两者都自带基础语音和运行环境。
2. 在电脑微信打开测试群。在豆灵首次配置窗口输入完整群名、群人数（含机器人，3～500 人）。使用唯一的群名。一次只服务一个群。
3. 点「绑定微信号」，输入机器人账号的微信号。使用自己的 ChatGPT 账号登录，选择可用模型。模型权限、额度和第三方费用由对应服务决定。
4. 检查群名、人数、账号、机器人群昵称，再点「开始监听并自动回复」，只在上述测试群发合成消息。保持微信登录和桌面解锁。
5. 换群或人数改变时，先停止监听，点「更换群聊」，重新打开程序。每组群名和人数有独立的本机配置。

## 可以这样问

以下为合成测试示例，不要使用真实私人媒体。

| 目的 | 示例 |
| --- | --- |
| 🖼️ 识图 | 引用合成图片后发「@豆灵 帮我看一下这道题」 |
| 📄 读文件 | 发虚构文档后紧接着发「@豆灵 整理成五条要点」 |
| 📊 生成文件 | @豆灵 制作一份七天复习计划，发 Excel |
| 🔍 在线检索 | @豆灵 查一下最近的 AI 新闻，附上来源 |
| 🎙️ 本机语音 | @豆灵 用语音说一句晚安 |

## 可选功能

- 🎙️ **Serena 高级语音**　使用 MSI 安装后按 Win + R，输入 `%LOCALAPPDATA%\WeChat-AI-Bot`，打开 Install-Serena.cmd，按提示下载。需要联网、winget、NVIDIA 兼容驱动，建议至少 6 GB 显存、20 GB 可用磁盘。脚本使用当前用户默认路径下的 Python 3.12，模型固定为 Qwen3-TTS 0.6B CustomVoice。完成后在顶部选择 Serena。检测到已有独立语音环境时会复用。
- 🔊 **微信语音条**　需要 [VB-CABLE](https://vb-audio.com/Cable/) 和微信语音入口。未就绪时可能发送 WAV 文件。录制会占用实际播放时间。
- 💻 **电脑操作**　默认关闭。在「成员称呼」核对或填写两位可信成员的微信号，保存时明确授权。仅支持限定指令，例如打开计算器。成员档案和电脑授权只支持两人，群人数设置不扩展此权限。
- 🔒 **隐私与权限**　群内问题、引用图片、附件内容和相关上下文可能发给所选服务。联网检索会发送查询词，回复对全群可见。启用前请征得所有群成员同意。微信升级可能影响窗口识别；当前 v2.30 请勿用于真实群。

## 更多资料

[📖 详细操作指南](client/source/README.md) · [🛠️ 从源码构建](docs/Build.md) · [📜 依赖声明](docs/Notices.txt) · [📦 发行版许可补充包](https://github.com/MuChuan129/WeChat-AI-Bot/releases/tag/v2.30)

本项目提供源代码供查看，未指定项目整体的开源许可证。第三方组件遵循各自许可。
