"""Local script templates, Mock video, and the Haomao Seedance video adapter."""
import json
import os
import shutil
import subprocess
import time
import uuid
from typing import Protocol
from .core import DATA, controlled, settings
from .models import dimensions

class ProviderError(Exception):
    def __init__(self, category, transient=False, unknown=False, terminal_generation=False, retry_after=0, safe_detail=''):
        self.category, self.transient, self.unknown = category, transient, unknown
        self.terminal_generation = terminal_generation
        self.retry_after = retry_after
        self.safe_detail = safe_detail
        super().__init__(category)

class VideoProvider(Protocol):
    def capabilities(self) -> dict: ...
    def submit(self, request: dict, client_id: str) -> str: ...
    def get_status(self, provider_id: str) -> str: ...
    def download(self, provider_id: str, target) -> None: ...

class TextProvider(Protocol):
    def generate(self, product: dict, options: dict, index: int) -> dict: ...

class MockText:
    def generate(self, product, options, index):
        if options.get('director_script'):
            return dict(options['director_script'])
        if options.get('automatic_text'):
            from .auto_text import script_for
            return script_for(options,index)
        if options.get('video_type_sequence'):
            from .distribution import local_script
            sequence=options['video_type_sequence']
            if not 1<=int(index)<=len(sequence):raise ProviderError('video_type_sequence_invalid')
            base=dict(options);base.pop('video_type_sequence')
            return local_script(self.generate(product,base,index),sequence[int(index)-1],product,base)
        if options.get('script_formula')=='de_scenario_v2':
            from .prompts import frozen_script
            sequence=options.get('script_sequence')
            if sequence is not None:
                from .prompts import digest
                if (not isinstance(sequence,list) or not sequence or digest(sequence)!=options.get('script_sequence_digest')
                        or not 1<=int(index)<=len(sequence)):
                    raise ProviderError('approved_script_sequence_invalid')
                script=sequence[int(index)-1]
                if not isinstance(script,dict) or script.get('formula_id')!='de_scenario_v2':
                    raise ProviderError('approved_script_sequence_invalid')
                return json.loads(json.dumps(script,ensure_ascii=False))
            return frozen_script(options)
        if options.get('script_formula'):
            from .formulas import build_script
            return build_script(product, options, index)
        # Fixed, bilingual demonstration templates; product facts aren't machine-translated.
        scenes = ['静态全景', '缓慢推进', '细节特写', '侧面展示', '俯视构图']
        scene = scenes[(index - 1) % len(scenes)]
        target = options['speech'].strip() or ('Entdecke dieses Produkt.' if options['language'] == 'de' else 'Discover this product.')
        if options['language'] not in ('de', 'en') and not options['speech'].strip():
            raise ProviderError('mock_language_requires_target_speech')
        script = dict(idea=f'创意 {index}：{scene}', scene=options['scene'], shot=scene,
                      consistency='保持参考图外观；不得添加未经确认的规格或功能',
                      target_speech=target, forbidden=product['banned'],
                      confirmed_facts=product['facts'])
        script['prompt'] = json.dumps(dict(**script, language=options['language'],
            tone=options['tone'], voice_style=options['voice'], duration=options['duration'],
            aspect=options['aspect'], style=options['style'], resolution=options.get('resolution', 'preview'), native_audio=True,
            instruction='由视频模型直接生成原生口播；只使用已确认事实'), ensure_ascii=False)
        all_text = script['prompt'].casefold()
        # Banned content is included in the negative prompt, so check positive content only.
        for word in product['banned'].splitlines():
            if word.strip() and word.strip().casefold() in (target + product['facts']).casefold():
                raise ProviderError('banned_claim_in_positive_content')
        return json.loads(json.dumps(script))

    def caption(self, script, options, index):
        if script.get('director'):
            return script['target_speech'], '#TikTokShop', script['translation_note']
        if script.get('formula_id'):
            return script['caption_de'], '#Produkt #Alltag', script['translation_note']
        if options['language'] == 'de':
            return f'Entdecke dieses Produkt. Perspektive {index}.', '#Produkt #Inspiration', f'探索这件商品。视角 {index}。'
        if options['language'] == 'en':
            return f'Discover this product. View {index}.', '#Product #Inspiration', f'探索这件商品。视角 {index}。'
        return script['target_speech'], '#Mock', '模拟模式无法翻译此语言，请人工填写中文翻译。'

