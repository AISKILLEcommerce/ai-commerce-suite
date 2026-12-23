"""Conservative error classification. Codes are evidence; text alone never grants scope."""
import re

TEMPORARY_GENERATION_CODES={'temporary_generation_error','generation_timeout','generation_temporarily_unavailable'}

def uncertain(remote):
    error=remote.get('error') or {};code=str(error.get('code','') if isinstance(error,dict) else error).lower()
    return any(k in code for k in ('submission_not_confirmed','submission_unknown','unknown_submission','unconfirmed'))

def classify(remote):
    error=remote.get('error') or {};error=error if isinstance(error,dict) else {'message':str(error)}
    code=str(error.get('code','')).lower();message=str(error.get('message',remote.get('message',''))).lower();text=code+' '+message
    if uncertain(remote):return 'submission_unknown'
    if any(x in text for x in ('risk_control','risk_detected','security_block','风控','安全风控','风险控制')):return 'platform_risk_control'
    if any(x in text for x in ('verification','captcha','请完成验证','人工验证','需要验证')):
        if error.get('scope')=='account' and error.get('source') in ('platform','official') and error.get('account_id'):
            return 'account_verification_scoped'
        return 'manual_verification'
    if any(x in text for x in ('rate_limit','too_many_requests','请求过于频繁','请求频率','频率限制')):return 'rate_limit'
    if any(x in text for x in ('global_quota','organization_quota','service_quota','user_quota_limit','全局额度','整体额度','组织额度')):return 'global_quota_limit'
    if (code in ('auth_required','unauthorized','account_disabled','permission_denied')
            and error.get('scope')=='account' and error.get('source') in ('platform','official') and error.get('account_id')):
        return 'account_permission_scoped'
    if any(x in text for x in ('auth_required','unauthorized','permission','membership','account_disabled','权限','登录','账号异常','当前功能不可用')):return 'account_permission'
    if any(x in code for x in ('image','material','reference')) or any(x in message for x in ('图片无效','参考图异常','素材异常','图片过小')):return 'material_error'
    if (code in ('copyright_rejected','safety_rejected','content_policy_rejected','content_rejected')
            or any(x in text for x in ('copyright','policy_rejected','内容违规','侵权'))):return 'content_policy_error'
    if any(x in text for x in ('invalid_parameter','invalid_request','unsupported_model','参数异常')):return 'script_or_policy_error'
    if code in ('cooldown','account_cooldown','temporary_cooldown'):return 'temporary_cooldown'
    if code in ('network_error','connection_error','network_timeout'):return 'network_error'
    if any(x in text for x in ('service_unavailable','internal_error','server_busy','overloaded','服务异常','系统繁忙')):return 'platform_service_error'
    excluded=any(x in message for x in ('额度未扣除','未消耗额度','额度扣除失败','未扣额度'))
    candidate=code in ('quota_exhausted','account_quota_exhausted','request_quota_insufficient','insufficient_quota','insufficient_credit','credit_exhausted') or any(x in message for x in ('额度不足','额度耗尽','额度已用完','额度消耗完','今日额度已用完','insufficient credit'))
    if candidate and not excluded:
        scope=error.get('quota_scope') or remote.get('quota_scope')
        source=error.get('source') or remote.get('error_source')
        account=error.get('account_id') or remote.get('metadata',{}).get('account_id')
        model=error.get('model') or remote.get('model')
        if scope in ('global','service'):return 'global_quota_limit'
        if scope in ('organization','user','shared') and source in ('platform','official'):return 'shared_quota_limit'
        if (scope in ('model','account_model') and source in ('platform','official') and isinstance(model,str)
                and model and remote.get('status')=='failed'):
            if scope=='account_model' or error.get('quota_owner')=='account':
                return 'model_account_quota' if account else 'quota_scope_unknown'
            return 'model_shared_quota'
        if scope=='account' and source in ('platform','official') and account and remote.get('status')=='failed':return 'account_quota_confirmed'
        return 'quota_scope_unknown'
    if code in TEMPORARY_GENERATION_CODES and remote.get('status')=='failed':return 'temporary_generation_failure'
    if str(remote.get('status','')).lower() in ('failed','error','expired','cancelled','canceled'):return 'unknown_generation_failure'
    return ''

def message(remote):
    category=classify(remote)
    descriptions={'account_quota_confirmed':'已核实单账号额度耗尽，保留任务等待授权资源或额度恢复','quota_scope_unknown':'额度范围不明确，等待核对；禁止自动换号','global_quota_limit':'整体额度限制，停止新提交','rate_limit':'请求频率限制，停止新提交','platform_risk_control':'平台风控，停止新提交','manual_verification':'需要人工验证','account_permission':'账号权限或登录异常','account_permission_scoped':'仅此账号权限异常'}
    return descriptions.get(category,str(remote.get('error') or remote.get('message') or remote.get('status','生成失败')))
