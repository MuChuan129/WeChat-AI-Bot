"""Local Qwen audition. Does not open a server or send text to a remote service."""
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
import queue,threading,time,os,sys,traceback,winsound
from contextlib import redirect_stdout,redirect_stderr
import engine
base=Path(__file__).resolve().parent
if sys.stdout is None:sys.stdout=open(base/'runtime.log','w',encoding='utf-8')
if sys.stderr is None:sys.stderr=sys.stdout
folder=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else base/'试听'
choices={'Vivian  ·  明亮':'Vivian','Serena  ·  温柔':'Serena'}
model=None
current=None
running=False
updates=queue.Queue()
def worker(text,voice):
    global model
    try:
        if model is None:
            updates.put('首次加载模型，请稍候…')
            model=engine.load(accelerated=True)
        updates.put('本机合成中…')
        dest=folder/'我的语音'
        dest.mkdir(parents=True,exist_ok=True)
        path=dest/(voice+'-'+time.strftime('%Y%m%d-%H%M%S')+'.wav')
        t=time.perf_counter()
        result=engine.synth(model,text,voice,path)
        updates.put((path,result['seconds'],time.perf_counter()-t))
    except Exception as e:
        traceback.print_exc()
        sys.stderr.flush()
        updates.put((None,None,None))
def start():
    global running,t0
    if running:return
    s=edit.get('1.0','end-1c').strip()
    if not s or len(s)>120:
        messagebox.showinfo('试听','请填写 1 至 120 个字。');return
    running=True
    t0=time.perf_counter()
    make.config(state='disabled');play.config(state='disabled')
    winsound.PlaySound(None,0)
    status.set('正在准备…')
    threading.Thread(target=worker,args=(s,choices[voice.get()]),daemon=True).start()
def check():
    global current,running
    while not updates.empty():
        e=updates.get()
        if isinstance(e,str):status.set(e);continue
        current,length,elapsed=e
        running=False
        make.config(state='normal')
        if current:
            status.set(f'音频 {length:.1f} 秒  ·  合成 {elapsed:.1f} 秒  ·  已存入「我的语音」')
            play.config(state='normal')
        else:
            status.set('未能合成，请关闭占用显存的程序后重开试听器。')
    timer.config(text=('%d 秒'%(time.perf_counter()-t0)) if running else '')
    root.after(250,check)
def playback():
    if current and current.is_file():winsound.PlaySound(str(current),winsound.SND_ASYNC | winsound.SND_FILENAME)
def show():
    p=folder/'我的语音'
    p.mkdir(parents=True,exist_ok=True)
    os.startfile(str(p))
def close():
    if running and not messagebox.askyesno('结束试听','当前仍在合成。要中止并退出吗？'):return
    winsound.PlaySound(None,0)
    root.destroy()
if __name__=='__main__':
    import ctypes
    ctypes.windll.user32.SetProcessDPIAware()
    root=tk.Tk()
    root.title('Qwen3-TTS   /   本机试听')
    bg='#f3f5f9'; ink='#192b43';accent='#234b87'
    root.configure(bg=bg,padx=25,pady=20)
    root.columnconfigure(0,weight=1)
    root.rowconfigure(3,weight=1)
    def font(n,b='normal'):return ('Microsoft YaHei UI',n,b)
    tk.Label(root,text='中文语音试听',font=font(19,'bold'),fg=ink,bg=bg).grid(row=0,column=0,sticky='w')
    tk.Label(root,text='Qwen3-TTS 0.6B   ·   仅在本机运行   ·   关闭窗口释放显存',font=font(10),fg='#536581',bg=bg).grid(row=1,column=0,sticky='w',pady=(3,12))
    line=tk.Frame(root,bg=bg);line.grid(row=2,column=0,sticky='ew',pady=(0,10))
    voice=tk.StringVar(value=next(iter(choices)))
    for key in choices:
        tk.Radiobutton(line,text=key,variable=voice,value=key,fg=ink,bg=bg,font=font(11,'bold')).pack(side='left',padx=(0,22))
    edit=tk.Text(root,width=46,height=6,wrap='char',font=font(12),fg=ink,bg='white',relief='flat',padx=14,pady=12,undo=True)
    edit.grid(row=3,column=0,sticky='nsew')
    edit.insert('1.0','嗨，我是豆灵！今天想听点什么呀？要不，先来听听昨天的科技新闻吧。')
    line=tk.Frame(root,bg=bg);line.grid(row=4,column=0,sticky='ew',pady=16)
    def button(label,cmd,back,fore):
        b=tk.Button(line,text=label,command=cmd,bg=back,fg=fore,relief='flat',font=font(11,'bold'),padx=15,pady=6)
        b.pack(side='left',padx=(0,10))
        return b
    make=button('生成语音',start,accent,'white')
    play=button('播放',playback,'white',accent);play.config(state='disabled')
    button('打开目录',show,'white',accent)
    timer=tk.Label(line,font=font(10),fg=ink,bg=bg);timer.pack(side='right')
    status=tk.StringVar(value='一次最多 120 字。生成完成后点击播放。')
    tk.Label(root,textvariable=status,fg=ink,bg=bg,font=font(10)).grid(row=5,column=0,sticky='w')
    root.protocol('WM_DELETE_WINDOW',close)
    root.after(250,check)
    root.mainloop()

