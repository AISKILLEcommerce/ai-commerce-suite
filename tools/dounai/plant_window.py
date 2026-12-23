"""Local desktop entry for the PlantKit queue."""
import json,os,hashlib
from pathlib import Path
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from tkinter.scrolledtext import ScrolledText
from PIL import Image,ImageTk
import plant44 as pk

def show():
    root=tk.Tk();root.title('豆奶 V4.4   /   商品一致性');root.geometry('1040x740');root.minsize(860,600)
    root.option_add('*Font',('Microsoft YaHei UI',10))
    panel=ttk.Frame(root,padding=16);panel.pack(fill='both',expand=True)
    side=ttk.Frame(panel);side.pack(side='left',fill='y',padx=(0,20))
    ttk.Label(side,text='商品母版   /   V4.4',font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w',pady=8)
    data=list(pk.INDEX)
    pick=ttk.Combobox(side,state='readonly',width=32,values=[k+'   '+pk.INDEX[k]['name'] for k in data]);pick.pack(fill='x')
    pic=ttk.Label(side);pic.pack(pady=10)
    note=ttk.Label(side,wraplength=285,justify='left');note.pack(anchor='w')
    def sku():return data[pick.current()]
    def update(*_):
        k=sku()
        with Image.open(pk.KIT/k/'01_full.jpg') as im:
            im.thumbnail((275,275));pic.image=ImageTk.PhotoImage(im);pic.config(image=pic.image)
        note.config(text=pk.INDEX[k]['structure'])
    pick.current(0);pick.bind('<<ComboboxSelected>>',update);update()
    for title,name in [('查看结构图','02_structure.png'),('查看身高比例（仅校对）','03_scale.png')]:
        ttk.Button(side,text=title,command=lambda n=name:os.startfile(str(pk.KIT/sku()/n))).pack(fill='x',pady=4)
    main=ttk.Frame(panel);main.pack(fill='both',expand=True)
    ttk.Label(main,text='每条填写完整视频脚本，单独一行 --- 分隔多条。每批只选一个 SKU。').pack(anchor='w',pady=8)
    body=ScrolledText(main,wrap='word',height=12);body.pack(fill='both',expand=True)
    row=ttk.Frame(main);row.pack(fill='x',pady=8)
    boards={};idx=ttk.Spinbox(row,from_=1,to=200,width=4);idx.set('1');idx.pack(side='left')
    msg=ttk.Label(main,text='可选附图，依次为分镜、人物、装配。每条最多 3 张。',wraplength=570);msg.pack(anchor='w')
    def attach(clear=False):
        n=int(idx.get())
        if clear:boards.pop(n,None)
        elif len(boards.get(n,[]))<3:
            file=filedialog.askopenfilename(filetypes=[('图片','*.png *.jpg *.jpeg *.webp')])
            if file:boards.setdefault(n,[]).append(file)
        msg.config(text='   '.join(str(a)+' • '+','.join(Path(b).name for b in v) for a,v in boards.items()) or '无附图')
    ttk.Button(row,text='给指定条目加图',command=attach).pack(side='left',padx=6)
    ttk.Button(row,text='清除该条附图',command=lambda:attach(True)).pack(side='left')
    preview=ScrolledText(main,wrap='word',height=10,state='disabled',background='#edf5f1');preview.pack(fill='both',expand=True,pady=8)
    last={}
    def read():
        parts=pk.re.split(r'(?m)^[ \t]*---[ \t]*$',body.get('1.0','end-1c'))
        if any(n<1 or n>len(parts) for n in boards):raise ValueError('附图序号超出脚本数')
        return json.dumps(dict(sku=sku(),items=[dict(final_prompt=x,storyboard_images=boards.get(i,[])) for i,x in enumerate(parts,1)]),ensure_ascii=False,indent=2).encode()
    def action(send=False):
        try:
            raw=read();folder=pk.ROOT/'plant-drafts';folder.mkdir(exist_ok=True)
            f=folder/(hashlib.sha256(raw).hexdigest()+'.json')
            if not f.exists():f.write_bytes(raw)
            if f.read_bytes()!=raw:raise ValueError('输入快照不一致')
            out=pk.prepare(f);doc=json.loads((out/'batch.json').read_bytes())
            if send:
                if last.get('out')!=out:raise ValueError('请先预检当前稿件')
                result=pk.commit(out)
                messagebox.showinfo('待生产',doc['batch_id']+'\n共 %d 条，已存在 %d 条。未启动生成。'%(len(doc['items']),result['existing']))
                return
            text=doc['batch_id']+'   /   预检通过，尚未入队\n'
            for a in doc['items']:
                text+='\n'+a['title']+'  ·  '+' → '.join(Path(v['path']).name for v in a['reference_images']+a['storyboard_images'])+'\n'+a['final_prompt']+'\n'
            preview.config(state='normal');preview.delete('1.0','end');preview.insert('end',text);preview.config(state='disabled');last['out']=out
        except Exception as exc:messagebox.showerror('未完成',str(exc))
    foot=ttk.Frame(main);foot.pack(fill='x')
    ttk.Button(foot,text='1   预检并查看成稿',command=action).pack(side='left')
    ttk.Button(foot,text='2   导入待生产队列',command=lambda:action(True)).pack(side='right')
    root.mainloop()
