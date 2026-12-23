"""Offline v2 script checker/renderer. Python standard library only; no API/DB."""
import argparse
import json
import re
import sys
from pathlib import Path
from _compiler import clean_brief,clean_shots,clean_text,compile_model_prompt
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


def check(payload,name,speech_profile=None,compilation_mode=None,prompt_options=None):
    reject_credentials(payload);reject_credentials(name)
    if not isinstance(payload,dict) or not isinstance(payload.get('brief'),dict):
        raise ValueError('输入必须包含brief对象和七个shots')
    if any(payload.get(key,default)!=default for key,default in (('duration',15),('aspect','9:16'),('country','DE'),('language','de'))):
        raise ValueError('此检查器只验证德国德语15秒9:16网站模式；其他要求请使用通用稿')
    v34=payload.get('creative_profile',{}).get('execution_version')=='sseu-execution-3.4'
    compilation_mode=compilation_mode or ('optimized' if v34 else 'original')
    raw=dict(payload['brief'])
    raw.setdefault('input_mode','image_name');raw.setdefault('usage_mode','visual_only')
    version=payload.get('script_schema_version',2)
    if type(version) is not int or version not in (2,3):raise ValueError('脚本schema版本无效')
    brief=clean_brief(raw);shots=clean_shots(payload.get('shots'),version)
    product=dict(name=clean_text(name,120),banned='',facts=brief['confirmed_facts'])
    if not product['name']:raise ValueError('商品名称不能为空')
    profile=speech_profile or payload.get('speech_profile','fast_commerce')
    visual=payload.get('visual_profile')
    if version==3 and isinstance(payload.get('product_facts'),dict):
        from pathlib import Path
        root=str(Path(__file__).resolve().parents[3])
        if root not in sys.path:sys.path.insert(0,root)
        from diversity.product_facts import normalize,evidence
        facts=normalize(payload['product_facts'],name)
        product['facts']=evidence(facts);product['name']=product['name']
    result,legacy=compile_for_profile(product,brief,shots,profile,visual,version)
    if version==3:
        from diversity.creative_validator import validate_script
        quality=validate_script(payload,result,check_plan=False)
        result['quality']=quality
        for item in quality['hard_error']:result['issues'].append(dict(field=item['field'],message=item['message'],level='error'))
        result['ready']=not any(i['level']=='error' for i in result['issues'])
    if compilation_mode not in ('original','optimized','compact'):raise ValueError('未知提示词编译模式')
    if compilation_mode!='original' and not v34:
        if version!=3:raise ValueError('optimized/compact当前仅支持V3；V2请使用original')
        result=compile_model_prompt(result,payload,compilation_mode,prompt_options)
    if version==3:
        from diversity.content_contract import audit,spoken_numbers,WORDS
        # One canonical final narration feeds prompt, preview, timing and segments.
        segments=[dict(v,text=spoken_numbers(v['text'])) for v in result['voice_segments']]
        old_target=result['target_speech']; final=' '.join(v['text'] for v in segments)
        for before,after in zip(result['voice_segments'],segments):
            result['prompt']=result['prompt'].replace('„'+before['text']+'“','„'+after['text']+'“')
        if payload.get('voice_beats'):
            beats=payload['voice_beats']
            if not isinstance(beats,list) or not beats or beats[0]['start']!=0 or beats[-1]['end']!=15 or any(b['end']<=b['start'] for b in beats) or any(a['end']!=b['start'] for a,b in zip(beats,beats[1:])):raise ValueError('voice_beats必须连续覆盖0–15秒')
            if ' '.join(b['text'] for b in beats) != old_target:raise ValueError('voice_beats必须引用同一权威audio_de，不得另写一版台词')
            segments=[dict(b,text=spoken_numbers(b['text'])) for b in beats];final=' '.join(v['text'] for v in segments)
            import re as _re
            result['prompt']=_re.sub(r'\d+(?:\.\d+)?[–-]\d+(?:\.\d+)?秒：„[^“]*“','',result['prompt'])
            result['prompt']+='\n'+'\n'.join(str(v['start'])+'–'+str(v['end'])+'秒：„'+v['text']+'“' for v in segments)
        result['voice_segments']=segments;result['target_speech']=final;result['model_target_speech']=final;result['model_voice_segments']=segments
        result['word_count']=len(WORDS.findall(final))
        speed=PROFILES[profile];result['estimated_speech_seconds']=[round(result['word_count']/speed['rate'][1]+speed['padding'],1),round(result['word_count']/speed['rate'][0]+speed['padding'],1)]
        if result.get('prompt_optimization'):
            result['prompt_optimization'].update(characters=len(result['prompt']),german_words_model=result['word_count'])
        # Only compiler/global boilerplate yields to authored concrete first frame.
        head,sep,tail=result['prompt'].partition('【分镜】' if '【分镜】' in result['prompt'] else '【0–')
        fixes=[]
        if any('叶片' in shot['framing'].split('；')[0] and ('近景' in shot['framing'] or '特写' in shot['framing']) for shot in shots):
            for template in ('，保留商品完整轮廓','，商品完整或指定局部清楚入镜'):
                if template in head:head=head.replace(template,'');fixes.append(dict(before=template,after='',basis='全局通用完整轮廓模板与作者叶片局部镜头冲突；保留具体分镜'))
        opening_template=visual.get('parameters',{}).get('opening_hook',{}).get('prompt','') if visual else ''
        if opening_template and payload.get('hook',{}).get('hook_visual') and opening_template!=payload['hook']['hook_visual']:
            before='首帧：'+opening_template
            if before in head:head=head.replace(before,'');fixes.append(dict(before=before,after=payload['hook']['hook_visual'],basis='全局首帧通用模板让位于作者明确写出的首帧；具体画面仍在首镜'))
        result['prompt']=head+sep+tail
        if payload.get('production_contract') and not v34:
            contract=payload['production_contract']
            cues=['【生活拍摄执行】普通德国家庭手机拍摄，允许真实生活痕迹；主体曝光明亮，保留绿叶自然层次和参考原色，白盆不过曝。']
            for beat in contract.get('opening_beats',[]):
                cues.append(str(beat.get('at'))+'秒画面事件：'+str(beat.get('event',''))+'；可见信息：'+str(beat.get('payoff','')))
            for i,shot in enumerate(payload.get('shots',[]),1):
                for beat in shot.get('information_beats',[]):
                    cues.append('镜头'+str(i)+'的镜内信息变化：'+str(beat))
            result['prompt']+='\n'+'\n'.join(cues)
            from _prompt_modes import detect
            for finding in detect(payload):
                if finding.get('severity') in ('error','manual_review'):
                    result['issues'].append(dict(level='error',field=finding['field'],message=finding['code']+'：'+str(finding['evidence'])))
            if len(result['prompt'])>7000:result['issues'].append(dict(level='error',field='prompt',message='最终提示词超过7000字符'))
        if v34:
            from diversity.prompt_v34 import render
            result=render(result,payload,compilation_mode)
            fixes=[]
        result['template_fixes']=fixes
        result['content_contract']=audit(payload,result)
        for finding in result['content_contract']['findings']:
            result['issues'].append(dict(field=finding['field'],message=finding['code']+'：'+finding['reason']+' 原文：'+finding['original'],level='error' if finding['level']=='error' else 'warning'))
        result['ready']=not any(i['level']=='error' for i in result['issues'])
        import hashlib as _hashlib
        result['final_prompt_sha256']=_hashlib.sha256(result['prompt'].encode('utf-8')).hexdigest()
        result['operator_preview']=dict(final_prompt_sha256=result['final_prompt_sha256'],compilation_mode=compilation_mode,first_subtitle=shots[0]['subtitle_de'],final_speech=final,voice_segments=segments,review_shots=result['content_contract']['findings'],creative_intent=payload.get('creative_intent',''))
        result['copy_text']='最终实际模式：'+compilation_mode+'\n首屏字幕：'+shots[0]['subtitle_de']+'\n最终德语口播：'+final+'\n\n'+result['prompt']
    if payload.get('production_contract'):
        from diversity.ugc_policy import audit as ugc_audit
        result['issues'].extend(ugc_audit(payload))
        result['ready']=not any(i['level']=='error' for i in result['issues'])
        result.setdefault('operator_preview',{})['production_review']=ugc_audit(payload)
        result['operator_preview']['subtitle_delivery']='自动制作可见德语字幕衍生版；脚本编排字幕待音轨复核'
    result['source']='portable_skill_draft'
    return dict(brief=brief,shots=shots,speech_profile=profile,visual_profile=visual,script_schema_version=version,creative_profile=payload.get('creative_profile'),validation=dict(ready=result['ready'],issues=result['issues'],
        speech_profile=profile,legacy_website_ready=legacy['ready'] if version==2 else False,legacy_website_issues=legacy['issues'] if version==2 else [dict(level='error',field='schema',message='V3仅本地动态格式，不是原网站七镜格式')],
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
    parser=argparse.ArgumentParser(description='离线检查德国15秒SSEU V2七镜或V3动态分镜，输出规则结果和完整提示词')
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--name',required=True,help='用户给出的商品名称')
    parser.add_argument('--out',type=Path,help='可选新输出路径；不覆盖已有文件')
    parser.add_argument('--format',choices=('json','text'),default='json')
    parser.add_argument('--speech-profile',choices=tuple(PROFILES),help='默认fast_commerce；网站原35词规则用legacy_website')
    parser.add_argument('--compilation-mode',choices=('original','optimized','compact'),default=None)
    parser.add_argument('--prompt-options',type=Path,help='可配置口播建议值JSON；不改变原兼容上限')
    args=parser.parse_args()
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
    try:
        report=check(load(args.input),args.name,args.speech_profile,args.compilation_mode,json.loads(args.prompt_options.read_text(encoding='utf-8-sig')) if args.prompt_options else None)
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
