using System;
using System.Linq;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Reflection;
using System.Windows.Forms;
using System.Collections.Generic;

// Presentation only. No files, API clients, queue changes or worker lifecycle.
static class IosTheme {
    public static readonly Color Ink=Color.FromArgb(28,32,42),Muted=Color.FromArgb(111,119,135),Blue=Color.FromArgb(0,106,245),Canvas=Color.FromArgb(245,247,251);
    static readonly Font Body=new Font("Microsoft YaHei UI",10F),Small=new Font("Microsoft YaHei UI",9F),Strong=new Font("Microsoft YaHei UI",10F,FontStyle.Bold);
    static ToolTip tips=new ToolTip {AutoPopDelay=16000,InitialDelay=650,ReshowDelay=200};
    public static GraphicsPath Round(RectangleF r,float radius) {
        float d=Math.Min(radius*2,Math.Min(r.Width,r.Height));var p=new GraphicsPath();if(d<=0)return p;
        p.AddArc(r.X,r.Y,d,d,180,90);p.AddArc(r.Right-d,r.Y,d,d,270,90);p.AddArc(r.Right-d,r.Bottom-d,d,d,0,90);p.AddArc(r.X,r.Bottom-d,d,d,90,90);p.CloseFigure();return p;
    }
    static void Buffer(Control c){typeof(Control).GetProperty("DoubleBuffered",BindingFlags.Instance|BindingFlags.NonPublic).SetValue(c,true,null);}
    static void Frame(Form f) {
        f.SuspendLayout();f.Font=Body;f.BackColor=Canvas;Buffer(f);
        Rectangle area=Screen.FromControl(f).WorkingArea;
        f.Size=new Size(Math.Min(1260,Math.Max(1000,area.Width-56)),Math.Min(850,Math.Max(650,area.Height-48)));
        f.MinimumSize=new Size(1000,650);
        f.Paint+=delegate(object sender,PaintEventArgs e){
            if(f.ClientSize.Width<1||f.ClientSize.Height<1)return;
            using(var b=new LinearGradientBrush(f.ClientRectangle,Color.FromArgb(248,250,254),Color.FromArgb(239,243,250),75f))e.Graphics.FillRectangle(b,f.ClientRectangle);
        };
    }
    public static void Button(Button b,bool primary=false,bool tinted=false) {
        b.AutoSize=false;b.FlatStyle=FlatStyle.Flat;b.FlatAppearance.BorderSize=0;b.UseVisualStyleBackColor=false;
        b.BackColor=primary?Blue:tinted?Color.FromArgb(233,239,255):Color.White;b.ForeColor=primary?Color.White:tinted?Color.FromArgb(71,83,177):Ink;b.Font=Strong;b.Cursor=Cursors.Hand;
        b.Height=40;b.Width=Math.Max(b.Width,TextRenderer.MeasureText(b.Text,Strong).Width+34);b.Margin=new Padding(5,6,5,6);b.AccessibleName=b.Text;
        bool hover=false,down=false;
        Action shape=delegate {if(b.Width>0&&b.Height>0){var old=b.Region;using(var path=Round(new RectangleF(0,0,b.Width,b.Height),b.Height/2f))b.Region=new Region(path);if(old!=null)old.Dispose();}};
        b.Resize+=delegate {shape();};shape();
        b.MouseEnter+=delegate {hover=true;b.Invalidate();};b.MouseLeave+=delegate {hover=false;down=false;b.Invalidate();};b.MouseDown+=delegate {down=true;b.Invalidate();};b.MouseUp+=delegate {down=false;b.Invalidate();};b.GotFocus+=delegate {b.Invalidate();};b.LostFocus+=delegate {b.Invalidate();};
        b.Paint+=delegate(object sender,PaintEventArgs e){
            e.Graphics.SmoothingMode=SmoothingMode.AntiAlias;var r=new Rectangle(0,0,b.Width-1,b.Height-1);
            Color baseColor=!b.Enabled?Color.FromArgb(239,241,245):down?Color.FromArgb(213,225,247):hover?(primary?Color.FromArgb(0,94,226):Color.FromArgb(237,243,255)):b.BackColor;
            if(primary&&down)baseColor=Color.FromArgb(0,80,205);
            using(var path=Round(r,b.Height/2f)){
                using(var fill=new LinearGradientBrush(r,primary&&b.Enabled?ControlPaint.Light(baseColor,.1f):baseColor,baseColor,90f))e.Graphics.FillPath(fill,path);
                using(var pen=new Pen(b.Focused?Color.FromArgb(80,Blue):primary?Color.FromArgb(0,95,226):Color.FromArgb(223,229,239),b.Focused?2f:1f))e.Graphics.DrawPath(pen,path);
            }
            TextRenderer.DrawText(e.Graphics,b.Text,b.Font,r,b.Enabled?b.ForeColor:Color.FromArgb(163,170,182),TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter|TextFormatFlags.EndEllipsis);
        };
    }
    static void LabelStyle(Label l,bool title=false){l.BackColor=Color.Transparent;l.ForeColor=title?Ink:Muted;l.Font=title?Strong:Small;l.AutoEllipsis=true;tips.SetToolTip(l,l.Text);l.TextChanged+=delegate {tips.SetToolTip(l,l.Text);};}
    public static void Grid(DataGridView g){
        Buffer(g);g.BorderStyle=BorderStyle.None;g.BackgroundColor=Color.White;g.GridColor=Color.FromArgb(236,239,245);g.CellBorderStyle=DataGridViewCellBorderStyle.None;g.AdvancedCellBorderStyle.All=DataGridViewAdvancedCellBorderStyle.None;
        g.ColumnHeadersBorderStyle=DataGridViewHeaderBorderStyle.None;g.EnableHeadersVisualStyles=false;g.ColumnHeadersHeightSizeMode=DataGridViewColumnHeadersHeightSizeMode.DisableResizing;g.ColumnHeadersHeight=43;
        g.ColumnHeadersDefaultCellStyle=new DataGridViewCellStyle {BackColor=Color.FromArgb(247,249,252),ForeColor=Muted,Font=Strong,Padding=new Padding(10,0,6,0),SelectionBackColor=Color.FromArgb(247,249,252)};
        g.DefaultCellStyle=new DataGridViewCellStyle {BackColor=Color.White,ForeColor=Ink,Font=Body,SelectionBackColor=Color.FromArgb(232,240,255),SelectionForeColor=Color.FromArgb(24,62,118),Padding=new Padding(10,0,6,0)};
        g.AlternatingRowsDefaultCellStyle.BackColor=Color.FromArgb(251,252,254);g.RowTemplate.Height=43;g.RowHeadersVisible=false;g.RowHeadersBorderStyle=DataGridViewHeaderBorderStyle.None;g.AllowUserToResizeRows=false;
        g.CellPainting+=delegate(object sender,DataGridViewCellPaintingEventArgs e){
            if(e.RowIndex<0||e.ColumnIndex<0)return;
            if(g.Columns[e.ColumnIndex].Name!="state"){
                e.Paint(e.CellBounds,DataGridViewPaintParts.All&~DataGridViewPaintParts.Border&~DataGridViewPaintParts.Focus);
                using(var line=new Pen(Color.FromArgb(235,239,246)))e.Graphics.DrawLine(line,e.CellBounds.Left,e.CellBounds.Bottom-1,e.CellBounds.Right,e.CellBounds.Bottom-1);
                e.Handled=true;return;
            }
            string text=Convert.ToString(e.FormattedValue);if(String.IsNullOrEmpty(text))return;
            e.Paint(e.CellBounds,DataGridViewPaintParts.Background);e.Graphics.SmoothingMode=SmoothingMode.AntiAlias;
            using(var line=new Pen(Color.FromArgb(235,239,246)))e.Graphics.DrawLine(line,e.CellBounds.Left,e.CellBounds.Bottom-1,e.CellBounds.Right,e.CellBounds.Bottom-1);
            Color ink=Color.FromArgb(49,104,196),fill=Color.FromArgb(233,241,255);
            if(text.Contains("归档")){ink=Color.FromArgb(28,129,86);fill=Color.FromArgb(229,246,237);}else if(text.Contains("失败")||text.Contains("核验")){ink=Color.FromArgb(191,68,66);fill=Color.FromArgb(255,236,234);}else if(text.Contains("核对")||text.Contains("暂停")){ink=Color.FromArgb(163,112,29);fill=Color.FromArgb(255,245,219);}
            var badge=new Rectangle(e.CellBounds.X+10,e.CellBounds.Y+(e.CellBounds.Height-25)/2,Math.Min(e.CellBounds.Width-18,TextRenderer.MeasureText(text,Small).Width+16),25);
            using(var path=Round(badge,12))using(var brush=new SolidBrush(fill))e.Graphics.FillPath(brush,path);
            TextRenderer.DrawText(e.Graphics,text,Small,badge,ink,TextFormatFlags.HorizontalCenter|TextFormatFlags.VerticalCenter|TextFormatFlags.EndEllipsis);e.Handled=true;
        };
    }
    static void Editor(TextBox box,bool code){box.BorderStyle=BorderStyle.None;box.BackColor=Color.White;box.ForeColor=Ink;box.Font=code?new Font("Consolas",10F):Body;}
    static void Input(Control input){
        if(input.Parent==null)return;var parent=input.Parent;int index=parent.Controls.GetChildIndex(input);var shell=new IosSurface {Radius=16,SurfaceColor=Color.FromArgb(245,247,251),Margin=new Padding(5,6,5,6)};
        shell.Size=new Size(input.Width+24,38);shell.TabIndex=input.TabIndex;input.Parent=shell;input.Dock=DockStyle.None;
        if(input is TextBox){var t=(TextBox)input;t.BorderStyle=BorderStyle.None;t.BackColor=Color.FromArgb(245,247,251);t.Font=Body;t.SetBounds(12,9,shell.Width-24,24);}
        else {input.SetBounds(10,6,shell.Width-20,28);input.BackColor=Color.FromArgb(245,247,251);var combo=input as ComboBox;if(combo!=null)combo.FlatStyle=FlatStyle.Flat;var number=input as NumericUpDown;if(number!=null)number.BorderStyle=BorderStyle.None;}
        parent.Controls.Add(shell);parent.Controls.SetChildIndex(shell,index);
    }
    static IosSurface Card(Control parent){var p=new IosSurface {Radius=22};parent.Controls.Add(p);return p;}
    static Label Caption(Control parent,string text){var label=new Label{Text=text,AutoSize=false};LabelStyle(label,true);parent.Controls.Add(label);return label;}
    public static void Task(Form form,DataGridView grid,TextBox details,Label connection,Label footer,Button historyButton){
        Frame(form);var originals=form.Controls.Cast<Control>().ToList();var buttons=originals.OfType<Button>().ToDictionary(b=>b.Text);
        var labels=originals.OfType<Label>().Where(l=>l!=connection&&l!=footer).ToList();
        Label heading=labels[0],hint=labels[1];heading.Text="视频工作台";heading.Font=new Font(Body.FontFamily,25,FontStyle.Bold);heading.ForeColor=Ink;heading.BackColor=Color.Transparent;
        hint.Text="商品事实  /  创意计划  /  动态分镜  /  视频生成  /  下载归档";LabelStyle(hint);hint.Font=new Font(Body.FontFamily,10F);LabelStyle(connection);connection.Font=new Font(Body.FontFamily,10F);LabelStyle(footer);
        var connectionCard=Card(form);connectionCard.Radius=16;connectionCard.SurfaceColor=Color.FromArgb(241,247,253);connection.Parent=connectionCard;
        var toolbar=Card(form);toolbar.Radius=23;var queue=Card(form);var detail=Card(form);var queueTitle=Caption(queue,"待办队列 · 自动清理已归档");var detailTitle=Caption(detail,"任务详情");
        historyButton.Parent=queue;Button(historyButton,false,true);
        historyButton.TextChanged+=delegate {queueTitle.Text=historyButton.Text.StartsWith("返回")?"已归档历史 · 文件全部保留":"待办队列 · 自动清理已归档";};
        var headerActions=new[]{"稿件与成片","账号资源池","自动化运营","历史创意维护"};
        var actionNames=new[]{"新建自由创作","检查连接","开始／继续","暂停调度","打开归档","关联远端任务","重试所选","素材质量与预览","人工确认恢复熔断"};
        foreach(var pair in buttons){Button(pair.Value,pair.Key=="开始／继续"||pair.Key=="自动批次",headerActions.Contains(pair.Key));}
        foreach(string n in actionNames)buttons[n].Parent=toolbar;
        grid.Parent=queue;grid.Anchor=AnchorStyles.None;grid.Dock=DockStyle.None;Grid(grid);
        grid.Columns["title"].FillWeight=36;grid.Columns["state"].FillWeight=13;grid.Columns["remote"].FillWeight=23;grid.Columns["error"].FillWeight=28;
        details.Parent=detail;details.Anchor=AnchorStyles.None;Editor(details,false);
        Action layout=delegate {
            int w=form.ClientSize.Width,h=form.ClientSize.Height;
            int headerGap=10,headerWidth=Math.Min(172,(w-300-headerGap*(headerActions.Length-1))/headerActions.Length);
            int headerLeft=w-32-headerWidth*headerActions.Length-headerGap*(headerActions.Length-1);
            heading.SetBounds(32,22,headerLeft-44,46);hint.SetBounds(34,77,w-68,26);
            for(int i=0;i<headerActions.Length;i++)
                buttons[headerActions[i]].SetBounds(headerLeft+i*(headerWidth+headerGap),34,headerWidth,43);
            connectionCard.SetBounds(29,109,w-58,37);connection.SetBounds(16,7,connectionCard.Width-32,24);
            toolbar.SetBounds(28,160,w-56,65);int gap=5,bw=(toolbar.Width-24-gap*(actionNames.Length-1))/actionNames.Length;
            for(int i=0;i<actionNames.Length;i++)buttons[actionNames[i]].SetBounds(12+i*(bw+gap),12,bw,41);
            int qh=Math.Max(145,h-402);queue.SetBounds(28,242,w-56,qh);queueTitle.SetBounds(20,12,320,26);historyButton.SetBounds(queue.Width-240,8,220,34);grid.SetBounds(12,51,queue.Width-24,queue.Height-63);
            detail.SetBounds(28,queue.Bottom+14,w-56,99);detailTitle.SetBounds(20,10,200,22);details.SetBounds(20,37,detail.Width-40,51);
            footer.Anchor=AnchorStyles.None;footer.SetBounds(33,h-39,Math.Max(260,w-420),27);buttons["自动批次"].Anchor=buttons["按商品日期整理"].Anchor=AnchorStyles.None;buttons["自动批次"].SetBounds(w-373,h-43,145,35);buttons["按商品日期整理"].SetBounds(w-217,h-43,184,35);
        };form.Resize+=delegate {layout();};layout();form.ResumeLayout(true);
    }
    public static void Diversity(Form form,TabControl tabs,Label status,DataGridView styles,DataGridView plans,TextBox report,TextBox config,TextBox quotas,TextBox search,ComboBox category,ComboBox mode,ComboBox actor,NumericUpDown seed){
        Frame(form);var heading=new Label{Text="创意与多样性管理",Font=new Font(Body.FontFamily,25,FontStyle.Bold),ForeColor=Ink,BackColor=Color.Transparent};form.Controls.Add(heading);
        var subtitle=new Label{Text="SSEU V3 · 商品事实、生活事件、动态分镜与生成前规则检查"};LabelStyle(subtitle);subtitle.Font=new Font(Body.FontFamily,10F);form.Controls.Add(subtitle);
        var badge=Card(form);badge.Radius=17;badge.SurfaceColor=Color.FromArgb(237,244,255);var badgeText=new Label{Text="本地创作  ·  离线检测",TextAlign=ContentAlignment.MiddleCenter,ForeColor=Blue,Font=Strong,BackColor=Color.Transparent};badge.Controls.Add(badgeText);
        var navigation=new IosSegments(tabs);form.Controls.Add(navigation);var viewport=Card(form);viewport.Radius=22;tabs.Parent=viewport;tabs.Dock=DockStyle.None;tabs.Anchor=AnchorStyles.None;
        tabs.Appearance=TabAppearance.FlatButtons;tabs.SizeMode=TabSizeMode.Fixed;tabs.ItemSize=new Size(140,24);tabs.Padding=new Point(0,0);
        foreach(TabPage page in tabs.TabPages){
            page.BackColor=Color.White;page.Padding=new Padding(14,8,14,10);
            foreach(Control c in page.Controls.Cast<Control>().ToArray()){
                var flow=c as FlowLayoutPanel;if(flow!=null){flow.BackColor=Color.White;flow.Padding=new Padding(3,2,3,6);flow.Height=64;flow.WrapContents=true;
                    foreach(Control child in flow.Controls.Cast<Control>().ToArray()){
                        var button=child as Button;if(button!=null)Button(button,new[]{"保存参数库","生成／恢复计划","检测历史及批内重复"}.Contains(button.Text));
                        var label=child as Label;if(label!=null){LabelStyle(label);label.Margin=new Padding(8,17,2,0);}
                    }
                    flow.SizeChanged+=delegate {ResizeToolbar(flow);};
                }
                var buttonC=c as Button;if(buttonC!=null){Button(buttonC,true);buttonC.Height=42;}
                var labelC=c as Label;if(labelC!=null){LabelStyle(labelC);labelC.Padding=new Padding(8,10,8,5);labelC.Height=54;}
            }
        }
        foreach(var c in new Control[]{search,category,mode,actor,seed})Input(c);
        foreach(TabPage page in tabs.TabPages)foreach(var flow in page.Controls.OfType<FlowLayoutPanel>())ResizeToolbar(flow);
        Grid(styles);Grid(plans);styles.RowTemplate.Height=41;plans.RowTemplate.Height=43;
        var headers=new Dictionary<string,string>{{"id","参数编号"},{"category","分类"},{"name","名称"},{"description","描述"},{"prompt","生成约束"},{"negative_prompt","避免内容"},{"weight","权重"},{"enabled","启用"},{"version","版本"},{"family","参数家族"}};
        foreach(DataGridViewColumn c in styles.Columns)if(headers.ContainsKey(c.Name))c.HeaderText=headers[c.Name];
        Editor(report,true);Editor(config,true);Editor(quotas,false);quotas.BackColor=Color.FromArgb(248,250,254);quotas.Height=96;
        var reportPage=report.Parent;int reportIndex=reportPage.Controls.GetChildIndex(report);var reportCard=new Panel {Dock=DockStyle.Fill,BackColor=Color.White,Padding=new Padding(12,42,12,12)};
        report.Parent=reportCard;report.Dock=DockStyle.Fill;var reportTitle=new Label {Text="检测报告",Font=Strong,ForeColor=Ink,BackColor=Color.White,Location=new Point(12,9),Size=new Size(220,26)};reportCard.Controls.Add(reportTitle);reportPage.Controls.Add(reportCard);reportPage.Controls.SetChildIndex(reportCard,reportIndex);
        var statusCard=Card(form);status.Dock=DockStyle.None;status.Parent=statusCard;LabelStyle(status);status.Font=Small;statusCard.Radius=17;
        Action layout=delegate {
            int w=form.ClientSize.Width,h=form.ClientSize.Height;heading.SetBounds(32,22,w-340,46);subtitle.SetBounds(34,77,w-350,28);badge.SetBounds(w-254,36,220,38);badgeText.SetBounds(4,4,212,30);
            navigation.SetBounds(30,119,w-60,52);viewport.SetBounds(28,187,w-56,Math.Max(320,h-259));
            // Crop only the old tab strip; retain the original TabControl/pages/events.
            tabs.SetBounds(-4,-31,viewport.Width+8,viewport.Height+36);
            statusCard.SetBounds(28,h-57,w-56,42);status.SetBounds(14,9,statusCard.Width-28,27);
        };form.Resize+=delegate {layout();};layout();form.ResumeLayout(true);
    }
    static void ResizeToolbar(FlowLayoutPanel flow){
        if(flow.ClientSize.Width<1)return;int used=flow.Padding.Left,maxRows=1,rowHeight=52;
        foreach(Control c in flow.Controls){int width=c.Width+c.Margin.Horizontal;if(used+width>flow.ClientSize.Width-flow.Padding.Right){maxRows++;used=flow.Padding.Left;}used+=width;}
        int wanted=Math.Max(62,maxRows*rowHeight+flow.Padding.Vertical);if(flow.Height!=wanted)flow.Height=wanted;
    }
}

