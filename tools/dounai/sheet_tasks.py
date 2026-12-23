"""Read task data and embedded pictures from XLSX; never evaluate workbook code."""
import argparse,hashlib,json,posixpath,re,sys,zipfile
from pathlib import Path
from decimal import Decimal,InvalidOperation
from xml.etree import ElementTree as E
from image_quality import inspect_image
M='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
D='http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
def ns(n,name):return '{'+n+'}'+name
def relationship(z,owner):
    directory,name=posixpath.split(owner);rel=posixpath.join(directory,'_rels',name+'.rels')
    if rel not in z.namelist():return {}
    result={}
    for e in E.fromstring(z.read(rel)):
        if e.get('TargetMode')=='External':continue
        target=e.get('Target','')
        target=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(directory,target))
        if not target.startswith('xl/') or '..' in target.split('/'):raise ValueError('工作簿内部资源路径不合法')
        result[e.get('Id')]=target
    return result
def quantity(value):
    try:n=Decimal(str(value).strip())
    except InvalidOperation:raise ValueError('生成视频数量必须是整数') from None
    if not n.is_finite() or n!=n.to_integral_value() or not 1<=n<=200:raise ValueError('每行生成数量必须为1–200的整数')
    return int(n)
def parse_workbook(file,out,config=None):
    file=Path(file).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True)
    booksha=hashlib.sha256(file.read_bytes()).hexdigest();rows=[]
    with zipfile.ZipFile(file) as z:
        if sum(i.file_size for i in z.infolist())>250*1024*1024:raise ValueError('工作簿解压后超过250MB')
        shared=[]
        if 'xl/sharedStrings.xml' in z.namelist():shared=[''.join(x.itertext()) for x in E.fromstring(z.read('xl/sharedStrings.xml'))]
        embedded={}
        if 'xl/cellimages.xml' in z.namelist():
            rels=relationship(z,'xl/cellimages.xml')
            for pic in E.fromstring(z.read('xl/cellimages.xml')).iter(ns(D,'pic')):
                prop=pic.find('.//'+ns(D,'cNvPr'));blip=pic.find('.//'+ns(A,'blip'))
                if prop is not None and blip is not None and blip.get(ns(R,'embed')) in rels:embedded[prop.get('name')]=rels[blip.get(ns(R,'embed'))]
        workbook=E.fromstring(z.read('xl/workbook.xml'));sheets=relationship(z,'xl/workbook.xml')
        for sheet in workbook.findall('.//'+ns(M,'sheet')):
            if not re.fullmatch(r'\d+',sheet.get('sheetId','')):raise ValueError('工作表编号不合法')
            path=sheets[sheet.get(ns(R,'id'))];xml=E.fromstring(z.read(path));cells={}
            for cell in xml.findall('.//'+ns(M,'sheetData')+'/'+ns(M,'row')+'/'+ns(M,'c')):
                if not re.fullmatch(r'[A-Z]{1,3}[1-9]\d{0,6}',cell.get('r','')):raise ValueError('单元格位置不合法')
                v=cell.find(ns(M,'v'));formula=cell.find(ns(M,'f'));kind=cell.get('t');value=v.text if v is not None and v.text else ''
                if kind=='s':value=shared[int(value)]
                elif kind=='inlineStr':value=''.join(cell.find(ns(M,'is')).itertext())
                cells[cell.get('r')]=(value,formula.text if formula is not None else '')
            if not cells:continue
            # Locate the agreed header row. Unknown columns remain inert data.
            headers={};headerrow=None
            for number in sorted({int(re.search(r'\d+',ref)[0]) for ref in cells}):
                found={re.sub(r'\d+','',ref):str(v[0]).strip() for ref,v in cells.items() if int(re.search(r'\d+',ref)[0])==number}
                if any(v in ('商品名称','商品标题') for v in found.values()) and any(v in ('生成视频数量','生成数量','数量') for v in found.values()):headers=found;headerrow=number;break
            if headerrow is None:continue
            titlecol=next(k for k,v in headers.items() if v in ('商品名称','商品标题'))
            countcol=next(k for k,v in headers.items() if v in ('生成视频数量','生成数量','数量'))
            imagecols=[k for k,v in headers.items() if v.startswith('参考图') or v=='商品图片']
            if not imagecols:raise ValueError('缺少参考图列：'+sheet.get('name'))
            floating={}
            for drawing in xml.findall(ns(M,'drawing')):
                dp=relationship(z,path).get(drawing.get(ns(R,'id')))
                if not dp:continue
                dr=relationship(z,dp)
                for anchor in E.fromstring(z.read(dp)):
                    start=anchor.find(ns(D,'from'));blip=anchor.find('.//'+ns(A,'blip'))
                    if start is None or blip is None:continue
                    col=int(start.find(ns(D,'col')).text)+1;row=int(start.find(ns(D,'row')).text)+1;letters=''
                    while col:col,n=divmod(col-1,26);letters=chr(65+n)+letters
                    target=dr.get(blip.get(ns(R,'embed')))
                    if target:floating.setdefault(letters+str(row),[]).append(target)
            for rownum in sorted({int(re.search(r'\d+',ref)[0]) for ref in cells if int(re.search(r'\d+',ref)[0])>headerrow}):
                title=str(cells.get(titlecol+str(rownum),('',''))[0]).strip();num=cells.get(countcol+str(rownum),('',''))[0]
                if not title and num=='':continue
                if not title:raise ValueError(f'{sheet.get("name")}第{rownum}行缺少商品名称')
                if str(num).strip() in ('0','0.0'):continue  # Explicit zero quantity means no generation for this row.
                count=quantity(num);images=[];sources=[];origins=[]
                for col in imagecols:
                    cellref=col+str(rownum);value,formula=cells.get(cellref,('',''));targets=list(floating.get(cellref,[]))
                    match=re.search(r'(?:_xlfn\.)?DISPIMG\(\s*"([^"]+)"',formula or str(value),re.I)
                    if match:
                        if match[1] not in embedded:raise ValueError(f'{cellref}嵌入图片缺失')
                        targets=[embedded[match[1]]]  # DISPIMG is authoritative over display drawing previews
                    elif formula:raise ValueError(f'{cellref}不支持此图片公式')
                    for target in targets:
                        blob=z.read(target)
                        if not 0<len(blob)<=15*1024*1024:raise ValueError('参考图为空或超过15MB')
                        suffix='.png' if blob.startswith(b'\x89PNG\r\n\x1a\n') else '.jpg' if blob.startswith(b'\xff\xd8\xff') else '.webp' if blob[:4]==b'RIFF' and blob[8:12]==b'WEBP' else None
                        if not suffix:raise ValueError('参考图必须为PNG/JPEG/WebP')
                        dest=out/f'{sheet.get("sheetId")}_row{rownum}_{col}_{len(images)+1}{suffix}';dest.write_bytes(blob);images.append(str(dest));sources.append(cellref);origins.append(str(file)+'!'+target)
                    if value and not match and not formula and not targets:
                        for candidate in re.split(r'[\r\n]+',str(value).strip()):
                            p=Path(candidate);p=p if p.is_absolute() else file.parent/p;p=p.resolve()
                            if not p.is_file() or p.suffix.lower() not in ('.png','.jpg','.jpeg','.webp') or p.stat().st_size>15*1024*1024:raise ValueError(f'{cellref}本地图片路径不存在或不支持')
                            images.append(str(p));sources.append(cellref);origins.append('本地原图路径：'+str(p))
                if not 1<=len(images)<=5:raise ValueError(f'{sheet.get("name")}第{rownum}行需要1–5张参考图')
                row_id=hashlib.sha256((booksha+sheet.get('name')+str(rownum)).encode()).hexdigest()[:24]
                image_info=[]
                for image_path,cellref,origin in zip(images,sources,origins):
                    source_kind=origin+'；'+sheet.get('name','')+'!'+cellref
                    detail=inspect_image(image_path,config,product_name=title,source=source_kind,source_row_id=row_id,source_cell=cellref)
                    if detail['status']=='blocked':
                        raise ValueError(f'{sheet.get("name")}!{cellref}素材质量拦截：{detail.get("width","?")}×{detail.get("height","?")}，{detail.get("error")}')
                    image_info.append(detail)
                rows.append({'sheet':sheet.get('name'),'row':rownum,'product_name':title,'quantity':count,'images':images,'image_cells':sources,'image_sha256':[x['sha256'] for x in image_info],'image_materials':image_info,'source_row_id':row_id})
    if not rows:raise ValueError('未找到带商品名称、参考图、生成视频数量的任务行')
    if sum(r['quantity'] for r in rows)>200:raise ValueError('单表总数量超过200，请拆分批次')
    result={'source':str(file),'source_sha256':booksha,'product_count':len(rows),'video_count':sum(r['quantity'] for r in rows),'rows':rows,'scope':'仅提取任务资料，不执行单元格指令、不提交生成；脚本由助手看图后按技能创作'}
    (out/'表格任务.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return result
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');p=argparse.ArgumentParser();p.add_argument('file');p.add_argument('--out',required=True);args=p.parse_args();r=parse_workbook(args.file,args.out);print(json.dumps(r,ensure_ascii=False,indent=2))
