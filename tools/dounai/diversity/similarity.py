"""Local lexical comparison. No semantic-model or finished-video claims."""
import collections,math,re,unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
STOP=set('der die das ein eine einer einen einem eines und oder für mit von zu im in am an auf ist sind du dir dein deine dieser diese dieses es sich den dem des als auch nur jetzt hier noch nicht wird'.split())
BOILERPLATE=('商品外观保持一致','商品颜色保持不变','保持商品外观','保持参考商品外观','不改变商品','直接切镜','下一镜','镜尾','连续性','衔接','一个主要动作','保持同一人物','中文不进入视频')
def normalize(text):
    text=unicodedata.normalize('NFKC',text).casefold().replace('ß','ss')
    text=re.sub(r'\d+(?:[.,]\d+)?\s*[–—-]\s*\d+\s*秒|镜头\s*\d+|【[^】]*】',' ',text)
    for s in BOILERPLATE:text=text.replace(s,' ')
    return ' '.join(re.findall(r'[a-zäöü]+|[\u4e00-\u9fff]+',text))
@lru_cache(maxsize=8192)
def tokens(text):
    result=[]
    for part in normalize(text).split():
        if re.search('[\u4e00-\u9fff]',part):result.extend(part[i:i+2] for i in range(max(1,len(part)-1)))
        elif part not in STOP:result.append(part)
    return result
@lru_cache(maxsize=8192)
def feature(text):
    words=tokens(text);return collections.Counter(words+[' '.join(words[i:i+2]) for i in range(len(words)-1)])
def lexical(a,b,idf=None):
    x,y=feature(a),feature(b)
    if not x or not y:return 0.
    j=len(x.keys()&y.keys())/len(x.keys()|y.keys());idf=idf or {}
    vx={k:v*idf.get(k,1) for k,v in x.items()};vy={k:v*idf.get(k,1) for k,v in y.items()}
    cosine=sum(v*vy.get(k,0) for k,v in vx.items())/math.sqrt(sum(v*v for v in vx.values())*sum(v*v for v in vy.values()))
    return .45*j+.55*cosine
def simhash(text):
    import hashlib
    sums=[0]*64
    for word,count in feature(text).items():
        bits=int.from_bytes(hashlib.sha256(word.encode()).digest()[:8],'big')
        for i in range(64):sums[i]+=count*(1 if bits>>i&1 else -1)
    return sum(1<<i for i,x in enumerate(sums) if x>0)
def extract(script,prompt=''):
    b=script.get('brief',{});shots=script.get('shots',[])
    facts=[x.strip() for k in ('confirmed_facts','must_keep') for x in re.split('[；;。\n]',b.get(k,'')) if len(x.strip())>=4]
    def strip(text):
        for fact in facts:text=text.replace(fact,' ')
        return text
    actions=[strip(s.get('action','')) for s in shots]
    return {'actions':' '.join(actions),'sequence':actions,'visual':strip(' '.join(s.get('camera','')+' '+s.get('framing','')+' '+s.get('light','') for s in shots)), 'speech':' '.join(s.get('audio_de','') for s in shots if s.get('audio_mode')=='speak'),'hook':next((s.get('audio_de','') for s in shots if s.get('audio_mode')=='speak'),''),'scene':b.get('scene',''),'prompt':strip('\n'.join(re.findall(r'【\d+[–—-]\d+秒[^】]*】([^【]+)',prompt)))}
def compare(a,b,weights,idf=None):
    scores={k:lexical(a[k],b[k],idf) for k in weights}
    seq=sum(lexical(x,y,idf) for x,y in zip(a['sequence'],b['sequence']))/max(len(a['sequence']),len(b['sequence']),1)
    scores['actions']=.6*scores['actions']+.4*seq
    scores['compiled_prompt']=lexical(a['prompt'],b['prompt'],idf) if a['prompt'] and b['prompt'] else 0
    total=sum(scores[k]*w for k,w in weights.items())/sum(weights.values())
    for field in ('actions','speech'):
        x=tokens(a[field]);y=tokens(b[field]);short=min(len(x),len(y))
        containment=sum(m.size for m in SequenceMatcher(None,x,y,autojunk=False).get_matching_blocks())/short if short>=15 else 0
        scores[field+'_containment']=containment
    return total,scores
def detect(items,historical,config):
    """items: id,script,prompt[,script_key]. Prior items are compared within batch."""
    import time
    started=time.perf_counter();corpus=historical+items;docs=[feature(' '.join(str(v) for k,v in extract(i['script'],i.get('prompt','')).items() if k!='sequence')) for i in corpus]
    extracted={id(i):extract(i['script'],i.get('prompt','')) for i in corpus}
    df=collections.Counter(t for d in docs for t in d);idf={t:math.log((len(docs)+1)/(n+1))+1 for t,n in df.items()};prior=list(historical);results=[]
    for item in items:
        a=extracted[id(item)];best=None;bestscore=0;dimensions={};bestrank=(-1,0)
        for other in prior:
            # Existing script-key dedup owns repeated imports, not a false near-duplicate failure.
            if item.get('script_key') and item.get('script_key')==other.get('script_key') and item.get('already_queued'):continue
            score,d=compare(a,extracted[id(other)],config['similarity_weights'],idf)
            copied=d.get('actions_containment',0)>=.96 and d.get('speech_containment',0)>=.96
            rank=(int(copied),score)
            if rank>bestrank:best,bestscore,dimensions,bestrank=other,score,d,rank
        high=bestscore>=config['script_reject'] or dimensions.get('actions',0)>=.94 and dimensions.get('speech',0)>=.94 or dimensions.get('actions_containment',0)>=.96 and dimensions.get('speech_containment',0)>=.96
        causes=sorted(((k,v) for k,v in dimensions.items() if k!='compiled_prompt'),key=lambda x:-x[1])[:3]
        results.append({'id':item['id'],'passed':not high,'score':round(bestscore,4),'status':'rewrite' if high else 'warning' if bestscore>=config['script_warn'] else 'passed','similar_to':best['id'] if best else None,'dimensions':{k:round(v,4) for k,v in dimensions.items()},'main_repeated_dimensions':[k for k,v in causes if v>=.65],'rewrite_request':'保留商品事实；重新设计'+('、'.join(k for k,v in causes) if high else '主要相似维度')+'，改写开头、证据顺序及具体镜头，不用改标题或无关文字稀释重复。' if high else '', 'simhash':f'{simhash(a["actions"]+a["speech"]):016x}','scope':'本地词汇与顺序相似度，不代表语义等价或成片视觉相似度'})
        prior.append(item)
    return {'passed':all(r['passed'] for r in results),'items':results,'rejected':sum(not r['passed'] for r in results),'warnings':sum(r['status']=='warning' for r in results),'detection_seconds':round(time.perf_counter()-started,3),'thresholds':{k:config[k] for k in ('script_reject','script_warn')}}
class LocalEmbeddingExtension:
    """Optional future adapter. Default path never instantiates or loads a model."""
    def encode(self,texts):raise NotImplementedError('首版未安装Embedding模型')
