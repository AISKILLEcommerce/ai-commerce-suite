"""Window reservation for a permitted BitBrowser connection.

This module never connects to BitBrowser. A caller supplies the official
provider operations and is responsible for its account permission.
"""
from contextlib import contextmanager

from release_flow import require


class WindowWait(Exception):
    """Durable wait classification for the scheduler."""


@contextmanager
def session(quota, *, role, task, profile, list_live, connect_existing, open_profile):
    require(role in ('publication','production','rollover') and isinstance(task, str) and task,
            '浏览器资源调用身份无效')
    require(type(profile) is int and profile > 0, '需要经验证的比特档案序号')
    owner = f'{role}:{task}'

    def wait(code, reason):
        quota.state(task, code, reason)
        raise WindowWait(reason)

    if not quota.lease(profile, owner):
        wait('waiting_browser_session', '档案被其他任务占用')
    try:
        alive = list_live()
        require(isinstance(alive, dict) and all(type(key) is int and int(key)>0 for key in alive),
                '比特窗口清单无效')
        if profile in alive:
            endpoint = connect_existing(alive[profile])
            if not endpoint:
                wait('waiting_browser_session', '已有窗口暂不可复用')
            quota.reused()
        else:
            reason = quota.begin(profile, owner, len(alive))
            if reason:
                wait(reason, '等待可用浏览器窗口或额度')
            # Transport errors leave the pending intent intact until
            # the provider can establish whether an open was accepted.
            endpoint, exhausted = open_profile(profile)
            quota.finish(profile, owner, bool(endpoint), exhausted)
            if exhausted:
                wait('waiting_browser_quota', '平台报告已达打开次数上限')
            if not endpoint:
                wait('waiting_browser_session', '平台未提供可用会话')
        quota.state(task, 'browser_in_use', role)
        yield endpoint
    finally:
        quota.release(profile, owner)
