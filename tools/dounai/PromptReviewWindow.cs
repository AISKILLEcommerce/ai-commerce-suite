using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Diagnostics;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Human-only native review surface; regular control commands cannot approve.
class PromptReviewWindow : Form {
    Process host; StreamWriter input; string session=""; JavaScriptSerializer json=new JavaScriptSerializer {MaxJsonLength=16000000};
    List<Dictionary<string,object>> rows=new List<Dictionary<string,object>>();
    Dictionary<string,object> current; int index=-1;
    Dictionary<string,string> checkedVersions=new Dictionary<string,string>();
    TextBox text=new TextBox(),comment=new TextBox(); Label status=new Label(); ListBox list=new ListBox();
    static string S(Dictionary<string,object> x,string k){return x.ContainsKey(k)&&x[k]!=null?Convert.ToString(x[k]):"";}
    public PromptReviewWindow(string root,string python) {
        Text="V3.6 · 最终提示词人工审核";Size=new Size(1180,830);MinimumSize=new Size(900,680);StartPosition=FormStartPosition.CenterParent;
        Font=new Font("Microsoft YaHei UI",10);BackColor=Color.FromArgb(246,248,252);
        status.Dock=DockStyle.Top;status.Height=80;status.Padding=new Padding(15);status.Text="只批准右侧完整最终提示词。批准不解除暂停、熔断、账号限制，也不自动启动生成。";Controls.Add(status);
        var split=new SplitContainer {Width=1120,Dock=DockStyle.Fill,SplitterDistance=245};Controls.Add(split);split.BringToFront();
        list.Dock=DockStyle.Fill;split.Panel1.Controls.Add(list);list.SelectedIndexChanged+=delegate {if(list.SelectedIndex>=0)LoadItem(list.SelectedIndex);};
        text.Multiline=true;text.ReadOnly=true;text.ScrollBars=ScrollBars.Both;text.WordWrap=true;text.Dock=DockStyle.Fill;text.Font=new Font("Microsoft YaHei UI",12);text.BackColor=Color.White;split.Panel2.Controls.Add(text);
        var bottom=new Panel {Dock=DockStyle.Bottom,Height=150};Controls.Add(bottom);bottom.BringToFront();
        comment.SetBounds(15,12,1120,45);comment.Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right;comment.Multiline=true;bottom.Controls.Add(comment);
        var bar=new FlowLayoutPanel {Left=12,Top=65,Width=1140,Height=76,Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right};bottom.Controls.Add(bar);
        Add(bar,"上一条",delegate{Select(index-1);});Add(bar,"下一条",delegate{Select(index+1);});
        Add(bar,"复制全文",delegate{if(current!=null)Clipboard.SetText(S(current,"prompt"));});Add(bar,"字号＋",delegate{text.Font=new Font(text.Font.FontFamily,Math.Min(24,text.Font.Size+1));});
        Add(bar,"字号－",delegate{text.Font=new Font(text.Font.FontFamily,Math.Max(9,text.Font.Size-1));});Add(bar,"全屏",delegate{WindowState=WindowState==FormWindowState.Maximized?FormWindowState.Normal:FormWindowState.Maximized;});
        Add(bar,"批准",delegate{Decide("approved",false);});Add(bar,"批准并下一条",delegate{Decide("approved",true);});
        Add(bar,"退回修改",delegate{Decide("revision_required",true);});Add(bar,"拒绝",delegate{Decide("rejected",true);});Add(bar,"撤回批准",delegate{Decide("invalidated",false);});Add(bar,"刷新",RefreshList);
        Add(bar,"自由稿详情与图片",ShowFree);Add(bar,"编辑自由稿",EditFree);
        Add(bar,"标记已读待批",MarkRead);Add(bar,"批准已读",ApproveRead);
        Shown+=delegate {
            try {
                host=Process.Start(new ProcessStartInfo(python,"-X utf8 \""+Path.Combine(root,"review_host.py")+"\""){WorkingDirectory=root,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,StandardOutputEncoding=Encoding.UTF8});
                input=new StreamWriter(host.StandardInput.BaseStream,new UTF8Encoding(false));
                var hello=json.Deserialize<Dictionary<string,object>>(host.StandardOutput.ReadLine());session=S(hello,"session");RefreshList();
            }catch(Exception e){MessageBox.Show(e.Message,"审核服务未启动");Close();}
        };
        FormClosed+=delegate{if(input!=null)input.Close();if(host!=null)host.Dispose();};
    }
    void Add(FlowLayoutPanel panel,string label,Action action){var b=new Button {Text=label,AutoSize=true,Height=34,BackColor=Color.White};b.Click+=delegate{try{action();}catch(Exception e){MessageBox.Show(e.Message,"未执行");}};panel.Controls.Add(b);}
    Dictionary<string,object> Call(Dictionary<string,object> request){
        request["session"]=session;input.WriteLine(json.Serialize(request));input.Flush();
        string line=host.StandardOutput.ReadLine();if(line==null)throw new Exception("审核服务已退出；未确认的操作请重新查询。");
        var r=json.Deserialize<Dictionary<string,object>>(line);if(!r.ContainsKey("ok")||!(bool)r["ok"])throw new Exception(S(r,"message"));return (Dictionary<string,object>)r["result"];
    }
    void RefreshList(){var r=Call(new Dictionary<string,object>{{"action","list"}});rows.Clear();list.Items.Clear();foreach(Dictionary<string,object> item in (IEnumerable)r["reviews"]){rows.Add(item);list.Items.Add(S(item,"state")+" · "+S(item,"job_id")+" v"+S(item,"revision"));}if(rows.Count>0)Select(Math.Max(0,Math.Min(index,rows.Count-1)));}
    void Select(int i){if(i>=0&&i<rows.Count)list.SelectedIndex=i;}
    void LoadItem(int i){
        index=i;current=Call(new Dictionary<string,object>{{"action","detail"},{"review_id",rows[i]["review_id"]}});text.Text=S(current,"prompt");text.SelectionStart=0;text.ScrollToCaret();comment.Text=S(current,"comment");
        var b=(Dictionary<string,object>)current["binding"];
        status.Text=(current.ContainsKey("free")?"自由成稿 · 原文模式    ":"")+"状态："+S(current,"state")+"  模式："+S(b,"compilation_mode")+"  版本："+S(current,"revision")+"  模型："+S(b,"model")+"\r\n完整提示词 SHA256："+S(b,"prompt_sha256")+"\r\n批准只授权此版本入队；不会启动生成或解除安全限制。";
    }
    Dictionary<string,object> Free(){
        if(current==null || !current.ContainsKey("free"))throw new Exception("请选择自由成稿。");
        return (Dictionary<string,object>)current["free"];
    }
    void ShowFree(){
        var free=Free();
        using(var dialog=new Form{Text="自由稿详情 · 参考图按上传顺序",Size=new Size(920,600),StartPosition=FormStartPosition.CenterParent}) {
            var photos=new FlowLayoutPanel{Dock=DockStyle.Top,Height=155,AutoScroll=true};
            var previewImages=new List<Image>();
            foreach(string path in (IEnumerable)free["image_paths"]) {
                var photo=new PictureBox{Width=145,Height=145,SizeMode=PictureBoxSizeMode.Zoom};
                try{using(var source=Image.FromFile(path)){photo.Image=new Bitmap(source);previewImages.Add(photo.Image);}}catch(IOException){}
                photos.Controls.Add(photo);
            }
            var material=(Dictionary<string,object>)free["material"];var record=(Dictionary<string,object>)material["record"];
            var info=new TextBox{Multiline=true,ScrollBars=ScrollBars.Vertical,ReadOnly=true,Dock=DockStyle.Fill};
            info.Text="标题 "+S(record,"title")+" · 类型 "+S(record,"video_type")+"\r\n批次 "+S(free,"batch_id")+" · 版本 "+S(free,"display_version")+
                "\r\n审核 "+S(free,"review_state")+" · 生产状态 "+S(free,"production_state")+" · 已获本版本启动授权 "+S(free,"production_authorized")+
                "\r\n公式 "+json.Serialize(material["formula"])+"\r\n校验 "+json.Serialize(material["checks"])+"\r\n版本记录 "+json.Serialize(free["versions"])+
                "\r\n德语口播\r\n"+S(record,"voiceover_de")+"\r\n"+S(record,"voiceover_zh")+"\r\n\r\n发布文案\r\n"+S(record,"caption_de")+"\r\n"+S(record,"caption_zh");
            dialog.Controls.Add(info);dialog.Controls.Add(photos);dialog.ShowDialog(this);
            foreach(var image in previewImages)image.Dispose();
        }
    }
    void EditFree(){
        var free=Free();
        if(S(free,"display_version")!=S(free,"version"))throw new Exception("历史版本只读，请打开当前版本。");
        var material=(Dictionary<string,object>)free["material"];var record=(Dictionary<string,object>)material["record"];
        using(var dialog=new Form{Text="编辑当前自由稿 · 保存后重新审核",Size=new Size(950,690),StartPosition=FormStartPosition.CenterParent}) {
            var editor=new TextBox{Multiline=true,ScrollBars=ScrollBars.Both,Dock=DockStyle.Fill,Text=S(current,"prompt")};
            var footer=new Panel{Dock=DockStyle.Bottom,Height=135};
            var voice=new TextBox{Left=12,Top=27,Width=890,Height=56,Multiline=true,Text=S(record,"voiceover_de"),Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right};
            footer.Controls.Add(new Label{Left=12,Top=5,Width=530,Text="实际德语口播。请与提示词口播区保持一致。"});footer.Controls.Add(voice);
            var save=new Button{Text="保存新版本",Left=12,Top=92,Width=135,DialogResult=DialogResult.OK};footer.Controls.Add(save);
            dialog.Controls.Add(editor);dialog.Controls.Add(footer);
            if(dialog.ShowDialog(this)==DialogResult.OK){
                Call(new Dictionary<string,object>{{"action","revise_free"},{"review_id",current["review_id"]},{"binding_sha256",current["binding_sha256"]},{"prompt",editor.Text},{"voiceover_de",voice.Text},{"comment",comment.Text}});
                index=int.MaxValue;RefreshList();
            }
        }
    }
    void MarkRead(){
        var free=Free();
        if(S(free,"display_version")!=S(free,"version")||S(current,"state")!="pending_review")throw new Exception("只能标记当前待审版本。");
        checkedVersions[S(current,"review_id")]=S(current,"binding_sha256");
        MessageBox.Show("已标记这一个版本已读。待确认的已读版本："+checkedVersions.Count);
    }
    void ApproveRead(){
        if(checkedVersions.Count==0)return;
        if(MessageBox.Show("确认批准已逐条查看全文的 "+checkedVersions.Count+" 个版本？本操作不会启动生产。","人工批量批准",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;
        var items=new List<Dictionary<string,object>>();
        foreach(var pair in checkedVersions)items.Add(new Dictionary<string,object>{{"review_id",pair.Key},{"binding_sha256",pair.Value}});
        var result=Call(new Dictionary<string,object>{{"action","approve_selected"},{"items",items}});
        checkedVersions.Clear();RefreshList();MessageBox.Show(json.Serialize(result),"批量审核结果");
    }
    void Decide(string state,bool next){
        if(current==null)return;
        if(state=="approved"&&MessageBox.Show("我已阅读完整最终提示词，确认此版本可用于视频生产。","明确人工批准",MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes)return;
        if(state!="approved"&&String.IsNullOrWhiteSpace(comment.Text))throw new Exception("请填写具体退回、拒绝或撤回原因。");
        var r=Call(new Dictionary<string,object>{{"action","decision"},{"review_id",current["review_id"]},{"binding_sha256",current["binding_sha256"]},{"state",state},{"comment",comment.Text}});
        if(r.ContainsKey("enqueue_error"))MessageBox.Show("审核已记录，但未能入队："+S(r,"enqueue_error"),"入队仍需处理");
        int target=index+(next?1:0);RefreshList();Select(Math.Min(target,rows.Count-1));
    }
}
