"""No network. Screenshot observations are never imported into mx_item."""
from studio import *
from matrix import HOME
import csv,hashlib
folder=ROOT/'results/dual'
rows=list(csv.DictReader((folder/'reference.csv').open(encoding='utf-8-sig')))
assert len(rows)==12
for row in rows:
    content=(HOME.parent/'dual'/'reference'/row['file']).read_bytes()
    assert hashlib.sha256(content).hexdigest().upper()==row['sha256']
seen=['upload','immediate','schedule','draft','quick','ai','disclosure','posts']
profiles=[]
for p in ('128','120'):
    visible=seen+(['link','shop','showcase','search'] if p=='120' else [])
    profiles.append(dict(编号=p,类型='白号' if p=='128' else '橱窗号',证据='仅截图，不授予权限',
                        **{k:CAP_STATES[1] if k in visible else CAP_STATES[0] for k in CAPS}))
bookings=[]
for hour in (9,13,18):
    t=local('2026-12-14',hour*60+40,'Europe/Berlin')
    bookings.append(dict(profile='120',local=display(t,'Europe/Berlin'),beijing=display(t,'Asia/Shanghai'),utc=display(t,'UTC'),
        source='截图记录，非平台回执',published=None,analytics=False))
(folder/'reference.json').write_text(json.dumps(dict(profiles=profiles,bookings=bookings),ensure_ascii=False,indent=2),encoding='utf8')
print('12 hashes verified',bookings)