class MockVideo:
    def __init__(self, config=None):
        self.config = config

    def capabilities(self):
        s = self.config or settings()
        return {k: s['VIDEO_' + k.upper()] == 'true' for k in ('native_audio', 'reference_image', 'duration', 'aspect_ratio')}

    def submit(self, request, client_id):
        mode = request['options']['scenario']
        if mode == 'auth':
            raise ProviderError('authentication_failed')
        if mode == '429' and request['attempts'] < 2:
            raise ProviderError('rate_limited', transient=True)
        if mode == 'unknown':
            raise ProviderError('submission_unknown', unknown=True)
        pid = uuid.uuid4().hex
        controlled(f'mock_jobs/{pid}.json', 'mock_jobs').write_text(json.dumps(dict(
            ready_at=time.time() + 1, request=request, client_id=client_id)), encoding='utf-8')
        return pid

    def job(self, pid):
        if not pid.isalnum():
            raise ProviderError('invalid_provider_id')
        p = controlled(f'mock_jobs/{pid}.json', 'mock_jobs')
        if not p.exists():
            raise ProviderError('provider_task_not_found')
        return json.loads(p.read_text(encoding='utf-8'))

    def get_status(self, pid):
        job = self.job(pid)
        if time.time() < job['ready_at']:
            return 'generating'
        if job['request']['options']['scenario'] == 'generation_fail':
            raise ProviderError('generation_failed', terminal_generation=True)
        return 'completed'

    def download(self, pid, target):
        job = self.job(pid)
        if job['request']['options']['scenario'] == 'download_fail':
            raise ProviderError('download_failed', transient=True)
        opts = job['request']['options']
        w, h = dimensions(opts.get('resolution', 'preview'), opts['aspect'])
        # Deliberately synthetic, silent audio; this is not AI footage or spoken narration.
        cmd = [binary('FFMPEG_PATH', 'ffmpeg'), '-y', '-f', 'lavfi', '-i',
               f'color=c=0x183d55:s={w}x{h}:r=24', '-f', 'lavfi', '-i',
               'anullsrc=r=44100:cl=stereo', '-t', str(opts['duration']),
               '-vf', "drawtext=text='MOCK TEST - NO AI SPEECH':fontcolor=white:fontsize=16:x=(w-text_w)/2:y=h/2",
               '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-movflags', '+faststart', '-f', 'mp4', str(target)]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
        except (OSError, subprocess.SubprocessError):
            raise ProviderError('ffmpeg_failed_check_tools') from None

def binary(env, fallback):
    value = os.getenv(env, fallback)
    p = shutil.which(value)
    if not p:
        raise ProviderError('missing_' + fallback)
    return p

def validate_media(path, duration=None, aspect=None, resolution=None, *, native_resolution=False, expected_size=None):
    try:
        r = subprocess.run([binary('FFPROBE_PATH', 'ffprobe'), '-v', 'error', '-show_streams',
             '-show_format', '-of', 'json', str(path)], check=True, capture_output=True, timeout=30)
        info = json.loads(r.stdout)
        vs = next(x for x in info['streams'] if x['codec_type'] == 'video')
        assert any(x['codec_type'] == 'audio' for x in info['streams'])
        actual = float(info['format']['duration'])
        assert actual > 0
        if duration is not None:
            assert abs(actual - duration) < 1
        if aspect:
            expected = {'9:16': 9/16, '16:9': 16/9, '1:1': 1}[aspect]
            assert abs(vs['width']/vs['height'] - expected) < .01
        if expected_size:assert (vs['width'],vs['height'])==expected_size
        if resolution:
            if resolution == '768p' or native_resolution:
                # Native H3 grids can vary the long edge. Never relabel 720p or
                # upscale a result; verify the true 768 short edge and ratio.
                assert min(vs['width'], vs['height']) == int(resolution.removesuffix('p'))
            else:
                assert (vs['width'], vs['height']) == dimensions(resolution, aspect)
        return info
    except (OSError, ValueError, KeyError, StopIteration, AssertionError, subprocess.SubprocessError):
        raise ProviderError('invalid_media') from None

def providers(options=None):
    s = options['models'] if options and 'models' in options else settings()
    if (s['TEXT_PROVIDER'] != 'mock' and not (s['TEXT_PROVIDER']=='flu' and (options or {}).get('automatic_text'))) or s['VIDEO_PROVIDER'] not in ('mock', 'haomao', 'mili', 'reelbox'):
        raise ProviderError('real_adapter_not_implemented_supply_official_docs')
    if s['VIDEO_PROVIDER']=='reelbox':
        from .reelbox import ReelBoxVideo
        return MockText(),ReelBoxVideo(s,(options or {}).get('model_selection',{}).get('video',{}))
    if s['VIDEO_PROVIDER'] == 'mili':
        from .mili import MiliVideo
        profile = (options or {}).get('model_selection', {}).get('video', {})
        return MockText(), MiliVideo(s, profile)
    if s['VIDEO_PROVIDER'] == 'haomao':
        from .haomao import HaomaoVideo
        profile = (options or {}).get('model_selection', {}).get('video', {})
        return MockText(), HaomaoVideo(s, profile)
    return MockText(), MockVideo(s)
