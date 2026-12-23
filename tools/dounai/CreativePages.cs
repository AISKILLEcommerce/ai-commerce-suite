using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Collections;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Editors are hosted by DiversityWindow; all validation stays in the shared offline CLI.
class CreativePages {
    readonly string root;readonly Func<string[],Task<string>> command;readonly Action<string> status;
    readonly JavaScriptSerializer json=new JavaScriptSerializer{MaxJsonLength=16000000};
    public ComboBox Preset=new ComboBox();
    public CreativePages(string project,Func<string[],Task<string>> run,Action<string> notify){root=project;command=run;status=notify;}
    static Button AddButton(FlowLayoutPanel bar,string name,EventHandler action){var b=new Button{Text=name,Width=128,Height=38};IosTheme.Button(b);bar.Controls.Add(b);b.Click+=action;return b;}
    string Temp(string name,object data){string p=Path.Combine(root,"data","creative-ui",name+".json");Directory.CreateDirectory(Path.GetDirectoryName(p));File.WriteAllText(p,json.Serialize(data),Encoding.UTF8);return p;}
    public TabPage JsonPage(string title,string load,string save){
        var page=new TabPage(title){BackColor=Color.White};var bar=new FlowLayoutPanel{Dock=DockStyle.Top,Height=62};var editor=new TextBox{Dock=DockStyle.Fill,Multiline=true,ScrollBars=ScrollBars.Both,WordWrap=false,Font=new Font("Consolas",10),Text="{}"};
        page.Controls.Add(editor);page.Controls.Add(bar);bar.BringToFront();
        AddButton(bar,"读取当前资料",async delegate {try{editor.Text=await command(new[]{load});status(title+"：已读取，未修改任务。");}catch(Exception e){status(e.Message);}});
        if(save!="")AddButton(bar,"保存并校验",async delegate {try{var value=json.DeserializeObject(editor.Text);status(await command(new[]{save,Temp(title,value)}));}catch(Exception e){status(e.Message);}});
        AddButton(bar,"导入 JSON",delegate {using(var d=new OpenFileDialog{Filter="JSON (*.json)|*.json"})if(d.ShowDialog()==DialogResult.OK)editor.Text=File.ReadAllText(d.FileName,Encoding.UTF8);});
        AddButton(bar,"导出 JSON",delegate {using(var d=new SaveFileDialog{Filter="JSON (*.json)|*.json",FileName=title+".json"})if(d.ShowDialog()==DialogResult.OK)File.WriteAllText(d.FileName,editor.Text,Encoding.UTF8);});
        if(title=="人物与内容配额"){
            Preset.DropDownStyle=ComboBoxStyle.DropDownList;Preset.Width=140;Preset.Items.AddRange(new object[]{"mixed","no_actor","creator","pov","commercial","custom"});Preset.SelectedIndex=0;bar.Controls.Add(Preset);
            AddButton(bar,"载入可编辑预设",async delegate {try{var data=json.Deserialize<Dictionary<string,object>>(await command(new[]{"creative-library"}));var cfg=(Dictionary<string,object>)data["profiles"];string key=Convert.ToString(Preset.SelectedItem);cfg["default_preset"]=key;if(key!="custom")cfg["actor_quotas"]=((Dictionary<string,object>)cfg["presets"])[key];editor.Text=json.Serialize(cfg);status("预设已载入编辑区，保存后生效；锁定与偏差仍需核对。");}catch(Exception e){status(e.Message);}});
        }
        page.Enter+=async delegate {if(editor.Text=="{}")try{editor.Text=await command(new[]{load});}catch(Exception e){status(e.Message);}};
        return page;
    }
    public TabPage LibraryPage(){
        var page=new TabPage("内容创意库"){BackColor=Color.White};var bar=new FlowLayoutPanel{Dock=DockStyle.Top,Height=106,WrapContents=true};var grid=new DataGridView{Dock=DockStyle.Fill,ReadOnly=true,AllowUserToAddRows=false,AllowUserToDeleteRows=false,RowHeadersVisible=false,SelectionMode=DataGridViewSelectionMode.FullRowSelect,MultiSelect=false,AutoSizeColumnsMode=DataGridViewAutoSizeColumnsMode.DisplayedCells};
        var editor=new TextBox{Dock=DockStyle.Bottom,Height=140,Multiline=true,WordWrap=false,ScrollBars=ScrollBars.Both,Font=new Font("Consolas",9)};
        var search=new TextBox{Width=180};var category=new ComboBox{Width=175,DropDownStyle=ComboBoxStyle.DropDownList};bar.Controls.Add(search);bar.Controls.Add(category);
        foreach(string k in new[]{"id","category","name","family","weight","enabled","version"})grid.Columns.Add(k,k);
        page.Controls.Add(grid);page.Controls.Add(editor);page.Controls.Add(bar);bar.BringToFront();
        List<Dictionary<string,object>> all=new List<Dictionary<string,object>>();Dictionary<string,object> selected=null;bool initialized=false;
        Action filter=delegate {grid.Rows.Clear();foreach(var p in all.Where(x=>(Convert.ToString(category.SelectedItem)=="全部分类"||Convert.ToString(category.SelectedItem)==Convert.ToString(x["category"]))&&(search.Text==""||json.Serialize(x).IndexOf(search.Text,StringComparison.OrdinalIgnoreCase)>=0))){int i=grid.Rows.Add(grid.Columns.Cast<DataGridViewColumn>().Select(c=>p[c.Name]).ToArray());grid.Rows[i].Tag=p;}};
        Func<Task> reload=async delegate {var data=json.Deserialize<Dictionary<string,object>>(await command(new[]{"creative-library"}));all=((IEnumerable)data["parameters"]).Cast<Dictionary<string,object>>().ToList();category.Items.Clear();category.Items.Add("全部分类");foreach(var c in all.Select(p=>Convert.ToString(p["category"])).Distinct())category.Items.Add(c);category.SelectedIndex=0;initialized=true;filter();};
        search.TextChanged+=delegate {filter();};category.SelectedIndexChanged+=delegate {filter();};grid.SelectionChanged+=delegate {if(grid.SelectedRows.Count==0)return;selected=grid.SelectedRows[0].Tag as Dictionary<string,object>;if(selected!=null)editor.Text=json.Serialize(selected);};
        AddButton(bar,"刷新",async delegate {try{await reload();}catch(Exception e){status(e.Message);}});
        AddButton(bar,"新增参数",delegate {if(all.Count==0)return;var p=json.Deserialize<Dictionary<string,object>>(json.Serialize(selected??all[0]));p["id"]="custom_"+Guid.NewGuid().ToString("N");p["name"]="新参数（请编辑）";p["family"]="new_meaning";p["version"]=1;p["enabled"]=false;all.Add(p);selected=p;filter();editor.Text=json.Serialize(p);status("新参数默认停用；完整编辑、校验并保存后再启用。");});
        AddButton(bar,"应用单项编辑",delegate {try{var value=json.Deserialize<Dictionary<string,object>>(editor.Text);if(selected==null||Convert.ToString(value["id"])!=Convert.ToString(selected["id"]))throw new Exception("稳定ID不可改名；新含义请新增参数。");int i=all.IndexOf(selected);all[i]=value;selected=value;filter();status("已应用到内存，需保存参数库才生效。");}catch(Exception e){status(e.Message);}});
        AddButton(bar,"保存参数库",async delegate {try{status(await command(new[]{"creative-save",Temp("library",new{parameters=all})}));await reload();}catch(Exception e){status(e.Message);}});
        AddButton(bar,"恢复默认",async delegate {try{await command(new[]{"creative-reset"});await reload();status("默认参数已恢复，自定义ID保留为停用；旧计划快照保留。");}catch(Exception e){status(e.Message);}});
        AddButton(bar,"导入 JSON",delegate {using(var d=new OpenFileDialog{Filter="JSON (*.json)|*.json"})if(d.ShowDialog()==DialogResult.OK){var value=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(d.FileName,Encoding.UTF8));all=((IEnumerable)value["parameters"]).Cast<Dictionary<string,object>>().ToList();filter();status("已读入编辑区，保存时统一校验；未调用生成服务。");}});
        AddButton(bar,"导出 JSON",delegate {using(var d=new SaveFileDialog{Filter="JSON (*.json)|*.json",FileName="内容创意库.json"})if(d.ShowDialog()==DialogResult.OK)File.WriteAllText(d.FileName,json.Serialize(new{schema_version=3,parameters=all}),Encoding.UTF8);});
        page.Enter+=async delegate {if(!initialized)try{await reload();}catch(Exception e){status(e.Message);}};
        return page;
    }
}
