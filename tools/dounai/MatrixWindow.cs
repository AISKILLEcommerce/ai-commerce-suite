using System;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Drawing;
using System.Collections.Generic;
using System.Linq;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Row=System.Collections.Generic.Dictionary<string,object>;

class MatrixWindow:Form {
    readonly Color blue=Color.FromArgb(25,103,216),dark=Color.FromArgb(25,42,68);
    FlowLayoutPanel sidebar=new FlowLayoutPanel(),toolbar=new FlowLayoutPanel();
    DataGridView table=new DataGridView();
    Label title=new Label(),message=new Label(),counter=new Label();
    TextBox filter=new TextBox(),input=new TextBox();
    PictureBox shot=new PictureBox(),master=new PictureBox();
    Row[] data=new Row[0]; string tab="总控制台";bool busy,testing;
    Task operation=Task.FromResult(0);
    string[] tabs="总控制台 历史已发布 新视频库存 联调候选 浏览器额度 真实计划 批量授权 发布执行 重复拦截 发布账号 账号能力 商品权限 商品快照 发布设置 作品核对 截图证据 运营策略 AI文案 发布计划 库存需求 视频素材 样本标注 缺文案 商品资产 分镜管理 视频质量 生产账号 异常中心 系统设置".Split();
    Dictionary<string,string> buttons=new Dictionary<string,string>{
        {"联调候选","上传核对"},{"新视频库存","准入 自动分配"},{"真实计划","新建 暂停 恢复 取消 批量确认"},{"批量授权","撤销"},{"发布执行","紧急停止"},{"发布账号","保存 分组 应用策略 暂停 恢复 导入账号 新建权限 历史版本"},{"账号能力","保存能力"},{"商品快照","保存快照"},{"发布设置","保存"},{"作品核对","模拟已预约 模拟取消预约 模拟审核中 模拟已发布 模拟草稿已保存 模拟失败 标记未知"},{"商品权限","撤销 恢复"},{"运营策略","保存 复制 历史版本"},
        {"AI文案","生成 保存 核准 文案模板 历史版本"},{"发布计划","今日 明日 未来7天 自定义 改期 换账号 换视频 修改文案 暂停 复核恢复 批量复核 取消 人工包 任务设置 模拟未知 模拟执行"},
        {"库存需求","申请生产 七天样本"},{"样本标注","高清 常规 局部 片段 原片 标注 观察点"},{"视频素材","高清 原片"},{"缺文案","保存"}};
    JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=32000000};
    static string dir=Environment.CurrentDirectory;
    static string output=Path.Combine(dir,"results","dual");
    string log=Path.Combine(output,"ui.log");
    QualityCenter center;
    Button Add(FlowLayoutPanel box,string name,bool primary){
        var b=new Button{Text=name,Height=34,Width=box==sidebar?153:Math.Max(60,26+name.Length*14),FlatStyle=FlatStyle.Flat,BackColor=primary?blue:Color.White,
            ForeColor=primary?Color.White:dark,Cursor=Cursors.Hand,Margin=new Padding(2)};
        b.FlatAppearance.BorderSize=0;b.Click+=(s,e)=>{if(!busy)operation=Run(box==sidebar?"页面":name,name);};
        box.Controls.Add(b);return b;
    }
    string Bridge(string request){
        var psi=new ProcessStartInfo(Environment.GetEnvironmentVariable("A3_PY"),"matrix_ui.py"){
            WorkingDirectory=dir,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
        using(var p=Process.Start(psi)){
            var bytes=Encoding.UTF8.GetBytes(request);
            p.StandardInput.BaseStream.Write(bytes,0,bytes.Length);p.StandardInput.Close();
            var error=p.StandardError.ReadToEndAsync();var text=p.StandardOutput.ReadToEnd();
            p.WaitForExit();if(p.ExitCode!=0)throw new Exception(error.Result.Trim());return text;
        }
    }
    Task<string> Send(string op,string file=""){
        var ids=table.SelectedRows.Cast<DataGridViewRow>().Where(x=>x.Tag!=null).Select(x=>(string)((Row)x.Tag)["编号"]).ToArray();
        string request=json.Serialize(new {op,tab,ids,raw=input.Text,testing,file});
        return Task.Run(()=>Bridge(request));
    }
    void Picture(PictureBox box,string file){
        if(box.Image!=null){box.Image.Dispose();box.Image=null;}
        if(File.Exists(file))using(var im=Image.FromFile(file))box.Image=new Bitmap(im);
    }
    void Details(){
        var r=table.CurrentRow==null?null:table.CurrentRow.Tag as Row;
        Picture(shot,r!=null&&r.ContainsKey("_image")?(string)r["_image"]:"");
        Picture(master,r!=null&&r.ContainsKey("_master")?(string)r["_master"]:"");
        if(r!=null&&r.ContainsKey("_json"))input.Text=(string)r["_json"];
    }
    void Apply(){
        table.SuspendLayout();table.Rows.Clear();table.Columns.Clear();
        foreach(var key in data.SelectMany(r=>r.Keys).Distinct().Where(x=>!x.StartsWith("_"))){
            var col=table.Columns[table.Columns.Add(key,key)];
            if(key=="编号"&&(tab=="商品快照"||tab=="商品权限"))col.Visible=false;
            col.Width=key=="商品ID"||key=="来源"||key=="UTC"||key=="名称"?188:key=="编号"?150:key=="说明"||key=="详情"||key=="阻断"||key=="文案"?430:key=="当地"||key=="北京"?188:112;
        }
        foreach(var r in data.Where(x=>filter.Text==""||x.Any(k=>!k.Key.StartsWith("_")&&Convert.ToString(k.Value).IndexOf(filter.Text,StringComparison.OrdinalIgnoreCase)>=0))){
            int i=table.Rows.Add(table.Columns.Cast<DataGridViewColumn>().Select(k=>r.ContainsKey(k.Name)?r[k.Name]:null).ToArray());table.Rows[i].Tag=r;
        }
        counter.Text=table.Rows.Count+" / "+data.Length+" 条";table.ResumeLayout();Details();
    }
    async Task Run(string op,string page=""){
        if(busy)return;
        var watch=Stopwatch.StartNew();busy=true;sidebar.Enabled=toolbar.Enabled=table.Enabled=filter.Enabled=false;
        message.Text="正在处理…";
        try{
            string result="已加载";string file="";
            if(op=="初始化")await Send("初始化");
            if(op=="页面"||op=="初始化"){
                if(new[]{"商品资产","分镜管理","视频质量"}.Contains(page)){
                    if(center==null||center.IsDisposed)center=new QualityCenter(null);
                    center.Show();center.Activate();center.OpenModule(page);message.Text="已打开 "+page;return;
                }
                tab=page;title.Text=tab;filter.Clear();input.Clear();
                foreach(Button b in sidebar.Controls.OfType<Button>()){b.BackColor=b.Text==tab?blue:Color.White;b.ForeColor=b.Text==tab?Color.White:dark;}
                toolbar.Controls.Clear();
                var localRelease=new[]{"历史已发布","新视频库存","联调候选","浏览器额度","真实计划","批量授权","发布执行","重复拦截"}.Contains(tab);
                var cmds=(buttons.ContainsKey(tab)?buttons[tab]+" ":"")+(localRelease?"刷新":"刷新 导出");
                foreach(string cmd in cmds.Split())Add(toolbar,cmd,cmd==cmds.Split()[0]);
            }else if(op!="刷新"){
                if(op=="导入账号"){using(var dialog=new OpenFileDialog{Filter="JSON|*.json"}){if(dialog.ShowDialog()!=DialogResult.OK){message.Text="已取消";return;}file=dialog.FileName;}}
                result=json.Deserialize<string>(await Send(op,file));
                if(op=="历史版本"||op=="观察点"){input.Text=result;message.Text=op+" · 只读参考";return;}
                if(op=="原片"||op=="片段"){Process.Start(new ProcessStartInfo(result){UseShellExecute=true});message.Text="已打开本地文件";return;}
                if(new[]{"常规","局部","高清"}.Contains(op)){Picture(shot,result);message.Text=result;return;}
            }
            data=json.Deserialize<Row[]>(await Send("加载"));Apply();message.Text=result;
        }catch(Exception e){message.Text="已阻止 · "+e.Message;}
        finally{
            sidebar.Enabled=toolbar.Enabled=table.Enabled=filter.Enabled=true;busy=false;
            if(testing)File.AppendAllText(log,tab+" | "+op+" | "+table.RowCount+" | "+watch.ElapsedMilliseconds+" ms | "+message.Text+Environment.NewLine);
        }
    }
    async Task ClickOn(string name,bool nav=false){
        var b=(nav?sidebar:toolbar).Controls.OfType<Button>().Single(x=>x.Text==name);
        b.PerformClick();await operation;
        if(message.Text.StartsWith("已阻止")&&name!="保存")throw new Exception(message.Text);
    }
    void Verify(bool check,string label){
        if(!check)throw new Exception(label);
        File.AppendAllText(log,"PASS "+label+Environment.NewLine);
    }
    void CapturePage(string name){
        Refresh();
        using(var bmp=new Bitmap(Width,Height)){
            DrawToBitmap(bmp,new Rectangle(Point.Empty,Size));bmp.Save(Path.Combine(output,name+".png"));
        }
    }
    async Task Test(){
        try{
            CapturePage("总控制台");await ClickOn("发布账号",true);Verify(table.RowCount==50,"50 accounts");
            filter.Text="白号";Verify(table.RowCount==20,"filter 20");filter.Clear();
            table.ClearSelection();table.Rows[0].Selected=true;table.Rows[1].Selected=true;
            input.Text="复测分组";await ClickOn("分组");await ClickOn("刷新");filter.Text="复测分组";Verify(table.RowCount==2,"persist group");filter.Clear();
            input.Text="{\"limit\":6}";await ClickOn("保存");Verify(message.Text.StartsWith("已阻止"),"invalid quota");
            input.Text="{\"note\":\"offline\"}";await ClickOn("保存");await ClickOn("刷新");filter.Text="offline";Verify(table.RowCount==1,"save account");filter.Clear();
            await ClickOn("暂停");await ClickOn("恢复");await ClickOn("导出");Verify(File.Exists(Path.Combine(message.Text,"report.csv")),"export");CapturePage("发布账号");
            await ClickOn("商品快照",true);Verify(table.RowCount==30,"listings");CapturePage("商品快照");await ClickOn("商品权限",true);CapturePage("商品权限");
            await ClickOn("账号能力",true);Verify(table.RowCount==50,"capabilities");
            await ClickOn("发布计划",true);await ClickOn("明日");Verify(table.RowCount==250,"plan 250");CapturePage("发布计划");
            input.Text=DateTime.Now.AddDays(4).ToString("yyyy-MM-dd");await ClickOn("改期");Verify(message.Text.Contains("原子"),"atomic move");
            await ClickOn("暂停");await ClickOn("复核恢复");await ClickOn("批量复核");await ClickOn("人工包");await ClickOn("取消");filter.Text="cancelled";Verify(table.RowCount==1,"cancel");
            filter.Text="planned";await ClickOn("模拟执行");filter.Text="scheduled";Verify(table.RowCount==1,"schedule only");
            await ClickOn("作品核对",true);Verify(table.RowCount==1,"booking ledger");CapturePage("预约核对");
            await ClickOn("AI文案",true);await ClickOn("生成");await ClickOn("核准");await ClickOn("历史版本");Verify(input.Text.StartsWith("["),"copy history");
            await ClickOn("运营策略",true);input.Text="副本";await ClickOn("复制");Verify(table.RowCount==2,"policy copy");
            await ClickOn("商品权限",true);await ClickOn("撤销");await ClickOn("恢复");
            await ClickOn("库存需求",true);await ClickOn("申请生产");
            await ClickOn("样本标注",true);filter.Text="OL180-BLACK";await ClickOn("高清");Verify(shot.Image!=null&&shot.Image.Width>=720,"native preview");CapturePage("样本标注");await ClickOn("观察点");await ClickOn("常规");
            input.Text="{\"sec\":5,\"box\":[100,200,200,240]}";await ClickOn("局部");Verify(shot.Image.Width==200,"pixel crop");
            foreach(string module in new[]{"商品资产","视频质量","分镜管理"}){await ClickOn(module,true);Verify(center.Visible,module);center.Hide();}
            foreach(var t in tabs.Where(x=>!new[]{"商品资产","视频质量","分镜管理"}.Contains(x)))await ClickOn(t,true);
            await ClickOn("发布账号",true);
            foreach(float ratio in new[]{1f,1.25f,1.5f,2f}){
                using(var f=new MatrixWindow(false)){
                    f.ShowInTaskbar=false;f.StartPosition=FormStartPosition.Manual;f.Location=new Point(-8000,-8000);f.Show();
                    f.Scale(new SizeF(ratio,ratio));f.PerformLayout();
                    Verify(f.table.Width>300&&f.table.Height>160&&f.sidebar.Width>100,"layout "+ratio+"x "+f.table.Size);
                }
            }
            File.AppendAllText(log,"COMPLETE\n");
        }catch(Exception e){File.AppendAllText(log,"FAIL "+e.ToString());Environment.ExitCode=1;}
        finally{Close();}
    }
    public MatrixWindow(bool boot){
        Text="豆奶  V5.0 Alpha 5.2    /    离线矩阵工作台";Font=new Font("Microsoft YaHei UI",9);BackColor=Color.FromArgb(243,246,250);ForeColor=dark;
        AutoScaleMode=AutoScaleMode.Dpi;ClientSize=new Size(1370,840);MinimumSize=new Size(920,680);StartPosition=FormStartPosition.CenterScreen;
        sidebar.Dock=DockStyle.Left;sidebar.Width=188;sidebar.Padding=new Padding(10,16,0,0);sidebar.FlowDirection=FlowDirection.TopDown;sidebar.WrapContents=false;sidebar.AutoScroll=true;
        sidebar.Controls.Add(new Label{Text="  豆奶   /   α 5.2",Font=new Font(Font.FontFamily,15,FontStyle.Bold),Height=54,Width=161});
        foreach(string name in tabs)Add(sidebar,name,false);
        var body=new TableLayoutPanel{Dock=DockStyle.Fill,RowCount=6,ColumnCount=1,Padding=new Padding(10,14,14,8)};
        foreach(int h in new[]{55,85,43,0,161,44})body.RowStyles.Add(h==0?new RowStyle(SizeType.Percent,100):new RowStyle(SizeType.Absolute,h));
        var top=new FlowLayoutPanel{Dock=DockStyle.Fill};
        title.Font=new Font(Font.FontFamily,17,FontStyle.Bold);title.Size=new Size(230,45);
        top.Controls.Add(title);top.Controls.Add(new Label{Text="离线演练     /     真实素材独立待核     /     无外部发布",ForeColor=blue,Width=510,Height=40,TextAlign=ContentAlignment.MiddleLeft});
        body.Controls.Add(top);toolbar.Dock=DockStyle.Fill;toolbar.AutoScroll=true;body.Controls.Add(toolbar);
        var search=new FlowLayoutPanel{Dock=DockStyle.Fill};filter.Width=300;counter.Width=135;
        search.Controls.Add(new Label{Text="筛选记录",Width=78});search.Controls.Add(filter);search.Controls.Add(counter);search.Controls.Add(new Label{Text="Ctrl 或 Shift 多选    ·    下方填写修改内容",Width=358});body.Controls.Add(search);
        table.Dock=DockStyle.Fill;table.ReadOnly=true;table.AllowUserToAddRows=false;table.RowHeadersVisible=false;table.SelectionMode=DataGridViewSelectionMode.FullRowSelect;
        table.BorderStyle=BorderStyle.None;table.BackgroundColor=Color.White;table.RowTemplate.Height=38;table.ColumnHeadersHeight=41;
        table.GridColor=BackColor;table.CellBorderStyle=DataGridViewCellBorderStyle.SingleHorizontal;table.EnableHeadersVisualStyles=false;
        table.ColumnHeadersDefaultCellStyle.BackColor=Color.FromArgb(223,233,248);table.DefaultCellStyle.SelectionBackColor=Color.FromArgb(220,237,255);table.DefaultCellStyle.SelectionForeColor=blue;
        body.Controls.Add(table);
        var lower=new Panel{Dock=DockStyle.Fill,Padding=new Padding(0,6,0,0)};
        input.Multiline=true;input.Dock=DockStyle.Fill;input.ScrollBars=ScrollBars.Vertical;input.BorderStyle=BorderStyle.FixedSingle;
        lower.Controls.Add(input);foreach(var x in new[]{shot,master}){x.Dock=DockStyle.Right;x.Width=132;x.SizeMode=PictureBoxSizeMode.Zoom;lower.Controls.Add(x);}
        body.Controls.Add(lower);message.Dock=DockStyle.Fill;message.AutoEllipsis=true;message.ForeColor=blue;body.Controls.Add(message);
        Controls.Add(body);Controls.Add(sidebar);
        table.SelectionChanged+=(s,e)=>{if(!busy)Details();};filter.TextChanged+=(s,e)=>{if(!busy)Apply();};
        foreach(PictureBox x in new[]{shot,master})x.DoubleClick+=(s,e)=>{if(x.Image!=null)using(var f=new Form{Width=900,Height=850,Text="原始证据"}){f.Controls.Add(new PictureBox{Dock=DockStyle.Fill,Image=x.Image,SizeMode=PictureBoxSizeMode.Zoom});f.ShowDialog();}};
        if(boot)Shown+=async(s,e)=>{if(testing)File.WriteAllText(log,"WinForms event test\n");await Run("初始化","总控制台");if(testing)await Test();};
    }
    [STAThread]static void Main(string[] args){
        bool test=args.Contains("test");bool first;
        using(var mutex=new System.Threading.Mutex(true,"DounaiAlpha52"+test,out first)){
            if(!first)return;Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MatrixWindow(true){testing=test});
        }
    }
}
