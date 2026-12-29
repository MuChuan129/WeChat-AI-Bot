"""Explicit local commands from the two pinned members. Never interpret model or web output."""
import datetime as dt
import json, os, re, subprocess, threading, time, uuid, webbrowser
from pathlib import Path
from urllib.parse import quote_plus
from dataclasses import dataclass
from profile_memory import group_scope,member_scope
import plan
ROOT=Path.home()/'Documents'/'豆灵公开版'/os.getenv('GR_PROFILE','WeChatAIBot')
STATE=Path(os.environ.get('LOCALAPPDATA','.'))/os.getenv("GR_PROFILE","WeChatAIBot")
_LOCK=threading.RLock()
APPS={'计算器':'calc.exe','记事本':'notepad.exe','画图':'mspaint.exe','资源管理器':'explorer.exe','文件资源管理器':'explorer.exe'}
@dataclass(frozen=True)
class Action:
    verb:str
    arg:str=''
    delay:int=0

def parse(q):
    q=re.sub(r'^(?:豆灵|麻烦|请你?|能不能|帮我|给我|在我的电脑上|在电脑上|电脑上|电脑端|电脑操作[：:]?|/电脑\s*)+','',q.strip()).strip().rstrip('。！!？?')
    if re.fullmatch(r'(?:打开|启动|运行)(?:一下|我的|电脑上的|电脑的|电脑)?(?:计算器|记事本|画图|文件资源管理器|资源管理器|工作台|豆灵工作台|浏览器|默认浏览器)',q):
        return Action('open',re.sub(r'^(?:打开|启动|运行)(?:一下|我的|电脑上的|电脑的|电脑)?','',q))
    m=re.fullmatch(r'(?:在|打开|用)?(?:默认)?浏览器(?:里|中|并|帮我|，|去|\s)*(?:搜一下|搜搜|搜索|查找|搜|查一下)\s*[：:]?\s*(.{1,130})',q)
    if m:return Action('browser',m[1])
    m=re.fullmatch(r'(?:记一笔|记录笔记|新建笔记|添加笔记|写笔记|帮我记下|记下|记笔记|保存笔记|在记事本里写)[：:，\s]*(.{1,280})',q)
    if m:return Action('note',m[1])
    if re.fullmatch(r'(?:自动)?(?:分类整理|整理一下|整理|归类)(?:我的)?(?:豆灵)?(?:工作台|专用文件夹|工作文件夹)(?:里的|中的|的)?(?:所有)?(?:文件)?',q):return Action('sort')
    if re.fullmatch(r'(?:查看|列出|显示)?(?:我的)?(?:定时)?提醒列表',q):return Action('list')
    m=re.fullmatch(r'(\d{1,4})\s*(分钟|秒钟?|小时|天)(?:以|之)?后\s*提醒我[：:，\s]*(.{1,100})',q)
    if m:return Action('remind',m[3],int(m[1])*{'天':86400,'小时':3600,'分钟':60,'秒钟':1,'秒':1}[m[2]])
    m=re.fullmatch(r'(今天|明天|后天)?(上午|早上|下午|晚上)?(\d{1,2})(?:点|时|:|：)(半|\d{1,2})?分?\s*提醒我[：:，\s]*(.{1,100})',q)
    if m:
        hour=int(m[3]);minute=30 if m[4]=='半' else int(m[4] or 0)
        if m[2] in ('下午','晚上') and hour<12:hour+=12
        if hour>23 or minute>59:return Action('invalid')
        now=dt.datetime.now()
        when=now.replace(hour=hour,minute=minute,second=0,microsecond=0)+dt.timedelta(days={'明天':1,'后天':2}.get(m[1],0))
        if not m[1] and when<=now:when+=dt.timedelta(days=1)
        return Action('remind',m[5],int((when-now).total_seconds()+.999))
    if re.match(r'^(?:提醒我|设置提醒)(?:在)?',q):
        rest=re.sub(r'^(?:提醒我|设置提醒)(?:在)?','',q)
        m=re.match(r'(\d{1,4}(?:分钟|秒|小时|天)后)(.+)',rest)
        if m:return parse(m[1]+'提醒我'+m[2])
    if re.match(r'^(?:打开|启动|运行|执行|关闭|关机|重启电脑|删除文件|截屏|发送桌面|运行命令)',q):return Action('unsupported')

