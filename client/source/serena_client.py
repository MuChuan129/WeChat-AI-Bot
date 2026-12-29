"""Local Qwen worker. Keep IPC private to Group Relay. No network or file handoff."""
import atexit,io,os,struct,subprocess,threading,time,wave
from pathlib import Path

LAB=Path(os.environ.get("LOCALAPPDATA","."))/"Programs"/"Qwen3-TTS-Local"
VOICE="Serena"
class LocalVoice:
    def __init__(self):
        self._serial=threading.Lock()
        self._state=threading.Lock()
        self._child=None
        self._active=False
        self._log=None
        self._retry=0
    def _say(self,msg):
        if self._log:self._log(msg)
    def _drop(self,child):
        if child is None:return
        with self._state:
            if self._child is child:self._child=None
        if child.poll() is None:
            try:child.kill()
            except OSError:pass
    def stop(self):
        with self._state:
            self._active=False
            child=self._child
            self._child=None
        self._drop(child)
    def start(self,log):
        with self._state:
            self._active=True
            self._retry=0
            self._log=log
        threading.Thread(target=self._work,args=(None,),daemon=True,name='SerenaWarmup').start()
    def _open(self):
        with self._state:
            if not self._active or time.monotonic()<self._retry:return None
            if self._child and self._child.poll() is None:return self._child
            py=LAB/'venv'/'Scripts'/'python.exe'
            script=LAB/'relay_serena.py'
            if not py.is_file() or not script.is_file():raise FileNotFoundError()
            self._say("正在后台准备 Serena 本地语音…")
            env={k:v for k,v in os.environ.items() if not k.startswith(('PYTHON','_PYI_'))}
            child=subprocess.Popen([str(py),'-E','-s','-B','-u','-X','utf8',str(script)],
                cwd=str(LAB),env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self._child=child
        if self._timed_read(child,4,70)!=b'QW22':raise ValueError('worker not ready')
        self._say("Serena 已就绪，语音在本机生成。")
        return child
    def _timed_read(self,child,n,timeout):
        timer=threading.Timer(timeout,self._drop,args=(child,))
        timer.daemon=True
        timer.start()
        try:
            out=bytearray()
            while len(out)<n:
                b=child.stdout.read(n-len(out))
                if not b:raise EOFError()
                out.extend(b)
            return bytes(out)
        finally:timer.cancel()
    def _work(self,text):
        with self._serial:
            try:
                child=self._open()
                if not child or text is None:return None
                raw=text.encode('utf8')
                start=time.monotonic()
                child.stdin.write(struct.pack('!I',len(raw))+raw)
                child.stdin.flush()
                n=struct.unpack('!I',self._timed_read(child,4,90))[0]
                if not 14444<=n<=4000000:raise ValueError()
                data=self._timed_read(child,n,8)
                with wave.open(io.BytesIO(data),'rb') as w:
                    if (w.getframerate(),w.getnchannels(),w.getsampwidth())!=(24000,1,2):raise ValueError()
                    frames=w.getnframes()
                    if len(w.readframes(frames))!=frames*2 or frames<7200:raise ValueError()
                self._say(f"Serena 合成完成，用时 {time.monotonic()-start:.1f} 秒，语音 {frames/24000:.1f} 秒。")
                return data
            except (OSError,ValueError,EOFError,struct.error,wave.Error):
                with self._state:
                    failed=self._child
                    if self._active:
                        self._retry=time.monotonic()+60
                        self._say("Serena 暂时不可用，先用清甜自然，稍后自动重试。")
                self._drop(failed)
                return None
    def wav(self,text):
        return self._work(text)
client=LocalVoice()
atexit.register(client.stop)
