"""Deterministic source evidence for the V4.0 production protocol."""
import hashlib
import json
import os
import re
import uuid
from pathlib import Path


SKILL = 'tiktok-commerce-creative'
ROOT = Path(__file__).resolve().parent
SOURCES = {'codex_skill', 'chatgpt_external', 'other_external', 'human_authored', 'legacy_formula'}
EXTERNAL = {'chatgpt_external', 'other_external'}


def skill_status():
    installed=Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'skills'/SKILL/'SKILL.md'
    bundled=ROOT/'skill-distribution'/SKILL/'SKILL.md'
    selected=installed if installed.is_file() else bundled
    if not selected.is_file():
        raise ValueError('找不到新版创作 Skill')
    raw=selected.read_bytes()
    version=re.search(r'(?m)^# .*?V(\d+(?:\.\d+)+)\s*$',raw.decode('utf-8-sig'))
    if not version:
        raise ValueError('创作 Skill 文件缺少可识别版本')
    sha=hashlib.sha256(raw).hexdigest()
    return dict(name=SKILL,version=version[1],content_hash=sha,installed_path=str(installed),
                bundled_path=str(bundled),selected_path=str(selected),installed=installed.is_file(),
                bundled_matches=bundled.is_file() and bundled.read_bytes()==raw)


def input_provenance(doc, external_path):
    from free_creation import fields, parse_json
    source=doc.get('source')
    if source not in SOURCES:
        raise ValueError('请指定受支持的成稿来源')
    if 'formula' in doc or (source=='legacy_formula' and not doc.get('formula_provenance')):
        raise ValueError('V4公式追溯使用 formula_provenance')
    provenance=doc.get('skill_provenance')
    if source=='codex_skill':
        fields(provenance,{'name','version','content_hash'},'创作技能来源')
        actual=skill_status()
        if any(provenance.get(k)!=actual[k] for k in ('name','version','content_hash')):
            raise ValueError('创作技能名称、版本或SHA-256与当前文件不一致')
    elif provenance not in (None,'unknown'):
        fields(provenance,{'name','version','content_hash'},'外部技能来源')
        if not all(isinstance(provenance.get(k),str) and provenance[k] for k in ('name','version','content_hash')):
            raise ValueError('无法验证的外部技能来源用 unknown')
    if source not in EXTERNAL:
        if external_path is not None:
            raise ValueError('external-import 需要外部成稿来源')
        return None
    if external_path is None:
        raise ValueError('外部成稿须使用 external-import 并提供原稿文件')
    path=Path(external_path).resolve()
    if path.suffix.lower() not in ('.txt','.md','.markdown','.json') or path.stat().st_size>8*1024*1024:
        raise ValueError('原稿须为不超过8 MiB的UTF-8 TXT、Markdown或JSON')
    raw=path.read_bytes()
    raw.decode('utf-8-sig')
    sha=hashlib.sha256(raw).hexdigest()
    evidence=dict(sha256=sha,format=path.suffix.lower(),snapshot='external-sources/'+sha+'/original')
    return dict(raw=raw,document=parse_json(raw) if path.suffix.lower()=='.json' else None,metadata=evidence)


def bind_source(source, item):
    from free_creation import fields, text_hash
    prompt=item['final_prompt']
    mapping=item.get('source_mapping')
    if mapping is None and source['document'] is None and source['raw'].decode('utf-8-sig')==prompt:
        mapping={'start_byte':len(source['raw'])-len(prompt.encode()),'end_byte':len(source['raw'])}
    if not isinstance(mapping,dict):
        raise ValueError('缺少可复核的最终正文位置；如有多个候选段，请确认实际提交的范围')
    if source['document'] is not None:
        fields(mapping,{'item_index','prompt_sha256'},'JSON正文定位')
        index=mapping.get('item_index')
        try:
            if type(index) is not int or index<0:
                raise ValueError()
            value=source['document']['items'][index]['final_prompt']
        except (IndexError,KeyError,TypeError,ValueError):
            raise ValueError('JSON定位必须指向原稿 items 的有效 final_prompt') from None
        position=('json',index)
    else:
        fields(mapping,{'start_byte','end_byte','prompt_sha256'},'原稿字节定位')
        start,end=(mapping.get(k) for k in ('start_byte','end_byte'))
        if type(start) is not int or type(end) is not int or not 0<=start<end<=len(source['raw']):
            raise ValueError('原稿正文范围无效')
        try:
            value=source['raw'][start:end].decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError('正文范围须位于完整UTF-8字符边界') from None
        position=('bytes',start,end)
    sha=text_hash(prompt)
    if value!=prompt or mapping.get('prompt_sha256',sha)!=sha:
        raise ValueError('提取结果与原稿位置的正文不一致')
    item['source_mapping']=dict(mapping,prompt_sha256=sha)
    return position


def snapshot_external(root, source):
    path=Path(root)/source['metadata']['snapshot']
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        pending=path.with_name('pending-'+uuid.uuid4().hex)
        try:
            pending.write_bytes(source['raw'])
            os.replace(pending,path)
        finally:
            pending.unlink(missing_ok=True)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=source['metadata']['sha256']:
        raise ValueError('外部原稿快照哈希冲突')


def check_explicit_spec(prompt):
    durations=re.findall(r'(?:视频\s*总时长|视频\s*时长|总时长|总长度|total\s+duration)\s*[:：=为]\s*(\d+(?:\.\d+)?)\s*(?:秒|s\b)',prompt,re.I)
    ratios=re.findall(r'(?:画面比例|画幅比例|视频比例|宽高比|aspect\s+ratio)\s*[:：=为]\s*(\d+\s*[:：]\s*\d+)',prompt,re.I)
    if any(float(x)!=15 for x in durations) or any(re.sub(r'\s','',x).replace('：',':')!='9:16' for x in ratios):
        raise ValueError('正文明确声明的总时长或画幅与生产规格冲突')


def voice_check(prompt, expected):
    from free_creation import QUOTED, speech_tokens, voice_status
    if not expected:
        return 'needs_human_voice_check'
    normalized=re.sub(r'(?im)^\s*(?:#{1,6}\s*)?(?:\*\*)?(?:【|\[)?(?:原生德语台词|德语台词|德语对白|德语旁白|德语口播|voice[- ]?over(?:\s*\(de-DE\))?|dialogue|sprechertext)(?:】|\])?(?:\*\*)?\s*[:：]?\s*(?=\r?$|[„“"«])',
                      '【原生德语口播】\n',prompt)
    status=voice_status(normalized,expected)
    if status=='matched':
        return status
    quoted=[''.join(match) for match in QUOTED.findall(prompt)]
    if quoted and speech_tokens(' '.join(quoted))==speech_tokens(expected):
        return 'matched'
    candidates=[]
    for line in prompt.splitlines():
        if re.search(r'(?:德语|旁白|台词|口播|角色[AB甲乙]|Voiceover|Sprecher(?:in)?|Dialog|sagt)\s*(?:[A-Z甲乙男女][：:]?|[：:])',line,re.I):
            candidates.extend(''.join(match) for match in QUOTED.findall(line))
    if candidates and speech_tokens(' '.join(candidates))==speech_tokens(expected):
        return 'matched'
    return 'needs_human_voice_check'
