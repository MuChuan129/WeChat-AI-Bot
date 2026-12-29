using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Linq;
using Microsoft.Win32;
using System.Windows.Automation;
using A=System.Windows.Automation.AutomationElement;
partial class WeChatLink{
    // The endpoint preference belongs to Weixin. Restore previous preferences after each operation.
    [DllImport("combase.dll",CharSet=CharSet.Unicode)] static extern int WindowsCreateString(string s,int n,out IntPtr p);
    [DllImport("combase.dll")] static extern int WindowsDeleteString(IntPtr p);
    [DllImport("combase.dll")] static extern IntPtr WindowsGetStringRawBuffer(IntPtr p,out int n);
    [DllImport("combase.dll")] static extern int RoGetActivationFactory(IntPtr id,ref Guid iid,out IntPtr p);
    [DllImport("combase.dll")] static extern int RoInitialize(int mode);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]delegate int GetRoute(IntPtr self,int pid,int flow,int role,out IntPtr value);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)]delegate int SetRoute(IntPtr self,int pid,int flow,int role,IntPtr value);
    static IntPtr Hs(string s){
        if(String.IsNullOrEmpty(s))return IntPtr.Zero;
        IntPtr p;Marshal.ThrowExceptionForHR(WindowsCreateString(s,s.Length,out p));return p;
    }
    static string CableInput(){
        using(var root=Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture")){
            foreach(string key in root.GetSubKeyNames())using(var item=root.OpenSubKey(key)){
                if(Convert.ToInt32(item.GetValue("DeviceState"))!=1)continue;
                using(var props=item.OpenSubKey("Properties")){
                    var name=Convert.ToString(props.GetValue("{a45c254e-df1c-4efd-8020-67d146a850e0},2"));
                    if(String.Equals(name,"CABLE Output",StringComparison.OrdinalIgnoreCase))
                        return @"\\?\SWD#MMDEVAPI#{0.0.1.00000000}."+key+"#{2eef81be-33fa-4800-9670-1cd474972c3f}";
                }
            }
        }
        return null;
    }
    class CableRoute:IDisposable{
        IntPtr obj;
        GetRoute get;
        SetRoute set;
        string[] old=new string[3];
        int changed;
        readonly int pid;
        public CableRoute(int target){
            pid=target;
            RoInitialize(1);
            IntPtr id=Hs("Windows.Media.Internal.AudioPolicyConfig");
            var iid=new Guid("ab3d4648-e242-459f-b02f-541c70306324");
            try{Marshal.ThrowExceptionForHR(RoGetActivationFactory(id,ref iid,out obj));}
            finally{WindowsDeleteString(id);}
            var table=Marshal.ReadIntPtr(obj);
            set=(SetRoute)Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(table,25*IntPtr.Size),typeof(SetRoute));
            get=(GetRoute)Marshal.GetDelegateForFunctionPointer(Marshal.ReadIntPtr(table,26*IntPtr.Size),typeof(GetRoute));
        }
        public string Read(int role){
            IntPtr h;
            Marshal.ThrowExceptionForHR(get(obj,pid,1,role,out h));
            if(h==IntPtr.Zero)return "";
            try{int n;var p=WindowsGetStringRawBuffer(h,out n);return Marshal.PtrToStringUni(p,n);}
            finally{WindowsDeleteString(h);}
        }
        void Write(int role,string value){
            var h=Hs(value);
            try{Marshal.ThrowExceptionForHR(set(obj,pid,1,role,h));}
            finally{if(h!=IntPtr.Zero)WindowsDeleteString(h);}
        }
        public bool Bind(string id){
            for(int i=0;i<3;i++)old[i]=Read(i);
            for(int i=0;i<3;i++){Write(i,id);changed++;}
            Thread.Sleep(300);
            for(int i=0;i<3;i++)if(!String.Equals(id,Read(i),StringComparison.OrdinalIgnoreCase))return false;
            return true;
        }
        public void Dispose(){
            bool failed=false;
            while(changed>0){changed--;try{Write(changed,old[changed]);}catch{failed=true;}}
            Marshal.Release(obj);
            if(failed)throw new Halt("请检查微信输入设备，原音频设置未恢复。");
        }
    }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)]struct WaveCaps{
        public ushort mid,pid;public uint version;
        [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)]public string name;
        public uint formats;public ushort channels,reserved;public uint support;
    }
    [StructLayout(LayoutKind.Sequential,Pack=2)]struct Pcm{
        public ushort format,channels;public uint samples,bytes;public ushort block,bits,extra;
    }
    [StructLayout(LayoutKind.Sequential)]struct HeaderAudio{
        public IntPtr data;public int size,recorded;public IntPtr user;public uint flags,loops;public IntPtr next,reserved;
    }
    [DllImport("winmm.dll")]static extern int waveOutGetNumDevs();
    [DllImport("winmm.dll",CharSet=CharSet.Unicode)]static extern int waveOutGetDevCapsW(IntPtr dev,out WaveCaps caps,int size);
    [DllImport("winmm.dll")]static extern int waveOutOpen(out IntPtr handle,int dev,ref Pcm pcm,IntPtr cb,IntPtr instance,uint flags);
    [DllImport("winmm.dll")]static extern int waveOutPrepareHeader(IntPtr h,IntPtr p,int n);
    [DllImport("winmm.dll")]static extern int waveOutWrite(IntPtr h,IntPtr p,int n);
    [DllImport("winmm.dll")]static extern int waveOutUnprepareHeader(IntPtr h,IntPtr p,int n);
    [DllImport("winmm.dll")]static extern int waveOutReset(IntPtr h);
    [DllImport("winmm.dll")]static extern int waveOutClose(IntPtr h);
    static int OutputId(){
        for(int i=0;i<waveOutGetNumDevs();i++){
            WaveCaps c;
            if(waveOutGetDevCapsW(new IntPtr(i),out c,Marshal.SizeOf(typeof(WaveCaps)))==0 && c.name.StartsWith("CABLE Input (VB-Audio"))return i;
        }
        return -1;
    }
    static int Voices(View v){
        return v.list.FindAll(TreeScope.Children,Condition.TrueCondition).Cast<A>().Count(a=>VoiceRow(a.Current.ClassName)||a.Current.Name.StartsWith("语音\n"));
    }
    [ComImport,Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface Devices{
        void Enumerate();void DefaultDevice();
        void GetDevice([MarshalAs(UnmanagedType.LPWStr)]string id,out Device d);
    }
    [ComImport,Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface Device{
        void Activate(ref Guid iid,int ctx,IntPtr args,[MarshalAs(UnmanagedType.IUnknown)]out object o);
    }
    [ComImport,Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface Sessions{
        void GetControl();void GetVolume();void List(out AudioList list);
    }
    [ComImport,Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface AudioList{
        void Count(out int count);void Item(int i,[MarshalAs(UnmanagedType.IUnknown)]out object item);
    }
    [ComImport,Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface CaptureSession{
        void State(out int state);
        void GetLabel();void SetLabel();void GetIcon();void SetIcon();void GetGrouping();void SetGrouping();
        void Register();void Unregister();void Id();void InstanceId();
        void Pid(out int pid);
    }
    static bool CapturingCable(string deviceId){
        string id=deviceId.Substring(deviceId.IndexOf("{0.0.1."));
        id=id.Substring(0,id.IndexOf('#'));
        var devices=(Devices)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
        Device dev;devices.GetDevice(id,out dev);
        object api;var iid=typeof(Sessions).GUID;dev.Activate(ref iid,23,IntPtr.Zero,out api);
        AudioList list;((Sessions)api).List(out list);
        int count;list.Count(out count);
        for(int i=0;i<count;i++){
            object obj;list.Item(i,out obj);var c=(CaptureSession)obj;
            int pid,state;c.State(out state);
            if(state!=1)continue;
            c.Pid(out pid);
            if(pid==pinnedPid)return true;
        }
        return false;
    }
    internal static uint SpeechRate(byte[] data){
        if(data==null||data.Length<46||BitConverter.ToInt32(data,0)!=0x46464952||
           BitConverter.ToInt32(data,8)!=0x45564157||BitConverter.ToInt16(data,20)!=1||
           BitConverter.ToInt16(data,22)!=1||BitConverter.ToInt16(data,34)!=16)return 0;
        uint rate=BitConverter.ToUInt32(data,24);
        if((rate!=22050&&rate!=24000)||data.Length>rate*100+44)return 0;
        return rate;
    }
    static object TrySpeech(View v,Req req){
        string id=CableInput();
        int dev=OutputId();
        if(id==null||dev<0)return null;
        var data=File.ReadAllBytes(StudioPath(req.path,"out"));
        uint rate=SpeechRate(data);
        if(rate==0)return null;
        int offset=12;
        while(offset+8<data.Length && BitConverter.ToInt32(data,offset)!=0x61746164)
            offset+=8+BitConverter.ToInt32(data,offset+4);
        if(offset+8>=data.Length)return null;
        offset+=8;
        var button=v.window.FindAll(TreeScope.Descendants,new PropertyCondition(A.ClassNameProperty,"mmui::XButton"))
            .Cast<A>().FirstOrDefault(e=>e.Current.Name.StartsWith("发语音")&&!e.Current.IsOffscreen);
        if(button==null)return null;
        var fmt=new Pcm{format=1,channels=1,samples=rate,bytes=rate*2,block=2,bits=16};
        IntPtr device;
        if(waveOutOpen(out device,dev,ref fmt,IntPtr.Zero,IntPtr.Zero,0)!=0)return null;
        bool started=false;
        var pinned=GCHandle.Alloc(data,GCHandleType.Pinned);
        int size=Marshal.SizeOf(typeof(HeaderAudio));
        var ptr=Marshal.AllocHGlobal(size);
        int old=Voices(v);
        try{
            var header=new HeaderAudio{size=data.Length-offset,data=IntPtr.Add(pinned.AddrOfPinnedObject(),offset)};
            Marshal.StructureToPtr(header,ptr,false);
            if(waveOutPrepareHeader(device,ptr,size)!=0)return null;
            using(var route=new CableRoute(pinnedPid)){
                if(!route.Bind(id)||OutputId()!=dev)return null;
                CheckAnchor(v,req);
                Require(v.Draft()==""&&v.window.Current.ProcessId==pinnedPid,Wrong);
                var r=button.Current.BoundingRectangle;
                int x=(int)(r.Left+r.Width/2),y=(int)(r.Top+r.Height/2);
                started=true;
                ClickButton(v.window,button);
                bool complete=false;
                try{
                    Thread.Sleep(700);
                    Require(WaitFor(()=>Named(v.window,"发送语音"),10)!=null,"微信未开始录音。");
                    v.CheckBinding();
                    Require(CapturingCable(id),"未确认微信正在使用虚拟麦克风，本次录音已取消。");
                    Require(waveOutWrite(device,ptr,size)==0,"虚拟音频设备不可用。");
                    for(int i=0;i<515;i++){
                        Thread.Sleep(100);
                        if(i%5==0)v.CheckBinding();
                        if((Marshal.ReadInt32(ptr,24)&1)!=0){complete=true;break;}
                    }
                    Thread.Sleep(360);v.CheckBinding();
                    Require(CapturingCable(id),"录音设备已切换，本次录音已取消。");
                    if(!complete)throw new Halt("语音超时。");
                    CheckAnchor(v,req);
                    var done=Named(v.window,"发送语音");
                    Require(done!=null && done.Current.ClassName=="mmui::XMouseEventView",Wrong);
                    ClickButton(v.window,done);
                }catch{
                    var cancel=Named(v.window,"取消");
                    if(Named(v.window,"发送语音")!=null&&cancel!=null)ClickButton(v.window,cancel);
                    throw;
                }
                Thread.Sleep(450);
            }
        }catch(Halt){throw;}
        catch{if(!started)return null;throw new Halt("微信语音条状态不确定，未重复发送。");}
        finally{
            waveOutReset(device);waveOutUnprepareHeader(device,ptr,size);waveOutClose(device);
            Marshal.FreeHGlobal(ptr);pinned.Free();
        }
        for(int j=0;j<18;j++){
            Thread.Sleep(170);
            v.CheckBinding();
            if(Voices(v)>old)return new {sent=true,native=true};
        }
        throw new Halt("未确认语音条，避免重复发送，请查看微信。");
    }
}
