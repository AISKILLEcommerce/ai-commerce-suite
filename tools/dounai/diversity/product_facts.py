"""Explicit product evidence. Context behavior is not a product performance claim."""
import copy,json
from pathlib import Path
from .library import digest

LISTS=('visible_facts','user_confirmed_facts','confirmed_selling_points','allowed_interactions','conditional_interactions','forbidden_claims','unknown_facts')
CONTEXT={'none','point_to_product','inspect_product','introduce_product','walk_past','read_nearby','daily_activity','pov_observe','compare_scene'}
DEMONSTRATIONS={'touch_product','move_product','arrange_product','assemble_product','clean_product','bend_product','water_test','load_test','demonstrate_confirmed_use'}

def normalize(value,product_name='',category=''):
    if value is None:value={}
    if not isinstance(value,dict):raise ValueError('product_facts必须是对象')
    result={k:copy.deepcopy(value.get(k,[])) for k in LISTS}
    for k in LISTS:
        if not isinstance(result[k],list) or any(not isinstance(x,(str,dict)) for x in result[k]):raise ValueError('事实列表格式不正确：'+k)
        if k!='conditional_interactions' and any(not isinstance(x,str) or not x.strip() for x in result[k]):raise ValueError('事实必须是非空文字：'+k)
    result.update(product_id=str(value.get('product_id','')),product_name=str(value.get('product_name') or product_name),category=str(value.get('category') or category),purchase_route=value.get('purchase_route','unknown'),offer_confirmed=value.get('offer_confirmed') is True,offer_details=str(value.get('offer_details','')),purchase_url=str(value.get('purchase_url','')))
    for field in ('confirmed_specifications','confirmed_functions','consumer_values'):
        if field not in value:continue
        entries=value[field]
        if not isinstance(entries,list) or any(not isinstance(x,str) or not x.strip() for x in entries):
            raise ValueError('事实或价值列表格式不正确：'+field)
        result[field]=list(entries)
    if 'offer' in value:result['offer']=copy.deepcopy(value['offer'])
    if 'gift_suitability' in value:result['gift_suitability']=copy.deepcopy(value['gift_suitability'])
    if result['purchase_route'] not in ('unknown','tiktok_product','shop_window','external'):raise ValueError('商品事实购买入口无效')
    if result['offer_confirmed'] and not result['offer_details'].strip():raise ValueError('确认优惠必须提供条件')
    if result['purchase_route']=='external':
        from urllib.parse import urlsplit
        url=urlsplit(result['purchase_url'])
        if url.scheme!='https' or not url.hostname or url.username or url.password:raise ValueError('外部购买入口需明确HTTPS地址')
    for c in result['conditional_interactions']:
        if not isinstance(c,dict) or c.get('interaction') not in DEMONSTRATIONS or not isinstance(c.get('requires'),list) or not c['requires']:raise ValueError('条件操作需interaction和明确requires事实')
    if any(x not in CONTEXT|DEMONSTRATIONS for x in result['allowed_interactions']):raise ValueError('未知商品操作，请使用标准操作代码')
    return result

def evidence(facts):
    return '\n'.join(facts.get(k,[])[i] for k in ('visible_facts','user_confirmed_facts','confirmed_selling_points','confirmed_specifications','confirmed_functions') for i in range(len(facts.get(k,[]))))

def supports(facts,requirements):
    known=set(evidence(facts).splitlines())
    for requirement in requirements:
        if requirement=='visible_appearance':
            if not facts['visible_facts']:return False
        elif requirement=='confirmed_offer':
            from .content_contract import offer_state
            if offer_state(facts)!='current_verified':return False
        elif requirement.startswith('interaction:'):
            if not allowed(facts,requirement.split(':',1)[1]):return False
        elif requirement not in known:return False
    return True

def allowed(facts,interaction):
    if interaction in CONTEXT:return True
    if interaction in facts['allowed_interactions']:return True
    known=set(facts['user_confirmed_facts']+facts['confirmed_selling_points']+facts.get('confirmed_specifications',[])+facts.get('confirmed_functions',[]))
    return any(c['interaction']==interaction and set(c['requires'])<=known for c in facts['conditional_interactions'])

def load_for_product(product,registry=None):
    from .history import product_key
    value=product.get('product_facts')
    if value is None and registry and Path(registry).exists():
        entries=json.loads(Path(registry).read_text(encoding='utf-8-sig'));value=entries.get(product_key(product),entries.get(product['product_name']))
    result=normalize(value,product['product_name'],product.get('category',''))
    if result['product_name']!=product['product_name']:raise ValueError('商品事实名称与当前商品不符')
    result['facts_key']=digest(result)
    return result


def category_value_guidance(facts):
    """Offer category reasoning to the author, not an automatically inserted claim."""
    known=' '.join(facts.get('user_confirmed_facts',[]))
    if facts.get('category')=='artificial_plant' and ('仿真' in known or 'künstlich' in known.casefold()):
        return {'supported_inference':'无需靠浇水或光照维持植物生长',
                'consumer_value':'摆放时可按装饰构图选择位置；可设计把浇水壶收好等不接触商品的场景',
                'does_not_establish':'免清洁、耐紫外线、可户外使用、防水、可塑形或组装方式'}
    return {}
