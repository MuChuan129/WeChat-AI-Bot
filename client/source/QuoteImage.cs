// Local, window-specific reads. Never capture the desktop, use the clipboard,
// open the last image in the chat or serialize the chat window.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Automation;
using A=System.Windows.Automation.AutomationElement;

partial class WeChatLink {
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr target,IntPtr dc,uint flags);
    static A FindClass(A root,string cls){
        return root.FindFirst(TreeScope.Descendants,new PropertyCondition(A.ClassNameProperty,cls));
    }
    static A Preview(int pid){
        var items=A.RootElement.FindAll(TreeScope.Children,new AndCondition(
            new PropertyCondition(A.ProcessIdProperty,pid),
            new PropertyCondition(A.ClassNameProperty,"mmui::PreviewWindow")));
        Require(items.Count<=1,"有多个微信预览窗口，请关闭后重试。");
        return items.Count==1?items[0]:null;
    }
    internal static Bitmap Render(A window){
        var layer=window.FindFirst(TreeScope.Children,new PropertyCondition(A.ClassNameProperty,"MMUIRenderSubWindowHW"));
        if(layer==null || layer.Current.ProcessId!=window.Current.ProcessId)return null;
        var bounds=window.Current.BoundingRectangle;
        var handle=new IntPtr(layer.Current.NativeWindowHandle);
        if(handle==IntPtr.Zero || bounds.Width<100 || bounds.Height<100 || bounds.Width*bounds.Height>20000000)return null;
        var bmp=new Bitmap((int)bounds.Width,(int)bounds.Height,PixelFormat.Format32bppRgb);
        try {
            using(var graphics=Graphics.FromImage(bmp)){
                var dc=graphics.GetHdc();
                try { if(!PrintWindow(handle,dc,2)){graphics.ReleaseHdc(dc);dc=IntPtr.Zero;bmp.Dispose();return null;} }
                finally { if(dc!=IntPtr.Zero)graphics.ReleaseHdc(dc); }
            }
            return bmp;
        } catch { bmp.Dispose();throw; }
    }
    static int Delta(Color a,Color b){
        return Math.Abs(a.R-b.R)+Math.Abs(a.G-b.G)+Math.Abs(a.B-b.B);
    }
    // Require both the quote bar and one dense image block, beyond the
    // author label. A plain typed "引用 ... 的消息 : 图片" is insufficient.
    internal static Rectangle Thumb(Bitmap bmp,int left,int bottom,double unit){
        if(bmp==null || unit<24 || unit>150)return Rectangle.Empty;
        int y0=bottom-(int)(unit*1.5),y1=bottom-(int)(unit*.29);
        int x0=left+(int)(unit*1.7),x1=Math.Min(bmp.Width-2,left+(int)(unit*12));
        if(left<0 || x0>=x1 || y0<0 || y1>=bmp.Height)return Rectangle.Empty;
        var bg=bmp.GetPixel(x0,y1);
        int start=-1,end=-1,bar=-1,top=y1,low=y0;
        for(int x=x0;x<x1;x++){
            int n=0,a=y1,b=y0;
            for(int y=y0;y<=y1;y++){
                if(Delta(bmp.GetPixel(x,y),bg)<19)continue;
                n++;a=Math.Min(a,y);b=y;
            }
            if(x<left+unit*2.18){
                if(n>=unit*.8)bar=x;
                continue;
            }
            if(n<unit*.41 || b-a<unit*.44)continue;
            if(start<0)start=x;
            if(end>=0 && x-end>unit*.14)return Rectangle.Empty;
            end=x;
            top=Math.Min(top,a);low=Math.Max(low,b);
        }
        var rect=Rectangle.FromLTRB(start,top,end+1,low+1);
        if(bar<0 || start<left+unit*2.6 || rect.Width<unit*.33 || rect.Width>unit*1.22 ||
           rect.Height<unit*.45 || rect.Height>unit*1.24)return Rectangle.Empty;
        return rect;
    }
    internal static Bitmap PreviewOnly(A viewer,out string status){
        status="preview_unavailable";
        var image=FindClass(viewer,"mmui::PreviewImage");
        if(image==null || image.Current.IsOffscreen)return null;
        var w=viewer.Current.BoundingRectangle;
        var r=image.Current.BoundingRectangle;
        if(!w.Contains(r) || r.Top-w.Top<20 || r.Width<120 || r.Height<120)return null;
        using(var bmp=Render(viewer)){
            if(bmp==null){status="render_unavailable";return null;}
            if(w!=viewer.Current.BoundingRectangle ||
                !A.Equals(image,FindClass(viewer,"mmui::PreviewImage")) ||
                image.Current.IsOffscreen || r!=image.Current.BoundingRectangle)return null;
            var area=new Rectangle((int)(r.Left-w.Left),(int)(r.Top-w.Top),(int)r.Width,(int)r.Height);
            area.Inflate(-2,-2);
            // Remove uniform letterboxing from the image pane, never include chrome.
            var bg=bmp.GetPixel(area.Left,area.Top);
            int x0=area.Right,x1=area.Left,y0=area.Bottom,y1=area.Top;
            for(int y=area.Top;y<area.Bottom;y+=4)for(int x=area.Left;x<area.Right;x+=4){
                if(Delta(bg,bmp.GetPixel(x,y))<15)continue;
                x0=Math.Min(x0,x);x1=Math.Max(x1,x);y0=Math.Min(y0,y);y1=Math.Max(y1,y);
            }
            if(x1-x0<50 || y1-y0<50)return null;
            status="ok";
            return bmp.Clone(Rectangle.FromLTRB(x0,y0,x1+1,y1+1),PixelFormat.Format24bppRgb);
        }
    }
    // A 180-degree self comparison measures asymmetry, not information.
    // For the previous low-asymmetry rejects only, require many substantial
    // interior transitions over both axes, in BOTH rendered samples.
    static bool DenseTexture(Bitmap sample){
        int total=0,strong=0;
        for(int y=1;y<sample.Height-1;y++)for(int x=1;x<sample.Width-1;x++){
            var c=sample.GetPixel(x,y);
            if(x<sample.Width-2){
                int d=Delta(c,sample.GetPixel(x+1,y));
                total+=d;if(d>=90)strong++;
            }
            if(y<sample.Height-2){
                int d=Delta(c,sample.GetPixel(x,y+1));
                total+=d;if(d>=90)strong++;
            }
        }
        return strong>=24 && total>=3600;
    }
    static bool StrictVisualEquality(Bitmap a,Bitmap b){
        int allError=0;
        for(int y=0;y<a.Height;y++)for(int x=0;x<a.Width;x++){
            int d=Delta(a.GetPixel(x,y),b.GetPixel(x,y));
            if(d>36)return false;
            allError+=d;
        }
        return allError<=5*a.Width*a.Height;
    }
    // GDI+ default resize samples only a few source pixels. Average areas first
    // to compare the actual Weixin thumbnail against a high-resolution preview.
    static Bitmap Area(Bitmap source,int n){
        var b=new Bitmap(n,n,PixelFormat.Format24bppRgb);
        using(var g=Graphics.FromImage(b)){
            g.InterpolationMode=System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode=System.Drawing.Drawing2D.PixelOffsetMode.Half;
            using(var attr=new ImageAttributes()){
                attr.SetWrapMode(System.Drawing.Drawing2D.WrapMode.TileFlipXY);
                g.DrawImage(source,new Rectangle(0,0,n,n),0,0,source.Width,source.Height,GraphicsUnit.Pixel,attr);
            }
        }
        return b;
    }
    static bool AreaMatch(Bitmap thumb,Bitmap full){
        double ratio=(double)thumb.Width*full.Height/(thumb.Height*full.Width);
        if(ratio<.88 || ratio>1.13 || full.Height<thumb.Height*2 || full.Width<thumb.Width*2)return false;
        foreach(int n in new int[]{10,20}){
            using(var a=Area(thumb,n))
            using(var b=Area(full,n)){
                double err=0, spread=0,edges=0;
                for(int y=0;y<n;y++)for(int x=0;x<n;x++){
                    var c=a.GetPixel(x,y);
                    int d=Delta(c,b.GetPixel(x,y));
                    err+=d;spread+=Delta(c,a.GetPixel(n-1-x,n-1-y));
                    if(x==0||y==0||x==n-1||y==n-1)edges+=d;
                }
                if(spread<n*n*18 || err>n*n*52 || err>spread*.52 || edges>65*(4*n-4))return false;
            }
        }
        return true;
    }
    internal static bool Similar(Bitmap thumb,Bitmap image){
        return VisualStatus(thumb,image)=="ok";
    }
    internal static string VisualStatus(Bitmap thumb,Bitmap image){
        if(thumb==null || image==null)return "preview_unavailable";
        double ratio=(double)thumb.Width*image.Height/(thumb.Height*image.Width);
        if(ratio<.72 || ratio>1.38)return "visual_mismatch";
        if(AreaMatch(thumb,image))return "ok";
        const int n=12;
        using(var a=new Bitmap(thumb,n,n))
        using(var b=new Bitmap(image,n,n)){
            double error=0,contrast=0;
            for(int y=1;y<n-1;y++)for(int x=1;x<n-1;x++){
                var c=a.GetPixel(x,y);
                error+=Delta(c,b.GetPixel(x,y));
                contrast+=Delta(c,a.GetPixel(n-1-x,n-1-y));
            }
            if(contrast<=1700){
                if(!DenseTexture(a) || !DenseTexture(b))return "visual_low_information";
                // Strict fallback for highly structured, almost symmetric
                // images. Check every cell including edges and corners. An
                // average RGB distance of five and a per-cell cap of 36 are
                // far tighter than the historical nonsymmetric match path.
                if(!StrictVisualEquality(a,b))return "visual_mismatch";
                // A finer sample is required as well: coarse sampling alone
                // can hide unrelated patterns between the same 12x12 cells.
                using(var finerA=new Bitmap(thumb,n*2,n*2))
                using(var finerB=new Bitmap(image,n*2,n*2)){
                    return StrictVisualEquality(finerA,finerB)?"ok":"visual_mismatch";
                }
            }
            // Keep the historical non-low-asymmetry checks unchanged.
            if(!(error<6500 && error<contrast*.58))return "visual_mismatch";
            // The middle 10x10 alone accepts images with unrelated borders.
            // Compare all four edges as well. Skip the corners: WeChat rounds
            // some thumbnails there. Favor no match over returning another image.
            int[] edge={0,0,0,0};
            for(int i=1;i<n-1;i++){
                edge[0]+=Delta(a.GetPixel(i,0),b.GetPixel(i,0));
                edge[1]+=Delta(a.GetPixel(i,n-1),b.GetPixel(i,n-1));
                edge[2]+=Delta(a.GetPixel(0,i),b.GetPixel(0,i));
                edge[3]+=Delta(a.GetPixel(n-1,i),b.GetPixel(n-1,i));
            }
            int strong=0;
            foreach(int d in edge){
                if(d>180*(n-2))return "visual_mismatch";
                if(d>90*(n-2))strong++;
            }
            return strong<2?"ok":"visual_mismatch";
        }
    }
    static string Jpeg(Bitmap image){
        double scale=Math.Min(1,1280.0/Math.Max(image.Width,image.Height));
        using(var output=new MemoryStream())
        using(var resized=new Bitmap(image,(int)(image.Width*scale),(int)(image.Height*scale))){
            resized.Save(output,ImageFormat.Jpeg);
            return output.Length<=1200000?Convert.ToBase64String(output.ToArray()):"";
        }
    }
    // This describes only the existing close-message attempt, not whether
    // the viewer really closed. Never add a second click, poll or close.
    internal static string PreviewCleanupStatus(bool currentExists,bool sameViewer,
                                               bool usableHandle,bool messageDelivered){
        if(!currentExists)return "not_needed";
        if(!sameViewer || !usableHandle)return "viewer_changed";
        return messageDelivered?"message_delivered":"message_unconfirmed";
    }
    static string QuotedImage(View v,Req req,out string status,out string cleanup){
        status="reference_unavailable";
        cleanup="not_needed";
        var item=v.Mention(req.nick,req.anchor);
        bool picture;
        string body=MentionBody(item.Current.Name,req.nick,out picture);
        if(!picture || body=="" || item.Current.IsOffscreen)return "";
        int pid=v.window.Current.ProcessId;
        if(Preview(pid)!=null){status="existing_preview";return "";}
        if(Card(pid)!=null){status="existing_card";return "";}
        var bounds=v.window.Current.BoundingRectangle;
        var row=item.Current.BoundingRectangle;
        double unit=Avatar(v.window).Current.BoundingRectangle.Width;
        if(row.Height<unit*2.95 || Math.Abs(row.Left-v.list.Current.BoundingRectangle.Left)>4){
            status="row_geometry";return "";
        }
        Bitmap thumb;
        int x,y;
        using(var bmp=Render(v.window)){
            if(bmp==null){status="render_unavailable";return "";}
            var box=Thumb(bmp,(int)(row.Left-bounds.Left),(int)(row.Bottom-bounds.Top),unit);
            if(box.IsEmpty){status="thumbnail_unverified";return "";}
            x=(int)bounds.Left+box.Left+box.Width/2;
            y=(int)bounds.Top+box.Top+box.Height/2;
            var screenBox=new System.Windows.Rect(bounds.Left+box.Left,bounds.Top+box.Top,box.Width,box.Height);
            if(!v.list.Current.BoundingRectangle.Contains(screenBox) || !row.Contains(screenBox)){
                status="thumbnail_outside";return "";
            }
            thumb=bmp.Clone(box,PixelFormat.Format24bppRgb);
        }
        using(thumb){
            if(Preview(pid)!=null){status="existing_preview";return "";}
            if(v.window.Current.BoundingRectangle!=bounds ||
                v.Mention(req.nick,req.anchor).Current.BoundingRectangle!=row){
                status="anchor_geometry_changed";return "";
            }
            ClickTarget(v.window,x,y,true);
            A viewer=null;
            status="preview_timeout";
            try {
                for(int j=0;j<14;j++){
                    Thread.Sleep(135);
                    if(viewer==null)viewer=Preview(pid);
                    if(viewer==null)continue;
                    using(var image=PreviewOnly(viewer,out status)){
                        if(image==null)continue;
                        status=VisualStatus(thumb,image);
                        if(status!="ok")continue;
                        v.Mention(req.nick,req.anchor);
                        var jpeg=Jpeg(image);
                        status=jpeg!=""?"ok":"encoding_rejected";
                        return jpeg;
                    }
                }
                return "";
            } finally {
                if(viewer!=null){
                    var now=Preview(pid);
                    bool sameViewer=now!=null && A.Equals(now,viewer);
                    bool usableHandle=false,messageDelivered=false;
                    if(sameViewer){
                        var hwnd=new IntPtr(now.Current.NativeWindowHandle);
                        IntPtr result;
                        usableHandle=hwnd!=IntPtr.Zero && hwnd!=pinnedHandle;
                        if(usableHandle)
                            messageDelivered=SendMessageTimeout(hwnd,0x10,IntPtr.Zero,IntPtr.Zero,2,800,out result)!=IntPtr.Zero;
                    }
                    cleanup=PreviewCleanupStatus(now!=null,sameViewer,usableHandle,messageDelivered);
                }
            }
        }
    }
}

