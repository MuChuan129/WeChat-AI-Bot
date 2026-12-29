"""Serena and local Kokoro synthesis to mono PCM for the WeChat cable."""
import threading, re, wave, io, os
from pathlib import Path
from serena_client import client, VOICE
NAMES=('元气动漫','清甜自然','温柔轻声','系统语音',VOICE)
_listener=None
def listening(log):
    global _listener
    _listener=log
    if current()==VOICE:client.start(log)
def stop():
    global _listener
    _listener=None
    client.stop()
_pack=Path(__file__).resolve().with_name('voicepack')
_config=Path(os.environ.get("LOCALAPPDATA","."))/os.getenv("GR_PROFILE","WeChatAIBot")/"voice-choice.txt"
_lock=threading.Lock()
_engine=None
def current():
    try:
        name=_config.read_text("utf8").strip()
        if name in NAMES:return name
    except OSError:pass
    return NAMES[0]
def select(name):
    if name in NAMES:
        _config.parent.mkdir(exist_ok=True,parents=True)
        _config.write_text(name,'utf8')
        if name!=VOICE:client.stop()
        elif _listener is not None:client.start(_listener)
def _load():
    global _engine
    if _engine is None:
        import sherpa_onnx as s
        p=lambda name:str(_pack/name)
        config=s.OfflineTtsKokoroModelConfig(model=p('model.int8.onnx'),voices=p('voices.bin'),tokens=p('tokens.txt'),
                    lexicon=p('lexicon-zh.txt')+','+p('lexicon-us-en.txt'))
        tts=s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(kokoro=config,num_threads=4),rule_fsts=p('date-zh.fst')+','+p('number-zh.fst'))
        if not tts.validate():raise ValueError('voice pack')
        _engine=s.OfflineTts(tts)
    return _engine
def wav(text,name=None):
    import numpy as np
    i=NAMES.index(name or current())
    if NAMES[i]=='系统语音':return None
    text=re.sub(r'[\x00-\x1f\x60#*]|[\U00010000-\U0010ffff]','',text)
    text=re.sub(r'(?<![a-zA-Z])AI(?![a-zA-Z])','人工智能',text,flags=re.I).replace('！','！ ').replace('；','。').strip()
    text=text[:145].rstrip('，、')
    if not text:return None
    if text[-1] not in '。！？.!?':text+='。'
    if NAMES[i]==VOICE:
        sound=client.wav(text)
        if sound is not None:return sound
        i=NAMES.index('清甜自然')
    with _lock:
        audio=_load().generate(text,sid=(11,3,4)[i],speed=(1.055,1.02,1.04)[i])
        x=np.array(audio.samples,dtype=np.float32)
    if len(x)<1600 or not np.isfinite(x).all():raise ValueError("invalid audio")
    peak=float(np.abs(x).max())
    if peak<.015:raise ValueError("empty audio")
    rate=audio.sample_rate*(1.,1.015,1.)[i]
    y=np.interp(np.arange(0,len(x),max(rate/22050,len(x)/1058400)),np.arange(len(x)),x)
    y=np.clip(y*(29800/peak),-32000,32000).astype('<i2')
    data=io.BytesIO()
    with wave.open(data,'wb') as f:
        f.setparams((1,2,22050,0,'NONE',''))
        f.writeframes(y.tobytes())
    return data.getvalue()

