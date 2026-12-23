"""Real test submission, dedicated profiles and evidence export. No simulated path."""
import argparse
import asyncio
import json
from pathlib import Path
import httpx
from .provider import BitBrowser


async def main(args):
    async with httpx.AsyncClient(base_url=args.server, timeout=120, trust_env=False) as c:
        if args.command == 'export':
            r = await c.get(f'/api/tasks/{args.task}/report')
            r.raise_for_status()
            Path(args.output).write_text(json.dumps(r.json(), ensure_ascii=False, indent=2), encoding='utf-8')
            print(args.output)
        elif args.command == 'create-profiles':
            cfg = (await c.get('/api/config')).json()
            p = BitBrowser(cfg['base_url'], args.token or '')
            ids = []
            try:
                for i in range(args.count):
                    result = await p.request('/browser/update', {'name': f'BBLAB-{i+1:02d}',
                        'remark': 'Independent stability testing', 'platform': '', 'platformIcon': '',
                        'url': 'about:blank', 'userName': '', 'password': '', 'proxyMethod': 2,
                        'proxyType': 'noproxy', 'workbench': 'disable', 'browserFingerPrint': {}})
                    ids.append(result['id'])
                    print(json.dumps({'created_id': result['id']}, ensure_ascii=False), flush=True)
            finally:
                await p.aclose()
                Path(args.output).write_text(json.dumps(ids, indent=2), encoding='utf-8')
        elif args.command == 'suite':
            ids = json.loads(Path(args.profiles).read_text(encoding='utf-8-sig'))
            manifest = {'submitted': [], 'not_executed': []}
            cases = [('lifecycle', ids[:1], 100), ('cdp', ids[:1], 100),
                     *[('concurrent', ids[:n], 1) for n in (1, 3, 5, 10, 20)],
                     ('disconnect', ids[:1], 1), ('crash', ids[:1], 1), ('soak', ids[:1], 1)]
            for index, (kind, selected, iterations) in enumerate(cases):
                target = (1, 3, 5, 10, 20)[index-2] if 2 <= index <= 6 else 1
                if len(selected) != target or not ids:
                    manifest['not_executed'].append({'kind': kind, 'target': target, 'reason': 'insufficient distinct dedicated profiles'})
                    continue
                if kind == 'crash' and not args.allow_crash:
                    manifest['not_executed'].append({'kind': kind, 'reason': '--allow-crash required'})
                    continue
                r = await c.post('/api/tasks', json={'kind': kind, 'profile_ids': selected,
                    'iterations': iterations, 'timeout': 90000 if kind == 'soak' else 14400,
                    'duration': 86400, 'hold_seconds': 10, 'retries': 0})
                r.raise_for_status()
                manifest['submitted'].append({'kind': kind, 'target': target, 'id': r.json()['id']})
                Path(args.output).write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            Path(args.output).write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            print(json.dumps(manifest, indent=2))


parser = argparse.ArgumentParser()
parser.add_argument('--server', default='http://127.0.0.1:8765')
sub = parser.add_subparsers(dest='command', required=True)
p = sub.add_parser('export'); p.add_argument('task'); p.add_argument('--output', default='report.json')
p = sub.add_parser('create-profiles'); p.add_argument('--count', type=int, default=20); p.add_argument('--token'); p.add_argument('--output', default='profiles.json')
p = sub.add_parser('suite'); p.add_argument('--profiles', required=True); p.add_argument('--allow-crash', action='store_true'); p.add_argument('--output', default='suite.json')
if __name__ == '__main__':
    asyncio.run(main(parser.parse_args()))