def view_request(q):
    return bool(re.search(r'(?:并|再|然后|同时|在电脑上|制作后|在本机|完成后|做好后)打开(?:文件|查看|报告|文档|它|看看)?[。！! ]*$',q))

def authorized(job,keys):
    if not job.speaker_key or job.is_self or job.speaker_key not in keys or not member_scope(job.speaker_key):return False
    try:
        value=plan.protect((STATE/'desktop-members.bin').read_bytes(),True).decode()
        return bool(value and group_scope(keys)==value)
    except Exception:return False

def _dir(name=''):
    base=ROOT
    root=base/name
    for folder in (base,root):
        if folder.is_symlink() or folder.is_junction():raise ValueError()
        folder.mkdir(exist_ok=True,parents=True)
    if root.resolve()!=root.absolute():raise ValueError()
    return root

def _name(folder,base,ext):
    return _dir(folder)/(base+'-'+dt.datetime.now().strftime('%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:5]+ext)

def report(product):
    if product.kind not in ('docx','xlsx','pptx','pdf','txt','png'):raise ValueError()
    p=_name('报告','豆灵报告','.'+product.kind)
    with p.open('xb') as f:f.write(product.data)
    os.startfile(str(p))
    return '已在电脑打开生成的报告。'

def _read():
    p=STATE/'local-alerts.bin'
    if not p.exists():return []
    return json.loads(plan.protect(p.read_bytes(),True))
def _write(items):
    STATE.mkdir(exist_ok=True,parents=True)
    path=STATE/'local-alerts.bin'
    temp=path.with_suffix('.tmp')
    temp.write_bytes(plan.protect(json.dumps(items,ensure_ascii=False).encode()))
    temp.replace(path)
def due():
    with _LOCK:
        jobs=_read();now=time.time()
        ready=[v for v in jobs if v[0]<=now]
        if ready:_write([v for v in jobs if v[0]>now])
        return [v[1] for v in ready if v[0]>now-86400]

def run(action,owner):
    v,a=action.verb,action.arg
    if v=='browser':
        if not webbrowser.open_new_tab('https://www.bing.com/search?q='+quote_plus(a)):raise OSError()
        return '已在电脑浏览器打开搜索页。'
    if v=='open':
        if a in APPS:
            exe=Path(os.environ['SystemRoot'])/('' if a.endswith('资源管理器') else 'System32')/APPS[a]
            subprocess.Popen([str(exe)],cwd=exe.parent,close_fds=True)
        elif a in ('工作台','豆灵工作台'):os.startfile(str(_dir()))
        elif a in ('浏览器','默认浏览器'):
            if not webbrowser.open_new_tab('https://www.bing.com/'):raise OSError()
        else:raise ValueError()
        return '已请求电脑打开'+a+'。'
    if v=='note':
        p=_name('笔记','便签','.txt')
        with p.open('x',encoding='utf-8-sig') as f:f.write(a+'\n')
        return '已保存到电脑的「豆灵工作台 / 笔记」。'
    if v=='sort':
        count=0
        for p in list(_dir().iterdir())[:500]:
            if p.is_symlink() or p.is_junction() or not p.is_file():continue
            category=next((k for k,exts in {'表格':'xlsx csv','文档':'pdf docx txt md pptx','图片':'png jpg jpeg webp bmp','音视频':'wav mp3 mp4 mov'}.items() if p.suffix[1:].lower() in exts.split()),None)
            if not category:continue
            dest=_dir(category)/p.name
            if dest.exists():continue
            try:p.rename(dest);count+=1
            except OSError:pass
        return f'已在「豆灵工作台」分类整理 {count} 个文件，重名和占用文件已跳过。'
    if v=='list':
        with _LOCK:count=sum(1 for j in _read() if j[2]==owner)
        return f'你有 {count} 个电脑提醒待触发。'
    if v=='remind':
        if not 1<=action.delay<=31*86400:return '请指定未来 31 天内的提醒时间。'
        with _LOCK:
            jobs=_read()
            if len(jobs)>=40:return '本机已保存 40 条提醒，请稍后再添加。'
            when=time.time()+action.delay
            _write(jobs+[[when,a,owner]])
        return '已设置电脑弹窗提醒，时间为'+time.strftime('%m月%d日 %H:%M:%S',time.localtime(when))+'，请保持豆灵运行。'
    return '这个操作暂不支持。可打开计算器、记事本或工作台，也可用浏览器搜索、记笔记、设提醒。'

