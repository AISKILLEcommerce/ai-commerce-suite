using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class DiversityWindow : Form {
    string root,python; bool preview; JavaScriptSerializer json=new JavaScriptSerializer { MaxJsonLength=16000000 };
    Dictionary<string,object> loaded; List<Dictionary<string,object>> all;
    DataGridView grid=new DataGridView(), plans=new DataGridView(); TextBox search=new TextBox(), config=new TextBox(), report=new TextBox();
    ComboBox category=new ComboBox(), mode=new ComboBox(), actor=new ComboBox(); NumericUpDown seed=new NumericUpDown();
    Label status=new Label(); string source="",manifest="",lastOut=""; Button planButton,checkButton;
    TextBox quotas=new TextBox();
    CreativePages creativePages; ProductionStrategyPanel strategy;
    static string Q(string s) {return "\""+s.Replace("\"","\\\"")+"\"";}
    string S(Dictionary<string,object> o,string k) {return o.ContainsKey(k)&&o[k]!=null?Convert.ToString(o[k]):"";}
    public DiversityWindow(string toolRoot,string py,bool offlinePreview=false) {
        root=toolRoot;python=py;preview=offlinePreview;Text="视觉多样性 · 离线创作与检测";Size=new Size(1160,800);MinimumSize=new Size(950,650);StartPosition=FormStartPosition.CenterParent;Font=new Font("Microsoft YaHei UI",10);
        var tabs=new TabControl { Dock=DockStyle.Fill };Controls.Add(tabs);
        Text="创意与多样性管理 · SSEU V3.4";
        strategy=new ProductionStrategyPanel(root);var strategyTab=new TabPage("批次生产策略");strategyTab.Controls.Add(strategy);tabs.TabPages.Add(strategyTab);
        creativePages=new CreativePages(root,Command,delegate(string message){status.Text=message;});
        var styles=new TabPage("视觉风格库");var planning=new TabPage("创作前计划");var checking=new TabPage("脚本质量检测");var options=new TabPage("模式与参数");
        tabs.TabPages.AddRange(new[]{creativePages.LibraryPage(),styles,creativePages.JsonPage("商品事实","facts","facts-save"),creativePages.JsonPage("人物与内容配额","creative-profiles","creative-config"),planning,checking,creativePages.JsonPage("历史创意记录","creative-history",""),options});
        var filter=new FlowLayoutPanel { Dock=DockStyle.Top,Height=44 };styles.Controls.Add(filter);
        filter.Controls.Add(new Label {Text="搜索",AutoSize=true,Margin=new Padding(8,10,4,0)});search.Width=180;filter.Controls.Add(search);category.DropDownStyle=ComboBoxStyle.DropDownList;category.Width=180;category.Items.Add("全部分类");filter.Controls.Add(category);
        var save=new Button {Text="保存参数库",AutoSize=true};filter.Controls.Add(save);var reset=new Button {Text="恢复默认参数",AutoSize=true};filter.Controls.Add(reset);
        grid.Dock=DockStyle.Fill;grid.AllowUserToAddRows=false;grid.AllowUserToDeleteRows=false;grid.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.DisplayedCells;grid.RowHeadersVisible=false;styles.Controls.Add(grid);grid.BringToFront();
        foreach(string c in new[]{"id","category","name","description","prompt","negative_prompt","weight","enabled","version","family"}) {
            DataGridViewColumn col=c=="enabled"?(DataGridViewColumn)new DataGridViewCheckBoxColumn():new DataGridViewTextBoxColumn();col.Name=c;col.HeaderText=c;col.ReadOnly=new[]{"id","category","version","family"}.Contains(c);grid.Columns.Add(col);
        }
        grid.CellEndEdit+=delegate {SyncGrid();};search.TextChanged+=delegate {Filter();};category.SelectedIndexChanged+=delegate {Filter();};save.Click+=async delegate {await Save();};reset.Click+=async delegate {try {await Command("reset");await LoadLibrary();status.Text="已恢复默认参数，历史和计划保留。";}catch(Exception e){ShowError(e);}};
        var ptop=new FlowLayoutPanel {Dock=DockStyle.Top,Height=84,WrapContents=true};planning.Controls.Add(ptop);
        var choose=new Button {Text="选择Excel／请求JSON",Width=185};ptop.Controls.Add(choose);choose.Click+=delegate {using(var d=new OpenFileDialog {Filter="商品任务 (*.xlsx;*.json)|*.xlsx;*.json"}){if(d.ShowDialog()==DialogResult.OK){source=d.FileName;status.Text="计划输入："+source;}}};
        mode.DropDownStyle=ComboBoxStyle.DropDownList;mode.Items.AddRange(new object[]{"original","standard","strong","custom"});mode.SelectedIndex=1;mode.Width=130;ptop.Controls.Add(mode);
        ptop.Controls.Add(new Label {Text="随机种子",AutoSize=true,Margin=new Padding(8,8,0,0)});seed.Maximum=2000000000;seed.Value=20261202;seed.Width=120;ptop.Controls.Add(seed);
        actor.DropDownStyle=ComboBoxStyle.DropDownList;actor.Items.AddRange(new object[]{"mixed","none","adult"});actor.SelectedIndex=0;actor.Width=90;ptop.Controls.Add(actor);
        planButton=new Button {Text="生成／恢复计划",Width=150};ptop.Controls.Add(planButton);planButton.Click+=async delegate {await MakePlan();};
        var export=new Button {Text="打开计划及报告目录",Width=185};ptop.Controls.Add(export);export.Click+=delegate {if(lastOut!="")Process.Start(new ProcessStartInfo("explorer.exe",Q(lastOut)){UseShellExecute=true});};
        plans.Dock=DockStyle.Fill;plans.ReadOnly=true;plans.AllowUserToAddRows=false;plans.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.DisplayedCells;planning.Controls.Add(plans);plans.BringToFront();
        foreach(var c in new[]{"创意编号","商品","序号","视频类型","叙事结构","人物形式","钩子家族","购买理由","证明方式","分镜结构","摄影","色调","相似风险","审核状态"})plans.Columns.Add(c,c);
        quotas.Multiline=true;quotas.ReadOnly=true;quotas.ScrollBars=ScrollBars.Vertical;quotas.Dock=DockStyle.Bottom;quotas.Height=98;quotas.Text="每个商品独立统计摄影、色调、场景组合覆盖及软配额偏差。";planning.Controls.Add(quotas);quotas.BringToFront();
        var ctop=new FlowLayoutPanel {Dock=DockStyle.Top,Height=48};checking.Controls.Add(ctop);
        var pick=new Button {Text="选择脚本清单JSON",Width=185};ctop.Controls.Add(pick);pick.Click+=delegate {using(var d=new OpenFileDialog {Filter="脚本清单 (*.json)|*.json"}){if(d.ShowDialog()==DialogResult.OK){manifest=d.FileName;status.Text="检测输入："+manifest;}}};
        checkButton=new Button {Text="检测历史及批内重复",Width=190};ctop.Controls.Add(checkButton);checkButton.Click+=async delegate {await CheckScripts();};
        var subtitleReviewed=new CheckBox {Text="已人工核对字幕与实际德语声音",Width=290,Height=40};ctop.Controls.Add(subtitleReviewed);
        var burn=new Button {Text="制作德语字幕衍生版",Width=185};ctop.Controls.Add(burn);burn.Click+=async delegate {if(!subtitleReviewed.Checked){status.Text="请先人工核对实际声音与SRT；默认草案不是语音转录。";return;}using(var d=new FolderBrowserDialog {Description="选择同时含成片.mp4和德语字幕草案.srt的归档目录"})if(d.ShowDialog()==DialogResult.OK){burn.Enabled=false;try{var cfg=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(root,"config.json"),Encoding.UTF8));var file=Path.Combine(root,"data","subtitle-request.json");File.WriteAllText(file,json.Serialize(new {folder=d.SelectedPath,reviewed=true,config=cfg.ContainsKey("subtitles")?cfg["subtitles"]:null}),Encoding.UTF8);report.Text=await Command("subtitles",file);status.Text="字幕衍生版完成；原始成片保留，仍需人工检查位置。";}catch(Exception e){status.Text="字幕未完成，不重新生成视频："+e.Message;}finally{burn.Enabled=true;}}};
        report.Multiline=true;report.ReadOnly=true;report.ScrollBars=ScrollBars.Both;report.Dock=DockStyle.Fill;report.WordWrap=false;checking.Controls.Add(report);report.BringToFront();
        var explain=new Label {Text="新批次默认SSEU V3：先事实与联合计划，再由助手创作。original为显式V2兼容；standard／strong／custom保留。人物配额在独立页人工调整。",Dock=DockStyle.Top,Height=52};options.Controls.Add(explain);
        config.Multiline=true;config.ScrollBars=ScrollBars.Both;config.Dock=DockStyle.Fill;config.WordWrap=false;options.Controls.Add(config);config.BringToFront();var saveCfg=new Button {Text="保存模式与配额配置",Dock=DockStyle.Bottom,Height=38};options.Controls.Add(saveCfg);saveCfg.Click+=async delegate {await Save();};
        status.Dock=DockStyle.Bottom;status.Height=54;status.Text="本窗口只做离线规划与检测，不提交视频，不占用账号。";Controls.Add(status);status.BringToFront();Shown+=async delegate {await LoadLibrary();};
        IosTheme.Diversity(this,tabs,status,grid,plans,report,config,quotas,search,category,mode,actor,seed);
    }
    async Task<string> Command(params string[] args) {
        return await Task.Run(delegate {string extra=preview && new[]{"plan","check","cancel","import-history","creative-history","creative-approve","migrate-v3","audit-history"}.Contains(args[0])?" --db "+Q(Path.Combine(root,"data","ui-preview","queue.sqlite3")):"";var info=new ProcessStartInfo(python,Q(Path.Combine(root,"diversity_cli.py"))+" "+String.Join(" ",args.Select(Q))+extra) {UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=root,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};using(var p=Process.Start(info)){var o=p.StandardOutput.ReadToEndAsync();var e=p.StandardError.ReadToEndAsync();p.WaitForExit();if(p.ExitCode!=0)throw new Exception(e.Result);return o.Result;}});
    }
    async Task LoadLibrary() {
        try {loaded=json.Deserialize<Dictionary<string,object>>(await Command("library"));all=((IEnumerable)loaded["parameters"]).Cast<Dictionary<string,object>>().ToList();config.Text=Pretty(loaded["profiles"]);category.Items.Clear();category.Items.Add("全部分类");foreach(var c in all.Select(x=>S(x,"category")).Distinct())category.Items.Add(c);category.SelectedIndex=0;Filter();}catch(Exception e){ShowError(e);}
    }
    string Pretty(object value) { // JavaScriptSerializer has no pretty writer; indentation sufficient for editable settings.
        string raw=json.Serialize(value);var b=new StringBuilder();int depth=0;bool quoted=false,escape=false;foreach(char c in raw){if(quoted){b.Append(c);if(escape)escape=false;else if(c=='\\')escape=true;else if(c=='"')quoted=false;continue;}if(c=='"'){quoted=true;b.Append(c);}else if(c=='{'||c=='['){depth++;b.Append(c).AppendLine().Append(new string(' ',depth*2));}else if(c=='}'||c==']'){depth--;b.AppendLine().Append(new string(' ',depth*2)).Append(c);}else if(c==',')b.Append(c).AppendLine().Append(new string(' ',depth*2));else if(c==':')b.Append(": ");else b.Append(c);}return b.ToString();
    }
    void SyncGrid(){foreach(DataGridViewRow r in grid.Rows){var p=r.Tag as Dictionary<string,object>;if(p==null)continue;foreach(DataGridViewColumn c in grid.Columns){if(c.ReadOnly)continue;object v=r.Cells[c.Name].Value;if(c.Name=="weight"){double w;if(!Double.TryParse(Convert.ToString(v),out w)){status.Text="weight应为数字，尚未保存。";continue;}v=w;}p[c.Name]=v??"";}}}
    void Filter(){if(all==null)return;SyncGrid();grid.Rows.Clear();string term=search.Text.Trim();string cat=Convert.ToString(category.SelectedItem);foreach(var p in all.Where(x=>(cat=="全部分类"||cat==""||S(x,"category")==cat)&&(term==""||json.Serialize(x).IndexOf(term,StringComparison.OrdinalIgnoreCase)>=0))){int n=grid.Rows.Add(grid.Columns.Cast<DataGridViewColumn>().Select(c=>p.ContainsKey(c.Name)?p[c.Name]:null).ToArray());grid.Rows[n].Tag=p;}}
    async Task Save(){try{grid.EndEdit();SyncGrid();var cfg=json.Deserialize<Dictionary<string,object>>(config.Text);var tmp=Path.Combine(root,"data","diversity-ui-edit.json");File.WriteAllText(tmp,json.Serialize(new {parameters=all,profiles=cfg}),Encoding.UTF8);await Command("save",tmp);await LoadLibrary();status.Text="配置已保存；已有计划不重新随机分配。若修改了参数描述，旧计划需恢复对应库版本或重新规划。";}catch(Exception e){ShowError(e);}}
    async Task MakePlan(){if(source==""){status.Text="请先选择Excel或含products的请求JSON。";return;}planButton.Enabled=false;try{string chosen=Convert.ToString(mode.SelectedItem);if(chosen=="original"){status.Text="原始模式使用主任务台原有流程，不创建多样性计划。";return;}var req=Path.GetExtension(source).Equals(".json",StringComparison.OrdinalIgnoreCase)?json.Deserialize<Dictionary<string,object>>(File.ReadAllText(source,Encoding.UTF8)):new Dictionary<string,object>{{"excel",source}};
            // Resolve source-relative paths before writing the UI request in data.
            foreach(string key in new[]{"excel","manifest","diversity_plan","product_facts_file"})if(req.ContainsKey(key))req[key]=Path.GetFullPath(Path.Combine(Path.GetDirectoryName(source),Convert.ToString(req[key])));
            if(req.ContainsKey("products"))foreach(Dictionary<string,object> p in (IEnumerable)req["products"])p["images"]=((IEnumerable)p["images"]).Cast<object>().Select(x=>Path.GetFullPath(Path.Combine(Path.GetDirectoryName(source),Convert.ToString(x)))).ToArray();
            var cfg=json.Deserialize<Dictionary<string,object>>(config.Text);req["diversity"]=new {mode=chosen,script_schema_version=3,seed=(int)seed.Value,actor_mode=Convert.ToString(actor.SelectedItem),creative_preset=Convert.ToString(creativePages.Preset.SelectedItem),config=chosen=="custom"?cfg:null};req["production_strategy"]=strategy.Strategy();req["shot_constraints"]=strategy.ShotConstraints();req["batch_id"]=source;
            lastOut=Path.Combine(root,"data","diversity-ui-plans",Path.GetFileNameWithoutExtension(source));Directory.CreateDirectory(lastOut);string request=Path.Combine(lastOut,"请求.json");File.WriteAllText(request,json.Serialize(req),Encoding.UTF8);await Command("plan",request,"--out",lastOut);
            var plan=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(Path.Combine(lastOut,"多样性创作计划.json"),Encoding.UTF8));plans.Rows.Clear();foreach(Dictionary<string,object> a in (IEnumerable)plan["assignments"]){var p=(Dictionary<string,object>)a["parameters"];var cp=a.ContainsKey("creative_profile")?(Dictionary<string,object>)a["creative_profile"]:new Dictionary<string,object>();var values=new List<object>{S(cp,"creative_id")==""?S(a,"assignment_id"):S(cp,"creative_id"),a["product_name"],a["video_index"],a["video_type"],S(cp,"narrative_structure"),S(cp,"actor_presentation"),S(cp,"hook_family"),S(cp,"purchase_reason"),S(cp,"evidence_type"),cp.ContainsKey("shot_structure")?json.Serialize(cp["shot_structure"]):"V2七镜",((Dictionary<string,object>)p["visual_style"])["name"],((Dictionary<string,object>)p["color_tone"])["name"],S(a,"nearest_visual_similarity"),"仅计划／待创作审核"};plans.Rows.Add(values.ToArray());}
            var lines=new List<string>();foreach(var pair in (Dictionary<string,object>)plan["statistics"]){var stat=(Dictionary<string,object>)pair.Value;var counts=(Dictionary<string,object>)stat["counts"];lines.Add(S(stat,"product_name")+"："+S(stat,"count")+"条；摄影"+((Dictionary<string,object>)counts["visual_style"]).Count+"种；色调"+((Dictionary<string,object>)counts["color_tone"]).Count+"种；场景组合"+((Dictionary<string,object>)counts["scene_combo"]).Count+"种；配额偏差"+((IEnumerable)stat["deviations"]).Cast<object>().Count()+"项。");}quotas.Text=String.Join("\r\n",lines)+(plan.ContainsKey("creative_statistics")?"\r\n人物与内容实际／目标配额："+json.Serialize(plan["creative_statistics"]):"");status.Text="创意计划已生成；脚本待创作；审核未执行；当前禁止入队。目录："+lastOut;
        }catch(Exception e){ShowError(e);}finally{planButton.Enabled=true;}}
    async Task CheckScripts(){if(manifest==""){status.Text="请先选择脚本清单。";return;}checkButton.Enabled=false;try{lastOut=Path.Combine(root,"data","diversity-ui-checks",Path.GetFileNameWithoutExtension(manifest));Directory.CreateDirectory(lastOut);report.Text=await Command("check",manifest,"--out",lastOut);status.Text="检测完成，报告与待改稿清单："+lastOut;}catch(Exception e){report.Text=e.Message;status.Text="未通过；原稿及报告保留于："+lastOut;}finally{checkButton.Enabled=true;}}
    void ShowError(Exception e){status.Text="未完成："+e.Message;MessageBox.Show(e.Message,"创意与多样性管理");}
}
