"""Local Alpha 6 publication console commands."""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from flow_allocator import allocate
from release5 import ALPHA6_LEDGER, LEDGER, create, ledger, pack, snapshot
from release_external import batch, rows
from release_a6_catalog import by_kind, migrate as migrate_catalog, save_accounts, save_listings
from release_flow import approve, export_batch, facts_head, initialise_anchor, migrate, preserve_baseline, ready, revoke
from release_worker import LIVE_MODES, serve, service_command


def initialize(registry, offline):
    if offline:
        if registry.resolve() == ALPHA6_LEDGER.resolve():
            raise ValueError('正式发布台账路径不能用于模拟')
        create(registry)
        migrate(registry)
        initialise_anchor(registry)
        with ledger(registry, True) as db:
            db.execute("INSERT INTO control VALUES ('flow_mode','synthetic')")
            db.execute("UPDATE control SET value='1' WHERE name='baseline_complete'")
            db.execute("UPDATE control SET value='0' WHERE name='stopped'")
        return
    with ledger(LEDGER) as db:
        original = LEDGER.with_suffix('.head').read_text(encoding='ascii')
        if original != facts_head(db):
            raise ValueError('源台账检查点不匹配')
    registry.parent.mkdir(parents=True, exist_ok=True)
    snapshot(LEDGER, registry)
    with ledger(registry) as db:
        if original != facts_head(db):
            raise ValueError('快照期间台账发生变化')
    with registry.with_suffix('.head').open('x', encoding='ascii') as marker:
        marker.write(original)
    if registry.resolve() == ALPHA6_LEDGER.resolve():
        with ledger(registry, True) as db:
            preserve_baseline(db, registry)
            db.execute("INSERT OR REPLACE INTO control VALUES ('flow_mode','assisted')")
            db.execute("UPDATE control SET value='0' WHERE name='stopped'")


def windows(start, days, minutes):
    zone = ZoneInfo('Europe/Berlin')
    midnight = datetime.fromisoformat(start)
    if midnight.tzinfo is not None or midnight.time() != datetime.min.time() or not 1 <= days <= 7:
        raise ValueError('请输入德国日期及 1 至 7 天')
    for day in range(days):
        for minute in sorted(set(minutes)):
            if type(minute) is not int or not 0 <= minute < 1440:
                raise ValueError('时间须为德国午夜起算的分钟数')
            naive = midnight + timedelta(days=day, minutes=minute)
            early = naive.replace(tzinfo=zone)
            if early.utcoffset() != naive.replace(tzinfo=zone, fold=1).utcoffset():
                raise ValueError('夏令时切换时段需指定其他时间')
            if early.timestamp() > datetime.now(zone).timestamp():
                yield early.isoformat()


def status(registry):
    with ledger(registry) as db:
        day = datetime.now(ZoneInfo('Europe/Berlin')).date().isoformat()
        metrics = dict(
            today=db.execute("SELECT count(*) FROM flow_plan WHERE day=? AND state!='cancelled'", (day,)).fetchone()[0],
            active=[row[0] for row in db.execute("SELECT DISTINCT subject FROM flow_plan WHERE state='submitting'")],
            blocked_imports=db.execute("SELECT count(*) FROM flow_event WHERE action='external_blocked'").fetchone()[0],
            failures=db.execute("SELECT count(*) FROM flow_event WHERE action='blocked'").fetchone()[0],
        )
        totals = {}
        for row in db.execute('''SELECT kind,evidence FROM facts WHERE kind IN ('scheduled','published')'''):
            response=json.loads(row['evidence'])
            channel=('assisted' if response.get('verification')=='user_reported' else
                     response.get('mode') or 'historical')
            totals.setdefault(channel,{}).setdefault(row['kind'],0)
            totals[channel][row['kind']]+=1
        gateway_reference=os.environ.get('DOUNAI_SHOP_GATEWAY_CONFIG')
        return dict(metrics=metrics, result_totals=totals, gateway_configured=bool(gateway_reference),
                    state=dict(db.execute('SELECT state,count(*) FROM flow_plan GROUP BY state')),
                    controls=dict(db.execute("SELECT name,value FROM control WHERE name IN ('flow_mode','a6_running','a6_command','a6_heartbeat')")),
                    adapters=LIVE_MODES,
                    events=[dict(row) for row in db.execute('SELECT * FROM flow_event ORDER BY id DESC LIMIT 50')])


