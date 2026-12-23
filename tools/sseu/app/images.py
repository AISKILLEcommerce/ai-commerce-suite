"""Ordered product references; first image remains the legacy cover."""
import io,json,uuid
from PIL import Image,ImageOps,UnidentifiedImageError
from .core import controlled

def paths(product):
    value=product.get('image_refs','[]')
    try:refs=json.loads(value) if isinstance(value,str) else value
    except (ValueError,TypeError):raise ValueError('参考图记录格式异常') from None
    if not refs:refs=[product['image']] if product.get('image') else []
    if not isinstance(refs,list) or len(refs)>5 or any(not isinstance(x,str) for x in refs):raise ValueError('商品最多5张参考图')
    for rel in refs:controlled(rel,'images')
    return refs

async def save(files):
    if not 1<=len(files)<=5:raise ValueError('请上传1至5张参考图')
    refs=[]
    try:
        for file in files:
            raw=await file.read(5*1024*1024+1)
            if len(raw)>5*1024*1024:raise ValueError('每张参考图最大5MB')
            try:
                with Image.open(io.BytesIO(raw)) as source:
                    if source.format not in ('PNG','JPEG','WEBP') or source.width*source.height>16000000:raise ValueError('仅支持不超过1600万像素的PNG/JPEG/WebP')
                    source.load();source=ImageOps.exif_transpose(source)
                    rgba=source.convert('RGBA');prepared=Image.new('RGB',rgba.size,'white');prepared.paste(rgba,mask=rgba.getchannel('A'));prepared.thumbnail((2048,2048))
                    rel='images/'+uuid.uuid4().hex+'.jpg';refs.append(rel);prepared.save(controlled(rel,'images'),'JPEG',quality=92)
            except (UnidentifiedImageError,OSError,Image.DecompressionBombError):raise ValueError('图片损坏或格式不受支持') from None
        return refs
    except BaseException:
        for rel in refs:controlled(rel,'images').unlink(missing_ok=True)
        raise
