using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]

internal static class Program {
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern IntPtr GetThreadDpiAwarenessContext();
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool AreDpiAwarenessContextsEqual(IntPtr a,IntPtr b);
    [STAThread]
    static int Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        bool portable=File.Exists(Path.Combine(root,"runtime","python.exe"));
        if(!portable) root=Path.GetDirectoryName(root);
        string python=Path.Combine(root,portable?@"runtime\python.exe":@".venv\Scripts\python.exe");
        if(Array.IndexOf(args,"--dpi-test")>=0){
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using(var probe=new Host(root,python,Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString()),portable,false,false,true)){
                var handle=probe.Handle;
                if(!probe.LayoutFits())return 3;
                return AreDpiAwarenessContextsEqual(GetThreadDpiAwarenessContext(),new IntPtr(-4))?0:2;
            }
        }
        if(Array.IndexOf(args,"--self-test")>=0)
            return File.Exists(python)&&File.Exists(Path.Combine(root,"version.json"))?0:1;
        if(!File.Exists(python)){MessageBox.Show("CyberLife 运行环境不存在。","CyberLife");return 1;}
        string home=Environment.GetEnvironmentVariable("CYBERLIFE_HOME");
        bool standard=String.IsNullOrWhiteSpace(home);
        if(standard)home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"CyberLife");
        home=Path.GetFullPath(home);
        string hash;
        using(var sha=SHA256.Create())hash=BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(home.ToUpperInvariant()))).Replace("-","");
        bool first;
        using(var mutex=new Mutex(true,@"Local\CyberLifeDesktop-"+hash,out first)){
            if(!first){MessageBox.Show("CyberLife 桌面控制器已运行，请使用系统托盘。","CyberLife");return 0;}
            try {
                Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new Host(root,python,home,portable,standard,Array.IndexOf(args,"--background")>=0));
                return 0;
            } finally {mutex.ReleaseMutex();}
        }
    }
}

