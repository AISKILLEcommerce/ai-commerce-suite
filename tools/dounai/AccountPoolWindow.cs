using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// All reads and management actions go through the same control/Queue API.
class AccountPoolWindow : Form {
    string root,python; bool preview,busy;
    Label summary=new Label(),reason=new Label(); DataGridView grid=new DataGridView();
    TextBox detail=new TextBox(); FlowLayoutPanel commands=new FlowLayoutPanel();
    JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=16000000};
    static string Q(string x){return "\""+x.Replace("\"","\\\"")+"\"";}
    static string S(Dictionary<string,object> o,string key){return o.ContainsKey(key)&&o[key]!=null?Convert.ToString(o[key]):"";}
    static string DateValue(Dictionary<string,object> o,string key){double n;return Double.TryParse(S(o,key),out n)?new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc).AddSeconds(n).ToLocalTime().ToString("MM-dd HH:mm"):"未知";}
    static string LabelFor(string s){switch(s){case "clear":return "未报告阻塞";case "missing":return "账号清单缺失";case "authorization":return "授权异常";case "verification":return "待验证";case "quota_blocked":return "远端额度阻塞";case "cooldown":return "冷却中";case "official":return "正式额度接口";case "human_confirmed":return "人工核对";case "platform_scoped_error":return "平台分范围错误";case "unscoped_error_needs_review":return "平台额度范围待核对";case "available":return "可用";case "unknown":return "未知";case "exhausted":return "已耗尽";case "submitting":return "提交中";case "generating":return "生成中";case "downloading":return "下载中";case "submission_unknown":return "提交待核对";case "verification_required":return "待人工验证";case "permission_blocked":return "权限异常";case "disabled":return "人工停用";case "offline":return "离线";case "unverified":return "授权未核实";case "single_account":return "固定账号授权";case "independent_resource":return "独立资源授权";default:return s;}}
    public AccountPoolWindow(string project,string runtime,bool offline=false){
        root=project;python=runtime;preview=offline;Text="V4.3.1 · 账号资源池";Size=new Size(1220,780);MinimumSize=new Size(1020,660);StartPosition=FormStartPosition.CenterParent;Font=new Font("Microsoft YaHei UI",10);BackColor=Color.FromArgb(246,248,252);
        var title=new Label {Text="账号资源池与生产资格",Font=new Font(Font.FontFamily,20,FontStyle.Bold),Dock=DockStyle.Top,Height=58,Padding=new Padding(20,12,0,0)};Controls.Add(title);
        var layout=new TableLayoutPanel {Dock=DockStyle.Fill,RowCount=5,ColumnCount=1,Padding=new Padding(18,8,18,18)};
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute,134));layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));layout.RowStyles.Add(new RowStyle(SizeType.Percent,100));layout.RowStyles.Add(new RowStyle(SizeType.Absolute,62));layout.RowStyles.Add(new RowStyle(SizeType.Absolute,136));Controls.Add(layout);layout.BringToFront();
        summary.Dock=DockStyle.Fill;summary.Font=new Font(Font.FontFamily,11,FontStyle.Bold);layout.Controls.Add(summary,0,0);
        commands.Dock=DockStyle.Top;commands.AutoSize=true;commands.AutoSizeMode=AutoSizeMode.GrowAndShrink;
        commands.WrapContents=true;layout.Controls.Add(commands,0,1);
        Add("刷新全部账号",async delegate{await RefreshPool(true);});
        Add("账号详情",async delegate{await AccountDetail();});
        Add("历史阻塞与任务",async delegate{await History();});
        Add("纠正每日账本",async delegate{await Manage("quota-ledger-correct");});
        Add("人工核对额度",async delegate{await Manage("quota-review");});
        Add("人工核对授权",async delegate{await Manage("account-authorize");});
        Add("核对本地异常",async delegate{await Manage("account-clear");});
        Add("人工停用",async delegate{await Manage("account-disable");});
        Add("启用账号",async delegate{await Manage("account-enable");});
        Add("查看熔断",async delegate{await ShowSafety(false);});
        Add("复评历史熔断",async delegate{
            var result=await Invoke("safety-recheck");await RefreshPool(false);
            MessageBox.Show(S(result,"reason"),"历史保护复评");
        });
        Add("核对共享额度恢复",async delegate{await RecoverWithEvidence("shared-quota-clear");});
        Add("核对模型额度恢复",async delegate{await RecoverWithEvidence("model-quota-clear");});
        Add("正式恢复熔断",async delegate{await ShowSafety(true);});
        Add("暂停新提交",async delegate{await Invoke("pause");await RefreshPool(false);});
        grid.Dock=DockStyle.Fill;grid.ReadOnly=true;grid.AllowUserToAddRows=false;grid.AllowUserToDeleteRows=false;grid.MultiSelect=false;grid.RowHeadersVisible=false;grid.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.AllCells;grid.SelectionMode=DataGridViewSelectionMode.FullRowSelect;grid.BackgroundColor=Color.White;grid.RowTemplate.Height=32;
        foreach(string name in new[]{"账号","日额度","今日已消耗","当前预占","本地估算余额","平台确认余额","运行状态","豆奶实时状态","本地授权","可派发","阻塞原因"})grid.Columns.Add(name,name);
        IosTheme.Grid(grid);grid.SelectionChanged+=delegate{var row=Selected();if(row!=null)detail.Text=Describe(row);};layout.Controls.Add(grid,0,2);
        reason.Dock=DockStyle.Fill;reason.ForeColor=Color.FromArgb(150,65,35);layout.Controls.Add(reason,0,3);
        detail.Dock=DockStyle.Fill;detail.Multiline=true;detail.ReadOnly=true;detail.ScrollBars=ScrollBars.Both;layout.Controls.Add(detail,0,4);
        Shown+=async delegate{if(preview){summary.Text="离线预览，不读取或修改生产账号";commands.Enabled=false;}else await RefreshPool(false);};
    }
    void Add(string text,Func<Task> action){var b=new Button {Text=text,AutoSize=true,Height=30,Margin=new Padding(3)};IosTheme.Button(b,false,true);b.Click+=async delegate{if(busy)return;busy=true;commands.Enabled=false;try{await action();}catch(Exception e){MessageBox.Show(e.Message,"未执行");}finally{busy=false;commands.Enabled=true;}};commands.Controls.Add(b);}
    Dictionary<string,object> Selected(){return grid.SelectedRows.Count==0?null:grid.SelectedRows[0].Tag as Dictionary<string,object>;}
    async Task<Dictionary<string,object>> Invoke(string args){
        if(preview)throw new Exception("预览模式禁止操作");
        using(var p=new Process {StartInfo=new ProcessStartInfo(python,Q(Path.Combine(root,"control.py"))+" "+args){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=root}}){
            p.Start();var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();await Task.WhenAll(output,error);await Task.Run(()=>p.WaitForExit());
            if(p.ExitCode!=0)throw new Exception(output.Result+error.Result);var result=json.Deserialize<Dictionary<string,object>>(output.Result);return result;
        }
    }
    async Task RefreshPool(bool refresh){
        var r=await Invoke("accounts"+(refresh?" --refresh":""));var c=(Dictionary<string,object>)r["account_pool_summary"];
        string local=S(c,"daily_remaining"), platform=S(c,"platform_daily_remaining");
        double until;
        string reset=Double.TryParse(S(c,"daily_reset_at"),out until)?
            Math.Max(0,(int)Math.Ceiling((until-(DateTime.UtcNow-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds)/60)).ToString()+" 分钟":"未知";
        summary.Text="账号 "+S(c,"total")+"    理论日额度 "+S(c,"daily_cap")+"    今日成功 "+S(c,"daily_success")+
            "    今日失败 "+S(c,"daily_failed")+"    本地/远端占用 "+S(c,"active")+"/"+S(c,"remote_occupied")+"    预占 "+S(c,"daily_reserved")+"    扣费待核对 "+S(c,"daily_pending")+
            "\r\n本地估算剩余 "+(local==""?"未知":local+"（"+S(c,"daily_remaining_known")+" 个账号）")+
            "    平台确认剩余 "+(platform==""?"未知":platform)+"    耗尽或额度阻塞 "+S(c,"quota_blocked")+
            "    当前可生产 "+S(c,"idle_available")+"    距下次重置 "+reset+
            "\r\n任务待核对 "+S(r,"quota_review_count")+"    最后同步 "+DateValue(r,"last_sync_at");
        var safety=(Dictionary<string,object>)r["safety"];
        summary.Text+="\r\n生成成功率 "+Percent(safety,"generation_success_rate")+"    普通生成失败率 "+Percent(safety,"generation_failure_rate")+
            "    系统故障率 "+Percent(safety,"system_failure_rate");
        reason.Text="调度  "+S(r,"dispatch_reason")+"\r\n"+(S(r,"sync_error")==""?"本地余额为估算。平台报告的实际阻塞优先。":"同步异常  "+S(r,"sync_error"));
        grid.Rows.Clear();
        foreach(Dictionary<string,object> a in (IEnumerable)r["account_statuses"]){
            var daily=a.ContainsKey("daily_quota")?(Dictionary<string,object>)a["daily_quota"]:new Dictionary<string,object>();
            string remaining=S(daily,"platform_remaining"), localRemaining=S(daily,"remaining");
            string runtimeState=S(a,"enabled")!="1"?"停用":
                S(a,"unknown_submissions")!="0"?"待核对":
                S(a,"active_tasks")!="0"?LabelFor(S(a,"runtime_status")):"空闲";
            int index=grid.Rows.Add(S(a,"account_name"),S(daily,"cap"),S(daily,"consumed"),S(daily,"reserved"),
                localRemaining==""?"未知":localRemaining,remaining==""?"未知":remaining,runtimeState,
                LabelFor(S(a,"remote_status")),LabelFor(S(a,"authorization_scope")),
                S(a,"dispatch_eligible")=="True"?"是":"否",S(a,"dispatch_reason"));
            grid.Rows[index].Tag=a;
        }
    }
    static string RemoteUntil(Dictionary<string,object> a){
        DateTimeOffset time;
        return DateTimeOffset.TryParse(S(a,"remote_until"),out time)?time.ToLocalTime().ToString("MM-dd HH:mm zzz"):"未知";
    }
    static string Describe(Dictionary<string,object> a){
        return S(a,"account_name")+"  "+S(a,"account_id")+"\r\n远端  "+LabelFor(S(a,"remote_status"))+"  "+S(a,"remote_reason")+
            "  阻塞截止  "+RemoteUntil(a)+"  同步时间  "+DateValue(a,"last_sync_at")+
            "\r\n本地授权  "+LabelFor(S(a,"authorization_scope"))+"  额度状态  "+LabelFor(S(a,"effective_quota_status"))+
            "\r\n派发状态  "+S(a,"dispatch_reason")+"\r\n每日账本  "+(a.ContainsKey("daily_quota")?new JavaScriptSerializer().Serialize(a["daily_quota"]):"未知")+ "\r\n额度记录  "+(a.ContainsKey("quota_records")?new JavaScriptSerializer().Serialize(a["quota_records"]):"未知");
    }
    async Task AccountDetail(){
        var a=Selected();if(a==null)throw new Exception("请先选择账号");
        var r=await Invoke("account-detail --account "+Q(S(a,"account_id")));
        detail.Text=Describe((Dictionary<string,object>)r["account"]);
    }
    static string Percent(Dictionary<string,object> value,string key) {
        double number;
        return Double.TryParse(S(value,key),out number)?number.ToString("P1"):"样本不足";
    }
    static string Blockers(Dictionary<string,object> value) {
        object raw;
        if(!value.TryGetValue("dispatch_blockers",out raw) || raw==null)return "";
        return String.Join("\r\n",((IEnumerable)raw).Cast<Dictionary<string,object>>()
            .Select(b=>S(b,"label")+"  "+S(b,"reason")+
                (S(b,"model")==""?"":"  模型 "+S(b,"model"))+
                (S(b,"attempt_id")==""?"":"  尝试 "+S(b,"attempt_id"))));
    }
    static string FailureCounts(Dictionary<string,object> s) {
        return "素材和脚本 "+S(s,"material_script_error_count")+"，内容审核 "+S(s,"content_review_failure_count")+
            "，单账号额度 "+S(s,"account_quota_exhausted_count")+"，单账号授权 "+S(s,"account_authorization_failure_count")+
            "，共享额度 "+S(s,"shared_quota_failure_count")+"，额度归属未知 "+S(s,"unknown_quota_failure_count")+
            "，提交不明 "+S(s,"unknown_submission_count")+"，系统故障 "+S(s,"system_failure_count");
    }
    public async Task ShowSafety(bool recover){
        var r=await Invoke("accounts");
        var safety=(Dictionary<string,object>)r["safety"];
        var counts=(Dictionary<string,object>)r["account_pool_summary"];
        var trigger=safety.ContainsKey("trigger")?safety["trigger"] as Dictionary<string,object>:null;
        string explanation="保护状态  "+S(r,"dispatch_reason")+"\r\n"+Blockers(r)+"\r\n触发原因  "+S(safety,"reason")+
            (trigger==null?"":"\r\n触发时间  "+DateValue(trigger,"at")+"\r\n触发任务  "+S(trigger,"job_id")+
            "\r\n原始错误  "+S(trigger,"error_code")+"  "+S(trigger,"error_detail"))+
            "\r\n影响范围  "+S(safety,"impact")+"\r\n当前核对  最近成功同步 "+DateValue(r,"last_sync_at")+
            "，授权异常 "+S(counts,"authorization_blocked")+"，额度阻塞 "+S(counts,"quota_blocked")+
            "，任务待核对 "+S(r,"quota_review_count")+
            (S(r,"sync_error")==""?"":"\r\n同步异常  "+S(r,"sync_error"))+
            (r.ContainsKey("model_quota_blocks")?"\r\n共享模型额度  "+json.Serialize(r["model_quota_blocks"]):"")+
            "\r\n恢复条件  "+S(safety,"recovery_required")+
            "\r\n恢复依据中的 breaker_updated_at  "+S(safety,"updated_at");
        detail.Text=explanation;
        if(!recover){MessageBox.Show(explanation,"熔断详情");return;}
        if(S(safety,"open")!="True"){MessageBox.Show("当前没有开启的全局熔断");return;}
        if(MessageBox.Show(explanation+"\r\n\r\n导入已核实的恢复依据？恢复后需另行启动指定批次。",
            "人工恢复核对",MessageBoxButtons.YesNo,MessageBoxIcon.Warning)==DialogResult.Yes)
            await RecoverWithEvidence("safety-ack");
    }
    async Task RecoverWithEvidence(string action){
        using(var file=new OpenFileDialog{Filter="恢复依据 (*.json)|*.json",Title="选择人工核对依据 JSON"}){
            if(file.ShowDialog()!=DialogResult.OK)return;
            if(MessageBox.Show(File.ReadAllText(file.FileName,Encoding.UTF8),"确认恢复依据",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;
            await Invoke(action+" --evidence "+Q(file.FileName));await RefreshPool(false);
        }
    }
    async Task Manage(string action){
        var row=Selected();if(row==null)throw new Exception("请先选择账号");
        // Evidence files let the operator state scope and source without an unsafe
        // checkbox that would pretend to establish platform production permission.
        using(var d=new OpenFileDialog {Filter="人工核对依据 (*.json)|*.json",Title="选择明确的人工核对依据，格式见V4.1专项交付说明"}){
            if(d.ShowDialog()!=DialogResult.OK)return;
            if(MessageBox.Show(File.ReadAllText(d.FileName,Encoding.UTF8),"确认账号 "+S(row,"account_name")+" 的核对依据",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;
            await Invoke(action+" --account "+Q(S(row,"account_id"))+" --evidence "+Q(d.FileName));await RefreshPool(false);
        }
    }
    async Task History(){var a=Selected();if(a==null)throw new Exception("请先选择明确账号");var r=await Invoke("account-history --account "+Q(S(a,"account_id")));detail.Text=json.Serialize(r);}
}
