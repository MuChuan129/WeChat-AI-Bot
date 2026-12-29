// A private, local Windows UI Automation client. Input/output use the parent pipes only.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Automation;
using A=System.Windows.Automation.AutomationElement;
using System.Runtime.InteropServices;

partial class WeChatLink {
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr handle);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr handle);
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [StructLayout(LayoutKind.Sequential)] struct Point { public int x,y; }
    [DllImport("user32.dll")] static extern bool ScreenToClient(IntPtr window,ref Point p);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr window, uint msg,
        IntPtr key, IntPtr pos, uint flags, uint timeout, out IntPtr result);
    static void ClickButton(A window,A button,bool profile=false){
        var r=button.Current.BoundingRectangle;
        ClickTarget(window,(int)(r.X+r.Width/2),(int)(r.Y+r.Height/2),profile);
    }
    static void ClickTarget(A window,int x,int y,bool profile){
        var hwnd=new IntPtr(window.Current.NativeWindowHandle);
        RequireUsableHandle(hwnd);
        var p=new Point{x=x,y=y};
        Require(ScreenToClient(hwnd,ref p) && p.x>0 && p.y>0 && p.x<32768 && p.y<32768,Wrong);
        var pos=new IntPtr((p.y<<16)|p.x);
        IntPtr result;
        // A background, non-minimized window may be usable. A minimized or
        // hidden one has no verified live UI, do not click cached coordinates.
        RequireUsableHandle(hwnd);
        Require(SendMessageTimeout(hwnd,0x201,new IntPtr(1),pos,2,1500,out result)!=IntPtr.Zero,Wrong);
        Require(SendMessageTimeout(hwnd,0x202,IntPtr.Zero,pos,2,1500,out result)!=IntPtr.Zero,
            profile?AccountError:"未确认发送，请核对微信。");
    }

    public class Req {
        public string action, channel, nick, answer, anchor, binding, media, path;
    }
    public class Row {
        public string key, question, media;
        public bool picture;
    }
    // WeChat appends a separate accessibility line containing the quoted
    // author's name and message. Never export that line to the caller.
    internal static string MentionBody(string text,string nick,out bool picture){
        picture=false;
        if(String.IsNullOrEmpty(nick) || String.IsNullOrEmpty(text))return "";
        int split=text.IndexOf('\n');
        string first=(split<0?text:text.Substring(0,split)).Trim();
        string tag="@"+nick;
        if(first.Length>420 || (!first.StartsWith(tag,StringComparison.Ordinal) &&
            !first.EndsWith(tag,StringComparison.Ordinal)))return "";
        if(split>=0){
            var quote=text.Substring(split+1).Trim();
            var m=Regex.Match(quote,@"^引用[ \u2005\u3000]+[^\r\n]{1,100}?[ \u2005\u3000]+的消息[ \u2005\u3000]*[:：][ \u2005\u3000]*([^\r\n]+)$");
            if(!m.Success)return "";
            picture=m.Groups[1].Value.Trim()=="图片" || m.Groups[1].Value.Trim()=="[图片]";
        }
        return first;
    }
    class Halt:Exception {public Halt(string msg):base(msg){}}
    class Minimized:Exception {}
    class StaleMention:Exception {}
    static void Require(bool cond, string msg) { if(!cond) throw new Halt(msg); }
    internal static void RequireWindowState(bool exists,bool visible,bool iconic){
        Require(exists,Wrong);
        if(!visible || iconic)throw new Minimized();
    }
    static void RequireUsableHandle(IntPtr hwnd){
        // Do not try to restore, or substitute a window when it is gone.
        bool exists=hwnd!=IntPtr.Zero && IsWindow(hwnd);
        RequireWindowState(exists,exists && IsWindowVisible(hwnd),exists && IsIconic(hwnd));
    }
    internal static Dictionary<string,object> MinimizedReply(string action,bool writeStarted){
        bool beforeDraft=action=="prepare" && !writeStarted;
        bool maybeDraft=action=="commit" || action=="verify" || (action=="prepare" && writeStarted);
        string error=maybeDraft?
            "机器人微信已最小化或隐藏，可能已有草稿或发送未确认，请恢复原窗口并核对。不会自动重试。":
            beforeDraft?
            "机器人微信已最小化或隐藏，尚未写入本次草稿，请恢复原窗口。":
            "机器人微信已最小化或隐藏，无法可靠读取或操作，请恢复原窗口。";
        return new Dictionary<string,object>{
            {"minimized",true},{"code","WECHAT_MINIMIZED"},{"beforeDraft",beforeDraft},{"error",error}
        };
    }
    static string Hash(string text){
        using(var sha=SHA256.Create()){
            return Convert.ToBase64String(sha.ComputeHash(Encoding.UTF8.GetBytes(text)));
        }
    }
    static string Runtime(A node){return String.Join(".",node.GetRuntimeId());}
    static A ById(A root,string id){
        return root.FindFirst(TreeScope.Descendants,new PropertyCondition(A.AutomationIdProperty,id));
    }
    const string Header="content_view.top_content_view.title_h_view.left_v_view.left_content_v_view.left_ui_.";
    const string Line=Header+"big_title_line_h_view.";
    const string Wrong="目标群或窗口已变化，已停止。";
    internal static readonly string Target=Environment.GetEnvironmentVariable("GR_GROUP")??"机器人示例群";
    internal static readonly int Size=int.Parse(Environment.GetEnvironmentVariable("GR_SIZE")??"3");
    const string NotBound="只允许已配置的群。请核对微信主窗口、群名和人数。";
    internal static bool Allowed(string name, string count, string sub) {
        return name==Target && (count=="("+Size+")" || count=="（"+Size+"）") && sub==Target;
    }
    internal static void RequireSingle(int matches) {
        Require(matches!=0,"未找到机器人群窗口，请在机器人微信打开指定群聊，不要最小化。");
        Require(matches==1,Wrong);
    }
    const string AccountError="无法核对微信号，请关闭微信资料卡，打开机器人主窗口后重新检测。";
    internal static readonly string AccountPath=Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),Environment.GetEnvironmentVariable("GR_PROFILE")??"WeChatAIBot","wechat-account.bin");
    internal static string Fingerprint(string id){
        Require(!String.IsNullOrWhiteSpace(id) && Regex.IsMatch(id.Trim(),@"^[a-zA-Z0-9_-]{5,64}$"),AccountError);
        return Hash("GroupRelay/WeChat/v1\n"+id.Trim().ToLowerInvariant());
    }
    static string BoundKey(){
        try{
            var bytes=ProtectedData.Unprotect(File.ReadAllBytes(AccountPath),null,DataProtectionScope.CurrentUser);
            var value=Encoding.ASCII.GetString(bytes);
            Require(Convert.FromBase64String(value).Length==32,AccountError);
            return value;
        } catch(Exception){throw new Halt("本机微信号绑定缺失或不可用，请重新绑定机器人账号。");}
    }
    static A Card(int pid){
        var cards=A.RootElement.FindAll(TreeScope.Children,new AndCondition(
            new PropertyCondition(A.ProcessIdProperty,pid),
            new PropertyCondition(A.ClassNameProperty,"mmui::ProfileUniquePop")));
        Require(cards.Count<=1,AccountError);
        return cards.Count==0?null:cards[0];
    }
    static A Avatar(A window){
        var nav=ById(window,"MainView.main_tabbar");
        Require(nav!=null,AccountError);
        var icons=nav.FindAll(TreeScope.Children,new PropertyCondition(A.ClassNameProperty,"mmui::ContactHeadView"));
        Require(icons.Count==1 && !icons[0].Current.IsOffscreen,AccountError);
        return icons[0];
    }
    static string ProfileKey(A window){
        int pid=window.Current.ProcessId;
        Require(Card(pid)==null,AccountError);
        ClickButton(window,Avatar(window),true);
        string unused;
        return ReadProfile(window,out unused);
    }
    static string ReadProfile(A window,out string display){
        display="";
        int pid=window.Current.ProcessId;
        A card=null;
        const string row="right_v_view.user_info_center_view.basic_line_view";
        try{
            for(int i=0;i<20;i++){
                Thread.Sleep(85);
                if(card==null)card=Card(pid);
                if(card==null)continue;
                foreach(A line in card.FindAll(TreeScope.Descendants,new PropertyCondition(A.AutomationIdProperty,row))){
                    var key=ById(line,row+".basic_line.key_text");
                    if(key==null || key.Current.Name.Trim().TrimEnd('：',':')!="微信号")continue;
                    var value=ById(line,row+".ProfileTextView");
                    if(value!=null && !String.IsNullOrWhiteSpace(value.Current.Name)){
                        var label=ById(card,"right_v_view.nickname_button_view.display_name_text");
                        if(label!=null)display=(label.Current.Name??"").Trim();
                        return Fingerprint(value.Current.Name);
                    }
                }
            }
            throw new Halt(AccountError);
        } finally {
            if(card!=null){
                var current=Card(pid);
                if(current!=null && A.Equals(current,card)){
                    var hwnd=new IntPtr(current.Current.NativeWindowHandle);
                    IntPtr result;
                    Require(hwnd!=IntPtr.Zero && hwnd!=new IntPtr(window.Current.NativeWindowHandle),AccountError);
                    SendMessageTimeout(hwnd,0x10,IntPtr.Zero,IntPtr.Zero,2,800,out result);
                    for(int i=0;i<8 && Card(pid)!=null;i++)Thread.Sleep(65);
                    Require(Card(pid)==null,AccountError);
                }
            }
        }
    }
    static void SaveKey(string key){
        Directory.CreateDirectory(Path.GetDirectoryName(AccountPath));
        var temp=AccountPath+"."+Guid.NewGuid().ToString("N");
        try {
            File.WriteAllBytes(temp,ProtectedData.Protect(Encoding.ASCII.GetBytes(key),null,DataProtectionScope.CurrentUser));
            if(File.Exists(AccountPath))File.Replace(temp,AccountPath,null);
            else File.Move(temp,AccountPath);
        } finally { if(File.Exists(temp))File.Delete(temp); }
    }
    // Discover by header and account. Subsequent calls must stay in this session.
    static int pinnedPid;
    static IntPtr pinnedHandle;
    static string pinnedChannel;
    class View {
        public A window, list, editor;
        A title, size, sub;
        public string name, channel;
        public int count;
        public void CheckBinding(){
            var h=new IntPtr(window.Current.NativeWindowHandle);
            RequireUsableHandle(h);
            bool match=title!=null && size!=null && sub!=null &&
                Allowed(title.Current.Name.Trim(),size.Current.Name.Trim(),sub.Current.Name.Trim());
            RequireUsableHandle(h);
            Require(match,NotBound);
        }
        public View(string expected,string binding=null) {
            bool pinned=!String.IsNullOrEmpty(expected);
            if(pinned)Require(expected==pinnedChannel,Wrong);
            else pinnedChannel=null;
            var found=new List<A>();
            foreach(var proc in Process.GetProcessesByName("Weixin")) using(proc){
                if(pinned && proc.Id!=pinnedPid)continue;
                // A floating profile or image preview can become MainWindowHandle.
                // Keep checking the original window, never follow a popup.
                var h=pinned?pinnedHandle:proc.MainWindowHandle;
                if(pinned){if(h==parked)Wake(h);RequireUsableHandle(h);}
                else if(h==IntPtr.Zero || !IsWindowVisible(h) || IsIconic(h))continue;
                var w=A.FromHandle(h);
                if(w==null || w.Current.ProcessId!=proc.Id || w.Current.ClassName!="mmui::MainWindow")continue;
                var candidateTitle=ById(w,Line+"current_chat_name_label");
                if(candidateTitle==null || candidateTitle.Current.Name.Trim()!=Target)continue;
                var candidateSize=ById(w,Line+"current_chat_count_label");
                var candidateSub=ById(w,Header+"sub_title_");
                if(candidateSize!=null && candidateSub!=null &&
                    Allowed(candidateTitle.Current.Name.Trim(),candidateSize.Current.Name.Trim(),
                            candidateSub.Current.Name.Trim())) found.Add(w);
            }
            if(found.Count==0)RequireSingle(0);
            if(!pinned){
                string key=binding??BoundKey();
                window=found.FirstOrDefault(w=>ProfileKey(w)==key);
                Require(window!=null,"微信号不匹配，请用机器人账号打开指定群聊并核对绑定。");
            } else {
                RequireSingle(found.Count);
                window=found[0];
            }
            title=ById(window,Line+"current_chat_name_label");
            size=ById(window,Line+"current_chat_count_label");
            sub=ById(window,Header+"sub_title_");
            CheckBinding();
            name=Target;
            count=Size;
            list=ById(window,"chat_message_list");
            editor=ById(window,"chat_input_field");
            Require(list!=null && editor!=null && !list.Current.IsOffscreen && !editor.Current.IsOffscreen
                    && editor.Current.ClassName=="mmui::ChatInputField","请保持微信消息列表和输入框可见。");
            var parts=new object[]{window.Current.ProcessId,window.Current.NativeWindowHandle,
                name,count,sub.Current.Name,Runtime(list),Runtime(editor),Runtime(Avatar(window))};
            channel=Hash(String.Join("\n",parts));
            Require(String.IsNullOrEmpty(expected) || expected==channel,Wrong);
            if(binding!=null)SaveKey(binding);
            pinnedPid=window.Current.ProcessId;
            pinnedHandle=new IntPtr(window.Current.NativeWindowHandle);
            pinnedChannel=channel;
        }
        public List<Row> Read(string nick,string compare,out int copies){
            CheckBinding();
            var result=new List<Row>();
            copies=0;
            var items=list.FindAll(TreeScope.Children,Condition.TrueCondition);
            CheckBinding();
            A prev=null;
            foreach(A item in items){
                if(item.Current.ControlType!=ControlType.ListItem)continue;
                string text=item.Current.Name ?? "";
                string kind=item.Current.ClassName;
                bool plain=kind=="mmui::ChatTextItemView";
                if(plain && compare!=null && text.Trim()==compare)copies++;
                bool picture=false;
                string body=plain?MentionBody(text,nick,out picture):"";
                result.Add(new Row{key=Hash(Runtime(item)+"\n"+kind+"\n"+text),
                          question=body,picture=picture,media=picture?"":(body!="" && text.Contains("\n") && text.Contains("语音") && prev!=null && VoiceRow(prev.Current.ClassName)?"voice":MediaKind(body,prev))});
                if(kind!="mmui::ChatItemView")prev=item;
            }
            CheckBinding();
            return result;
        }
        public A Mention(string nick,string anchor){
            CheckBinding();
            Require(!String.IsNullOrEmpty(nick) && !String.IsNullOrEmpty(anchor),Wrong);
            foreach(A item in list.FindAll(TreeScope.Children,new PropertyCondition(A.ClassNameProperty,"mmui::ChatTextItemView"))){
                var text=item.Current.Name??"";
                bool picture;
                if(MentionBody(text,nick,out picture)!="" &&
                    Hash(Runtime(item)+"\n"+item.Current.ClassName+"\n"+text)==anchor)return item;
            }
            throw new StaleMention();
        }
        public string Speaker(string nick,string anchor,out string display){
            display="";
            var item=Mention(nick,anchor);
            var r=item.Current.BoundingRectangle;
            var bounds=list.Current.BoundingRectangle;
            var unit=Avatar(window).Current.BoundingRectangle.Width;
            int x=(int)(r.Left+unit*.91), y=(int)(r.Top+unit*.85);
            if(item.Current.IsOffscreen || unit<24 || unit>150 || r.Height<unit ||
               Math.Abs(r.Left-bounds.Left)>=4 || !r.Contains(x,y) ||
               !bounds.Contains(x,y) || Card(window.Current.ProcessId)!=null)return "";
            CheckBinding();
            if(item.Current.BoundingRectangle!=r || !A.Equals(item,Mention(nick,anchor)))return "";
            ClickTarget(window,x,y,true);
            string key;
            try {key=ReadProfile(window,out display);}
            catch(Halt e){
                if(e.Message!=AccountError || Card(window.Current.ProcessId)!=null)throw;
                return "";
            }
            var after=Mention(nick,anchor);
            if(!A.Equals(item,after) || after.Current.BoundingRectangle!=r)return "";
            return key;
        }
        public string Draft(){
            var val=(ValuePattern)editor.GetCurrentPattern(ValuePattern.Pattern);
            string text=val.Current.Value;
            var tp=(TextPattern)editor.GetCurrentPattern(TextPattern.Pattern);
            string doc=tp.DocumentRange.GetText(-1).TrimEnd('\r','\n');
            Require(text==doc,"输入框状态不一致，已停止，请检查微信草稿。");
            return text;
        }
        public A Button(){
            CheckBinding();
            var rect=editor.Current.BoundingRectangle;
            var matches=new List<A>();
            foreach(A b in window.FindAll(TreeScope.Descendants,
                new PropertyCondition(A.ControlTypeProperty,ControlType.Button))){
                if(b.Current.Name!="发送" && b.Current.Name!="发送(S)")continue;
                var r=b.Current.BoundingRectangle;
                if(!b.Current.IsOffscreen && r.Top>=rect.Bottom-3 && r.Top<rect.Bottom+100
                        && r.Left>=rect.Left && r.Left<=rect.Right+30)matches.Add(b);
            }
            CheckBinding();
            Require(matches.Count==1,"找不到唯一的微信发送按钮，请检查输入框。");
            return matches[0];
        }
    }
    // A missing original question is skippable only before a draft exists.
    // At commit we cannot discard the draft or infer whether the user sent it.
    internal static void RequireAnchor(bool found,bool beforeDraft){
        if(!found && beforeDraft)throw new StaleMention();
        Require(found,"原提问已离开当前列表，未发送。");
    }
    static int CheckAnchor(View v,Req req){
        int copies;
        var rows=v.Read(null,req.answer,out copies);
        RequireAnchor(rows.Any(r=>r.key==req.anchor),req.action=="prepare");
        return copies;
    }
    static object Dispatch(Req req){
        bool writeStarted=false;
        try {return DispatchBound(req,ref writeStarted);}
        catch(Minimized){return MinimizedReply(req==null?null:req.action,writeStarted);}
    }
    static object DispatchBound(Req req,ref bool writeStarted){
        if(req.action=="restore"){Restore();return new {ok=true};}
        if(req.action=="focus"){FocusChat();return new {ok=true};}
        bool bind=req.action=="bind";
        if(bind)Require(String.IsNullOrEmpty(req.channel) && !String.IsNullOrEmpty(req.binding),AccountError);
        else if(req.action!="group")Require(!String.IsNullOrEmpty(req.channel),Wrong);
        var v=new View(req.channel,bind?req.binding:null);
        if(req.action=="group" || bind)return new {name=v.name,count=v.count,channel=v.channel};
        if(req.action=="park"){Park(pinnedHandle);return new {ok=true};}
        if(req.action=="media")return ReadMedia(v,req);
        if(req.action=="product")return SendProduct(v,req);
        if(req.action=="picture"){
            string status,cleanup;
            string image=QuotedImage(v,req,out status,out cleanup);
            new View(req.channel);
            return new {jpeg=image,status=status,cleanup=cleanup};
        }
        if(req.action=="speaker"){
            string display;
            var key=v.Speaker(req.nick,req.anchor,out display);
            new View(req.channel);
            string bot=BoundKey();
            return new {speaker=key==""?"":Hash("GroupRelay/sender/v1\n"+bot+"\n"+key),
                        display=key==""?"":display, self=key==bot};
        }
        if(req.action=="read"){
            int copies;
            var rows=v.Read(req.nick,null,out copies);
            new View(req.channel);
            return new {rows=rows};
        }
        Require(req.action=="prepare" || req.action=="commit" || req.action=="verify","不支持的操作。");
        Require(!String.IsNullOrEmpty(req.answer) && req.answer.Length<=600 &&
            req.answer.IndexOfAny(new char[]{'\r','\n','\t','@','＠'})<0,"拒绝无效回答。");
        if(req.action=="verify"){
            int n;
            v.Read(null,req.answer,out n);
            var draft=v.Draft();
            return new {copies=n,empty=draft=="",matches=draft==req.answer,trimmed=draft.Trim()==req.answer};
        }
        int old=CheckAnchor(v,req);
        var button=v.Button();
        if(req.action=="prepare"){
            Require(v.Draft().Length==0,"微信输入框已有草稿，未覆盖，未发送。");
            var edit=(ValuePattern)v.editor.GetCurrentPattern(ValuePattern.Pattern);
            Require(!edit.Current.IsReadOnly,"微信输入框当前只读。");
            v.CheckBinding();
            // After starting SetValue a failed response does not prove that
            // the editor is unchanged. A minimized result must be hard-stop.
            writeStarted=true;
            edit.SetValue(req.answer);
            Thread.Sleep(210);
            var check=new View(req.channel);
            Require(check.Draft()==req.answer,"微信没有完整接收文字，请检查草稿。未点击发送。");
            return new {ready=true};
        }
        Require(button.Current.IsEnabled,"发送按钮未就绪，请检查微信草稿。");
        Require(v.Draft()==req.answer,"草稿内容已变化，未点击发送。");
        v.CheckBinding();
        ClickButton(v.window,button);
        for(int i=0;i<14;i++){
            Thread.Sleep(220);
            var after=new View(req.channel);
            int copies;
            after.Read(null,req.answer,out copies);
            if(copies>old && after.Draft()=="")return new {sent=true};
        }
        throw new Halt("未确认回答是否发送，请检查微信，不会自动重试。");
    }

    [MTAThread] static void Main(string[] args){
        SetProcessDPIAware();
        Console.InputEncoding=new UTF8Encoding(false);
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length==1 && args[0]=="speak"){Speak();return;}
        var json=new JavaScriptSerializer();
        string line;
        try{while((line=Console.ReadLine())!=null){
            try{ Console.WriteLine(json.Serialize(Dispatch(json.Deserialize<Req>(line)))); }
            catch(StaleMention){ Console.WriteLine(json.Serialize(new {stale=true,error="原提问已离开列表。"})); }
            catch(Minimized){ Console.WriteLine(json.Serialize(MinimizedReply("commit",true))); }
            catch(Halt e){ Console.WriteLine(json.Serialize(new {error=e.Message})); }
            catch(Exception){Console.WriteLine(json.Serialize(new {error="微信窗口或控件不可用，请检查当前聊天和输入框。不会自动重试。"}));}
        }}finally{Restore();}
    }
}
