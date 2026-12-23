using System;
using System.IO;
using System.Text;
using System.Diagnostics;
using System.Drawing;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class FreeCreationWindow : Form {
    readonly string root,python;
    readonly JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=16000000};
    readonly TextBox sku=new TextBox(),requirements=new TextBox(),batch=new TextBox(),output=new TextBox();
    readonly NumericUpDown count=new NumericUpDown {Minimum=1,Maximum=200,Value=10};
    readonly FlowLayoutPanel images=new FlowLayoutPanel {Dock=DockStyle.Top,Height=115,AutoScroll=true};
    Dictionary<string,object> context;
    string contextSku="";
    static string Quote(string value){return "\""+value.Replace("\"","\\\"")+"\"";}
    public FreeCreationWindow(string root,string python) {
        this.root=root;this.python=python;
        Text="V4.1 · 创作简报与成稿导入";Size=new Size(1000,760);MinimumSize=new Size(870,650);StartPosition=FormStartPosition.CenterParent;
        BackColor=Color.FromArgb(246,248,252);Font=new Font("Microsoft YaHei UI",10);
        var input=new TableLayoutPanel {Dock=DockStyle.Top,Height=125,ColumnCount=4,RowCount=3,Padding=new Padding(12)};
        input.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,130));input.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));
        input.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute,130));input.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,50));
        for(int i=0;i<3;i++)input.RowStyles.Add(new RowStyle(SizeType.Absolute,34));
        Field(input,"商品 SKU",sku,0,0);Field(input,"数量",count,2,0);
        Field(input,"批次 ID",batch,0,1);Field(input,"拍摄规格",new Label{Text="德国 · 15秒 · 9:16 · de-DE"},2,1);
        Field(input,"本次要求",requirements,0,2);
        var bar=new FlowLayoutPanel {Dock=DockStyle.Top,Height=52,Padding=new Padding(10)};bar.WrapContents=false;bar.AutoScroll=true;
        Add(bar,"读取商品与原图",LoadContext);
        Add(bar,"导出 Codex 创作任务",Export);
        Add(bar,"导入预检",async delegate{await Import(true);});
        Add(bar,"导入待生产",async delegate{await Import(false);});
        Add(bar,"外部成稿",ImportExternal);
        Add(bar,"查询批次",async delegate{ShowJson(await Call("free-status","--batch-id",BatchId()));});
        Add(bar,"启动指定批次",async delegate {
            var id=BatchId();
            if(MessageBox.Show("只为批次 "+id+" 的当前合格稿件开放新派发。其他批次已提交任务仍可监控。确认启动？","确认生产启动",MessageBoxButtons.YesNo,MessageBoxIcon.Warning)!=DialogResult.Yes)return;
            ShowJson(await Call("start","--batch-id",id));
        });
        output.Dock=DockStyle.Fill;output.Multiline=true;output.ReadOnly=true;output.ScrollBars=ScrollBars.Both;
        output.Text="读取商品并导出简报，或导入已经完成的提示词。外部成稿使用原文件和 Codex 提取的协议 JSON。";
        Controls.Add(output);Controls.Add(images);Controls.Add(bar);Controls.Add(input);
    }
    static void Field(TableLayoutPanel panel,string label,Control field,int col,int row) {
        panel.Controls.Add(new Label{Text=label,Dock=DockStyle.Fill,TextAlign=ContentAlignment.MiddleLeft},col,row);
        field.Dock=DockStyle.Fill;panel.Controls.Add(field,col+1,row);
    }
    void Add(FlowLayoutPanel bar,string label,Func<Task> run) {
        var button=new Button {Text=label,AutoSize=true,Height=31};
        IosTheme.Button(button,false,false);bar.Controls.Add(button);
        button.Click+=async delegate {
            button.Enabled=false;
            try{await run();}catch(Exception e){MessageBox.Show(e.Message,"操作未完成");}
            finally{if(!button.IsDisposed)button.Enabled=true;}
        };
    }
    string BatchId() {
        if(String.IsNullOrWhiteSpace(batch.Text))throw new Exception("请填写明确的批次 ID。");
        return batch.Text.Trim();
    }
    void ShowJson(object value){output.Text=json.Serialize(value);}
    internal async Task<Dictionary<string,object>> Call(params string[] args) {
        return await Task.Run(delegate {
            var start=new ProcessStartInfo(python,"-X utf8 "+Quote(Path.Combine(root,"control.py"))+" "+string.Join(" ",Array.ConvertAll(args,Quote))) {
                WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,
                StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
            };
            using(var process=Process.Start(start)){
                var stdout=process.StandardOutput.ReadToEndAsync();var stderr=process.StandardError.ReadToEndAsync();
                process.WaitForExit();
                if(String.IsNullOrWhiteSpace(stdout.Result))throw new Exception(stderr.Result);
                var result=json.Deserialize<Dictionary<string,object>>(stdout.Result);
                if(process.ExitCode!=0)throw new Exception(Convert.ToString(result["message"]));
                return result;
            }
        });
    }
    static Dictionary<string,object> Object(object value){return (Dictionary<string,object>)value;}
    async Task LoadContext() {
        string key=sku.Text.Trim();
        context=await Call("product-context","--sku",key);
        contextSku=key;
        while(images.Controls.Count>0){var pic=(PictureBox)images.Controls[0];images.Controls.RemoveAt(0);if(pic.Image!=null)pic.Image.Dispose();pic.Dispose();}
        var product=Object(context["product"]);
        foreach(Dictionary<string,object> photo in (System.Collections.IEnumerable)product["reference_images"]) {
            var pic=new PictureBox{Width=112,Height=100,SizeMode=PictureBoxSizeMode.Zoom};
            try{using(var image=Image.FromFile(Convert.ToString(photo["path"])))pic.Image=new Bitmap(image);}catch(IOException){}
            images.Controls.Add(pic);
        }
        ShowJson(context);
    }
    async Task Export() {
        if(context==null || contextSku!=sku.Text.Trim())await LoadContext();
        var skill=(await Call("skill-status"))["skill"];
        var task=new Dictionary<string,object>{{"schema_version","4.1"},{"batch_id",BatchId()},
            {"product_context",context},{"creative_skill",skill},
            {"expected_count",(int)count.Value},
            {"additional_requirements",requirements.Text},{"target_market","DE"},{"language","de-DE"},{"duration_seconds",15},{"aspect_ratio","9:16"}};
        using(var file=new SaveFileDialog{Filter="Codex 创作简报 (*.json)|*.json",FileName=BatchId()+".json"}) {
            if(file.ShowDialog(this)==DialogResult.OK)File.WriteAllText(file.FileName,json.Serialize(task),new UTF8Encoding(false));
        }
    }
    async Task Import(bool dryRun) {
        using(var file=new OpenFileDialog {Filter="自由成稿 (*.json)|*.json"}) {
            if(file.ShowDialog(this)!=DialogResult.OK)return;
            var args=new List<string>{"free-import","--file",file.FileName};
            if(dryRun)args.Add("--dry-run");
            var result=await Call(args.ToArray());
            batch.Text=Convert.ToString(result["batch_id"]);ShowJson(result);
        }
    }
    async Task ImportExternal() {
        using(var source=new OpenFileDialog {Title="选择外部原稿",Filter="成稿文件|*.txt;*.md;*.markdown;*.json"})
        using(var manifest=new OpenFileDialog {Title="选择已提取正文位置的生产 JSON",Filter="生产协议 (*.json)|*.json"}) {
            if(source.ShowDialog(this)!=DialogResult.OK || manifest.ShowDialog(this)!=DialogResult.OK)return;
            var result=await Call("external-import","--file",manifest.FileName,"--source-file",source.FileName,"--dry-run");
            batch.Text=Convert.ToString(result["batch_id"]);
            var text=new StringBuilder();
            foreach(Dictionary<string,object> item in (System.Collections.IEnumerable)result["items"]){
                text.AppendLine(Convert.ToString(item["draft_id"])+" · SKU "+Convert.ToString(item["sku"]));
                text.AppendLine("参考图 SHA-256 "+json.Serialize(item["reference_sha256"]));
                text.AppendLine("提示词 SHA-256 "+Convert.ToString(item["prompt_sha256"]));
                text.AppendLine(Convert.ToString(item["final_prompt"]));text.AppendLine();
            }
            using(var preview=new Form {Text="外部原稿提取预览",Width=900,Height=620,StartPosition=FormStartPosition.CenterParent}){
                preview.Controls.Add(new TextBox {Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Both,Text=text.ToString(),Dock=DockStyle.Fill});
                var ok=new Button {Text="原文导入待生产",DialogResult=DialogResult.OK,Dock=DockStyle.Bottom,Height=42};
                preview.Controls.Add(ok);
                if(preview.ShowDialog(this)!=DialogResult.OK)return;
            }
            ShowJson(await Call("external-import","--file",manifest.FileName,"--source-file",source.FileName));
        }
    }

}
