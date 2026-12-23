"""Assignment across verified accounts and proposed operating windows."""
from collections import Counter
import json
import sqlite3
from zoneinfo import ZoneInfo

from release_flow import planning, tz_time


def allocate(db, candidates, accounts, windows, max_tasks=250):
    allocations = []
    blocked = []
    zone = ZoneInfo('Europe/Berlin')
    usage = Counter()
    times = {}
    for existing in db.execute("SELECT subject,day,body FROM flow_plan WHERE state!='cancelled'"):
        usage[existing['subject'], existing['day']] += 1
        times.setdefault(existing['subject'], []).append(
            tz_time(json.loads(existing['body'])['when']).timestamp())
    ordered_windows = [(when, tz_time(when).astimezone(zone)) for when in sorted(
        set(windows), key=lambda value: tz_time(value).timestamp())]
    enabled = [account for account in accounts if account.get('enabled')]
    for candidate in candidates:
        if len(allocations) >= max_tasks:
            break
        reasons = []
        listings = candidate.get('listings') or {}
        for when, local in ordered_windows:
            day = local.date().isoformat()
            instant = local.timestamp()
            options = sorted(enabled, key=lambda account: usage[account.get('subject'), day])
            for account in options:
                subject = account.get('subject')
                limit = account.get('limit', 5)
                gap = account.get('gap', 60)
                if type(limit) is int and usage[subject, day] >= limit:
                    reasons.append('账号当日额度已满')
                    continue
                if type(gap) is int and any(abs(instant-timestamp)<gap*60 for timestamp in times.get(subject, [])):
                    reasons.append('发布时间间隔不足')
                    continue
                try:
                    allocation = planning(db, candidate['sha256'], account, when, candidate['description'],
                                          candidate['hashtags'], candidate['settings'], listings.get(subject))
                except (ValueError, OSError) as error:
                    reasons.append(str(error))
                    continue
                except sqlite3.IntegrityError:
                    reasons.append('素材已分配或额度已占用')
                    continue
                allocations.append(allocation)
                usage[subject, day] += 1
                times.setdefault(subject, []).append(instant)
                break
            else:
                continue
            break
        else:
            blocked.append(dict(sha256=candidate['sha256'],
                                reasons=list(dict.fromkeys(reasons)) or ['没有符合条件的账号或时间窗口']))
    return dict(assigned=allocations, blocked=blocked)
