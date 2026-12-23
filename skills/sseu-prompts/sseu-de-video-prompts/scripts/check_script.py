"""Offline v2 script checker/renderer. Python standard library only; no API/DB."""
import argparse
import json
import re
import sys
from pathlib import Path
from _compiler import clean_brief,clean_shots,clean_text
from speech_profiles import compile_for_profile,PROFILES


def reject_credentials(value):
    if isinstance(value,dict):
        for key,item in value.items():
            if str(key).casefold() in ('api_key','apikey','authorization','access_token','password'):
                raise ValueError('输入含凭据字段，请移除密钥后再处理')
            reject_credentials(item)
    elif isinstance(value,list):
        for item in value:reject_credentials(item)
    elif isinstance(value,str) and re.search(r'\b(?:sk-[A-Za-z0-9_-]{20,}|RB-[A-Za-z0-9-]{8,}|Bearer\s+\S{8,})',value,re.I):
        raise ValueError('输入疑似含API凭据，请移除后再处理')


def check(payload,name,speech_profile=None):
    reject_credentials(payload);reject_credentials(name)
    if not isinstance(payload,dict) or not isinstance(payload.get('brief'),dict):
        raise ValueError('输入必须包含brief对象和七个shots')
    if any(payload.get(key,default)!=default for key,default in (('duration',15),('aspect','9:16'),('country','DE'),('language','de'))):
        raise ValueError('此检查器只验证德国德语15秒9:16网站模式；其他要求请使用通用稿')
    raw=dict(payload['brief'])
    raw.setdefault('input_mode','image_name');raw.setdefault('usage_mode','visual_only')
    brief=clean_brief(raw);shots=clean_shots(payload.get('shots'))
    product=dict(name=clean_text(name,120),banned='',facts=brief['confirmed_facts'])
    if not product['name']:raise ValueError('商品名称不能为空')
    profile=speech_profile or payload.get('speech_profile','fast_commerce')
    result,legacy=compile_for_profile(product,brief,shots,profile)
    result['source']='portable_skill_draft'
    return dict(brief=brief,shots=shots,speech_profile=profile,validation=dict(ready=result['ready'],issues=result['issues'],
        speech_profile=profile,legacy_website_ready=legacy['ready'],legacy_website_issues=legacy['issues'],
        word_count=result['word_count'],estimated_speech_seconds=result['estimated_speech_seconds'],
        scope='仅结构与文本规则检查；未核验图片事实、实际语音、人工审核或发布要求'),compiled=result)


def load(path):
    if path.stat().st_size>200000:raise ValueError('输入文件过大，请精简为单条脚本JSON')
    text=path.read_text(encoding='utf-8-sig').strip()
    if len(text)>50000:raise ValueError('输入超过当前网站的50000字符导入限制')
    if text.startswith('```'):
        text=re.sub(r'^```(?:json)?\s*','',text,flags=re.I)
        text=re.sub(r'\s*```$','',text)
    return json.loads(text)


def main():
    parser=argparse.ArgumentParser(description='离线检查德国15秒七镜头JSON，输出规则结果和视频提示词')
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--name',required=True,help='用户给出的商品名称')
    parser.add_argument('--out',type=Path,help='可选新输出路径；不覆盖已有文件')
    parser.add_argument('--format',choices=('json','text'),default='json')
    parser.add_argument('--speech-profile',choices=tuple(PROFILES),help='默认fast_commerce；网站原35词规则用legacy_website')
    args=parser.parse_args()
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    try:
        report=check(load(args.input),args.name,args.speech_profile)
        if args.format=='json':text=json.dumps(report,ensure_ascii=False,indent=2)+'\n'
        else:
            verdict='规则检查通过（未人工审核）' if report['validation']['ready'] else '规则检查未通过'
            issues='\n'.join(f"{i['level']}：{i['message']}" for i in report['validation']['issues'])
            text=report['compiled']['copy_text']+'\n\n'+verdict+'\n'+issues+'\n'
        if args.out:
            args.out.parent.mkdir(parents=True,exist_ok=True)
            with args.out.open('x',encoding='utf-8') as target:target.write(text)
            print(json.dumps(dict(output=str(args.out),validation=report['validation']),ensure_ascii=False))
        else:print(text,end='')
        return 0 if report['validation']['ready'] else 2
    except (OSError,ValueError,TypeError,KeyError) as error:
        # Never echo JSON data, credential values or a raw parser document.
        message=str(error) if isinstance(error,ValueError) and not isinstance(error,json.JSONDecodeError) else '文件读取、JSON格式或字段检查失败；原输入未修改'
        print(json.dumps(dict(error=message,ready=False),ensure_ascii=False))
        return 3


if __name__=='__main__':raise SystemExit(main())
