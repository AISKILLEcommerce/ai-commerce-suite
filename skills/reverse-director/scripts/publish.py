"""Publish all three Markdown views from the same approved text."""
import re

def number(i):
    cn='零一二三四五六七八九'
    if i<10:return cn[i]
    if i>=100:return str(i)
    return (cn[i//10] if i>=20 else '')+'十'+(cn[i%10] if i%10 else '')

def secs(n):
    return f'{n:.3f}'.rstrip('0').rstrip('.')

def render(units,times):
    pairs, videos, boards=[],[],[]
    for i,u in enumerate(units,1):
        title=f"## 第{number(i)}段｜{secs(times[u['a']])}–{secs(times[u['b']])}秒"
        for key in ('video_final','board_final','translation'):
            if not isinstance(u.get(key),str) or not u[key].strip() or '```' in u[key]:
                raise ValueError(f'{title} 请填写纯文本 {key}，详见 workflow.md')
        v,b,tr=[u[k].strip() for k in ('video_final','board_final','translation')]
        for label in ['商品参考','人物','环境','摄影机','声音与语速','结尾衔接','商品最终状态','禁止事项']:
            if f'【{label}】' not in v:raise ValueError(title+' 缺少 '+label)
        if not re.search(r'【0[–-][\d.]+秒】',v):raise ValueError(title+' 缺少段内时间轴')
        for label in ['画面规格','人物一致性','商品一致性','场景一致性','禁止事项']:
            if f'【{label}】' not in b:raise ValueError(title+' 分镜缺少 '+label)
        for slot,idx,_ in u['cells']:
            mark=f"【{slot}｜{secs(times[idx]-times[u['a']])}秒】"
            if b.count(mark)!=1:raise ValueError(title+' 分镜需包含 '+mark)
        video='### ① 视频生成提示词\n\n```text\n'+v+'\n```\n\n### 中文口播翻译\n\n'+tr
        board='### ② 分镜图生成提示词\n\n```text\n'+b+'\n```'
        pairs.append(title+'\n\n'+video+'\n\n'+board)
        videos.append(title+'\n\n'+video)
        boards.append(title+'\n\n'+board)
    return tuple('\n\n---\n\n'.join(group) for group in (pairs,videos,boards))