internal sealed class Host:Form {
    readonly string root,python,home,prefix;
    readonly bool portable,standard,background;
    readonly NotifyIcon tray;
    readonly Label status=new Label();
    readonly Button open=new Button(),quit=new Button(),hide=new Button();
    readonly CheckBox notify=new CheckBox(),startup=new CheckBox();
    readonly System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    bool busy,exitAllowed,initial=true,verified,changingStartup;
    int? lastCount;
    string runKey=@"Software\Microsoft\Windows\CurrentVersion\Run";
    string runName="CyberLifeDesktop";
    string PrefPath {get{return Path.Combine(home,"desktop-ui.txt");}}
    string StartupCommand {get{return "\""+Application.ExecutablePath+"\" --background";}}
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool DestroyIcon(IntPtr icon);
    static Icon ChatIcon(Color purple){
        using(var bitmap=new Bitmap(64,64))
        using(var g=Graphics.FromImage(bitmap))
        using(var fill=new SolidBrush(purple))
        using(var pen=new Pen(Color.White,4)){
            g.SmoothingMode=System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.FillEllipse(fill,0,0,63,63);
            g.DrawPolygon(pen,new Point[]{new Point(13,17),new Point(51,17),new Point(51,41),
                new Point(32,41),new Point(22,49),new Point(22,41),new Point(13,41)});
            for(int x=20;x<=40;x+=10)g.FillEllipse(Brushes.White,x,27,5,5);
            var handle=bitmap.GetHicon();
            try{using(var temp=Icon.FromHandle(handle))return (Icon)temp.Clone();}
            finally{DestroyIcon(handle);}
        }
    }
    public Host(string root,string python,string home,bool portable,bool standard,bool background,bool probe=false){
        this.root=root;this.python=python;this.home=home;this.portable=portable;this.standard=standard;this.background=background;
        prefix=portable?"-I -B -m cyberlife ":"-m cyberlife ";
        SuspendLayout();
        Text="CyberLife 桌面控制器";AutoScaleDimensions=new SizeF(96,96);AutoScaleMode=AutoScaleMode.Dpi;
        Font=new Font("Microsoft YaHei UI",10);BackColor=Color.White;ForeColor=Color.FromArgb(37,37,59);
        FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;ClientSize=new Size(404,300);
        StartPosition=FormStartPosition.CenterScreen;
        var purple=Color.FromArgb(121,96,244);
        var soft=Color.FromArgb(238,235,255);
        var red=Color.FromArgb(186,49,69);
        Icon=ChatIcon(purple);
        var badge=new PictureBox{Image=Icon.ToBitmap(),SizeMode=PictureBoxSizeMode.Zoom};
        badge.SetBounds(22,22,52,52);
        status.SetBounds(88,12,300,72);status.TextAlign=ContentAlignment.MiddleLeft;
        status.Font=new Font(Font,FontStyle.Bold);
        open.Text="打开聊天";open.SetBounds(22,94,176,42);open.BackColor=purple;open.ForeColor=Color.White;
        hide.Text="隐藏到托盘";hide.SetBounds(206,94,176,42);hide.BackColor=soft;
        quit.Text="退出并停止服务";quit.SetBounds(14,249,158,40);quit.ForeColor=red;quit.TextAlign=ContentAlignment.MiddleLeft;
        foreach(var button in new[]{open,hide,quit}){
            button.FlatStyle=FlatStyle.Flat;button.FlatAppearance.BorderSize=0;button.Cursor=Cursors.Hand;
        }
        notify.Text="消息通知（仅显示数量）";notify.SetBounds(24,151,355,36);notify.Checked=true;
        startup.Text="登录 Windows 后后台启动";startup.SetBounds(24,189,355,36);startup.Enabled=standard;
        var line=new Panel{BackColor=soft};line.SetBounds(22,240,360,1);
        Controls.AddRange(new Control[]{badge,status,open,hide,notify,startup,line,quit});
        tray=new NotifyIcon{Icon=Icon,Text="CyberLife",Visible=!probe};
        var menu=new ContextMenuStrip{Font=Font,BackColor=Color.White,ForeColor=ForeColor,ShowCheckMargin=true,ShowImageMargin=false};
        var header=new ToolStripLabel();menu.Items.Add(header);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("打开聊天",null,async (s,e)=>await OpenChat()).ForeColor=purple;
        menu.Items.Add("显示控制器",null,(s,e)=>Reveal());
        menu.Items.Add(new ToolStripSeparator());
        foreach(var box in new[]{notify,startup}){
            var item=new ToolStripMenuItem(box.Text);
            item.Click+=(s,e)=>box.Checked=!box.Checked;
            menu.Opening+=(s,e)=>{item.Checked=box.Checked;item.Enabled=box.Enabled;};
            menu.Items.Add(item);
        }
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出并停止服务",null,async (s,e)=>await Quit()).ForeColor=red;
        foreach(ToolStripItem item in menu.Items)if(!(item is ToolStripSeparator))item.Padding=new Padding(6,7,12,7);
        status.TextChanged+=(s,e)=>{
            header.Text=status.Text;
            header.ForeColor=status.ForeColor=status.Text.StartsWith("本地服务已连接")?Color.FromArgb(17,125,83):Color.FromArgb(153,87,15);
        };
        status.Text="检查本地服务…";
        tray.ContextMenuStrip=menu;tray.DoubleClick+=async (s,e)=>await OpenChat();
        ResumeLayout(true);
        if(probe){
            ApplyPrefs("10|10|480|280|0");
            return;
        }
        ReadPrefs();ReadStartup();
        open.Click+=async (s,e)=>await OpenChat();hide.Click+=(s,e)=>Hide();quit.Click+=async (s,e)=>await Quit();
        notify.CheckedChanged+=(s,e)=>SavePrefs();startup.CheckedChanged+=(s,e)=>ChangeStartup();
        FormClosing+=(s,e)=>{if(!exitAllowed&&e.CloseReason==CloseReason.UserClosing){e.Cancel=true;SavePrefs();Hide();}else{SavePrefs();tray.Visible=false;timer.Stop();}};
        Resize+=(s,e)=>{if(WindowState==FormWindowState.Minimized)Hide();};
        timer.Interval=5000;timer.Tick+=async (s,e)=>await Poll(false);
        Shown+=async (s,e)=>{if(background)Hide();await Poll(true);timer.Start();};
    }
    void Reveal(){Show();WindowState=FormWindowState.Normal;Activate();}
    void ReadPrefs(){
        try{
            if(!File.Exists(PrefPath))return;
            ApplyPrefs(File.ReadAllText(PrefPath));
        }catch(IOException){}catch(UnauthorizedAccessException){}
    }
    internal bool LayoutFits(){
        return !notify.Checked && ClientRectangle.Contains(quit.Bounds) && quit.Top>startup.Bottom
            && ClientRectangle.Contains(hide.Bounds) && ClientRectangle.Contains(status.Bounds);
    }
    void ApplyPrefs(string prefs){
        string[] a=prefs.Split('|');
        if(a.Length!=5)return;
        notify.Checked=a[4]=="1";
        // Legacy dimensions were physical pixels from an older, shorter layout.
        int x,y;if(!Int32.TryParse(a[0],out x)||!Int32.TryParse(a[1],out y))return;
        if(Screen.FromPoint(new Point(x,y)).WorkingArea.Contains(new Rectangle(x,y,Width,Height))){
            StartPosition=FormStartPosition.Manual;
            Location=new Point(x,y);
        }
    }
    void SavePrefs(){
        try{Directory.CreateDirectory(home);var r=WindowState==FormWindowState.Normal?Bounds:RestoreBounds;File.WriteAllText(PrefPath,String.Join("|",new string[]{r.X.ToString(),r.Y.ToString(),r.Width.ToString(),r.Height.ToString(),notify.Checked?"1":"0"}));}catch(IOException){}catch(UnauthorizedAccessException){}
    }
    void ReadStartup(){
        changingStartup=true;
        try{using(var key=Registry.CurrentUser.OpenSubKey(runKey)){startup.Checked=key!=null&&String.Equals(key.GetValue(runName) as string,StartupCommand,StringComparison.OrdinalIgnoreCase);}}catch{startup.Enabled=false;}
        finally{changingStartup=false;}
    }
    void ChangeStartup(){
        if(changingStartup||!standard)return;
        if(MessageBox.Show(startup.Checked?"允许 CyberLife 随 Windows 登录后台启动服务？":"取消此安装的开机启动？","CyberLife",MessageBoxButtons.YesNo)!=DialogResult.Yes){ReadStartup();return;}
        try{
            using(var key=Registry.CurrentUser.CreateSubKey(runKey)){
                string old=key.GetValue(runName) as string;
                if(old!=null&&!String.Equals(old,StartupCommand,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("已有其他安装位置的开机启动配置，请先取消旧版设置。");
                if(startup.Checked)key.SetValue(runName,StartupCommand,RegistryValueKind.String);
                else if(old!=null)key.DeleteValue(runName,false);
            }
        }catch(Exception e){MessageBox.Show(e.Message,"开机启动设置失败");ReadStartup();}
    }
    ProcessStartInfo StartInfo(string args,bool redirect){
        var p=new ProcessStartInfo(python,prefix+args){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=redirect,RedirectStandardError=redirect};
        p.EnvironmentVariables["CYBERLIFE_HOME"]=home;
        return p;
    }
    sealed class Result {public int Code;public string Output;}
    Task<Result> Command(string args,int timeout=25000){
        return Task.Run(async ()=>{
            using(var p=Process.Start(StartInfo(args,true))){
                var stdout=p.StandardOutput.ReadToEndAsync();var stderr=p.StandardError.ReadToEndAsync();
                if(!p.WaitForExit(timeout)){try{p.Kill();}catch{}throw new TimeoutException("本地命令超时");}
                return new Result{Code=p.ExitCode,Output=await stdout};
            }
        });
    }
    async Task<Dictionary<string,object>> State(){
        var r=await Command("--desktop-state");
        if(r.Code!=0)throw new InvalidOperationException("无法检查 CyberLife 服务。");
        return json.Deserialize<Dictionary<string,object>>(r.Output);
    }
    async Task EnsureVerified(){
        if(portable&&!verified){
            var check=await Command("--verify-release",45000);
            if(check.Code!=0)throw new InvalidOperationException("发布包校验失败，请重新完整解压。");
        }
        verified=true;
    }
    async Task<Dictionary<string,object>> EnsureService(){
        await EnsureVerified();
        var current=await State();
        if((string)current["state"]=="free"){
            // Only launch the configured local instance. Never kill an unknown process.
            using(var p=Process.Start(StartInfo("--ui",false))){}
            for(int i=0;i<24;i++){
                await Task.Delay(500);current=await State();
                if((string)current["state"]=="ready")break;
                if((string)current["state"]=="version_mismatch")break;
            }
        }
        return current;
    }
    void UpdateState(Dictionary<string,object> value){
        string state=(string)value["state"];
        if(state=="ready"){
            status.Text="本地服务已连接 · 端口 "+value["port"];
            if(value.ContainsKey("notification_count")&&value["notification_count"]!=null){
                int count=Convert.ToInt32(value["notification_count"]);
                if(lastCount.HasValue&&count>lastCount.Value&&notify.Checked){
                    tray.ShowBalloonTip(4000,"CyberLife","收到 "+(count-lastCount.Value)+" 条主动消息，打开聊天查看。",ToolTipIcon.Info);
                }
                lastCount=count;
            }
        }else{
            lastCount=null;
            status.Text=state=="version_mismatch"?"运行版本不同，请先安全退出旧版。":state=="blocked"?"端口已占用或服务尚未就绪；不会停止未知进程。":"本地服务未运行。";
        }
    }
    async Task Poll(bool first){
        if(busy)return;busy=true;
        try{
            var current=first?await EnsureService():await State();UpdateState(current);
            if(initial){initial=false;if(!background&&(string)current["state"]=="ready"){var result=await Command("--desktop-open");if(result.Code!=0)status.Text="Edge 应用窗口未打开，请使用浏览器启动脚本。";}}
        }catch(Exception){status.Text="本地服务检查失败，请检查启动环境。";}
        finally{busy=false;}
    }
    async Task OpenChat(){
        if(busy)return;busy=true;
        try{var current=await EnsureService();UpdateState(current);if((string)current["state"]!="ready"){Reveal();return;}var r=await Command("--desktop-open");if(r.Code!=0){status.Text="未找到 Edge 或无法打开应用窗口。";Reveal();}}
        catch(Exception){status.Text="无法打开聊天窗口。";Reveal();}
        finally{busy=false;}
    }
    async Task Quit(){
        if(busy)return;
        if(MessageBox.Show("退出 CyberLife 并安全停止后台服务？正在运行的任务可能中止。","CyberLife",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
        busy=true;timer.Stop();
        try{var current=await State();if((string)current["state"]!="ready"&&(string)current["state"]!="free"){status.Text="不是当前版本的可验证服务；控制器不会停止它。";exitAllowed=true;Close();return;}var r=await Command("--stop",25000);if(r.Code!=0){status.Text="无法确认安全退出；没有强制结束其他进程。";Reveal();return;}exitAllowed=true;Close();}
        catch(Exception){status.Text="停止服务失败，请使用原停止脚本。";Reveal();}
        finally{busy=false;if(!exitAllowed)timer.Start();}
    }
}
