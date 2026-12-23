"""Operator entry points for Level 0 release data and repeatable tests."""
import argparse
import time
import json
from pathlib import Path
from release_setup import prepare
from release_history import run
from release_intake import import_completed
from release5 import LAB, LEDGER, snapshot

def main():
    cli = argparse.ArgumentParser()
    commands = cli.add_subparsers(dest='command',required=True)
    commands.add_parser('prepare')
    commands.add_parser('history')
    intake = commands.add_parser('intake')
    intake.add_argument('queue',type=Path)
    intake.add_argument('archive',type=Path)
    intake.add_argument('--ids',nargs='+',help='仅扫描这些已存在的生产任务ID')
    intake.add_argument('--watch',type=int,default=0,help='按指定秒数只读轮询完成任务')
    backup = commands.add_parser('backup')
    backup.add_argument('destination',type=Path)
    args = cli.parse_args()
    if args.command=='prepare':
        prepare()
    elif args.command=='history':
        run()
    elif args.command=='intake':
        if args.watch and args.watch < 30:
            cli.error('轮询间隔至少 30 秒')
        while True:
            result = import_completed(args.queue,args.archive,ids=set(args.ids) if args.ids else None)
            if result:
                with (LAB/'intake-events.jsonl').open('a',encoding='utf8') as log:
                    for entry in result:
                        log.write(json.dumps(entry,ensure_ascii=False)+'\n')
            print('入库检查记录',len(result),flush=True)
            if not args.watch:
                break
            time.sleep(args.watch)
    elif args.command=='backup':
        print(snapshot(LEDGER,args.destination))

if __name__=='__main__':
    main()
