"""Name + reference image -> one visual writing request, no mandatory brief."""
import hashlib
import json
import re
from .core import db,controlled
from . import prompts


def create_image_draft(name,image_rel,request_id,video_type='pain_solution'):
    from .images import paths
    refs=image_rel if isinstance(image_rel,list) else [image_rel]
    if not 1<=len(refs)<=5:raise ValueError('请上传1至5张参考图')
    image_rel=refs[0]
    name=prompts.clean_text(name,120)
    if not name:raise ValueError('请填写商品名称')
    if not re.fullmatch(r'[a-f0-9]{32}',request_id):raise ValueError('页面已失效，请刷新后重新提交')
    hashes=[hashlib.sha256(controlled(rel,'images').read_bytes()).hexdigest() for rel in refs]
    image_hash=hashes[0] if len(hashes)==1 else hashlib.sha256('\n'.join(hashes).encode()).hexdigest()
    with db(True) as c:
        existing=c.execute('SELECT * FROM prompt_drafts WHERE id=?',(request_id,)).fetchone()
        if existing:
            product=json.loads(existing['product_json'])
            original_hashes=[hashlib.sha256(controlled(rel,'images').read_bytes()).hexdigest() for rel in paths(product)]
            if product['name']!=name or original_hashes!=hashes:
                raise ValueError('这次请求已保存其他输入，请刷新页面后重新开始')
            return request_id,False
        sku='IMG-'+hashlib.sha256((name+'\n'+image_hash).encode()).hexdigest()[:24]
        product=c.execute('SELECT * FROM products WHERE sku=? AND deleted=0',(sku,)).fetchone()
        if not product:
            # Keep soft-deleted items intact; do not restore or overwrite them.
            if c.execute('SELECT 1 FROM products WHERE sku=?',(sku,)).fetchone():sku+='-'+request_id[:6]
            product_id=c.execute("INSERT INTO products(sku,name,facts,banned,image,image_refs) VALUES(?,?,?,?,?,?)",(sku,name,
                '用户提供的商品名称：'+name+'。本条创作以参考图外观为依据，其他属性未核实。',
                '虚构优惠\n虚构认证\n虚构买家经历',image_rel,json.dumps(refs) if len(refs)>1 else '[]')).lastrowid
            product=dict(c.execute('SELECT * FROM products WHERE id=?',(product_id,)).fetchone())
        else:product=dict(product)
        brief=prompts.clean_brief(dict(input_mode='image_name',video_type=video_type,offer='无',usage_mode='visual_only',purchase_route='unknown'))
        script=prompts.compile_script(product,brief,prompts.outline(brief))
        c.execute('INSERT INTO prompt_drafts(id,product_id,product_hash,product_json,title,brief,script) VALUES (?,?,?,?,?,?,?)',
            (request_id,product['id'],prompts.digest(product),json.dumps(product,ensure_ascii=False),name+' · 图片创作',
             json.dumps(brief,ensure_ascii=False),json.dumps(script,ensure_ascii=False)))
        prompts.archive(c,dict(c.execute('SELECT * FROM prompt_drafts WHERE id=?',(request_id,)).fetchone()))
        return request_id,True


def visual_brief(value):
    if not isinstance(value,dict):raise ValueError('图文模型没有返回可用的创作设定')
    # These are model observations and fictional scene choices, never user-verified
    # product facts. Purchase routes and offers cannot be invented by the model.
    data={k:value.get(k,'') for k in prompts.BRIEF_FIELDS}
    data.update(input_mode='image_name',facts_confirmed=False,offer_confirmed=False,
        offer='无',purchase_route='unknown',purchase_url='',usage_mode='visual_only',
        actor_mode=value.get('actor_mode','adult'))
    brief=prompts.clean_brief(data)
    for key in ('confirmed_facts','audience','scene','pain','core_benefit','usage','result','emotion','life_state','must_keep'):
        if not brief[key]:raise ValueError('模型创作设定不完整，保留本次调用记录')
    if brief['actor_mode']=='adult' and not brief['actor']:raise ValueError('模型没有返回人物连续性设定')
    return brief


def image_writing_request(d):
    brief={k:'' for k in prompts.BRIEF_FIELDS}
    brief.update(actor_mode='adult',offer='无',purchase_url='',video_type=d['brief'].get('video_type','pain_solution'))
    blank=prompts.outline(prompts.clean_brief(dict(input_mode='image_name',video_type=d['brief'].get('video_type','pain_solution'),offer='无',usage_mode='visual_only')))
    schema=dict(brief=brief,shots=blank)
    kind=prompts.VIDEO_TYPES[d['brief'].get('video_type','pain_solution')]
    shot_flow='；'.join(f'{start}–{end}秒{stage}' for (start,end),stage in zip(prompts.TIMES,kind['stages']))
    instructions=[
        '商品名称：'+d['product_json']['name']+'。参考图随本请求提供，请实际观察图片。\n',
        '用户只填写名称和参考图。直接完成德国TikTok生活分享短片创作，不输出问题清单，不要求补填资料。',
        f'用户选择的视频类型是【{kind["label"]}】，严格遵循公式：{kind["formula"]}。七镜顺序：{shot_flow}。',
        '仅将图片可见的颜色、形状、结构和用户提供的名称用作外观依据；不推测看不出的尺寸、材质、真/仿属性、性能、认证、优惠或购买入口。',
        '按所选视频类型选择可信目标用户、场景、镜头顺序与表达；创作设定不能冒充实际测评或买家经历。',
        '图片无法证实功能和操作时，用观察、静态外观、摆放场景和近景细节表现，不编造搬运难易、组装、养护或效果。',
        '围绕所选类型组织镜头，同时只写一个核心卖点、一个可见结果和一个行动引导；价格刺激型没有已确认价格/优惠时不得提价格、折扣、限时或稀缺性。',
        kind['continuity']+'成年人物的服装发型与参考商品全片一致；可用actor_mode=none表示无人。',
        '德语使用自然de-DE与du称呼，口播建议28–34词、最多35词，完整句允许跨镜，预留动作与停顿。',
        'speak表示开始一句，必须填audio_de和audio_zh；continue表示承接上一句并将台词留空；pause表示留白且台词留空。',
        '每镜subtitle_de建议2–5词、最多两行，subtitle_zh提供中文对照；中文不进入实际音轨或字幕。',
        '没有已确认购买入口，结尾使用“Schau dir die Details an.”这样的商品细节邀请，不写购物按钮、TikTok Shop、链接、评论、点赞或关注。',
        '画面不生成字幕和价格，旁白由已选视频模型原生生成；只把要说的德语放audio_de，不夹分析和时间标签。',
        '只返回一个JSON代码框，填写如下brief和7个shots的全部字段。brief.confirmed_facts只能写图中可见外观，其他brief字段是创作设定；不要加入事实确认标志。',
        '不改写七镜数量，每个镜头一个明确动作，framing/action/camera/light/emotion/details都用具体中文。\n',
    ]
    return ''.join(instructions)+json.dumps(schema,ensure_ascii=False)