class IosSurface : Panel {
    public int Radius=22;public Color SurfaceColor=Color.White;
    public IosSurface(){SetStyle(ControlStyles.UserPaint|ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.SupportsTransparentBackColor,true);BackColor=Color.Transparent;}
    protected override void OnSizeChanged(EventArgs e){base.OnSizeChanged(e);if(Width>0&&Height>0){var previous=Region;using(var path=IosTheme.Round(new RectangleF(0,0,Width,Height),Radius))Region=new Region(path);if(previous!=null)previous.Dispose();}}
    protected override void OnPaint(PaintEventArgs e){
        base.OnPaint(e);if(Width<4||Height<4)return;e.Graphics.SmoothingMode=SmoothingMode.AntiAlias;
        var r=new Rectangle(1,1,Width-3,Height-4);
        using(var shadow=IosTheme.Round(new RectangleF(2,3,Width-5,Height-5),Radius))using(var brush=new SolidBrush(Color.FromArgb(10,55,75,115)))e.Graphics.FillPath(brush,shadow);
        using(var p=IosTheme.Round(r,Radius)){
            using(var b=new LinearGradientBrush(r,Color.FromArgb(255,SurfaceColor),SurfaceColor,90f))e.Graphics.FillPath(b,p);
            using(var pen=new Pen(Color.FromArgb(224,230,240)))e.Graphics.DrawPath(pen,p);
        }
    }
}
class IosSegments : Panel {
    readonly TabControl tabs;readonly List<Button> buttons=new List<Button>();
    public IosSegments(TabControl target){
        tabs=target;SetStyle(ControlStyles.UserPaint|ControlStyles.AllPaintingInWmPaint|ControlStyles.OptimizedDoubleBuffer|ControlStyles.SupportsTransparentBackColor,true);BackColor=Color.Transparent;
        for(int i=0;i<tabs.TabCount;i++){int index=i;var b=new Button{Text=tabs.TabPages[i].Text,Width=150,Height=40};IosTheme.Button(b);b.Click+=delegate {tabs.SelectedIndex=index;};buttons.Add(b);Controls.Add(b);}
        tabs.SelectedIndexChanged+=delegate {UpdateSelection();};Resize+=delegate {int width=(Width-12)/buttons.Count;for(int i=0;i<buttons.Count;i++)buttons[i].SetBounds(6+i*width,6,width-2,Height-12);};UpdateSelection();
    }
    void UpdateSelection(){int selected=Math.Max(0,tabs.SelectedIndex);for(int i=0;i<buttons.Count;i++){buttons[i].BackColor=i==selected?Color.White:Color.FromArgb(236,240,247);buttons[i].ForeColor=i==selected?IosTheme.Blue:IosTheme.Muted;buttons[i].Invalidate();}}
    protected override void OnPaint(PaintEventArgs e){base.OnPaint(e);e.Graphics.SmoothingMode=SmoothingMode.AntiAlias;using(var path=IosTheme.Round(new RectangleF(0,0,Width-1,Height-1),25))using(var b=new SolidBrush(Color.FromArgb(232,237,246)))e.Graphics.FillPath(b,path);}
}
