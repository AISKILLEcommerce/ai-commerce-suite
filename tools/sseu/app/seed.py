import json
from PIL import Image, ImageDraw
from .core import ROOT, db, controlled

def main():
    example = json.loads((ROOT / 'examples' / 'product.json').read_text(encoding='utf-8'))
    rel = 'images/sample-product.png'
    im = Image.new('RGB', (640, 640), '#ecf1eb')
    d = ImageDraw.Draw(im)
    d.rectangle((275, 410, 365, 540), fill='#272d30')
    d.line((320, 410, 320, 130), fill='#705945', width=12)
    for x,y in ((270,170),(350,210),(270,270),(350,320),(310,120)):
        d.ellipse((x-55,y-42,x+55,y+42),fill='#68845d')
    d.text((20, 20), 'MOCK PRODUCT REFERENCE', fill='#183d55')
    im.save(controlled(rel, 'images'))
    with db(True) as c:
        c.execute('INSERT OR IGNORE INTO products(sku,name,color,specs,facts,banned,country,language,image) VALUES (?,?,?,?,?,?,?,?,?)',
            tuple(example[k] for k in ('sku','name','color','specs','facts','banned','country','language')) + (rel,))
    print('示例商品已就绪；图片为示意绘图，仅用于模拟测试。')

if __name__ == '__main__':
    main()
