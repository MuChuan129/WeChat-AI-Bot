# 从源码构建 · Windows x64

本次使用 Python 3.12 x64、.NET Framework 4.8 和 PowerShell 7。使用独立环境，路径从仓库根目录算起。先从 [sherpa-onnx 的 TTS 模型发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models) 获取 kokoro-int8-multi-lang-v1_1 并解压到仓库同级。请核对模型许可。

```powershell
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install -r client/source/requirements.txt
$stage = Join-Path (Resolve-Path ..) ("group-relay-2.30-final-" + (Get-Date -Format yyyyMMddTHHmmss))
New-Item -ItemType Directory -Path $stage
Copy-Item client/source "$stage/source" -Recurse
python "$stage/source/prepare_voice.py" ../kokoro-int8-multi-lang-v1_1
& "$stage/source/build.ps1"
```

成功后得到 dist/GroupRelay.exe。准备安装包需使用仍包含 msilib 的 Python 3.12。变更依赖后请同步更新依赖声明。

```powershell
New-Item -ItemType Directory -Path "$stage/publish"
Copy-Item "$stage/dist/GroupRelay.exe" "$stage/publish/WeChat-AI-Bot.exe"
Copy-Item docs/Notices.txt,packaging/Install-Serena.cmd,Qwen3-TTS-Local/*.py "$stage/publish"
python packaging/build_msi.py "$stage/publish"
```

MSI 包含基础 EXE、依赖声明和可选语音脚本。Serena 的模型和第三方运行库需另行下载。原生语音使用独立安装的 VB-CABLE。常规构建自检不向微信发送消息。
