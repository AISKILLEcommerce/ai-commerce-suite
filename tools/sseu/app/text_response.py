"""Consume JSON or SSE once; retain only allowlisted transport diagnostics."""
import json,time
from .adapters import ProviderError

def content_text(value):
    if isinstance(value,str):return value
    if isinstance(value,list):return ''.join(x.get('text','') for x in value if isinstance(x,dict) and x.get('type') in ('text','output_text'))
    return ''

def consume(response,diag,progress,started,deadline):
    diag['http_status']=response.status_code
    if response.status_code!=200:
        from .retry_policy import retry_after
        diag['retry_after']=retry_after(response)
        code=response.status_code
        if code in (408,504,524):category='text_ai_gateway_timeout'
        elif code in (500,502,503):category='text_ai_gateway_unavailable'
        elif code in (400,401,402,403,404,422,429):category='text_ai_request_rejected'
        else:category='text_ai_http_error'
        raise ProviderError(category)
    sse='text/event-stream' in response.headers.get('content-type','').lower()
    diag['stream_received']=sse
    if not sse:
        body=bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body)>2*1024*1024:raise ProviderError('text_ai_response_too_large')
            if time.perf_counter()-started>deadline:raise ProviderError('text_ai_timeout')
        diag['response_bytes']=len(body)
        try:data=json.loads(body)
        except ValueError:raise ProviderError('text_ai_non_json_response') from None
        if not isinstance(data,dict) or not data.get('choices'):raise ProviderError('text_ai_missing_choices')
        choice=data['choices'][0];finish=choice.get('finish_reason');text=content_text(choice.get('message',{}).get('content'))
    else:
        parts=[];finish=None;total=0;last=0;diag['received_events']=0
        for line in response.iter_lines():
            if time.perf_counter()-started>deadline:raise ProviderError('text_ai_timeout')
            total+=len(line.encode('utf-8'))
            if total>2*1024*1024:raise ProviderError('text_ai_response_too_large')
            if not line.startswith('data:'):continue
            raw=line[5:].strip()
            if raw=='[DONE]':break
            if not raw:continue
            try:event=json.loads(raw)
            except ValueError:raise ProviderError('text_ai_invalid_stream') from None
            if not isinstance(event,dict) or event.get('error'):raise ProviderError('text_ai_stream_error')
            diag['received_events']+=1
            for choice in event.get('choices',[]):
                if choice.get('index',0)!=0:continue
                piece=content_text(choice.get('delta',{}).get('content'))
                if piece:parts.append(piece)
                if choice.get('finish_reason'):finish=choice['finish_reason']
            diag['content_chars']=sum(map(len,parts))
            if diag['content_chars']>50000:raise ProviderError('text_ai_response_too_large')
            if progress and time.perf_counter()-last>=1:progress(dict(diag));last=time.perf_counter()
        diag['response_bytes']=total;text=''.join(parts)
        if finish is None:raise ProviderError('text_ai_stream_interrupted')
    diag['finish_reason']=finish if finish in ('stop','length','content_filter','tool_calls') else 'other'
    diag['content_chars']=len(text)
    if finish=='length':raise ProviderError('text_ai_output_truncated')
    if finish not in (None,'stop'):raise ProviderError('text_ai_output_incomplete')
    if not text.strip():raise ProviderError('text_ai_empty_output')
    return text
