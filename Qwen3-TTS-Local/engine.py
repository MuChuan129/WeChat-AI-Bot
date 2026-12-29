"""Qwen local custom voices. File system only. No Gradio server or microphone."""
import os,time,sys
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',HF_HUB_DISABLE_PROGRESS_BARS='1',TOKENIZERS_PARALLELISM='false',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
LAB=Path(os.environ['LOCALAPPDATA'])/'Programs/Qwen3-TTS-Local'
os.environ['HF_HOME']=str(LAB/'cache'/'hf')
os.environ['TORCH_HOME']=str(LAB/'cache'/'torch')
os.environ['NUMBA_CACHE_DIR']=str(LAB/'cache'/'numba')
if (LAB/'sox').exists():os.environ['PATH']=str(LAB/'sox')+';'+os.environ.get('PATH','')
def load(accelerated=False):
    os.environ.setdefault('CUDNN_CONV_WSCAP_DBG','128')
    import torch
    from qwen_tts import Qwen3TTSModel
    if not torch.cuda.is_available():raise RuntimeError('没有检测到可用的 NVIDIA 显卡。')
    torch.set_num_threads(4)
    model=Qwen3TTSModel.from_pretrained(str(LAB/'model'),device_map='cuda:0',dtype=torch.float16,attn_implementation='sdpa',local_files_only=True)
    torch.cuda.synchronize()
    model.model.speech_tokenizer.model.to(device='cpu',dtype=torch.float32)
    model.model.speech_tokenizer.device = torch.device('cpu')
    model.model.talker.float()
    torch.cuda.empty_cache()
    if accelerated:
        import serena_fast
        serena_fast.enable(model)
    return model
def synth(model,text,speaker,path,seed=None):
    import torch,numpy as np,soundfile as sf
    if seed is not None:torch.manual_seed(seed)
    if not text.strip() or speaker not in ('Vivian','Serena'):raise ValueError()
    with torch.inference_mode():
        wavs,sr=model.generate_custom_voice(text=text,language='Chinese',speaker=speaker,non_streaming_mode=True,
                   max_new_tokens=min(1024,max(100,9*len(text)+30)),temperature=.82,top_p=.92)
        torch.cuda.synchronize()
    y=np.asarray(wavs[0],dtype=np.float32).ravel()
    if len(y)<sr*.3 or not np.isfinite(y).all() or np.max(np.abs(y))<.001:raise ValueError('录音输出无效。')
    if np.max(np.abs(y))>0.99:y=y*(.99/np.max(np.abs(y)))
    sf.write(path if hasattr(path,"write") else str(path),y,sr,format='WAV',subtype='PCM_16')
    return dict(seconds=len(y)/sr,rate=sr,peak=float(np.max(np.abs(y))),rms=float(np.sqrt(np.mean(y*y))))



