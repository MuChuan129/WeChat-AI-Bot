"""Bounded group attachments. The model supplies content, never paths or executable code."""
import base64, csv, io, json, re, os, zipfile, time, hashlib, subprocess, uuid
from pathlib import Path
import threading
_pdf_lock=threading.RLock()
from dataclasses import dataclass
from bridge import SkipQuestion
from PIL import Image, ImageOps
from xml.etree import ElementTree as ET

FORMATS={'docx':r'word|docx?|文档|简历|报告文件','pptx':r'pptx?|幻灯片|演示文稿','xlsx':r'excel|xlsx?|表格|工作簿',
         'pdf':'pdf','txt':r'txt|文本文件','md':'markdown|md文件','csv':'csv','png':r'长图|海报|信息图|图表|柱状图'}
CREATE=r'做|作成|整理成|整理为|制成|发[个一给份]|导出|输出|生成|制作|给我|写|转成|转换|另存|保存|改成|改为|出一|产出|提供|创建|弄|画|绘制|下载|打包'
FOLLOW=r'上[一个次份]|这份|那份|刚才|之前|昨天|前面|再改|继续|刚刚|原文件|改成|改为|转成|加一|再加|上一版|再做|换成|前一|上述|续写|修改|润色|调整|加上|再来|重新|改一下|改下|再把|刚做|优化一下'
VOICE=r'用语音|语音总结|语音播报|语音介绍|语音说|语音告诉|念一下|用.{0,5}女声|用.{0,5}声音|语音(条|回复|回答|说|读|播报|念|发)|读出来|念给|朗读|说给我听|发.{0,6}语音|语音回|发声|语音讲'
LIMIT=20*1024*1024
MAX_CHARS=28000
ROOT=Path(os.environ.get('LOCALAPPDATA','.'))/os.getenv("GR_PROFILE","WeChatAIBot")/'studio'
@dataclass(frozen=True)
class Product:
    kind:str
    data:bytes
    title:str
    @property
    def filename(self):
        return re.sub(r'[^\w一-龥 -]','',self.title)[:28].strip()+'_'+uuid.uuid4().hex[:7]+'.'+self.kind

def output_kind(q):
    if re.search('不要.{0,3}(文件|语音)|只(要|用)文字',q): return ''
    if re.search(VOICE,q) or q.strip()=='语音': return 'wav'
    hits=sorted((m.start(),k) for k,v in FORMATS.items() for m in re.finditer(v,q,re.I))
    if hits and (re.search(CREATE,q,re.I) or re.search('^(一份|来个|来份)?(pptx?|pdf|excel|word|docx|xlsx)$',q.strip(),re.I)):
        return hits[-1][1]
    if re.search(r'(生成|做|发给我|导出|保存|写).{0,8}文件',q): return 'docx'
    return ''

def instruction(kind):
    if kind=='wav':
        return '用自然、活泼的中文口语回答，像朋友在语音聊天，分短句，避免播音腔。最多90字，不用标题、序号、表情、引用标记或网址。不要念出检索步骤。'
    if not kind: return ''
    spec={
        'pptx':'第一行标题。每张幻灯片用 ## 标题 开始，下面3至5条简短要点，每条单独一行。',
        'xlsx':'只给出带表头的标准 CSV，逗号分隔，含逗号的字段用双引号。不要其他说明。',
        'csv':'只给带表头的标准 CSV，逗号分隔，含逗号的字段用双引号。',
        'png':'第一行标题。若要求数据图，每行一组 标签|数字 ，否则输出分行的精炼海报文案，最多18行。'
    }.get(kind,'第一行标题。正文完整分段，二级标题前用 ## 。不要给制作教程。')
    return '你负责撰写成品内容，本机程序负责排版成'+kind+'并直接发送。只输出完整正文，无代码围栏或下载链接。'+spec+'忠实保留原资料，不编造数据。'

def _cache(owner):
    return ROOT/'recent'/(hashlib.sha256(owner.encode()).hexdigest()+'.bin')
