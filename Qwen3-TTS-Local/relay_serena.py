"""One local child, stdin/stdout only. No socket, files, credentials or text logs."""
import sys,os,ctypes,io,struct
if os.name=='nt':
    ctypes.windll.kernel32.SetDllDirectoryW(None)
pipe=sys.stdout.buffer
sys.stdout=sys.stderr
import engine

def main():
    model=engine.load(accelerated=True)
    import torch
    pipe.write(b'QW22')
    pipe.flush()
    while True:
        packet=sys.stdin.buffer.read(4)
        if len(packet)!=4:return
        size=struct.unpack('!I',packet)[0]
        if not 1<=size<=1024:return
        raw=sys.stdin.buffer.read(size)
        if len(raw)!=size:return
        text=raw.decode('utf8')
        if not 1<=len(text)<=146:return
        audio=io.BytesIO()
        r=engine.synth(model,text,'Serena',audio)
        if r['rate']!=24000 or not .3<=r['seconds']<=82 or r['rms']<.001:return
        data=audio.getvalue()
        torch.cuda.empty_cache()
        pipe.write(struct.pack('!I',len(data))+data)
        pipe.flush()
if __name__=='__main__':
    main()
