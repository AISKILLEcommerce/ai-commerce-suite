"""Capacity verification using a temporary synthetic publication registry."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from random import Random
import subprocess
import sys
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from release5 import file_hash, ledger, register
from release_a6 import initialize, windows
from release_flow import approve, ready
from flow_allocator import allocate
from release_worker import set_running


def main():
    random = Random(6)
    zone = ZoneInfo('Europe/Berlin')
    start = (datetime.now(zone)+timedelta(days=1)).date().isoformat()
    slots = list(windows(start, 7, range(600, 900, 60)))
    with TemporaryDirectory() as folder:
        directory = Path(folder)
        registry = directory/'fixture.sqlite3'
        initialize(registry, True)
        candidates, accounts, listings = [], [], {}
        subjects = [f'test-{index}' for index in range(50)]
        with ledger(registry, True) as db:
            for account_index, subject in enumerate(subjects):
                shop = account_index % 2 == 0
                account = dict(subject=subject, type='橱窗' if shop else '白号', binding=subject,
                               market='DE', language='de-DE', verified=True, enabled=True)
                product = dict(subject=subject, market='DE', sku='TEST', asset_version='v1', variant='TEST-V',
                               id='100000000000000001', permission='allowed', status='active',
                               source='Mein Shop', name='Synthetic', evidence='fixture', stock=10, price='79',
                               currency='EUR', checked_at=datetime.now(zone).isoformat()) if shop else None
                accounts.append(account)
                if product:
                    listings[subject] = product
                for index in range(5):
                    identity = f'{subject}-{index}'
                    file = directory/(identity+'.fixture')
                    file.write_text(identity)
                    sha = file_hash(file)
                    fp = dict(rule=1, duration=5, frames=[random.getrandbits(64) for _ in range(15)], audio=[])
                    register(db, sha, 'new', fp, path=str(file), asset=identity, sku='TEST',
                             evidence=dict(external=True, technical=True, version='v1', account_type=account['type']))
                    ready(db, sha, dict(product_quality='pass', quality_evidence='fixture',
                                        unpublished_evidence='fixture', rights_evidence='fixture',
                                        sku='TEST', asset_version='v1', ai=True, commercial=shop))
                    candidates.append(dict(sha256=sha, description='Testmaterial', hashtags=['#Test'],
                        settings=dict(ai=True, commercial=shop, hd=True, comments=True,
                                      method='schedule', visibility='private'),
                        listings=listings if shop else {}))
            result = allocate(db, candidates, accounts, slots)
            ids = result['assigned']
            assert len(ids)==250 and not result['blocked'], result['blocked']
            approve(db, ids, dict(limit=250, expires=slots[0], adapter='manual', execution='offline',
                                  subjects=subjects, methods=['schedule'], skus=['TEST'], visibility=['private']))
        set_running(registry, True)
        subprocess.run([sys.executable, 'release_a6.py', '--db', str(registry), 'serve', '--drain'], check=True)
        with ledger(registry) as db:
            receipts = [json.loads(row[0]) for row in db.execute("SELECT evidence FROM facts WHERE kind='scheduled'")]
            assert len(receipts) == 250 and len({r['request'] for r in receipts}) == 250
            assert sum(r['account_type']=='橱窗' and bool(r['variant']) for r in receipts) == 125
            assert db.execute('SELECT count(DISTINCT day) FROM flow_plan').fetchone()[0]==1
            assert not db.execute('SELECT subject FROM flow_plan GROUP BY subject,day HAVING COUNT(*)>5').fetchall()
            print(json.dumps(dict(accounts=50, plans=250, scheduled_offline=250, shop=125, ordinary=125,
                                  seven_day_available_slots_per_account=len(slots), live=0)))


if __name__ == '__main__':
    main()
