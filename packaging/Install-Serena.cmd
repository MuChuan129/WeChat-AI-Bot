@echo off
setlocal
echo Optional Serena voice for NVIDIA GPUs. Requires 20 GB free, Python 3.12 and internet.
echo Downloads PyTorch from pytorch.org, dependencies from PyPI and Qwen weights from Hugging Face.
choice /M "Install optional local speech engine"
if errorlevel 2 exit /b
set "LAB=%LOCALAPPDATA%\Programs\Qwen3-TTS-Local"
if exist "%LAB%\relay_serena.py" goto existing
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" winget install --id Python.Python.3.12 --exact --scope user --source winget
if not exist "%PY%" goto failed
"%PY%" -m venv "%LAB%\venv" || goto failed
set "PY=%LAB%\venv\Scripts\python.exe"
"%PY%" -m pip install torch==2.8.0+cu126 torchaudio==2.8.0+cu126 --index-url https://download.pytorch.org/whl/cu126 || goto failed
"%PY%" -m pip install qwen-tts==0.1.1 transformers==4.57.3 accelerate==1.12.0 huggingface-hub==0.36.2 || goto failed
"%PY%" -c "import sys,huggingface_hub as h; h.snapshot_download('Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice',revision='85e237c12c027371202489a0ec509ded67b5e4b5',local_dir=sys.argv[1],allow_patterns=['*.json','*.safetensors','*.txt','speech_tokenizer/*'])" "%LAB%\model" || goto failed
copy /Y "%~dp0engine.py" "%LAB%\engine.py" || goto failed
copy /Y "%~dp0serena_fast.py" "%LAB%\serena_fast.py" || goto failed
copy /Y "%~dp0relay_serena.py" "%LAB%\relay_serena.py" || goto failed
:existing
echo Serena found. Choose Serena in the app.
pause
exit /b 0
:failed
echo Installation incomplete. Check Python 3.12, free space and network. Built-in voices remain available.
pause
exit /b 1