def edit(registry, action, data):
    result = None
    with ledger(registry, True) as db:
        if action == 'accounts':
            save_accounts(db, data)
        elif action == 'listings':
            save_listings(db, data)
        elif action == 'admit':
            ready(db, data['sha256'], data['proof'])
        elif action == 'plan':
            proposed = list(windows(data['start'], data['days'], data['minutes']))
            migrate_catalog(db)
            accounts = by_kind(db, 'account')
            controls = dict(db.execute('SELECT name,value FROM control'))
            if 'accounts' in data and controls.get('flow_mode') == 'synthetic':
                accounts = {row['subject']: row for row in data['accounts']}
            listings = by_kind(db, 'listing')
            candidates = []
            for item in data['candidates']:
                selected = {}
                references = item.get('listing_keys', {})
                for subject, key in references.items():
                    if key in listings and listings[key]['subject'] == subject:
                        selected[subject] = listings[key]
                if controls.get('flow_mode') == 'synthetic':
                    selected.update(item.get('listings', {}))
                candidates.append(dict(item, listings=selected))
            result = allocate(db, candidates, accounts.values(), proposed)
        elif action == 'approve':
            result = approve(db, data['ids'], data['scope'])
        elif action == 'revoke':
            revoke(db, data['approval'])
    return result


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument('--db', type=Path, required=True)
    commands = cli.add_subparsers(dest='action', required=True)
    config_watch = commands.add_parser('watch-config')
    config_watch.add_argument('file', type=Path)
    commands.add_parser('watch-status')
    commands.add_parser('init').add_argument('--offline', action='store_true')
    scan = commands.add_parser('scan')
    scan.add_argument('directory', type=Path)
    scan.add_argument('metadata', type=Path)
    scan.add_argument('--watch', type=float)
    service = commands.add_parser('serve').add_mutually_exclusive_group()
    service.add_argument('--once', action='store_true')
    service.add_argument('--drain', action='store_true')
    handoff = commands.add_parser('export-manual')
    handoff.add_argument('file', type=Path)
    handoff.add_argument('destination', type=Path)
    for name in ('status', 'enable', 'pause', 'stop', 'emergency'):
        commands.add_parser(name)
    for name in ('import', 'admit', 'plan', 'approve', 'revoke', 'accounts', 'listings'):
        commands.add_parser(name).add_argument('file', type=Path)
    args = cli.parse_args()
    db_path = args.db.resolve()
    if db_path == LEDGER.resolve():
        cli.error('请选择 Alpha 6 独立台账')
    result = None
    if args.action == 'watch-config':
        from release_watch import configure
        config=json.loads(args.file.read_text(encoding='utf-8-sig'))
        configure(db_path,**config)
    elif args.action == 'watch-status':
        from release_watch import view
        result=view(db_path)
    elif args.action == 'init':
        initialize(db_path, args.offline)
    elif args.action == 'serve':
        from release_transport import load_connectors
        result = serve(db_path, args.once, drain=args.drain,
                       connectors=load_connectors(os.environ.get("DOUNAI_SHOP_GATEWAY_CONFIG")))
    elif args.action in ('enable', 'pause', 'stop', 'emergency'):
        service_command(db_path, args.action)
    elif args.action == 'export-manual':
        data = json.loads(args.file.read_text(encoding='utf-8-sig'))
        result = str(export_batch(data['approval'], data['ids'], db_path, args.destination, assisted=True))
    elif args.action == 'status':
        result = status(db_path)
    elif args.action == 'scan':
        metadata = json.loads(args.metadata.read_text(encoding='utf-8-sig'))
        if args.watch is not None and args.watch < 5:
            cli.error('扫描间隔至少为 5 秒')
        seen = {}
        while True:
            records = []
            for path in sorted(args.directory.glob('*')):
                if path.suffix.lower() != '.mp4' or not path.is_file():
                    continue
                stat = path.stat()
                signature = stat.st_size, stat.st_mtime_ns
                if seen.get(path) != signature:
                    records.append(dict(metadata, path=str(path)))
                    seen[path] = signature
            result = batch(db_path, records)
            if args.watch is None:
                break
            print(pack(result), flush=True)
            import time
            time.sleep(args.watch)
    elif args.action == 'import':
        result = batch(db_path, rows(args.file))
    else:
        data = json.loads(args.file.read_text(encoding='utf-8-sig'))
        result = edit(registry=db_path, action=args.action, data=data)
    print(pack(result))


if __name__ == '__main__':
    main()
