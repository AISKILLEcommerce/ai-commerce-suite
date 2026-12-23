using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Diagnostics;
using System.Collections.Generic;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Row = System.Collections.Generic.Dictionary<string, object>;

public class QualityCenter : Form {
    static string root=Environment.CurrentDirectory;
    static Color blue=Color.FromArgb(0,99,227), ink=Color.FromArgb(26,39,62),paper=Color.FromArgb(243,246,250);
    JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=20000000};
    FlowLayoutPanel nav=new FlowLayoutPanel(), bar=new FlowLayoutPanel();
    DataGridView grid=new DataGridView();
    ComboBox filter=new ComboBox(),status=new ComboBox(),sku=new ComboBox();
    TextBox search=new TextBox(),note=new TextBox();
    Label count=new Label(),meta=new Label(),legend=new Label();
    PictureBox frame=new PictureBox(),master=new PictureBox();
    TrackBar slider=new TrackBar();
    string tab="视频质量", shot;
    Row[] rows=new Row[0];
    string[] files=new string[0];
    bool busy;
    Button ButtonIn(Control parent,string text,Action action,bool primary){
        var b=new Button{Text=text,Height=33,Width=24+text.Length*15,FlatStyle=FlatStyle.Flat,
            BackColor=primary?blue:Color.White,ForeColor=primary?Color.White:ink,Cursor=Cursors.Hand,Margin=new Padding(0,0,6,0)};
        b.FlatAppearance.BorderSize=0;
        b.Click+=(s,e)=>{try{action();}catch(Exception ex){MessageBox.Show(ex.Message,"豆奶 · 已阻止");}};
        parent.Controls.Add(b);return b;
    }
    T Put<T>(T box,int x,int y,int w,int h) where T:Control {
        box.SetBounds(x,y,w,h);Controls.Add(box);return box;
    }
    Label Title(string value,int x,int y,int width,int size){
        return Put(new Label{Text=value,Font=new Font("Microsoft YaHei UI",size,FontStyle.Bold),ForeColor=ink},x,y,width,38);
    }
    string Call(string op){
        var items=grid.SelectedRows.Cast<DataGridViewRow>().Select(r=>(Row)r.Tag).Where(x=>x!=null)
            .Select(x=>new { _id=x["_id"],_expected=x.ContainsKey("_expected")?x["_expected"]:null }).ToArray();
        string file="";
        if(op=="证据评分" || op=="导入脚本" || op=="导入候选" || op=="分镜已完成"){
            var dialog=new OpenFileDialog{Filter=op=="分镜已完成"?"分镜|*.png;*.jpg;*.jpeg;*.webp":"JSON|*.json"};
            if(dialog.ShowDialog()!=DialogResult.OK)return "";
            file=dialog.FileName;
        }
        var psi=new ProcessStartInfo(Environment.GetEnvironmentVariable("A3_PY"),"a3_ui.py"){
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,
            RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
        using(var p=Process.Start(psi)){
            byte[] data=Encoding.UTF8.GetBytes(json.Serialize(new {op,tab,items,note=note.Text,sku=sku.Text,file}));
            p.StandardInput.BaseStream.Write(data,0,data.Length);p.StandardInput.Close();
            string output=p.StandardOutput.ReadToEnd(),err=p.StandardError.ReadToEnd();p.WaitForExit();
            if(p.ExitCode!=0)throw new Exception(err);
            return output;
        }
    }
    void Command(string op){
        if(op=="刷新"){LoadPage();return;}
        if(op=="播放"){
            if(grid.CurrentRow!=null)Process.Start(new ProcessStartInfo((string)((Row)grid.CurrentRow.Tag)["_video"]){UseShellExecute=true});
            return;
        }
        if(op=="核对映射" && (grid.SelectedRows.Count!=1 || MessageBox.Show("仅核对此条与所选母版的对应关系。需提供依据，不确认平台商品。","核对映射",MessageBoxButtons.YesNo)!=DialogResult.Yes))return;
        if(op=="人工确认合格" && MessageBox.Show("已核对商品、交付、字幕音频及宣传证据？","确认所选素材",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
        var result=Call(op);if(result=="")return;
        MessageBox.Show(json.Deserialize<string>(result),"豆奶 · 本地记录");LoadPage();
    }
    public void OpenModule(string name){tab=name;LoadPage();}
    void LoadPage(){
        busy=true;bar.Controls.Clear();nav.Controls.Clear();
        foreach(string page in new[]{"视频质量","商品资产","分镜管理"}){
            string label=page;ButtonIn(nav,page,()=>{tab=label;LoadPage();},label==tab);
        }
        string cmds=tab=="视频质量"?"重检 播放 暂停 恢复 核对映射 证据评分 人工确认合格 不合格 已归档 改进需求 导出 刷新":
            tab=="商品资产"?"导入候选 导出 刷新":"导入脚本 分镜制作中 分镜已完成 分镜待确认 分镜已锁定 分镜制作失败 等待制作分镜 仅入队 刷新";
        foreach(string x in cmds.Split(' ')){string cmd=x;ButtonIn(bar,cmd,()=>Command(cmd),cmd==cmds.Split(' ')[0]);}
        rows=json.Deserialize<Row[]>(Call("list"));
        grid.Columns.Clear();
        if(rows.Length>0)foreach(string key in rows[0].Keys.Where(k=>!k.StartsWith("_")).OrderBy(k=>{int pos=Array.IndexOf(new[]{"SKU","母版","生成日期","技术","商品一致性","字幕音频","创意分","质量状态","证据","异常","商品","任务","标题","进度"},k);return pos<0?100:pos;})){
            var col=grid.Columns[grid.Columns.Add(key,key)];
            col.Width=key=="SKU"?145:key=="证据"||key=="母版"?68:key=="创意分"||key=="技术"?81:key=="字幕音频"?91:key=="商品一致性"?105:key=="异常"||key=="标题"||key=="脚本"||key=="结构"||key=="规则"?270:112;
            col.SortMode=DataGridViewColumnSortMode.Automatic;col.HeaderCell.Style.Padding=new Padding(0);
        }
        filter.Items.Clear();status.Items.Clear();filter.Items.Add("全部 SKU");status.Items.Add("全部状态");
        foreach(var x in rows.Select(r=>r["SKU"]).Distinct())filter.Items.Add(x);
        foreach(var x in rows.Select(r=>r[StatusKey()]).Distinct())status.Items.Add(x);
        search.Clear();note.Clear();filter.SelectedIndex=0;status.SelectedIndex=0;busy=false;Apply();
    }
    string StatusKey(){return tab=="视频质量"?"质量状态":tab=="商品资产"?"状态":"进度";}
    void Apply(){
        if(busy)return;
        busy=true;grid.Rows.Clear();grid.SuspendLayout();
        foreach(var r in rows){
            if(filter.SelectedIndex>0 && filter.Text!=Convert.ToString(r["SKU"]))continue;
            if(status.SelectedIndex>0 && status.Text!=Convert.ToString(r[StatusKey()]))continue;
            if(search.Text!="" && !r.Values.Any(v=>Convert.ToString(v).IndexOf(search.Text,StringComparison.OrdinalIgnoreCase)>=0))continue;
            var i=grid.Rows.Add(grid.Columns.Cast<DataGridViewColumn>().Select(k=>r[k.Name]).ToArray());
            grid.Rows[i].Tag=r;
            if(tab=="视频质量")grid.Rows[i].Cells["质量状态"].Style.ForeColor=Color.FromArgb(155,88,11);
        }
        grid.ResumeLayout();count.Text=grid.Rows.Count+"  /  "+rows.Length+"   条";busy=false;ShowRow();
    }
    string[] Files(Row r){
        var data=(System.Collections.IEnumerable)r["_files"];
        return data.Cast<object>().Select(x=>x.ToString()).ToArray();
    }
    void Picture(PictureBox box,string path){
        if(box.Image!=null){box.Image.Dispose();box.Image=null;}
        if(File.Exists(path))using(var img=Image.FromFile(path))box.Image=new Bitmap(img);
    }
    void ShowRow(){
        if(busy)return;
        if(grid.CurrentRow==null){meta.Text="";files=new string[0];Picture(frame,"");return;}
        Row r=(Row)grid.CurrentRow.Tag;if(r==null)return;
        files=Files(r);meta.Text=Convert.ToString(r["_info"]);
        sku.SelectedIndex=sku.Items.IndexOf(r["SKU"]);
        if(sku.SelectedIndex<0)sku.SelectedIndex=0;
        slider.Maximum=Math.Max(files.Length-1,0);slider.Value=files.Length/2;Frame();
    }
    void Frame(){
        Picture(frame,files.Length==0?"":files[slider.Value]);
        legend.Text=files.Length==0?"暂无图片":"证据  "+(slider.Value+1)+" / "+files.Length;
    }
    public QualityCenter(string output){
        shot=output;Text="豆奶 V5.0 Alpha 3   ·   离线工作台";BackColor=paper;ForeColor=ink;Font=new Font("Microsoft YaHei UI",9);
        AutoScaleMode=AutoScaleMode.None;ClientSize=new Size(1410,814);AutoScroll=true;
        Title("豆奶    /    资产与质量",24,17,320,17);
        Put(nav,355,18,400,37);
        Title("ALPHA 3     ·     本地离线     /     生产与发布关闭",969,23,425,10).ForeColor=blue;
        Put(bar,24,72,1370,38);
        Put(filter,24,129,186,32);Put(status,221,129,154,32);
        Title("筛选异常或关键词",398,132,130,9);Put(search,528,129,228,30);Put(count,790,131,180,30);
        filter.DropDownStyle=status.DropDownStyle=sku.DropDownStyle=ComboBoxStyle.DropDownList;
        filter.SelectedIndexChanged+=(s,e)=>Apply();status.SelectedIndexChanged+=(s,e)=>Apply();search.TextChanged+=(s,e)=>Apply();
        Put(grid,24,174,943,550);grid.ReadOnly=true;grid.AllowUserToAddRows=false;grid.RowHeadersVisible=false;grid.BorderStyle=BorderStyle.None;
        grid.SelectionMode=DataGridViewSelectionMode.FullRowSelect;grid.BackgroundColor=Color.White;grid.EnableHeadersVisualStyles=false;
        grid.ColumnHeadersDefaultCellStyle.BackColor=Color.FromArgb(226,233,245);grid.ColumnHeadersDefaultCellStyle.ForeColor=ink;
        grid.ColumnHeadersDefaultCellStyle.WrapMode=DataGridViewTriState.False;grid.ColumnHeadersHeight=42;grid.RowTemplate.Height=42;grid.CellBorderStyle=DataGridViewCellBorderStyle.SingleHorizontal;
        grid.GridColor=paper;grid.DefaultCellStyle.SelectionBackColor=Color.FromArgb(219,235,255);grid.DefaultCellStyle.SelectionForeColor=blue;
        grid.SelectionChanged+=(s,e)=>ShowRow();
        Title("证据预览",993,129,140,11);Title("母版对照 · 仅预览",1199,129,188,10);
        Put(frame,991,174,190,331);Put(master,1195,174,190,331);
        frame.SizeMode=master.SizeMode=PictureBoxSizeMode.Zoom;frame.BackColor=master.BackColor=Color.White;
        Put(slider,989,518,194,40);slider.TickStyle=TickStyle.None;slider.ValueChanged+=(s,e)=>Frame();
        Put(legend,996,555,176,25);
        Put(sku,1195,518,190,32);sku.Items.Add("未绑定 · 选择对照");
        foreach(var d in Directory.GetDirectories(Path.Combine(root,"PlantKit-V1"))){
            if(File.Exists(Path.Combine(d,"01_full.jpg")))sku.Items.Add(Path.GetFileName(d));
        }
        sku.SelectedIndexChanged+=(s,e)=>Picture(master,sku.SelectedIndex>0?Path.Combine(root,"PlantKit-V1",sku.Text,"01_full.jpg"):"");
        Put(meta,993,588,390,194);meta.AutoEllipsis=true;
        Title("复核或改进依据",24,751,138,10);Put(note,167,748,800,39);note.Multiline=true;
        Shown+=(s,e)=>{
            LoadPage();
            if(shot!=null){
                foreach(string page in new[]{"视频质量","商品资产","分镜管理"}){
                    tab=page;LoadPage();if(page=="视频质量")sku.SelectedItem="PB180-WHITE";Application.DoEvents();
                    using(var bmp=new Bitmap(Width,Height)){
                        DrawToBitmap(bmp,new Rectangle(Point.Empty,ClientSize));bmp.Save(Path.Combine(shot,page+".png"));
                    }
                }
                Close();
            }
        };
    }
    [STAThread] public static void Main(string[] args){
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new QualityCenter(args.Length==1?args[0]:null));
    }
}
