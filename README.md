# Group Relay · 豆灵 2.22

Windows 微信群助手，支持群内问答、引用图片、文件处理、在线检索、限定桌面操作和本机语音合成。

## 使用前

本项目通过 Windows UI 自动化操作微信，默认仅面向一个三人群。公开版使用「机器人示例群」作为占位名。构建前请统一替换源码和测试中的群名，先用手动模式核对账号、成员和目标窗口。使用外部模型处理问题时，相关文字和附件可能发给相应服务。

## 构建

1. 阅读 [Windows 客户端说明](group-relay-2.22-final-20261229T201057/source/README.md)，安装依赖。
2. 准备 sherpa-onnx 的 Kokoro 中文 v1.1 int8 语音包，在 source 目录执行 `python prepare_voice.py <解压目录>`，再执行 `.\build.ps1`。
3. 可选的 [Serena 本机加速模块](Qwen3-TTS-Local/README.txt) 使用 Qwen3-TTS 0.6B CustomVoice，需要兼容的 NVIDIA GPU。原生语音条需要 VB-CABLE。

仓库仅提供源码和构建说明，不含模型权重、个人配置、聊天记录和可执行文件。第三方语音组件的许可见 [VOICE-LICENSE](group-relay-2.22-final-20261229T201057/source/VOICE-LICENSE)。
