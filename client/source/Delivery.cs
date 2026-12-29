using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Automation;
using A=System.Windows.Automation.AutomationElement;
using System.Speech.Synthesis;
partial class WeChatLink {
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr h,int cmd);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int height,uint flags);
    [DllImport("user32.dll")] static extern bool IsZoomed(IntPtr h);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h,uint msg,IntPtr wp,IntPtr lp);
    static IntPtr parked;
    static System.Windows.Rect original;
    static bool maximized;
    static void Wake(IntPtr h){
        if(h!=IntPtr.Zero && IsWindow(h) && (!IsWindowVisible(h)||IsIconic(h))){
            ShowWindowAsync(h,4);
            for(int i=0;i<12&&(IsIconic(h)||!IsWindowVisible(h));i++)Thread.Sleep(60);
            Thread.Sleep(180);
        }
    }
    static void Park(IntPtr h){
        if(parked!=IntPtr.Zero)return;
        Wake(h);
        maximized=IsZoomed(h);
        if(maximized){ShowWindowAsync(h,9);Thread.Sleep(220);}
        original=A.FromHandle(h).Current.BoundingRectangle;
        Require(original.Width>400 && original.Width<10000,Wrong);
        int x=System.Windows.Forms.SystemInformation.VirtualScreen.Left-(int)original.Width-16;
        Require(SetWindowPos(h,new IntPtr(1),x,(int)original.Top,0,0,17),"无法收起微信。");
        parked=h;
    }
    static void Restore(){
        var h=parked;
        if(h==IntPtr.Zero || !IsWindow(h))return;
        parked=IntPtr.Zero;
        Wake(h);
        SetWindowPos(h,IntPtr.Zero,(int)original.Left,(int)original.Top,0,0,21);
        if(maximized)ShowWindowAsync(h,3);
    }
    static void FocusChat(){
        string key=BoundKey();
        foreach(var proc in System.Diagnostics.Process.GetProcessesByName("Weixin"))using(proc){
            var h=proc.MainWindowHandle;
            if(h==IntPtr.Zero)continue;
            var w=A.FromHandle(h);
            if(w==null||w.Current.ClassName!="mmui::MainWindow")continue;
            var title=ById(w,Line+"current_chat_name_label");
            if(title!=null&&title.Current.Name==Target){Wake(h);return;}
            if(IsIconic(h) && title==null){Wake(h);Thread.Sleep(200);}
            var choices=w.FindAll(TreeScope.Descendants,new PropertyCondition(A.ControlTypeProperty,ControlType.ListItem))
                .Cast<A>().Where(a=>a.Current.ClassName.ToLowerInvariant().Contains("session") &&
                Regex.IsMatch(a.Current.Name,@"^"+Regex.Escape(Target)+@"(?:\s|$|\(|（)")).ToList();
            if(choices.Count!=1)continue;
            Wake(h);
            if(ProfileKey(w)!=key)continue;
            var r=choices[0].Current.BoundingRectangle;
            if(r.Width<60||choices[0].Current.IsOffscreen)continue;
            ClickButton(w,choices[0]);Thread.Sleep(400);return;
        }
    }
    static A FindDialog(View v){
        var win=v.window.FindFirst(TreeScope.Children,new PropertyCondition(A.ClassNameProperty,"#32770"));
        if(win==null)win=A.RootElement.FindFirst(TreeScope.Children,new AndCondition(new PropertyCondition(A.ProcessIdProperty,pinnedPid),new PropertyCondition(A.ClassNameProperty,"#32770")));
        return win!=null && win.Current.ProcessId==pinnedPid?win:null;
    }
    static A WaitFor(Func<A> get,int times=28){
        for(int i=0;i<times;i++){Thread.Sleep(110);A a=get();if(a!=null)return a;}
        return null;
    }
    static A Named(A root,string name){
        return root.FindFirst(TreeScope.Descendants,new PropertyCondition(A.NameProperty,name));
    }
    static void FilePicker(View v,Req req,string path,bool incoming,bool dry=false){
        var win=WaitFor(()=>FindDialog(v));
        Require(win!=null && Regex.IsMatch(win.Current.Name,incoming?"另存|保存":"选择文件|打开"),"微信未打开正确的文件选择框。");
        var hwnd=new IntPtr(win.Current.NativeWindowHandle);
        var field=WaitFor(()=>win.FindFirst(TreeScope.Descendants,new AndCondition(
            new PropertyCondition(A.AutomationIdProperty,incoming?"1001":"1148"),new PropertyCondition(A.ControlTypeProperty,ControlType.Edit))));
        Require(field!=null,"未找到文件名输入框。");
        var edit=(ValuePattern)field.GetCurrentPattern(ValuePattern.Pattern);
        var ok=win.FindFirst(TreeScope.Descendants,new AndCondition(new PropertyCondition(A.AutomationIdProperty,"1"),new PropertyCondition(A.ClassNameProperty,"Button"))); 
        Require(ok!=null && Regex.IsMatch(ok.Current.Name,incoming?"保存":"打开|确定|选择"),"文件选择框的按钮无法核对。");
        edit.SetValue(path);
        Thread.Sleep(120);
        v.CheckBinding();CheckAnchor(v,req);
        Require(edit.Current.Value==path && ok.Current.IsEnabled && A.Equals(win,FindDialog(v)),Wrong);
        if(dry){PostMessage(hwnd,0x10,IntPtr.Zero,IntPtr.Zero);return;}
        Require(PostMessage(new IntPtr(ok.Current.NativeWindowHandle),0xF5,IntPtr.Zero,IntPtr.Zero),"微信文件选择框异常。");
        for(int i=0;i<25 && IsWindow(hwnd);i++)Thread.Sleep(100);
        Require(!IsWindow(hwnd),"文件选择尚未完成，请核对窗口。");
    }
    static string StudioPath(string path,string sub){
        var root=Path.Combine(Path.GetDirectoryName(AccountPath),"studio",sub)+Path.DirectorySeparatorChar;
        Require(path!=null && Path.GetFullPath(path).StartsWith(root,StringComparison.OrdinalIgnoreCase)
            && Path.GetDirectoryName(Path.GetFullPath(path))==root.TrimEnd('\\') && !Path.GetFileName(path).Contains(":"),Wrong);
        return path;
    }
    static void Press(A w,int x,int y,uint code,int flags){
        var h=new IntPtr(w.Current.NativeWindowHandle);
        var p=new Point{x=x,y=y};
        RequireUsableHandle(h);
        Require(ScreenToClient(h,ref p)&&p.x>0&&p.y>0&&p.x<32768&&p.y<32768,Wrong);
        Require(PostMessage(h,code,new IntPtr(flags),new IntPtr((p.y<<16)|p.x)),Wrong);
    }
    static void PressButton(View v,A b){
        var r=b.Current.BoundingRectangle;
        int x=(int)(r.Left+r.Width/2),y=(int)(r.Top+r.Height/2);
        Press(v.window,x,y,0x201,1);Press(v.window,x,y,0x202,0);
    }
    static bool WasSent(View v,string filename){
        foreach(A row in v.list.FindAll(TreeScope.Children,Condition.TrueCondition)){
            if(row.Current.ClassName.Contains("Text"))continue;
            if(row.Current.Name.Contains(filename))return true;
        }
        return false;
    }
    static A ConfirmBox(View v){
        foreach(A root in new A[]{v.window,A.RootElement}){
            foreach(A a in root.FindAll(TreeScope.Children,new PropertyCondition(A.ProcessIdProperty,pinnedPid))){
                var c=a.Current.ClassName.ToLowerInvariant();
                if(c.Contains("confirm")||c.Contains("sendfile")||c.Contains("sendimage")||c.Contains("sendmsg")||c.Contains("sendmessage"))return a;
            }
        }
        return null;
    }
    static object SendProduct(View v,Req req,bool dry=false){
        var path=StudioPath(req.path,"out");
        string filename=Path.GetFileName(path);
        Require(File.Exists(path)&&FindDialog(v)==null&&ConfirmBox(v)==null&&v.Draft()==""&&!WasSent(v,filename),"文件、草稿或已有弹窗状态异常。");
        if(path.EndsWith(".wav",StringComparison.OrdinalIgnoreCase)&&!dry){var voice=TrySpeech(v,req);if(voice!=null)return voice;}
        var btn=Named(v.window,"发送文件");
        Require(btn!=null&&btn.Current.ClassName=="mmui::XButton","微信文件按钮不可用。");
        CheckAnchor(v,req);
        PressButton(v,btn);
        FilePicker(v,req,path,false,dry);
        if(dry)return new {ready=true};
        bool clicked=false;
        for(int i=0;i<54;i++){
            Thread.Sleep(165);
            v.CheckBinding();
            if(WasSent(v,filename))return new {sent=true};
            if(clicked)continue;
            if(v.Draft()=="\uFFFC"){
                CheckAnchor(v,req);
                var sendButton=v.Button();
                v.CheckBinding();
                Require(v.Draft()=="\uFFFC" && sendButton.Current.IsEnabled,Wrong);
                clicked=true;ClickButton(v.window,sendButton);continue;
            }
            A box=ConfirmBox(v);
            if(box==null)continue;
            var send=Named(box,"发送")??Named(box,"发送(S)");
            if(send==null||send.Current.IsOffscreen||!send.Current.IsEnabled)continue;
            bool file=false,group=false;
            foreach(A e in box.FindAll(TreeScope.Descendants,Condition.TrueCondition)){
                string n=e.Current.Name??"";
                if(n.Contains(filename))file=true;
                if(n.Contains(Target))group=true;
            }
            if(!file&&!group)continue;
            CheckAnchor(v,req);v.CheckBinding();
            var root=box.Current.NativeWindowHandle==0?v.window:box;
            clicked=true;ClickButton(root,send);
        }
        throw new Halt("文件发送状态未确认，不重复投递。请核对微信。");
    }
    static bool FileRow(string cls){return Regex.IsMatch(cls,@"Chat.*(File|Doc).*View",RegexOptions.IgnoreCase);}
    static bool VoiceRow(string cls){return Regex.IsMatch(cls,@"Chat.*(Voice|Audio).*View",RegexOptions.IgnoreCase);}
    static bool ImageRow(string cls){return Regex.IsMatch(cls,@"Chat.*(Image|Pic).*View",RegexOptions.IgnoreCase);}
    static string FileNameIn(string text){
        var m=Regex.Match(text??"", @"(?i)(?:^|\n|文件[：: ]+|\[文件\]\s*)([^\r\n\\/:*?""<>|]{1,150}\.(?:docx|xlsx|pptx|txt|pdf|md|csv|json|png|jpg|jpeg|bmp|webp|py|js|ts|html|xml|log|yaml|css|cpp|java|c))(?=\s|$)");
        return m.Success?m.Groups[1].Value.Trim():"";
    }
    static string MediaKind(string question,A prev){
        if(question==""||prev==null)return "";
        string cls=prev.Current.ClassName;
        if(FileRow(cls)||cls=="mmui::ChatBubbleItemView"&&prev.Current.Name.StartsWith("文件\n")){
            return Regex.IsMatch(question,"文件|表格|文档|这个|这份|分析|总结|读|识别|提取|整理|转|做|看看|写|改|翻译|内容|附件|题|解答|[pP][dD][fF]|[pP][pP][tT]|[wW]ord|[eE]xcel|[xX]lsx")?"file":"";
        }
        if(VoiceRow(cls)&&Regex.IsMatch(question,"引用.*语音|上条|刚才|这条|这段|听听|听下|转写|转文字|说了|语音内容|语音里|回答上|语音消息|听一下"))return "voice";
        if(ImageRow(cls)&&Regex.IsMatch(question,"图|照片|截图|看下|看看|识别|拍的"))return "image";
        return "";
    }
    static A Previous(View v,Req req){
        var item=v.Mention(req.nick,req.anchor);
        A prev=TreeWalker.RawViewWalker.GetPreviousSibling(item);
        for(int i=0;i<2&&prev!=null&&prev.Current.ClassName=="mmui::ChatItemView";i++)
            prev=TreeWalker.RawViewWalker.GetPreviousSibling(prev);
        if(prev==null||prev.Current.IsOffscreen||MediaKind(item.Current.Name,prev)!=req.media)return null;
        var text=item.Current.Name;
        if(text.Contains("\n")){
            string quote=text.Substring(text.IndexOf('\n')+1);
            if(req.media=="file"){
                string f=FileNameIn(prev.Current.Name);
                if(f==""||!quote.Contains(f))return null;
            }else if(req.media=="voice"&&!quote.Contains("语音"))return null;
            else if(req.media=="image"&&!quote.Contains("图片"))return null;
        }
        return prev;
    }
    static A Popup(View v){
        foreach(A root in new A[]{v.window,A.RootElement}){
            foreach(A a in root.FindAll(TreeScope.Children,new PropertyCondition(A.ProcessIdProperty,pinnedPid)))
                if(a.Current.ClassName.ToLowerInvariant().Contains("menu")||a.Current.ControlType==ControlType.Menu)return a;
        }
        return null;
    }
    static object ReadMedia(View v,Req req){
        A item=Previous(v,req);
        if(item==null||Popup(v)!=null||FindDialog(v)!=null)return new {missing=true};
        var r=item.Current.BoundingRectangle;
        double u=Avatar(v.window).Current.BoundingRectangle.Width;
        int x=(int)(r.Left+u*2.64),y=(int)(r.Top+Math.Min(r.Height*.68,u*1.52));
        if(!r.Contains(x,y)||!v.list.Current.BoundingRectangle.Contains(x,y))return new {missing=true};
        if(req.media=="image"){
            if(Preview(pinnedPid)!=null)return new {missing=true};
            ClickTarget(v.window,x,y,true);
            var viewer=WaitFor(()=>Preview(pinnedPid));
            if(viewer==null)return new {missing=true};
            try{
                for(int i=0;i<12;i++){
                    Thread.Sleep(140);
                    string status;
                    using(var image=PreviewOnly(viewer,out status)){
                        if(image==null)continue;
                        Require(A.Equals(item,Previous(v,req)),Wrong);
                        return new {jpeg=Jpeg(image)};
                    }
                }
                return new {missing=true};
            }finally{
                if(A.Equals(viewer,Preview(pinnedPid)))PostMessage(new IntPtr(viewer.Current.NativeWindowHandle),0x10,IntPtr.Zero,IntPtr.Zero);
            }
        }
        string file=FileNameIn(item.Current.Name);
        bool voice=req.media=="voice";
        if(!voice && file=="")return new {missing=true};
        var old=item.Current.Name;
        if(voice){
            var spoken=Regex.Match(old,@"^语音\s*\d+[""’′“”]?秒\s*(.+)$",RegexOptions.Singleline);
            if(spoken.Success && spoken.Groups[1].Value.Length<3000)return new {transcript=spoken.Groups[1].Value};
        }
        Press(v.window,x,y,0x204,2);Press(v.window,x,y,0x205,0);
        var menu=WaitFor(()=>Popup(v),14);
        if(menu==null)return new {missing=true};
        var action=menu.FindAll(TreeScope.Descendants,Condition.TrueCondition).Cast<A>()
            .FirstOrDefault(e=>Regex.IsMatch(e.Current.Name,voice?@"^(转文字|转换为文字|语音转文字)":@"^另存为")&&!e.Current.IsOffscreen);
        if(action==null){
            var h=new IntPtr(menu.Current.NativeWindowHandle);
            if(h!=IntPtr.Zero && h!=pinnedHandle)PostMessage(h,0x10,IntPtr.Zero,IntPtr.Zero);
            return new {missing=true};
        }
        Require(A.Equals(item,Previous(v,req)),Wrong);
        var pos=action.Current.BoundingRectangle;
        var root=menu.Current.NativeWindowHandle==0?v.window:menu;
        int ax=(int)(pos.Left+pos.Width/2),ay=(int)(pos.Top+pos.Height/2);
        Press(root,ax,ay,0x201,1);Press(root,ax,ay,0x202,0);
        if(voice){
            for(int i=0;i<44;i++){
                Thread.Sleep(205);
                var cur=Previous(v,req);
                if(cur==null||!A.Equals(item,cur))break;
                var line=cur.Current.Name;
                if(line.StartsWith(old)&&line.Length>old.Length&&!line.Contains("转换中")){
                    string transcript=line.Substring(old.Length).Trim();
                    if(transcript.Length>0&&transcript.Length<3000)return new {transcript=transcript};
                }
            }
            return new {missing=true};
        }
        var path=StudioPath(req.path+Path.GetExtension(file),"in");
        Require(!File.Exists(path),Wrong);
        FilePicker(v,req,path,true);
        for(int j=0;j<35;j++){
            Thread.Sleep(140);
            if(File.Exists(path)&&new FileInfo(path).Length>0){
                v.CheckBinding();
                return new {ext=Path.GetExtension(file)};
            }
        }
        return new {missing=true};
    }
    static int Speak(){
        using(var synth=new SpeechSynthesizer())
        using(var s=new MemoryStream()){
            synth.SelectVoiceByHints(VoiceGender.NotSet,VoiceAge.NotSet,0,System.Globalization.CultureInfo.GetCultureInfo("zh-CN"));
            synth.Rate=1;synth.SetOutputToWaveStream(s);
            synth.Speak(Console.In.ReadToEnd());synth.SetOutputToNull();
            s.Position=0;s.CopyTo(Console.OpenStandardOutput());
        }
        return 0;
    }
}



