"""Non-secret model profiles and immutable task selections."""
import json
import re
import sqlite3
from .core import db, settings

RESOLUTIONS = {'preview': '轻量预览（Mock）', '480p': '480p', '720p': '720p HD', '768p': '768P · MiniMax H3', '1080p': '1080p Full HD'}
CAPABILITIES = {'native_audio': '原生音频与口播', 'reference_image': '商品参考图',
                'duration': '指定时长', 'aspect_ratio': '指定画幅'}


def dimensions(resolution, aspect):
    if resolution not in RESOLUTIONS or aspect not in ('9:16', '16:9', '1:1'):
        raise ValueError('不支持的清晰度或画幅')
    sizes = {'preview': (360, 640, 480), '480p': (480, 854, 480),
             '720p': (720, 1280, 720), '768p': (768, 1360, 768), '1080p': (1080, 1920, 1080)}
    short, long, square = sizes[resolution]
    return (short, long) if aspect == '9:16' else ((long, short) if aspect == '16:9' else (square, square))


def quality_label(value):
    return RESOLUTIONS.get(value or 'preview', '未知清晰度')


def legacy_profiles():
    s = settings()
    return [dict(id=f'legacy-{kind}', kind=kind, name=f'原有默认{label}模型（.env）',
        provider=s[prefix+'_PROVIDER'], model=s[prefix+'_MODEL'],
        resolutions=list(RESOLUTIONS) if kind == 'video' else [],
        capabilities={k: s['VIDEO_'+k.upper()] == 'true' for k in CAPABILITIES} if kind == 'video' else {},
        api_url_env=prefix+'_API_URL', api_key_env=prefix+'_API_KEY', enabled=True, revision=0, legacy=True)
        for kind, label, prefix in [('text','文本','TEXT'), ('video','视频','VIDEO')]]


def list_profiles(c, include_disabled=False):
    items = legacy_profiles()
    for row in c.execute('SELECT * FROM model_profiles ORDER BY kind,id'):
        p = dict(row)
        p.update(id=f'profile-{p["id"]}', resolutions=json.loads(p['resolutions']),
                 capabilities=json.loads(p['capabilities']), enabled=bool(p['enabled']), legacy=False)
        if p['enabled'] or include_disabled:
            items.append(p)
    for p in items:
        p['runnable'] = p['provider'] == 'mock' or (p['kind'] == 'video' and p['provider'] in ('haomao','mili','reelbox')) or (p['kind']=='text' and p['provider']=='flu')
    return items


