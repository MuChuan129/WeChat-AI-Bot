// Offline test entry point. Compile with WeChatLink.cs, QuoteImage.cs and
// /main:NativeQuoteChecks. This program never initializes Windows UI Automation.
using System;
using System.Drawing;
class NativeQuoteChecks {
    static int n;
    static void Check(bool ok,string label){if(!ok)throw new Exception(label); n++;}
    static int Main(){
        try { Test(); return 0; }
        catch(Exception ex){ Console.Error.WriteLine("NativeQuoteChecks failed: "+ex.Message);return 1; }
    }
    static void Test(){
        byte[] audio=new byte[256];
        BitConverter.GetBytes(0x46464952).CopyTo(audio,0);
        BitConverter.GetBytes(0x45564157).CopyTo(audio,8);
        audio[20]=1;audio[22]=1;audio[34]=16;
        foreach(int hz in new[]{22050,24000,16000}){
            BitConverter.GetBytes(hz).CopyTo(audio,24);
            Check(WeChatLink.SpeechRate(audio)==(hz==16000?0:hz),"voice sample rate");
        }
        BitConverter.GetBytes(24000).CopyTo(audio,24);
        audio[22]=2;
        Check(WeChatLink.SpeechRate(audio)==0,"reject stereo");
        bool picture;
        Check(WeChatLink.MentionBody("\u8bf7\u770b@R\u2005\n\u5f15\u7528 A \u7684\u6d88\u606f : \u56fe\u7247","R",out picture)=="\u8bf7\u770b@R" && picture,"suffix with image");
        Check(WeChatLink.MentionBody("@R question\n\u5f15\u7528 A \u7684\u6d88\u606f : [\u56fe\u7247]","R",out picture)=="@R question" && picture,"prefix with image");
        Check(WeChatLink.MentionBody("ordinary\n\u5f15\u7528 A \u7684\u6d88\u606f : @R question","R",out picture)=="" && !picture,"mention inside quote");
        Check(WeChatLink.MentionBody("@R question\nunrelated private text","R",out picture)=="","unrecognized multi-line row");
        using(var thumb=new Bitmap(48,48))
        using(var img=new Bitmap(192,192)){
            using(var g=Graphics.FromImage(thumb)){
                g.Clear(Color.DarkBlue);g.FillRectangle(Brushes.Gold,0,0,24,48);
            }
            using(var g=Graphics.FromImage(img)){
                g.Clear(Color.DarkBlue);g.FillRectangle(Brushes.Gold,0,0,96,192);
            }
            Check(WeChatLink.Similar(thumb,img),"equivalent size variants");
            using(var g=Graphics.FromImage(img)){
                g.FillRectangle(Brushes.Lime,0,0,192,16);
                g.FillRectangle(Brushes.Lime,0,176,192,16);
                g.FillRectangle(Brushes.Lime,0,0,16,192);
                g.FillRectangle(Brushes.Lime,176,0,16,192);
            }
            Check(!WeChatLink.Similar(thumb,img),"different borders on visually similar centers");
        }
        VisualReview();
        FineTextureReview();
        ThumbnailReview();
        Check(WeChatLink.Allowed("机器人示例群","(3)","机器人示例群"),"expected group");
        Check(!WeChatLink.Allowed("机器人示例群","(4)","机器人示例群"),"member change");
        Check(!WeChatLink.Allowed("机器人示例群","(3)","other"),"subtitle change");
        // Exercise the pre-draft vs. commit boundary without touching WeChat.
        AnchorCase(true,true,"");
        AnchorCase(true,false,"");
        AnchorCase(false,true,"StaleMention");
        AnchorCase(false,false,"Halt");
        WindowCase(true,true,false,"");
        WindowCase(true,true,true,"Minimized");
        WindowCase(true,false,false,"Minimized");
        WindowCase(false,false,true,"Halt");
        ReplyCase("group",false,false);
        ReplyCase("read",false,false);
        ReplyCase("picture",false,false);
        ReplyCase("speaker",false,false);
        ReplyCase("prepare",false,true);
        ReplyCase("prepare",true,false);
        ReplyCase("commit",false,false);
        ReplyCase("verify",false,false);
        Console.WriteLine("NativeQuoteChecks: {0} passed; no live UI or network.",n);
    }
    // Synthetic image review: never calls UIA, PrintWindow, or click.
    static Bitmap TileImage(int width,int height,Color a,Color b,int kind){
        var bmp=new Bitmap(width,height);
        using(var g=Graphics.FromImage(bmp)){
            g.Clear(a);
            using(var brush=new SolidBrush(b)){
                for(int y=0;y<4;y++)for(int x=0;x<4;x++){
                    bool filled=kind==0?(x+y)%2==0:kind==1?(y==1||y==2):kind==2?(x==1||x==2):false;
                    if(filled){
                        int left=x*width/4,top=y*height/4;
                        g.FillRectangle(brush,left,top,(x+1)*width/4-left,(y+1)*height/4-top);
                    }
                }
            }
        }
        return bmp;
    }
    static void VisualReview(){
        Color dark=Color.FromArgb(16,43,91), bright=Color.FromArgb(234,201,64);
        using(var symmetric=TileImage(48,48,dark,bright,0))
        using(var equal=TileImage(192,192,dark,bright,0))
        using(var inverse=TileImage(192,192,bright,dark,0))
        using(var alternate=TileImage(192,192,dark,bright,1))
        using(var wrongRatio=TileImage(192,384,dark,bright,0)){
            Check(WeChatLink.VisualStatus(symmetric,equal)=="ok" && WeChatLink.Similar(symmetric,equal),
                  "180 degree symmetric detailed exact resized image");
            Check(WeChatLink.VisualStatus(symmetric,inverse)=="visual_mismatch",
                  "same symmetric pattern with inverted distinct colors");
            Check(WeChatLink.VisualStatus(symmetric,alternate)!="ok" && !WeChatLink.Similar(symmetric,alternate),
                  "different symmetric structure with same colors");
            Check(!WeChatLink.Similar(symmetric,wrongRatio),"nonmatching long image ratio");
            using(var g=Graphics.FromImage(equal)){
                g.FillRectangle(Brushes.Magenta,0,0,192,16);
                g.FillRectangle(Brushes.Magenta,0,176,192,16);
                g.FillRectangle(Brushes.Magenta,0,0,16,192);
                g.FillRectangle(Brushes.Magenta,176,0,16,192);
            }
            Check(!WeChatLink.Similar(symmetric,equal),"symmetric center with unrelated edges");
            Check(WeChatLink.VisualStatus(symmetric,null)=="preview_unavailable","missing preview");
        }
        using(var pale=TileImage(48,48,Color.FromArgb(247,247,247),Color.FromArgb(252,252,252),0))
        using(var larger=TileImage(192,192,Color.FromArgb(247,247,247),Color.FromArgb(252,252,252),0)){
            Check(WeChatLink.VisualStatus(pale,larger)=="visual_low_information" && !WeChatLink.Similar(pale,larger),
                  "low texture same pale pattern still insufficient identity");
        }
        foreach(Color c in new Color[]{Color.White,Color.Black,Color.Beige}){
            using(var one=TileImage(48,48,c,c,3))
            using(var two=TileImage(192,192,c,c,3)){
                Check(WeChatLink.VisualStatus(one,two)=="visual_low_information" && !WeChatLink.Similar(one,two),
                      "solid fill insufficient identity "+c.Name);
            }
        }
        using(var portrait=TileImage(24,120,dark,bright,0))
        using(var scaled=TileImage(96,480,dark,bright,0)){
            Check(WeChatLink.Similar(portrait,scaled),"same identifiable long bitmap with preserved ratio");
        }
        Check(WeChatLink.PreviewCleanupStatus(false,false,false,false)=="not_needed","preview gone");
        Check(WeChatLink.PreviewCleanupStatus(true,false,true,false)=="viewer_changed","foreign preview won");
        Check(WeChatLink.PreviewCleanupStatus(true,true,false,false)=="viewer_changed","invalid owned preview handle");
        Check(WeChatLink.PreviewCleanupStatus(true,true,true,true)=="message_delivered","close only confirmed message delivery");
        Check(WeChatLink.PreviewCleanupStatus(true,true,true,false)=="message_unconfirmed","close message not confirmed");
    }
    static int PixelDelta(Color a,Color b){
        return Math.Abs(a.R-b.R)+Math.Abs(a.G-b.G)+Math.Abs(a.B-b.B);
    }
    static bool StrictScaleMatch(Bitmap a,Bitmap b,int n){
        using(var aa=new Bitmap(a,n,n))using(var bb=new Bitmap(b,n,n)){
            int sum=0,max=0;
            for(int y=0;y<n;y++)for(int x=0;x<n;x++){
                int d=PixelDelta(aa.GetPixel(x,y),bb.GetPixel(x,y));
                sum+=d;max=Math.Max(max,d);
            }
            return max<=36 && sum<=5*n*n;
        }
    }
    static void FineTextureReview(){
        // Leave every macrocell edge untouched, but change a symmetric
        // central patch. The coarse GDI sampling aliases the hidden detail;
        // the second sampling scale exposes that patch.
        Color a=Color.FromArgb(65,80,90),b=Color.FromArgb(175,190,200);
        using(var baseline=TileImage(192,192,a,b,0))
        using(var changed=(Bitmap)baseline.Clone()){
            using(var g=Graphics.FromImage(changed)){
                for(int y=0;y<12;y++)for(int x=0;x<12;x++){
                    Color core=baseline.GetPixel(x*16+8,y*16+8);
                    using(var up=new SolidBrush(Color.FromArgb(core.R+45,core.G+45,core.B+45))){
                        g.FillRectangle(up,x*16+4,y*16+4,8,8);
                    }
                }
            }
            Check(StrictScaleMatch(baseline,changed,12),"coarse synthetic aliases match only at coarse scale");
            Check(!StrictScaleMatch(baseline,changed,24),"higher frequency synthetic pattern differs");
            Check(!WeChatLink.Similar(baseline,changed),"coarse-alias unrelated detail cannot be accepted");
        }
    }

