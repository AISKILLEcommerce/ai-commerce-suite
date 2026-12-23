using System;
using System.IO;
using System.Drawing;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class ProductionStrategyPanel : UserControl {
    ComboBox mode=new ComboBox(),fixedType=new ComboBox(),unit=new ComboBox(),compiler=new ComboBox();
    CheckedListBox allowed=new CheckedListBox();DataGridView quota=new DataGridView();
    NumericUpDown shotCount=new NumericUpDown();CheckBox lockCount=new CheckBox(),singlePosition=new CheckBox();
    string root;JavaScriptSerializer json=new JavaScriptSerializer();
    static string[] ids={"pain_solution","product_showcase","spoken_recommendation","organic_seeding","daily_life","emotional_resonance","price_incentive","first_person_pov","visual_impact","gift_recommendation","qa_interaction","multi_scene_mix"};
    static string[] names={"痛点解决型","产品展示型","口播推荐型","好物种草型","日常生活型","情绪共鸣型","价格刺激型","第一人称型","视觉冲击型","礼物推荐型","问答互动型","多场景混剪型"};
    public ProductionStrategyPanel(string path){
        root=path;Dock=DockStyle.Fill;AutoScroll=true;Font=new Font("Microsoft YaHei UI",10);
        var flow=new FlowLayoutPanel {Dock=DockStyle.Top,Height=110,WrapContents=true};Controls.Add(flow);
        flow.Controls.Add(new Label {Text="批次类型策略",AutoSize=true});Combo(flow,mode,new[]{"auto_balanced","fixed_type","allowed_types","custom_quota"});
        flow.Controls.Add(new Label {Text="固定类型",AutoSize=true});Combo(flow,fixedType,names);
        flow.Controls.Add(new Label {Text="配额单位",AutoSize=true});Combo(flow,unit,new[]{"count","percent","weight"});
        flow.Controls.Add(new Label {Text="提示词模式",AutoSize=true});Combo(flow,compiler,new[]{"optimized","original","compact"});
        lockCount.Text="锁定镜头数";lockCount.Width=120;flow.Controls.Add(lockCount);shotCount.Minimum=1;shotCount.Maximum=8;shotCount.Value=3;flow.Controls.Add(shotCount);
        singlePosition.Text="明确锁定同一机位";singlePosition.Width=180;flow.Controls.Add(singlePosition);
        Add(flow,"保存策略预设",Save);Add(flow,"载入策略预设",LoadPreset);
        var body=new SplitContainer {Dock=DockStyle.Fill,Width=1000,SplitterDistance=320};Controls.Add(body);body.BringToFront();
        allowed.Dock=DockStyle.Fill;allowed.Items.AddRange(names);body.Panel1.Controls.Add(allowed);
        quota.Dock=DockStyle.Fill;quota.AllowUserToAddRows=false;quota.AllowUserToDeleteRows=false;quota.RowHeadersVisible=false;quota.AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.Fill;body.Panel2.Controls.Add(quota);quota.Columns.Add("type","视频类型");quota.Columns[0].ReadOnly=true;quota.Columns.Add("value","数量／百分比／权重");for(int i=0;i<ids.Length;i++)quota.Rows.Add(names[i],"0");
        var note=new Label {Dock=DockStyle.Bottom,Height=95,Padding=new Padding(12),Text="固定类型、限定类型不会套用至少5种类型的规则。百分比合计须为100，数量合计须等于商品数量。\r\n价格、礼物类型仍需真实依据。参数冲突停止规划，不静默换类型。\r\n最终完整提示词必须由人工审核；不能关闭。保存的预设不包含商品、assignment、脚本或批准记录。"};Controls.Add(note);note.BringToFront();
    }
    void Combo(FlowLayoutPanel flow,ComboBox box,string[] values){box.DropDownStyle=ComboBoxStyle.DropDownList;box.Width=160;box.Items.AddRange(values);box.SelectedIndex=0;flow.Controls.Add(box);}
    void Add(FlowLayoutPanel p,string text,Action a){var b=new Button {Text=text,AutoSize=true};b.Click+=delegate{try{a();}catch(Exception e){MessageBox.Show(e.Message);}};p.Controls.Add(b);}
    public Dictionary<string,object> Strategy(){
        var selected=new List<string>();foreach(int i in allowed.CheckedIndices)selected.Add(ids[i]);var q=new Dictionary<string,object>();
        foreach(DataGridViewRow row in quota.Rows){double value;if(!Double.TryParse(Convert.ToString(row.Cells[1].Value),out value)||Double.IsNaN(value)||Double.IsInfinity(value)||value<0)throw new Exception("配额必须为有限非负数");if(value>0)q[ids[row.Index]]=value;}
        return new Dictionary<string,object>{{"strategy_version",2},{"type_mode",Convert.ToString(mode.SelectedItem)},{"fixed_video_type",ids[fixedType.SelectedIndex]},{"allowed_video_types",selected},{"quota_unit",Convert.ToString(unit.SelectedItem)},{"video_type_quotas",q},{"compilation_mode",Convert.ToString(compiler.SelectedItem)},{"strict_execution",true},{"quality_first",true},{"shot_planning_mode","narrative_first"},{"human_prompt_review_required",true}};
    }
    public Dictionary<string,object> ShotConstraints(){var d=new Dictionary<string,object>();if(lockCount.Checked)d["locked_count"]=(int)shotCount.Value;if(singlePosition.Checked)d["single_position"]=true;return d;}
    void Save(){using(var d=new SaveFileDialog {Filter="策略预设 (*.json)|*.json",FileName="生产策略预设.json",InitialDirectory=root})if(d.ShowDialog()==DialogResult.OK)File.WriteAllText(d.FileName,json.Serialize(new Dictionary<string,object>{{"production_strategy",Strategy()},{"shot_constraints",ShotConstraints()}}),new System.Text.UTF8Encoding(false));}
    void LoadPreset(){using(var d=new OpenFileDialog {Filter="策略预设 (*.json)|*.json"})if(d.ShowDialog()==DialogResult.OK){var obj=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(d.FileName));var s=(Dictionary<string,object>)obj["production_strategy"];
        mode.SelectedItem=Convert.ToString(s["type_mode"]);fixedType.SelectedIndex=Array.IndexOf(ids,Convert.ToString(s["fixed_video_type"]));unit.SelectedItem=Convert.ToString(s["quota_unit"]);compiler.SelectedItem=Convert.ToString(s["compilation_mode"]);
        if(mode.SelectedIndex<0||fixedType.SelectedIndex<0||unit.SelectedIndex<0||compiler.SelectedIndex<0)throw new Exception("预设枚举无效");
        for(int i=0;i<ids.Length;i++){allowed.SetItemChecked(i,false);quota.Rows[i].Cells[1].Value="0";}foreach(object v in (IEnumerable)s["allowed_video_types"]){int i=Array.IndexOf(ids,Convert.ToString(v));if(i<0)throw new Exception("未知允许类型");allowed.SetItemChecked(i,true);}
        foreach(var pair in (Dictionary<string,object>)s["video_type_quotas"]){int i=Array.IndexOf(ids,pair.Key);if(i<0)throw new Exception("未知配额类型");quota.Rows[i].Cells[1].Value=Convert.ToString(pair.Value);}
        lockCount.Checked=false;singlePosition.Checked=false;if(obj.ContainsKey("shot_constraints")){var x=(Dictionary<string,object>)obj["shot_constraints"];if(x.ContainsKey("locked_count")){shotCount.Value=Convert.ToDecimal(x["locked_count"]);lockCount.Checked=true;}if(x.ContainsKey("single_position"))singlePosition.Checked=Convert.ToBoolean(x["single_position"]);}
    }}
}