def save_profile(form):
    kind = str(form.get('kind', ''))
    name = str(form.get('name', '')).strip()
    provider = str(form.get('provider', '')).strip().lower()
    model = str(form.get('model', '')).strip()
    if kind not in ('text', 'video') or not 1 <= len(name) <= 80:
        raise ValueError('请选择模型类型，配置名称须为 1–80 字符')
    if not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', provider):
        raise ValueError('供应商标识只支持小写字母、数字、下划线和短横线')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}', model) or '://' in model or model.startswith('sk-'):
        raise ValueError('模型标识须为 1–120 位字母、数字或 . _ : / -，请勿填入地址或密钥')
    refs = [str(form.get(k, '')).strip() for k in ('api_url_env','api_key_env')]
    if any(x and not re.fullmatch(r'[A-Z_][A-Z0-9_]{0,79}', x) for x in refs):
        raise ValueError('API 配置请填写环境变量名称，如 VIDEO_A_API_KEY，不要填写实际地址或密钥')
    resolutions = form.getlist('resolutions') if hasattr(form, 'getlist') else form.get('resolutions', [])
    if isinstance(resolutions, str): resolutions = [resolutions]
    resolutions = list(dict.fromkeys(resolutions)) if kind == 'video' else []
    if kind == 'video' and (not resolutions or any(r not in RESOLUTIONS for r in resolutions)):
        raise ValueError('视频模型须选择至少一种支持的清晰度')
    caps = {k: bool(form.get(k)) for k in CAPABILITIES} if kind == 'video' else {}
    if provider=='flu' and kind!='text':raise ValueError('Flu 当前仅接入提示词工作台的文本创作，请选择文本模型')
    if provider == 'haomao':
        from .haomao import MODELS
        if kind != 'video' or model not in MODELS:
            raise ValueError('好猫仅接入 Seedance 视频模型，请填写 seedance-2.0-fast、seedance-2.0-mini 或文档中的 2.0 标识')
        if any(r not in ('480p', '720p') for r in resolutions):
            raise ValueError('此好猫适配器仅开放 480p / 720p，请取消其他清晰度')
        caps = dict.fromkeys(CAPABILITIES, True)
    if provider == 'mili':
        from .mili import MODEL_RESOLUTIONS
        if kind != 'video' or model not in MODEL_RESOLUTIONS or any(r not in MODEL_RESOLUTIONS[model] for r in resolutions):
            raise ValueError('米粒模型：minimax-h3-01 仅支持 768p；rk-re-minimax-h3 支持 480p / 768p / 1080p')
        caps = dict.fromkeys(CAPABILITIES, True)
    if provider == 'reelbox':
        from .reelbox import MODELS
        if kind!='video' or model not in MODELS or resolutions!=['768p']:
            raise ValueError('ReelBox请使用standard_portrait（竖屏）或standard（横屏），仅选择768P')
        caps = dict.fromkeys(CAPABILITIES, True)
    enabled = int(bool(form.get('enabled')))
    values = (kind, name, provider, model, json.dumps(resolutions), json.dumps(caps), *refs, enabled)
    try:
        with db(True) as c:
            n = str(form.get('id', ''))
            if n:
                if not n.isdigit(): raise ValueError('原有 .env 配置请在本机 .env 中修改，或另建模型配置')
                row = c.execute('SELECT kind FROM model_profiles WHERE id=?', (int(n),)).fetchone()
                if not row: raise ValueError('模型配置不存在')
                if row['kind'] != kind: raise ValueError('已有配置不能更改文本/视频类型，请另建配置')
                changed = c.execute('''UPDATE model_profiles SET kind=?,name=?,provider=?,model=?,resolutions=?,
                    capabilities=?,api_url_env=?,api_key_env=?,enabled=?,revision=revision+1
                    WHERE id=? AND revision=?''', (*values, int(n), int(form.get('revision', 0)))).rowcount
                if not changed: raise ValueError('此配置已被修改，请刷新后再保存')
                return int(n)
            return c.execute('''INSERT INTO model_profiles
                (kind,name,provider,model,resolutions,capabilities,api_url_env,api_key_env,enabled)
                VALUES (?,?,?,?,?,?,?,?,?)''', values).lastrowid
    except sqlite3.IntegrityError:
        raise ValueError('同类型的配置名称已存在，请使用其他名称') from None


def select_models(c, options):
    """Resolve fresh IDs, never trust a client-supplied snapshot or capability list."""
    catalog = {p['id']: p for p in list_profiles(c)}
    explicit = bool(options.get('text_model_id') or options.get('video_model_id') or options.get('resolution'))
    selected = {}
    for kind in ('text','video'):
        identity = options.get(f'{kind}_model_id') or f'legacy-{kind}'
        p = catalog.get(identity)
        if not p or p['kind'] != kind:
            raise ValueError('所选模型不存在、已停用或类型不匹配，请刷新页面重新选择')
        if not p['runnable']:
            raise ValueError('所选供应商尚未接入真实适配器；请先选择 Mock 模型测试')
        selected[kind] = p
    resolution = options.get('resolution') or 'preview'
    if resolution not in selected['video']['resolutions']:
        raise ValueError('所选视频模型不支持此清晰度，请重新选择')
    dimensions(resolution, options['aspect'])
    options['resolution'] = resolution
    config = settings()
    for kind, prefix in [('text','TEXT'), ('video','VIDEO')]:
        config[prefix+'_PROVIDER'] = selected[kind]['provider']
        config[prefix+'_MODEL'] = selected[kind]['model']
    for k in CAPABILITIES:
        config['VIDEO_'+k.upper()] = 'true' if selected['video']['capabilities'].get(k) else 'false'
    options['models'] = config
    # Preserve the legacy config-change guard for old callers with no selectors.
    if explicit:
        options['model_selection'] = selected
    else:
        options.pop('model_selection', None)
    return options