    static Bitmap QuotePanel(bool bar,int variant){
        var bmp=new Bitmap(540,220);
        using(var g=Graphics.FromImage(bmp)){
            g.Clear(Color.White);
            if(bar)g.FillRectangle(Brushes.Gray,82,124,3,40);
            if(variant==0 || variant==1){
                g.FillRectangle(Brushes.DarkBlue,128,125,40,40);
                if(variant==1)g.FillRectangle(Brushes.DarkGreen,210,125,24,40);
            }else if(variant==2){
                using(var brush=new SolidBrush(Color.FromArgb(250,250,250)))g.FillRectangle(brush,128,125,40,40);
            }else if(variant==3){
                for(int x=128;x<160;x+=6)g.FillRectangle(Brushes.Gray,x,140,4,5);
            }
        }
        return bmp;
    }
    static void ThumbnailReview(){
        using(var valid=QuotePanel(true,0)){
            Rectangle target=WeChatLink.Thumb(valid,10,180,40);
            Check(target==new Rectangle(128,125,40,40),"unique quote thumbnail geometry unchanged");
            Check(WeChatLink.Thumb(valid,10,180,10).IsEmpty,"unsupported quote scale still refused");
        }
        using(var missingBar=QuotePanel(false,0))
            Check(WeChatLink.Thumb(missingBar,10,180,40).IsEmpty,"no unique quote bar");
        using(var two=QuotePanel(true,1))
            Check(WeChatLink.Thumb(two,10,180,40).IsEmpty,"two separated blocks cannot be guessed");
        using(var low=QuotePanel(true,2))
            Check(WeChatLink.Thumb(low,10,180,40).IsEmpty,"near blank thumbnail still insufficient");
        using(var text=QuotePanel(true,3))
            Check(WeChatLink.Thumb(text,10,180,40).IsEmpty,"plain label not image");
    }

    static void WindowCase(bool exists,bool visible,bool iconic,string expected){
        string result="";
        try{WeChatLink.RequireWindowState(exists,visible,iconic);}
        catch(Exception e){result=e.GetType().Name;}
        Check(result==expected,"window state "+exists+" "+visible+" "+iconic);
    }
    static void ReplyCase(string action,bool writeStarted,bool beforeDraft){
        var r=WeChatLink.MinimizedReply(action,writeStarted);
        Check((bool)r["minimized"] && (string)r["code"]=="WECHAT_MINIMIZED" &&
              (bool)r["beforeDraft"]==beforeDraft && !String.IsNullOrEmpty((string)r["error"]),
              "minimized classification "+action+" "+writeStarted);
    }
    static void AnchorCase(bool found,bool beforeDraft,string expected){
        string result="";
        try{WeChatLink.RequireAnchor(found,beforeDraft);}
        catch(Exception e){result=e.GetType().Name;}
        Check(result==expected,"anchor path "+found+" "+beforeDraft);
    }
}
