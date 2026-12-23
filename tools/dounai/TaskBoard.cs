using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class TaskBoard : Form {
    string root = AppDomain.CurrentDomain.BaseDirectory;
    string data, python, pythonw, batch, previous = "";
    Label connection = new Label(), footer = new Label();
    DataGridView grid = new DataGridView(); TextBox details = new TextBox();
    System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    bool preview;
    bool archivedHistory;
    Button historyButton=new Button {Text="已归档历史"};
    ComboBox importMode=new ComboBox {DropDownStyle=ComboBoxStyle.DropDownList};
    JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 8000000 };
    Dictionary<string,string> labels = new Dictionary<string,string> {
        {"generation_failed","视频生成失败"},{"script_blocked","脚本或内容待处理"},{"account_blocked","账号权限异常"},{"prompt_review_required","旧稿待审核"},{"pending_production","待生产"},{"cancelled","已取消"},{"waiting_account","等待空闲资源"},{"waiting_quota","等待额度恢复"},{"quota_review","额度及授权待核对"},{"ready","待提交"},{"submitting","提交中"},{"submission_unknown","提交待核对"},
        {"submitted","生成中"},{"downloading","待下载"},{"completed","已归档"},{"failed","生成失败"},{"test_pending","对照测试待授权"},{"paused","已暂停待复核"},{"material_review","素材待人工复核"},{"material_blocked","素材异常已拦截"},{"archive_invalid","成片待核验"}
    };
    static string Q(string value) { return "\"" + value.Replace("\"", "\\\"") + "\""; }
    static string S(Dictionary<string,object> o, string k) { return o.ContainsKey(k) && o[k]!=null ? Convert.ToString(o[k]) : ""; }
    TaskBoard(bool offlinePreview=false) {
        preview=offlinePreview;
        data = Path.Combine(root,"data"); Directory.CreateDirectory(data);
        python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe");
        var customPython=Environment.GetEnvironmentVariable("DOUNAI_PYTHON");
        if(!String.IsNullOrWhiteSpace(customPython))python=customPython;
        pythonw = Path.Combine(Path.GetDirectoryName(python),"pythonw.exe"); batch=Path.Combine(root,"batch.py");
        Text="豆奶批量视频 · 本机任务台 V4.3.1"; Size=new Size(1140,740); MinimumSize=new Size(1000,600);
        StartPosition=FormStartPosition.CenterScreen; Font=new Font("Microsoft YaHei UI",10);
        BackColor=Color.FromArgb(246,248,252);
        Label heading=new Label { Text="商品 → 叙事分镜 → 人工审稿 → 豆奶生成 → 归档", Font=new Font(Font.FontFamily,19,FontStyle.Bold) };
        heading.SetBounds(24,22,1080,42); Controls.Add(heading);
        Label hint=new Label { Text="成稿导入后待生产，按指定批次授权启动。" };
        hint.SetBounds(26,72,1060,28); Controls.Add(hint);
        connection.SetBounds(26,105,1060,28); connection.Text="正在检查豆奶连接…"; Controls.Add(connection);
        connection.Width=700;
        var review=new Button {Text="稿件与成片",BackColor=Color.White};review.Click+=async delegate {await ShowTask();};Controls.Add(review);
        var diversity=new Button {Text="创意与多样性",BackColor=Color.White};diversity.SetBounds(935,100,160,36);diversity.Click+=delegate {using(var d=new DiversityWindow(root,python,preview))d.ShowDialog(this);};Controls.Add(diversity);
        ButtonAt("新建自由创作",20,delegate {using(var window=new FreeCreationWindow(root,python))window.ShowDialog(this);});
        ButtonAt("检查连接",24,async delegate { await Check(); });
        ButtonAt("导入任务清单",180,async delegate {
            using(var dialog=new OpenFileDialog { Filter="任务清单 (*.json)|*.json" }) {
                if(dialog.ShowDialog()!=DialogResult.OK) return;
                try { var r=Parse(await Command("add",dialog.FileName,importMode.SelectedIndex==1?"--original":"--require-v3")); MessageBox.Show("模式："+S(r,"mode")+"\r\n新增 "+S(r,"added")+" 条任务；重复任务已去重。","导入完成"); }
                catch(Exception e) { MessageBox.Show(e.Message,"未导入"); }
            }
        });
        ButtonAt("开始／继续",336,async delegate { await StartSelected(); });
        ButtonAt("暂停调度",492,delegate { File.WriteAllText(Path.Combine(data,"stop.request"),"pause"); });
        ButtonAt("打开归档",648,delegate {
            var row=Selected(); string folder=row==null ? ArchiveRoot() : S(row,"folder");
            Directory.CreateDirectory(folder); Process.Start(new ProcessStartInfo("explorer.exe",Q(folder)) { UseShellExecute=true });
        });
        ButtonAt("关联远端任务",804,async delegate { await Bind(); });
        ButtonAt("重试所选",960,async delegate {
            var row=Selected(); if(row==null) { MessageBox.Show("请先选择明确失败的任务。","重试任务"); return; }
            if(IsQuotaFailure(row)){ShowFailureReview(row);return;}
            if(MessageBox.Show("确认已排查失败原因，并按原账号重新排队这条明确失败任务？不会自动换账号。","人工复核重试",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
            try { await Command("retry",S(row,"id")); footer.Text="已重新排队。确认豆奶账号恢复可用后，点击开始／继续。"; }
            catch(Exception e) { MessageBox.Show(e.Message,"暂时不能重试"); }
        });
        grid.SetBounds(24,208,1070,330); grid.Anchor=AnchorStyles.Top|AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right;
        grid.ReadOnly=true; grid.AllowUserToAddRows=false; grid.AllowUserToDeleteRows=false;
        grid.RowHeadersVisible=false; grid.SelectionMode=DataGridViewSelectionMode.FullRowSelect; grid.MultiSelect=true;
        grid.BackgroundColor=Color.White; grid.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill; grid.RowTemplate.Height=35;
        foreach(var c in new [] { new [] {"title","商品","24"},new [] {"state","状态","12"},new [] {"remote","豆奶任务ID","24"},new [] {"error","说明","40"} }) {
            int i=grid.Columns.Add(c[0],c[1]); grid.Columns[i].FillWeight=int.Parse(c[2]);
        }
        Controls.Add(grid);
        details.Multiline=true; details.ReadOnly=true; details.SetBounds(24,550,1070,75); details.Anchor=AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right; Controls.Add(details);
        grid.CellDoubleClick+=async delegate(object sender,DataGridViewCellEventArgs e){if(e.RowIndex>=0)await ShowTask();};
        grid.SelectionChanged+=delegate { var r=Selected(); if(r!=null) details.Text=S(r,"title")+"\r\n失败分类："+S(r,"failure_class")+" · "+S(r,"error")+"\r\n归档："+S(r,"folder"); };
        footer.SetBounds(390,642,350,36); footer.Anchor=AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right;
        footer.Text="等待商品任务。字幕为目标草案，成片需检查外观与实际德语声音。"; Controls.Add(footer);
        var organize=new Button { Text="按商品日期整理",BackColor=Color.White };
        organize.SetBounds(935,640,160,36);organize.Anchor=AnchorStyles.Bottom|AnchorStyles.Right;
        organize.Click+=async delegate { try { var r=Parse(await Command("organize")); MessageBox.Show("已整理 "+S(r,"moved")+" 条任务，文件已校验。","归档整理完成"); previous="";RefreshQueue(); } catch(Exception e) { MessageBox.Show(e.Message,"归档整理未完成"); } };Controls.Add(organize);
        var automatic=new Button {Text="自动批次"};
        Controls.Add(automatic);
        var materialButton=new Button {Text="素材质量与预览",BackColor=Color.White};
        materialButton.SetBounds(24,640,170,36);materialButton.Anchor=AnchorStyles.Bottom|AnchorStyles.Left;
        materialButton.Click+=async delegate {await ShowMaterials();};Controls.Add(materialButton);
        var safetyButton=new Button {Text="人工确认恢复熔断",BackColor=Color.White};
        safetyButton.SetBounds(205,640,175,36);safetyButton.Anchor=AnchorStyles.Bottom|AnchorStyles.Left;
        safetyButton.Click+=delegate {
            using(var pool=new AccountPoolWindow(root,python,preview))pool.ShowDialog(this);
            previous="";RefreshQueue();
        };Controls.Add(safetyButton);
        if(preview) {automatic.Enabled=false;organize.Enabled=false;Text+="【离线预览】";}
        if(preview){materialButton.Enabled=false;safetyButton.Enabled=false;}
        timer.Interval=1500; timer.Tick+=delegate { RefreshQueue(); };
        Shown+=async delegate { if(!preview)await Check();else connection.Text="离线预览：禁用视频提交；视觉计划使用隔离数据库。"; timer.Start(); };
        FormClosing+=delegate { if(!preview)File.WriteAllText(Path.Combine(data,"stop.request"),"pause"); timer.Stop(); };
        historyButton.Click+=delegate { archivedHistory=!archivedHistory;previous="";RefreshQueue(); };
        var operations=new Button {Text="自动化运营"};Controls.Add(operations);
        operations.Click+=delegate {using(var d=new OperationsWindow(root,preview))d.ShowDialog(this);};
        var accountPool=new Button {Text="账号资源池"};Controls.Add(accountPool);
        accountPool.Click+=delegate {using(var d=new AccountPoolWindow(root,python,preview))d.ShowDialog(this);};
        diversity.Text="历史创意维护";
        IosTheme.Task(this,grid,details,connection,footer,historyButton);
        automatic.Visible=false;
        Controls.OfType<Button>().Single(b=>b.Text=="导入任务清单").Visible=false;
        importMode.Items.AddRange(new object[]{"新任务：SSEU V3（默认）","original：V2 显式兼容"});importMode.SelectedIndex=0;importMode.Parent=grid.Parent;
        importMode.Visible=false;
        var historyMenu=new ContextMenuStrip();historyMenu.Items.Add("查看账号绑定与尝试记录",null,async delegate{
            var row=Selected();if(row==null)return;
            try{using(var p=Process.Start(new ProcessStartInfo(python,Q(Path.Combine(root,"control.py"))+" job-history --ids "+Q(S(row,"id"))){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8})){details.Text=await p.StandardOutput.ReadToEndAsync();}}
            catch(Exception e){MessageBox.Show(e.Message,"无法读取尝试历史");}
        });
        historyMenu.Items.Add("终态失败证据复核",null,delegate{
            var row=Selected();if(row!=null)ShowFailureReview(row);
        });
        historyMenu.Items.Add("复制所选为新任务（支持批量）",null,async delegate{
            if(preview)return;
            var ids=grid.SelectedRows.Cast<DataGridViewRow>().Select(r=>S((Dictionary<string,object>)r.Tag,"id")).ToArray();
            await CopyNewTasks(ids);
        });
        historyMenu.Items.Add("隔离本地异常任务（保留远端及额度）",null,async delegate{
            var row=Selected();if(row!=null)await IsolateTask(S(row,"id"));
        });
        historyMenu.Items.Add("核对原远端任务",null,async delegate{
            var row=Selected();if(row!=null)await ReconcileTask(S(row,"id"));
        });
        grid.ContextMenuStrip=historyMenu;
    }
    async Task CopyNewTasks(string[] ids) {
        if(preview || ids.Length==0)return;
        if(MessageBox.Show("将所选稿件复制为独立新任务，不自动提交；原任务的历史与额度记录保留。远端未核实或受限的复制稿暂不可生产。确认？","复制新任务",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
        try {
            using(var client=new FreeCreationWindow(root,python)){
                var result=await client.Call(new[]{"copy-new","--ids"}.Concat(ids).ToArray());
                var items=((IEnumerable)result["items"]).Cast<Dictionary<string,object>>();
                MessageBox.Show("本次新增 "+S(result,"created")+" 条。\r\n"+string.Join("\r\n",items.Select(x=>S(x,"source_id")+" → "+S(x,"task_id")+"\r\n"+S(x,"batch_id")+" "+S(x,"blocked_reason"))),"复制结果");
            }
            previous="";RefreshQueue();
        } catch(Exception e){MessageBox.Show(e.Message,"复制未完成");}
    }
    async Task IsolateTask(string id) {
        if(preview)return;
        if(MessageBox.Show("请先暂停调度并等待执行器退出。隔离不会撤销远端生成或清除额度占用。确认隔离？","隔离异常任务",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
        try{using(var client=new FreeCreationWindow(root,python))await client.Call("isolate-task","--task-id",id,"--reason","工作台人工隔离");previous="";RefreshQueue();}
        catch(Exception e){MessageBox.Show(e.Message,"隔离未完成（调度可能仍在运行）");}
    }
    async Task ReconcileTask(string id) {
        if(preview)return;
        try{using(var client=new FreeCreationWindow(root,python)){var result=await client.Call("reconcile","--ids",id);MessageBox.Show(new JavaScriptSerializer().Serialize(result),"远端核对结果");}previous="";RefreshQueue();}
        catch(Exception e){MessageBox.Show(e.Message,"核对未完成");}
    }
    async Task StartSelected() {
        if(preview)return;
        var ids=grid.SelectedRows.Cast<DataGridViewRow>().Select(r=>S((Dictionary<string,object>)r.Tag,"id")).ToArray();
        if(ids.Length==0){using(var batchWindow=new FreeCreationWindow(root,python))batchWindow.ShowDialog(this);return;}
        try{
            using(var client=new FreeCreationWindow(root,python)){
                if(ids.All(x=>x.StartsWith("copy-"))){
                    if(MessageBox.Show("启动所选复制任务；未核实的任务将单独跳过。确认？","生产授权",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
                    var receipt=await client.Call(new[]{"start-copies","--ids"}.Concat(ids).ToArray());
                    MessageBox.Show(json.Serialize(receipt),"复制任务派发结果");previous="";RefreshQueue();return;
                }
                var result=await client.Call("free-status","--task-id",ids[0]);
                var first=((IEnumerable)result["items"]).Cast<Dictionary<string,object>>().FirstOrDefault();
                if(first==null)throw new Exception("请选择自由成稿任务，或从新建自由创作输入批次 ID。");
                var id=S(first,"batch_id");
                if(MessageBox.Show("授权批次 "+id+" 中当前选中的 "+ids.Length+" 条任务？","生产授权",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
                await client.Call(new[]{"start","--batch-id",id,"--ids"}.Concat(ids).ToArray());
                previous="";RefreshQueue();
            }
        }catch(Exception e){MessageBox.Show(e.Message,"无法启动");}
    }

    static bool IsQuotaFailure(Dictionary<string,object> row) {
        return row!=null && (S(row,"failure_class").Contains("quota") ||
            (S(row,"state")=="generation_failed" && S(row,"remote")!="") ||
            (S(row,"state")=="quota_review" && S(row,"remote")!=""));
    }
    static string EvidenceValue(string value) {
        switch(value) {
            case "": case "unknown": return "无法核实";
            case "yes": return "是"; case "no": return "否";
            case "accepted": return "已受理"; case "not_accepted": return "已证实未受理";
            case "account": return "单账号"; case "account_model": return "账号内模型";
            case "model": return "模型共享"; case "shared": case "global": case "service": return "共享额度";
            case "same_account": return "仅原账号"; case "independent_accounts": return "已明确许可的独立账号";
            case "none": return "禁止重试"; default:return value;
        }
    }
    void ShowFailureReview(Dictionary<string,object> row) {
        if(preview)return;
        using(var client=new FreeCreationWindow(root,python))
        using(var dialog=new Form {Text="终态失败证据复核 · "+S(row,"title"),Size=new Size(850,535),
                MinimumSize=new Size(680,450),StartPosition=FormStartPosition.CenterParent}) {
            var text=new TextBox {Dock=DockStyle.Fill,Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Both};
            var buttons=new FlowLayoutPanel {Dock=DockStyle.Bottom,Height=70,WrapContents=true};
            var refresh=new Button {Text="查询原远端记录",AutoSize=true};
            var supplement=new Button {Text="登记补充依据",AutoSize=true};
            var export=new Button {Text="导出核对模板",AutoSize=true};
            var restore=new Button {Text="恢复单条生产资格",AutoSize=true,Enabled=false};
            buttons.Controls.AddRange(new Control[]{refresh,supplement,export,restore});
            dialog.Controls.Add(text);dialog.Controls.Add(buttons);
            Dictionary<string,object> item=null;
            var task=S(row,"id");
            Action<Dictionary<string,object>> render=response=>{
                item=(Dictionary<string,object>)response["item"];
                var result=(Dictionary<string,object>)item["result"];
                double seconds;
                string date=double.TryParse(S(item,"reviewed_at"),out seconds)?
                    new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc).AddSeconds(seconds).ToLocalTime().ToString("yyyy-MM-dd HH:mm:ss"):"尚未查询";
                var note=(Dictionary<string,object>)item["supplement"];
                text.Text="原尝试  "+S(item,"attempt_id")+"  原远端 ID  "+S(item,"remote_id")+
                    "\r\n原账号 ID  "+S(item,"account_id")+
                    "\r\n原始错误  "+S(item,"error_code")+"  "+S(item,"original_error")+
                    "\r\n\r\n上游发送  "+EvidenceValue(S(result,"sent"))+
                    "\r\n上游受理  "+EvidenceValue(S(result,"upstream"))+
                    "\r\n上游任务 ID  "+EvidenceValue(S(result,"upstream_task_id"))+
                    "\r\n实际扣费  "+EvidenceValue(S(result,"charged"))+
                    "\r\n恢复路径  "+EvidenceValue(S(result,"recovery_path"))+
                    "\r\n额度范围  "+EvidenceValue(S(result,"quota_scope"))+
                    "\r\n允许的重试范围  "+EvidenceValue(S(result,"retry_scope"))+
                    "\r\n最近核对  "+date+
                    "\r\n人工补充依据  "+S(note,"source")+"  "+S(note,"reference")+"  "+S(note,"note")+
                    "\r\n\r\n当前状态  "+(S(item,"can_restore")=="True"?"证据通过，可恢复为待生产。":S(item,"blocked_reason"));
                restore.Enabled=S(item,"can_restore")=="True";
                export.Enabled=true;
            };
            Func<string[],Task> load=async args=>{
                buttons.Enabled=false;
                try {render(await client.Call(args));}
                catch(Exception e){MessageBox.Show(e.Message,"复核未完成");}
                finally {buttons.Enabled=true;}
            };
            refresh.Click+=async delegate{await load(new[]{"failure-review","--task-id",task,"--refresh"});};
            supplement.Click+=async delegate{
                using(var file=new OpenFileDialog {Filter="补充证据 (*.json)|*.json"}) {
                    if(file.ShowDialog()==DialogResult.OK)
                        await load(new[]{"failure-review","--task-id",task,"--evidence",file.FileName});
                }
            };
            export.Enabled=false;
            export.Click+=delegate{
                if(item==null)return;
                using(var file=new SaveFileDialog {Filter="补充证据 (*.json)|*.json",FileName="failure-review-"+S(item,"attempt_id")+".json",OverwritePrompt=true}) {
                    if(file.ShowDialog()!=DialogResult.OK)return;
                    var data=new Dictionary<string,object>{{"task_id",task},{"attempt_id",item["attempt_id"]},
                        {"account_id",S(item,"account_id")},{"remote_id",S(item,"remote_id")},
                        {"source",""},{"reference",""},{"note",""}};
                    File.WriteAllText(file.FileName,json.Serialize(data),new UTF8Encoding(false));
                }
            };
            restore.Click+=async delegate{
                if(item==null || S(item,"can_restore")!="True")return;
                if(MessageBox.Show("恢复为待生产并撤销旧授权？实际提交须另行授权指定批次。",
                    "恢复单条生产资格",MessageBoxButtons.YesNo,MessageBoxIcon.Warning)==DialogResult.Yes) {
                    await load(new[]{"failure-restore","--task-id",task,"--review-id",S(item,"review_id")});
                    previous="";RefreshQueue();
                }
            };
            dialog.Shown+=async delegate{await load(new[]{"failure-review","--task-id",task});};
            dialog.ShowDialog(this);
        }
    }

    async Task ShowTask() {
        if(preview)return;
        var row=Selected();
        try{
          using(var client=new FreeCreationWindow(root,python))
          using(var dialog=new Form {Text="稿件与成片",Size=new Size(950,740),StartPosition=FormStartPosition.CenterParent}){
            var buttons=new FlowLayoutPanel {Dock=DockStyle.Bottom,Height=52,AutoScroll=true,WrapContents=false};
            Action<string,Action> add=(name,action)=>{
                var button=new Button{Text=name,AutoSize=true,Height=35};
                button.Click+=delegate{action();};buttons.Controls.Add(button);
            };
            if(row==null){using(var legacy=new PromptReviewWindow(root,python))legacy.ShowDialog(this);return;}
            var task=S(row,"id");
            var result=await client.Call("task-detail","--task-id",task);
            var item=(Dictionary<string,object>)result["item"];
            var material=(Dictionary<string,object>)item["material"];
            var record=(Dictionary<string,object>)material["record"];
            var text=new TextBox {Dock=DockStyle.Fill,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Both,Text=
                S(record,"final_prompt")+"\r\n\r\n德语口播\r\n"+S(record,"voiceover_de")+"\r\n\r\n发布文案\r\n"+S(record,"caption_de")+"\r\n"+S(record,"caption_zh")};
            var info=new Label {Dock=DockStyle.Top,Height=40,Text="版本 "+S(item,"version")+" · 来源 "+S(item,"source")+" · 成片审核 "+S(item,"video_review_state")+" · "+S(item,"copy_blocked_reason")};
            var pictures=new FlowLayoutPanel{Dock=DockStyle.Top,Height=122,AutoScroll=true};
            var owned=new List<Image>();
            var storyboardPaths=item.ContainsKey("storyboard_paths")?
                ((IEnumerable)item["storyboard_paths"]).Cast<string>().ToArray():new string[0];
            foreach(string image in ((IEnumerable)item["image_paths"]).Cast<string>().Concat(storyboardPaths)){
                var picture=new PictureBox {Width=115,Height=105,SizeMode=PictureBoxSizeMode.Zoom};
                try{using(var original=Image.FromFile(image))picture.Image=new Bitmap(original);owned.Add(picture.Image);}catch(ArgumentException){}catch(IOException){}
                pictures.Controls.Add(picture);
            }
            if(IsQuotaFailure(row))add("终态失败证据复核",()=>ShowFailureReview(row));
            add("复制为新任务",async ()=>await CopyNewTasks(new[]{task}));
            add("核对远端状态",async ()=>await ReconcileTask(task));
            add("隔离本地异常",async ()=>await IsolateTask(task));
            add("复制最终提示词",()=>{var prompt=S(record,"final_prompt");if(prompt!="")Clipboard.SetText(prompt);});
            if(S(item,"version")!="" && S(item,"remote")=="" && new[]{"pending_production","prompt_review_required","ready","waiting_account","waiting_quota","quota_review","material_review","material_blocked","paused"}.Contains(S(item,"production_state"))){
                add("修订稿件…",async ()=>{
                  try {
                    using(var edit=new Form {Text="修订稿件",Size=new Size(830,620),StartPosition=FormStartPosition.CenterParent}){
                      string originalPrompt=S(record,"final_prompt"),originalVoice=S(record,"voiceover_de");
                      var prompt=new TextBox{Dock=DockStyle.Fill,Multiline=true,ScrollBars=ScrollBars.Both,Text=originalPrompt};
                      var voice=new TextBox{Dock=DockStyle.Bottom,Multiline=true,Height=65,Text=originalVoice};
                      var save=new Button{Dock=DockStyle.Bottom,Text="保存新版本",DialogResult=DialogResult.OK};
                      var boards=storyboardPaths;
                      var assets=new FlowLayoutPanel{Dock=DockStyle.Top,Height=65,AutoScroll=true};
                      var choose=new Button{Text="选择分镜图…",AutoSize=true};
                      var clear=new Button{Text="清除分镜图",AutoSize=true};
                      var names=new Label{AutoSize=true,MaximumSize=new Size(545,0)};
                      Action refresh=()=>{names.Text=boards.Length==0?"未附分镜图":string.Join(" → ",boards.Select(p=>Path.GetFileName(p)));};
                      refresh();
                      choose.Click+=delegate{
                          using(var picker=new OpenFileDialog{Title="选择分镜图（按列表顺序上传）",Multiselect=true,
                              Filter="图片|*.png;*.jpg;*.jpeg;*.webp"}){
                              if(picker.ShowDialog(edit)!=DialogResult.OK)return;
                              if(picker.FileNames.Length+((IEnumerable)item["image_paths"]).Cast<string>().Count()>5){
                                  MessageBox.Show(edit,"商品原图和分镜图合计最多5张。","分镜图数量");return;
                              }
                              boards=picker.FileNames;refresh();
                          }
                      };
                      clear.Click+=delegate{boards=new string[0];refresh();};
                      assets.Controls.Add(choose);assets.Controls.Add(clear);assets.Controls.Add(names);
                      edit.Controls.Add(prompt);edit.Controls.Add(assets);edit.Controls.Add(voice);edit.Controls.Add(save);
                      if(edit.ShowDialog(dialog)!=DialogResult.OK)return;
                      var path=Path.Combine(Path.GetTempPath(),"dounai-"+Guid.NewGuid().ToString("N")+".json");
                      try{
                        await client.Call("task-revision-export","--task-id",task,"--file",path);
                        var revised=Parse(File.ReadAllText(path,Encoding.UTF8));
                        revised["final_prompt"]=prompt.Modified?prompt.Text:originalPrompt;
                        revised["voiceover_de"]=voice.Modified?voice.Text:originalVoice;
                        revised["storyboard_images"]=boards.Select((p,i)=>new {order=i+1,path=p}).ToArray();
                        File.WriteAllText(path,json.Serialize(revised),new UTF8Encoding(false));
                        await client.Call("free-revise","--task-id",task,"--expected-version",S(item,"version"),"--file",path);
                      }finally{File.Delete(path);}
                      dialog.Close();
                    }
                  }catch(Exception e){MessageBox.Show(e.Message,"修订未完成");}
                });
                add("取消未提交稿件",async ()=>{
                    if(MessageBox.Show("取消当前任务？版本记录会保留。","取消稿件",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
                    try{await client.Call("free-cancel","--task-id",task);dialog.Close();}catch(Exception e){MessageBox.Show(e.Message,"无法取消");}
                });
            }
            if(S(item,"production_state")=="completed"){
                var choices=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=150};
                choices.Items.AddRange(new object[]{"待成片审核","成片合格","成片不合格","需要重新生成"});choices.SelectedIndex=0;
                buttons.Controls.Add(choices);
                add("保存成片结论",async ()=>{
                  try{await client.Call("video-review","--task-id",task,"--video-state",new[]{"pending","passed","failed","regenerate"}[choices.SelectedIndex]);dialog.Close();}
                  catch(Exception e){MessageBox.Show(e.Message,"保存失败");}
                });
            }
            add("历史脚本审核",()=>{using(var legacy=new PromptReviewWindow(root,python))legacy.ShowDialog(dialog);});
            dialog.Controls.Add(text);dialog.Controls.Add(pictures);dialog.Controls.Add(info);dialog.Controls.Add(buttons);
            try{dialog.ShowDialog(this);}finally{foreach(var image in owned)image.Dispose();}
            previous="";RefreshQueue();
          }
        }catch(Exception e){MessageBox.Show(e.Message,"无法读取稿件");}
    }
    void ButtonAt(string title,int x,EventHandler action) {
        var b=new Button {Text=title,FlatStyle=FlatStyle.Flat,BackColor=Color.White}; b.SetBounds(x,150,145,38); b.Click+=action;if(preview)b.Enabled=false; Controls.Add(b);
    }
    Dictionary<string,object> Selected() { return grid.SelectedRows.Count==0 ? null : grid.SelectedRows[0].Tag as Dictionary<string,object>; }
    Dictionary<string,object> Parse(string text) { return json.Deserialize<Dictionary<string,object>>(text); }
    string ArchiveRoot() {
        string config=Path.Combine(root,"config.json");
        if(File.Exists(config)) {
            string configured=S(Parse(File.ReadAllText(config,Encoding.UTF8)),"archive_root");
            if(configured!="") return Path.GetFullPath(configured);
        }
        return Path.Combine(data,"archive");
    }
    async Task<string> Command(params string[] args) {
        return await Task.Run(delegate {
            var info=new ProcessStartInfo(python,Q(batch)+" "+string.Join(" ",args.Select(Q))) {
                UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=root,RedirectStandardOutput=true,RedirectStandardError=true,
                StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
            };
            using(var p=Process.Start(info)) {
                var output=p.StandardOutput.ReadToEndAsync(); var errors=p.StandardError.ReadToEndAsync(); p.WaitForExit();
                if(p.ExitCode!=0) throw new Exception(errors.Result); return output.Result;
            }
        });
    }
    async Task Check() {
        try { var h=Parse(await Command("check")); connection.Text="豆奶已连接 · "+S(h,"accounts")+" 个账号 · 引擎并发上限 "+S(h,"max_concurrency")+" · 本工具提交并跟踪最多"+S(h,"tracking_limit")+"条"; connection.ForeColor=Color.FromArgb(30,110,80); }
        catch { connection.Text="豆奶未连接：请打开豆奶，并开启设置中的本地API。"; connection.ForeColor=Color.Firebrick; }
    }
    List<string> SelectedIds() {
        return grid.SelectedRows.Cast<DataGridViewRow>().Select(r=>S(r.Tag as Dictionary<string,object>,"id")).Where(x=>x!="").Distinct().ToList();
    }
    async Task ShowMaterials() {
        var selected=Selected();if(selected==null){MessageBox.Show("请选择任务后查看素材。","素材质量");return;}
        var targetIds=SelectedIds();if(targetIds.Count==0)targetIds.Add(S(selected,"id"));
        using(var form=new Form {Text="素材质量与图片来源 · "+S(selected,"title"),Size=new Size(1000,680),MinimumSize=new Size(820,560),StartPosition=FormStartPosition.CenterParent,BackColor=Color.FromArgb(246,248,252)}) {
            var header=new Label {Text="商品："+S(selected,"title"),AutoSize=false};header.SetBounds(18,12,940,46);form.Controls.Add(header);
            var panel=new FlowLayoutPanel {Left=18,Top=64,Width=945,Height=500,Anchor=AnchorStyles.Top|AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right,AutoScroll=true,WrapContents=true};form.Controls.Add(panel);
            Func<Task> load=async delegate {
                foreach(Control card in panel.Controls){foreach(var picture in card.Controls.OfType<PictureBox>()){if(picture.Image!=null)picture.Image.Dispose();}card.Dispose();}panel.Controls.Clear();Dictionary<string,object> info;
                try{info=Parse(await Command("materials",S(selected,"id")));}catch(Exception e){MessageBox.Show(e.Message,"素材读取失败");return;}
                header.Text="商品："+S(info,"product_name")+"\r\n素材状态："+S(info,"quality_status")+" · 以任务清单名称核对商品关联";
                var imgs=info["images"] as IEnumerable;if(imgs==null)return;
                foreach(Dictionary<string,object> image in imgs) {
                    var card=new Panel {Width=450,Height=455,BackColor=Color.White,Margin=new Padding(8)};
                    var pic=new PictureBox {Left=10,Top=10,Width=200,Height=245,SizeMode=PictureBoxSizeMode.Zoom,BackColor=Color.FromArgb(242,244,248)};
                    string imgPath=S(image,"path");if(File.Exists(imgPath))try{using(var original=Image.FromFile(imgPath)){pic.Image=new Bitmap(original);}}catch{}card.Controls.Add(pic);
                    string status=S(image,"status");string hashMatches=Convert.ToString(image.ContainsKey("hash_matches")?image["hash_matches"]:false);
                    string desc="状态："+status+"\r\n尺寸："+S(image,"width")+" × "+S(image,"height")+" px\r\n文件："+S(image,"bytes")+" bytes\r\n来源："+S(image,"source")+"\r\nSHA256："+S(image,"sha256")+"\r\n哈希："+(hashMatches=="True"?"匹配":"待核对")+"\r\n"+S(image,"reason");
                    var label=new Label {Text=desc,Left=220,Top=10,Width=218,Height=430,AutoEllipsis=true};card.Controls.Add(label);panel.Controls.Add(card);
                }
            };
            var restore=new Button {Text="从已完成同商品任务恢复原图",Left=18,Top=576,Width=250,Height=34,Anchor=AnchorStyles.Bottom|AnchorStyles.Left};
            restore.Click+=async delegate {try{var args=new List<string>{"restore-images","--ids"};args.AddRange(targetIds);await Command(args.ToArray());MessageBox.Show("已为所选任务关联同商品已完成任务中的原图。脚本与创意计划未修改。","原图关联完成");previous="";RefreshQueue();await load();}catch(Exception e){MessageBox.Show(e.Message,"原图关联未完成");}};form.Controls.Add(restore);
            var approve=new Button {Text="人工复核通过",Left=278,Top=576,Width=145,Height=34,Anchor=AnchorStyles.Bottom|AnchorStyles.Left};
            approve.Click+=async delegate {try{var result=Parse(await Command("approve-materials",S(selected,"id")));MessageBox.Show("素材审核状态："+S(result,"quality_status"),"素材审核");previous="";RefreshQueue();await load();}catch(Exception e){MessageBox.Show(e.Message,"审核未通过");}};form.Controls.Add(approve);
            var close=new Button {Text="关闭",DialogResult=DialogResult.Cancel,Left=850,Top=576,Width=110,Height=34,Anchor=AnchorStyles.Bottom|AnchorStyles.Right};form.Controls.Add(close);form.CancelButton=close;
            await load();form.ShowDialog(this);
        }
    }
    void RefreshQueue() {
        var path=Path.Combine(data,"queue-status.json"); if(!File.Exists(path)) return;
        try {
            string text=File.ReadAllText(path,Encoding.UTF8); if(text==previous) return;
            var old=Selected(); string selected=old==null ? "" : S(old,"id"); var state=Parse(text);
            var jobs=(IEnumerable)state["jobs"];
            var pending=QueueView.Select(jobs,false);var archived=QueueView.Select(jobs,true);
            var visible=archivedHistory?archived:pending;
            grid.Rows.Clear();details.Clear();
            foreach(Dictionary<string,object> r in visible) {
                string status=S(r,"state");
                string label=(status=="ready" && S(r,"error").StartsWith("自动重试："))?"自动重试中":labels.ContainsKey(status)?labels[status]:status;
                string block=S(r,"copy_blocked_reason");
                if(block!="")label=block.Contains("远端待核对")?"远端待核对":"缺少有效失败证据";
                if(String.Equals(S(r,"remote_isolated"),"true",StringComparison.OrdinalIgnoreCase))label="独立隔离";
                int i=grid.Rows.Add(S(r,"title"),label,S(r,"remote"),block!=""?block:S(r,"error"));
                grid.Rows[i].Tag=r; if(S(r,"id")==selected) grid.Rows[i].Selected=true;
            }
            historyButton.Text=archivedHistory?"返回待办队列 ("+pending.Count+")":"已归档历史 ("+archived.Count+")";
            string circuit="";
            if(state.ContainsKey("safety") && state["safety"] is Dictionary<string,object>) {var safety=(Dictionary<string,object>)state["safety"];if(Convert.ToString(safety.ContainsKey("open")?safety["open"]:false)=="True")circuit=" · "+S(safety,"protection_label")+"："+S(safety,"reason");}
            footer.Text="待办 "+pending.Count+" · 已归档 "+archived.Count+" · 文件与记录保留"+(S(state,"error")==""?"":" · "+S(state,"error"))+circuit; previous=text;
        } catch { footer.Text="正在刷新任务状态…"; }
    }
    async Task Bind() {
        var row=Selected(); if(row==null || S(row,"state")!="submission_unknown") { MessageBox.Show("请选择提交待核对的任务，核对豆奶受理结果后关联。","关联任务"); return; }
        using(var input=new Form { Text="填写已核对的豆奶任务ID", Size=new Size(520,160), StartPosition=FormStartPosition.CenterParent }) {
            var field=new TextBox(); field.SetBounds(20,20,460,28); input.Controls.Add(field);
            var ok=new Button { Text="关联，不重新提交",DialogResult=DialogResult.OK }; ok.SetBounds(280,65,200,30); input.Controls.Add(ok); input.AcceptButton=ok;
            if(input.ShowDialog(this)==DialogResult.OK && field.Text.Trim()!="") {
                try { await Command("bind",S(row,"id"),"--remote",field.Text.Trim()); }
                catch(Exception e) { MessageBox.Show(e.Message,"关联失败"); }
            }
        }
    }
    [STAThread] static void Main(string[] args) {
        if(args.Contains("--operations") || Path.GetFileName(Application.ExecutablePath).StartsWith("OperationsManager",StringComparison.OrdinalIgnoreCase)) {Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new OperationsWindow(AppDomain.CurrentDomain.BaseDirectory));return;}
        bool preview=args.Contains("--offline-preview") || Path.GetFileName(Application.ExecutablePath).Equals("TaskBoard.Preview.exe",StringComparison.OrdinalIgnoreCase);
        using(var mutex=new Mutex(false,"Local\\DouNaiBatchTool20261201"+(preview?"Preview":""))) {
            if(!mutex.WaitOne(0)) return;
            try { Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false); Application.Run(new TaskBoard(preview)); }
            catch(Exception e) { MessageBox.Show(e.Message,"任务台启动失败"); }
            finally { mutex.ReleaseMutex(); }
        }
    }
}