def remember(owner,kind,content):
    if not owner or not content:return
    import plan
    p=_cache(owner)
    p.parent.mkdir(exist_ok=True,parents=True)
    for old in p.parent.glob('*.bin'):
        if time.time()-old.stat().st_mtime>86400: old.unlink(missing_ok=True)
    tmp=p.with_suffix('.tmp')
    tmp.write_bytes(plan.protect(json.dumps([time.time(),kind,content[:MAX_CHARS]],ensure_ascii=False).encode()))
    tmp.replace(p)
def recall(owner,q):
    if not owner or not re.search(FOLLOW,q):return '',''
    import plan
    try:
        ts,k,body=json.loads(plan.protect(_cache(owner).read_bytes(),True))
        if 0<=time.time()-ts<=86400:return k,body
    except Exception:pass
    return '',''

def _jpeg(im):
    if im.width*im.height>24000000: raise ValueError()
    im.thumbnail((1500,1500))
    out=io.BytesIO()
    ImageOps.exif_transpose(im).convert('RGB').save(out,'JPEG',quality=83)
    return base64.b64encode(out.getvalue()).decode()

def read_file(name,data):
    if not data or len(data)>LIMIT:raise ValueError()
    ext=Path(name).suffix.lower()
    f=io.BytesIO(data)
    pics=[]
    lines=[]
    count=0
    def add(line):
        nonlocal count
        if line.strip():
            count+=len(line)+1
            lines.append(line)
        return count>=MAX_CHARS
    if ext in ('.jpg','.jpeg','.webp','.png','.bmp'):
        with Image.open(f) as im:pics.append(_jpeg(im))
    elif ext=='.pdf':
        import pypdfium2 as pdf
        from threading import RLock
        with _pdf_lock, pdf.PdfDocument(data) as doc:
            for i in range(min(len(doc),100)):
                page=doc[i]
                txt=page.get_textpage().get_text_bounded()
                if len(txt.strip())<30 and len(pics)<4:
                    scale=min(2.0,1400/max(page.get_size()))
                    pics.append(_jpeg(page.render(scale=scale).to_pil().copy()))
                    txt+=' [见附图]'
                elif len(txt.strip())<30:txt+=' [未展开扫描页]'
                if add('第%d页 '%(i+1)+txt):break
            if len(doc)>100:add('[仅取前100页]')
    elif ext in ('.docx','.xlsx','.pptx'):
        with zipfile.ZipFile(f) as z:
            if len(z.infolist())>4000 or sum(e.file_size for e in z.infolist())>60000000:raise ValueError()
            def xml(n):
                x=z.read(n)
                if b'<!DOCTYPE' in x or b'<!ENTITY' in x: raise ValueError()
                return ET.fromstring(x)
            def texts(node):return ''.join(t.text or '' for t in node.iter() if t.tag.endswith('}t'))
            def ordered(pat):return sorted((n for n in z.namelist() if re.fullmatch(pat,n)),key=lambda n:int(re.search(r'\d+',n)[0]))
            if ext=='.xlsx':
                shared=[texts(i) for i in xml('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
                for n in ordered(r'xl/worksheets/sheet\d+\.xml'):
                    if add(n):break
                    for row in xml(n).iterfind('.//{*}row'):
                        values=[]
                        for c in row.findall('{*}c'):
                            val=c.findtext('{*}v') or texts(c)
                            if c.get('t')=='s':val=shared[int(val)]
                            values.append(c.get('r','')+'='+val)
                        if add('\t'.join(values)):break
            else:
                for n in (['word/document.xml'] if ext=='.docx' else ordered(r'ppt/slides/slide\d+\.xml')):
                    if count>=MAX_CHARS:break
                    for node in xml(n).iterfind('.//{*}p'):
                        if add(texts(node)):break
    elif ext in ('.txt','.md','.csv','.json','.py','.js','.ts','.html','.xml','.log','.yaml','.css','.cpp','.java','.c'):
        if b'\x00' in data[:2048] and not data.startswith((b'\xff\xfe',b'\xfe\xff')):raise ValueError()
        for enc in ('utf-8-sig','utf-16' if data[:2] in (b'\xff\xfe',b'\xfe\xff') else 'gb18030'):
            try:add(data.decode(enc));break
            except UnicodeError:continue
    if not lines and not pics:raise ValueError()
    return '\n'.join(lines)[:MAX_CHARS]+('\n[资料过长，已截取前段]' if count>MAX_CHARS else ''),pics

def clean(s):
    return re.sub(r'[\x00-\x08\x0b-\x1f]','',s).strip().lstrip('#• ').replace('**','').strip()
def rows(raw):
    result=[]
    for row in csv.reader(io.StringIO(raw),delimiter='\t' if '\t' in raw.splitlines()[0] else ','):
        if not row:continue
        result.append([("'"+v if re.match(r'^\s*[=+@\-]',v) and not re.fullmatch(r'-?\d+(\.\d+)?',v) else v)[:10000] for v in row[:120]])
    if not result:raise ValueError()
    return result

def make(kind,raw):
    raw=re.sub(r'\A\x60\x60\x60\w*\s*|\s*\x60\x60\x60\Z','',raw.strip()).strip()
    if not raw or len(raw)>60000:raise ValueError()
    lines=[l for l in raw.splitlines() if l.strip()]
    title=clean(lines[0])[:50] or '豆灵作品'
    out=io.BytesIO()
    if kind=='wav':
        import voice_local
        try:
            sound=voice_local.wav(raw)
            if sound:return Product(kind,sound,'语音')
        except Exception:pass
        tool=Path(__file__).with_name('WeChatLink.exe')
        proc=subprocess.run([str(tool),'speak'],input=raw[:160].encode(),capture_output=True,timeout=18,creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.stdout[:4]!=b'RIFF':raise ValueError()
        return Product(kind,proc.stdout,'语音')
    if kind in ('txt','md'):out.write(raw.encode('utf-8-sig'))
    elif kind in ('xlsx','csv'):
        table=rows(raw)
        title='数据表'
        if kind=='csv':
            st=io.StringIO()
            csv.writer(st).writerows(table)
            out.write(st.getvalue().encode('utf-8-sig'))
        else:
            import xlsxwriter
            book=xlsxwriter.Workbook(out,{'in_memory':True,'strings_to_formulas':False,'strings_to_urls':False})
            sheet=book.add_worksheet('数据')
            fmt=[book.add_format({'bg_color':bg,'font_color':col,'bold':not i,'valign':'vcenter','text_wrap':True,'font_name':'Microsoft YaHei'}) for i,(bg,col) in enumerate([('#105951','white'),('#F0F8F6','#153440'),('white','#153440')])]
            widths={}
            for i,row in enumerate(table):
                sheet.set_row(i,32 if not i else 28)
                for j,v in enumerate(row):
                    widths[j]=max(widths.get(j,14),min(54,len(v.encode('utf8'))*.78+6))
                    sheet.write(i,j,float(v) if i and re.fullmatch(r'-?(?:0|[1-9]\d{0,11})(?:\.\d{1,6})?',v) else v,fmt[0 if not i else 1+i%2])
            for j,w in widths.items():sheet.set_column(j,j,w)
            sheet.freeze_panes(1,0)
            if len(table)>1:sheet.autofilter(0,0,len(table)-1,max(widths))
            book.close()
    elif kind=='docx':
        from docx import Document
        from docx.shared import Pt,RGBColor
        from docx.oxml.ns import qn
        d=Document()
        for i,l in enumerate(lines):
            level=0 if i==0 else 1 if l.startswith('#') else 2
            p=d.add_paragraph(style=('Title','Heading 1','Normal')[level])
            p.paragraph_format.line_spacing=1.4
            r=p.add_run(clean(l))
            r.font.name='Microsoft YaHei'
            r._element.rPr.rFonts.set(qn('w:eastAsia'),'微软雅黑')
            r.font.size=Pt((23,16,11)[level])
            r.font.color.rgb=RGBColor.from_string('124E48' if level<2 else '233744')
        d.save(out)
    elif kind=='pptx':
        from pptx import Presentation
        from pptx.util import Inches,Pt
        from pptx.dml.color import RGBColor
        prs=Presentation()
        prs.slide_width=Inches(13.333)
        prs.slide_height=Inches(7.5)
        pages=[(title,[])]
        import textwrap
        for l in lines[1:]:
            if l.startswith('#'):
                pages.append((clean(l),[]));continue
            for phrase in textwrap.wrap(clean(l),34):
                if len(pages)==1 or len(pages[-1][1])>=6:pages.append((pages[-1][0],[]))
                pages[-1][1].append(phrase)
        if len(pages)>90:raise ValueError()
        for i,(heading,items) in enumerate(pages):
            slide=prs.slides.add_slide(prs.slide_layouts[6])
            bg=slide.background.fill;bg.solid();bg.fore_color.rgb=RGBColor.from_string('F2F8F6' if i else '104D49')
            def box(x,y,w,h,text,pt,color,bold=False):
                f=slide.shapes.add_textbox(*map(Inches,(x,y,w,h))).text_frame
                f.word_wrap=True
                p=f.paragraphs[0];p.text=text
                p.font.name='Microsoft YaHei';p.font.bold=bold;p.font.size=Pt(pt);p.font.color.rgb=RGBColor.from_string(color)
            box(.85,.44,11,.48,'%02d    /    %02d'%(i+1,len(pages)),14,'23A58D',True)
            box(.8,1 if i else 2.6,11.8,1.38 if i else 3,heading,24 if len(heading)>24 else (33 if i else 42),'114F48' if i else 'FFFFFF',True)
            for j,t in enumerate(items):
                box(.85,2.38+j*.75,.8,.6,'%02d'%(j+1),16,'158373',True)
                box(1.55,2.32+j*.75,11,.68,t.lstrip('- '),20,'233744')
        prs.save(out)
    elif kind=='pdf':
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
        d=Canvas(out,pagesize=(595,842))
        y=900
        for i,l in enumerate(lines):
            pt=21 if not i else 15 if l.startswith('#') else 11
            s=clean(l)
            while s:
                if y>770:
                    if i or s!=clean(l):d.showPage()
                    d.line(50,793,545,793)
                    d.drawString(510,40,str(d.getPageNumber()))
                    y=84
                n=int(480/pt)
                d.setFont('STSong-Light',pt)
                d.drawString(50,842-y,s[:n])
                s=s[n:];y+=pt*1.63
            y+=6
        d.save()
    elif kind=='png':
        from PIL import ImageDraw,ImageFont
        import textwrap
        body=[t for l in lines[1:] for t in textwrap.wrap(clean(l),25)]
        if len(body)>65:raise ValueError()
        im=Image.new('RGB',(1080,370+78*len(body)),'#F3F9F7')
        draw=ImageDraw.Draw(im)
        font=lambda n:ImageFont.truetype(str(Path(os.environ['WINDIR'])/'Fonts/msyh.ttc'),n)
        draw.rectangle((0,0,1080,250),'#104D49')
        draw.multiline_text((55,54),'\n'.join(textwrap.wrap(title,22)),fill='white',font=font(42))
        nums=[re.fullmatch(r'(.+?)\s*\|\s*(\d+(?:\.\d+)?)',t) for t in body]
        top=max([float(m[2]) for m in nums if m]+[1])
        for i,t in enumerate(body):
            y=290+i*78
            if nums[i]:
                m=nums[i];draw.rectangle((54,y+46,54+int(960*float(m[2])/top),y+54),'#0B9A7D')
                t=m[1]+'  '+m[2]
            draw.text((54,y),t,font=font(34),fill='#153740')
        im.save(out,'PNG')
    else:raise ValueError()
    return Product(kind,out.getvalue(),title)

