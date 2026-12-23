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

class OperationsWindow : Form {
    string root, python; bool busy=false,preview; JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=24000000};
    TabControl tabs=new TabControl(); Label status=new Label(),overview=new Label();
    DataGridView reviews=new DataGridView(); TextBox reviewCopy=new TextBox();
    DataGridView accounts=new DataGridView(),tasks=new DataGridView(),discoveries=new DataGridView(),published=new DataGridView(),errors=new DataGridView();
    TextBox accountEdit=new TextBox(),metaEdit=new TextBox(),policyEdit=new TextBox(),browserEdit=new TextBox(),logs=new TextBox(),details=new TextBox();
    System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer(); Dictionary<string,object> snapshot;
    static string Q(string s){return "\""+s.Replace("\"","\\\"")+"\"";}
    static string S(Dictionary<string,object>d,string k){return d.ContainsKey(k)&&d[k]!=null?Convert.ToString(d[k]):"";}
    public OperationsWindow(string toolRoot,bool offlinePreview=false){
        root=toolRoot.TrimEnd('\\','/');preview=offlinePreview;python=Path.Combine(root,".ops-venv","Scripts","python.exe");
        Text="自动化运营 · TikTok 发布管理";Size=new Size(1240,850);MinimumSize=new Size(1050,720);StartPosition=FormStartPosition.CenterParent;BackColor=IosTheme.Canvas;Font=new Font("Microsoft YaHei UI",10);
        var top=new FlowLayoutPanel{Dock=DockStyle.Top,Height=82,Padding=new Padding(20,15,12,8),BackColor=Color.White};Controls.Add(top);
        AddAsync(top,"开始运营",async delegate{await Command("preflight");await Command("start");StartWorker();await RefreshData();},true);
        AddAsync(top,"暂停运营",async delegate{await Command("pause");await RefreshData();});
        AddAsync(top,"立即检索",async delegate{await Command("scan");await RefreshData();});
        AddAsync(top,"自动检索开关",async delegate{await Toggle("auto_scan");});
        AddAsync(top,"自动发布开关",async delegate{await Toggle("auto_publish");});
        AddAsync(top,"刷新",async delegate{await RefreshData();});
        tabs.Dock=DockStyle.Fill;Controls.Add(tabs);tabs.BringToFront();
        var summary=Page("运营总览");overview.Dock=DockStyle.Top;overview.Height=90;overview.Padding=new Padding(12);overview.Font=new Font(Font.FontFamily,12);summary.Controls.Add(overview);SetupGrid(discoveries,"source_task_id:生产任务ID","status:检索状态","reason:阻塞原因 / 发布任务ID");discoveries.Dock=DockStyle.Fill;summary.Controls.Add(discoveries);discoveries.BringToFront();
        var accountPage=Page("TK账号管理");SplitEditor(accountPage,accounts,accountEdit);SetupGrid(accounts,"account_id:账号ID","name:名称","country:市场","browser_profile_id:浏览器环境","login_status:登录状态","today_count:今日正式发布","daily_limit:每日上限","abnormal_status:异常");
        var accountBar=Bar(accountPage);Add(accountBar,"新建绑定模板",delegate{accountEdit.Text=Pretty(new Dictionary<string,object>{{"account_id",""},{"name",""},{"country","DE"},{"browser_profile_id",""},{"authorized",false},{"enabled",false},{"paused",false},{"daily_limit",1},{"allowed_products",new string[0]},{"windows",new[]{new[]{"09:00","18:00"}}},{"timezone","Europe/Berlin"},{"mode","test"},{"auto_authorized",false}});});
        AddAsync(accountBar,"保存明确授权绑定",async delegate{await SendFile("account",accountEdit.Text);await RefreshData();});
        AddAsync(accountBar,"暂停 / 恢复账号",async delegate{var a=Selected(accounts);if(a==null)return;var copy=json.Deserialize<Dictionary<string,object>>(json.Serialize(a));copy["paused"]=!Convert.ToBoolean(copy["paused"]);await SendFile("account",json.Serialize(copy));await RefreshData();});
        accounts.SelectionChanged+=delegate{var a=Selected(accounts);if(a!=null)accountEdit.Text=Pretty(a);};
        var queuePage=Page("视频发布队列");SplitEditor(queuePage,tasks,metaEdit);SetupGrid(tasks,"publish_task_id:发布任务ID","source_task_id:生产任务ID","product_title:商品","account_id:账号","publish_status:状态","mode:模式","test_passed:本地测试通过","error_code:错误");
        var queueBar=Bar(queuePage);Add(queueBar,"绑定文案 / 手动入队",delegate{using(var d=new OpenFileDialog{Filter="按任务ID绑定的元数据 (*.json)|*.json"}){if(d.ShowDialog()==DialogResult.OK)metaEdit.Text=File.ReadAllText(d.FileName,Encoding.UTF8);}});
        AddAsync(queueBar,"保存文案绑定",async delegate{await SendFile("metadata",metaEdit.Text);await RefreshData();});
        AddAsync(queueBar,"审核指定生产任务",async delegate{string id=Ask("填写唯一生产任务ID；请先核对视频和已有文案");if(id!=""){await Command("approve","--id",id);await RefreshData();}});
        AddAsync(queueBar,"重试明确失败",async delegate{await TaskAction("retry",tasks);});AddAsync(queueBar,"恢复暂停任务",async delegate{await TaskAction("resume",tasks);});
        Add(queueBar,"打开视频归档",delegate{OpenPath(Selected(tasks),"video_path",true);});
        tasks.SelectionChanged+=delegate{var t=Selected(tasks);if(t!=null)status.Text="所选："+S(t,"source_task_id")+" · "+S(t,"video_path");};
        metaEdit.Text="{\r\n  \"source_task_id\": \"填写真实生产任务ID\",\r\n  \"product_id\": \"用户确认的商品ID\",\r\n  \"caption\": \"粘贴已有发布文案，不重新生成\",\r\n  \"hashtags\": [],\r\n  \"target_market\": \"DE\",\r\n  \"ai_generated\": true,\r\n  \"prohibited\": false\r\n}";
        var policy=Page("发布策略");Editor(policyEdit);policyEdit.Dock=DockStyle.Fill;policy.Controls.Add(policyEdit);var policyBar=Bar(policy);Add(policyBar,"加载真实策略",delegate{if(snapshot!=null)policyEdit.Text=Pretty(snapshot["settings"]);});AddAsync(policyBar,"保存发布策略",async delegate{await SendFile("config",policyEdit.Text);await RefreshData();});
        var done=Page("已发布视频");published.Dock=DockStyle.Fill;done.Controls.Add(published);SetupGrid(published,"publish_task_id:发布任务ID","product_title:商品","account_id:账号","published_at:发布时间UTC秒","published_video_url:核验链接");
        var exception=Page("异常任务");SplitEditor(exception,errors,details);SetupGrid(errors,"publish_task_id:发布任务ID","account_id:原账号","publish_status:状态","error_code:分类","error_message:原因");details.ReadOnly=true;var errorBar=Bar(exception);AddAsync(errorBar,"核对未知发布结果",async delegate{var t=Selected(errors);if(t==null)return;details.Text=Pretty(json.DeserializeObject(await Command("reconcile","--id",S(t,"publish_task_id"))));await RefreshData();});
        AddAsync(errorBar,"导入人工核对证据",async delegate{var t=Selected(errors);if(t==null)return;using(var d=new OpenFileDialog{Filter="核对证据 (*.json)|*.json"}){if(d.ShowDialog()==DialogResult.OK){await Command("review","--id",S(t,"publish_task_id"),"--file",d.FileName);await RefreshData();}}});
        Add(errorBar,"查看异常截图",delegate{OpenPath(Selected(errors),"screenshot_path",false);});errors.SelectionChanged+=delegate{var t=Selected(errors);if(t!=null)details.Text=Pretty(t);};
        var browserPage=Page("比特浏览器设置");Editor(browserEdit);browserEdit.ReadOnly=true;browserEdit.Dock=DockStyle.Fill;browserPage.Controls.Add(browserEdit);var bb=Bar(browserPage);AddAsync(bb,"测试连接",async delegate{browserEdit.Text=await Command("health");});AddAsync(bb,"获取浏览器环境",async delegate{browserEdit.Text=Pretty(json.DeserializeObject(await Command("profiles")));});Add(bb,"配置API地址与限流",delegate{tabs.SelectedIndex=3;if(snapshot!=null)policyEdit.Text=Pretty(snapshot["settings"]);});
        var logPage=Page("运行日志");Editor(logs);logs.ReadOnly=true;logs.Dock=DockStyle.Fill;logPage.Controls.Add(logs);
        var reviewPage=Page("文案审核");SplitEditor(reviewPage,reviews,reviewCopy);reviewCopy.ReadOnly=true;SetupGrid(reviews,"source_task_id:生产任务ID","purpose:审核用途","status:审核状态","copy_hash:文案哈希");
        var reviewBar=Bar(reviewPage);
        AddAsync(reviewBar,"审核所选文案",async delegate{var r=Selected(reviews);if(r==null)return;await Command("approve-review","--id",S(r,"source_task_id"),"--purpose",S(r,"purpose"));await Command("scan","--id",S(r,"source_task_id"));await RefreshData();});
        AddAsync(reviewBar,"本地测试转正式待审核",async delegate{var t=Selected(tasks);if(t==null){MessageBox.Show("请先在发布队列选择已通过的本地测试。");return;}await Command("promote-test","--id",S(t,"publish_task_id"));await RefreshData();});
        AddAsync(reviewBar,"独立Chromium测试模式",async delegate{await SendFile("config","{\"test_browser\":\"chromium\"}");await RefreshData();});
        AddAsync(reviewBar,"比特浏览器本地测试模式",async delegate{await SendFile("config","{\"test_browser\":\"bitbrowser\"}");await RefreshData();});
        AddAsync(reviewBar,"FFmpeg环境检查",async delegate{reviewCopy.Text=await Command("preflight");});
        reviews.SelectionChanged+=delegate{var r=Selected(reviews);if(r==null||snapshot==null||!snapshot.ContainsKey("source_metadata"))return;foreach(Dictionary<string,object> m in (IEnumerable)snapshot["source_metadata"])if(S(m,"source_task_id")==S(r,"source_task_id"))reviewCopy.Text=Pretty(m);};
        status.Dock=DockStyle.Bottom;status.Height=45;status.Padding=new Padding(15,8,8,8);status.ForeColor=IosTheme.Muted;Controls.Add(status);
        timer.Interval=5000;timer.Tick+=async delegate{if(!busy)await RefreshData();};Shown+=async delegate{await RefreshData();timer.Start();};FormClosed+=delegate{timer.Stop();};
    }
    TabPage Page(string title){var p=new TabPage(title){BackColor=Color.White,Padding=new Padding(12)};tabs.TabPages.Add(p);return p;}
    FlowLayoutPanel Bar(Control p){var bar=new FlowLayoutPanel{Dock=DockStyle.Top,Height=100,WrapContents=true,Padding=new Padding(2,5,2,5),AutoScroll=true};p.Controls.Add(bar);bar.BringToFront();return bar;}
    void Add(Control p,string title,EventHandler action,bool primary=false){var b=new Button{Text=title,AutoSize=true,Height=38,Margin=new Padding(4),Padding=new Padding(8,0,8,0)};IosTheme.Button(b,primary);b.Click+=async delegate(object sender,EventArgs e){try{action(sender,e);}catch(Exception ex){MessageBox.Show(ex.Message,"运营操作未完成");}await Task.Delay(1);};p.Controls.Add(b);}
    void AddAsync(Control p,string title,Func<Task> action,bool primary=false){var b=new Button{Text=title,AutoSize=true,Height=38,Margin=new Padding(4),Padding=new Padding(8,0,8,0)};IosTheme.Button(b,primary);b.Click+=async delegate{b.Enabled=false;try{await action();}catch(Exception ex){MessageBox.Show(ex.Message,"运营操作未完成");}finally{b.Enabled=true;}};p.Controls.Add(b);}
    // Async handlers report exceptions through Command rather than crashing the WinForms loop.
    async Task<string> Command(params string[] args){
        if(!File.Exists(python))throw new Exception("请先运行 install-operations.ps1 安装独立发布依赖。");
        return await Task.Run(delegate{
            var info=new ProcessStartInfo(python,"-m operations.cli --project "+Q(root)+" "+string.Join(" ",args.Select(Q))){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8};
            using(var p=Process.Start(info)){var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();p.WaitForExit();if(p.ExitCode!=0)throw new Exception(error.Result);return output.Result;}
        });
    }
    async Task SendFile(string command,string text){var folder=Path.Combine(root,"data","operations","ui-requests");Directory.CreateDirectory(folder);var path=Path.Combine(folder,Guid.NewGuid().ToString("N")+".json");File.WriteAllText(path,text,Encoding.UTF8);try{await Command(command,"--file",path);}finally{File.Delete(path);}}
    async Task TaskAction(string command,DataGridView grid){var t=Selected(grid);if(t==null)return;try{await Command(command,"--id",S(t,"publish_task_id"));await RefreshData();}catch(Exception e){MessageBox.Show(e.Message,"任务未重试");}}
    async Task Toggle(string key){if(snapshot==null)return;var config=(Dictionary<string,object>)snapshot["settings"];var value=!Convert.ToBoolean(config[key]);if(key=="auto_publish"&&value&&MessageBox.Show("开启队列自动授权策略。测试模式仍不执行正式发布；正式路径还需账号、平台许可和逐条发布授权。","自动发布策略",MessageBoxButtons.OKCancel)!=DialogResult.OK)return;await SendFile("config",json.Serialize(new Dictionary<string,object>{{key,value}}));await RefreshData();}
    void StartWorker(){var info=new ProcessStartInfo(python,"-m operations.cli --project "+Q(root)+" worker"){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true};Process.Start(info);}
    async Task RefreshData(){if(busy)return;busy=true;try{snapshot=json.Deserialize<Dictionary<string,object>>(await Command("status"));if(snapshot.ContainsKey("review_requests"))Fill(reviews,snapshot["review_requests"]);if(!accountEdit.ContainsFocus)Fill(accounts,snapshot["accounts"]);Fill(tasks,snapshot["tasks"]);Fill(discoveries,snapshot["discoveries"]);var list=((IEnumerable)snapshot["tasks"]).Cast<Dictionary<string,object>>().ToList();Fill(published,list.Where(t=>S(t,"publish_status")=="published"));Fill(errors,list.Where(t=>new[]{"failed","publish_unknown","manual_required","paused"}.Contains(S(t,"publish_status"))));var settings=(Dictionary<string,object>)snapshot["settings"];var worker=(Dictionary<string,object>)snapshot["worker"];var counts=(Dictionary<string,object>)snapshot["counts"];overview.Text="发布任务："+list.Count+"   已发布："+S(counts,"published")+"   本地测试通过："+list.Count(t=>S(t,"test_passed")=="1")+"   待核对："+S(counts,"publish_unknown")+"\r\nWorker运行："+S(worker,"running")+"   测试模式："+S(settings,"test_mode")+"   自动检索："+S(settings,"auto_scan")+"   自动发布："+S(settings,"auto_publish");logs.Text=Pretty(snapshot["logs"]);status.Text="真实数据库已刷新 · "+DateTime.Now.ToString("HH:mm:ss")+" · 正式发布默认关闭";}catch(Exception e){status.Text=e.Message;}finally{busy=false;}}
    void SetupGrid(DataGridView g,params string[] specs){g.ReadOnly=true;g.AllowUserToAddRows=false;g.AllowUserToDeleteRows=false;g.SelectionMode=DataGridViewSelectionMode.FullRowSelect;g.MultiSelect=false;foreach(string spec in specs){var a=spec.Split(':');g.Columns.Add(a[0],a[1]);}IosTheme.Grid(g);g.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill;}
    void SplitEditor(Control parent,DataGridView grid,TextBox edit){var split=new SplitContainer{Dock=DockStyle.Fill,Orientation=Orientation.Horizontal,SplitterDistance=220};grid.Dock=DockStyle.Fill;split.Panel1.Controls.Add(grid);Editor(edit);edit.Dock=DockStyle.Fill;split.Panel2.Controls.Add(edit);parent.Controls.Add(split);}
    void Editor(TextBox e){e.Multiline=true;e.ScrollBars=ScrollBars.Both;e.WordWrap=false;e.Font=new Font("Consolas",10);e.BackColor=Color.White;}
    void Fill(DataGridView g,object values){string old=Selected(g)==null?"":S(Selected(g),g.Columns[0].Name);g.Rows.Clear();foreach(Dictionary<string,object> row in (IEnumerable)values){var cells=g.Columns.Cast<DataGridViewColumn>().Select(c=>(object)S(row,c.Name)).ToArray();int i=g.Rows.Add(cells);g.Rows[i].Tag=row;if(S(row,g.Columns[0].Name)==old)g.Rows[i].Selected=true;}}
    Dictionary<string,object> Selected(DataGridView g){return g.SelectedRows.Count==0?null:g.SelectedRows[0].Tag as Dictionary<string,object>;}
    string Pretty(object o){return json.Serialize(o);}
    string Ask(string title){using(var f=new Form{Text=title,Size=new Size(640,165),StartPosition=FormStartPosition.CenterParent}){var field=new TextBox{Left=18,Top=18,Width=580};var ok=new Button{Text="确认已审核",Left=420,Top=65,Width=170,DialogResult=DialogResult.OK};f.Controls.Add(field);f.Controls.Add(ok);f.AcceptButton=ok;return f.ShowDialog(this)==DialogResult.OK?field.Text.Trim():"";}}
    void OpenPath(Dictionary<string,object> row,string key,bool parent){if(row==null)return;string path=S(row,key);if(parent)path=Path.GetDirectoryName(path);if(string.IsNullOrEmpty(path)||(!File.Exists(path)&&!Directory.Exists(path))){MessageBox.Show("文件尚不存在。");return;}Process.Start(new ProcessStartInfo("explorer.exe",Q(path)){UseShellExecute=true});}
}
