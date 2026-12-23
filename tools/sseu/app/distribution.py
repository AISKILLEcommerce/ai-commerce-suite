"""Type allocations for new local-template tasks; approved AI scripts stay frozen."""
from .prompts import VIDEO_TYPES

def parse(form,total,sample=False):
    counts={}
    for key in form:
        if key.startswith('type_count_'):
            kind=key[len('type_count_'):]
            if kind not in VIDEO_TYPES:raise ValueError('视频类型无效')
            try:value=int(form[key])
            except (ValueError,TypeError):raise ValueError('视频类型数量须为整数') from None
            if not 0<=value<=100:raise ValueError('每种视频类型数量须为0至100')
            if value:counts[kind]=value
    if not counts:raise ValueError('请分配至少一种视频类型')
    if sum(counts.values())!=int(total):raise ValueError('视频类型数量合计必须等于视频总数量')
    return [k for k,n in counts.items() for _ in range(n)][:1 if sample else int(total)]

def local_script(script,kind,product,options):
    info=VIDEO_TYPES[kind];duration=int(options['duration'])
    script=dict(script,video_type=kind,video_type_label=info['label'],idea=info['label']+' · '+product['name'])
    script['storyboard']=[dict(start=round(duration*i/7,2),end=round(duration*(i+1)/7,2),stage=stage,
        action=f"{stage}：围绕{product['name']}，仅展示参考图外观与已确认资料；{info['continuity']}") for i,stage in enumerate(info['stages'])]
    direction='\n'.join(f"{s['start']}–{s['end']}秒：{s['action']}" for s in script['storyboard'])
    script['prompt']+='\n本条视频类型：'+info['label']+'\n内容顺序：'+info['formula']+'\n'+direction+'\n未知功能不演示；未经确认的价格、优惠与购买入口不出现。'
    script['copy_text']=script.get('copy_text','')+'\n本地类型公式草稿（未经文本AI创作）：'+info['label']+'\n'+direction
    return script
