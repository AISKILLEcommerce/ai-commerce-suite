"""Wall-clock soak using synthetic data and real child processes."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

from release_a6 import status
from release_a6_tests import Worker
from release5 import ledger
from release_flow import approve
from release_worker import service_command, take


def run(report, seconds):
    start = time.monotonic()
    def log(**data):
        with report.open('a', encoding='utf8') as stream:
            stream.write(json.dumps(dict(elapsed=round(time.monotonic()-start, 2), **data))+'\n')
    fixture = Worker()
    fixture.setUp()
    f = fixture.fixture
    child = None
    try:
        first, second = f.create_plans(2)
        with ledger(f.db, True) as db:
            scope = dict(f.scope, execution='offline', visibility=['private'])
            approve(db, [first], scope)
            due = datetime.now(timezone.utc)+timedelta(seconds=seconds/2)
            approve(db, [second], dict(scope, not_before=due.isoformat()))
        def launch():
            return subprocess.Popen([sys.executable, str(Path(__file__).with_name('release_a6.py')),
                                     '--db', str(f.db), 'serve'])
        service_command(f.db, 'enable')
        child = launch()
        log(event='spawn', pid=child.pid)
        while time.monotonic()-start < seconds:
            elapsed = time.monotonic()-start
            current = status(f.db)
            pulse = json.loads(current['controls'].get('a6_heartbeat', '{}'))
            log(event='heartbeat', states=current['state'], worker=pulse)
            if child.poll() is not None:
                raise RuntimeError('worker exited unexpectedly')
            if elapsed >= seconds/2 + 5 and current['state'].get('scheduled') == 2:
                break
            time.sleep(min(30, max(0.2, seconds/10)))
        assert status(f.db)['state'].get('scheduled') == 2
        child.terminate()
        child.wait(timeout=10)
        service_command(f.db, 'enable')
        child = launch()
        log(event='restart', pid=child.pid)
        while time.monotonic()-start < seconds:
            assert child.poll() is None
            time.sleep(min(15, max(0.1, seconds-(time.monotonic()-start))))
            log(event='heartbeat', states=status(f.db)['state'])
        service_command(f.db, 'stop')
        child.wait(timeout=15)
        log(event='passed', states=status(f.db)['state'])
    except BaseException as error:
        log(event='failed', reason=repr(error))
        raise
    finally:
        if child and child.poll() is None:
            child.terminate()
            child.wait(timeout=10)
        fixture.doCleanups()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('report', type=Path)
    parser.add_argument('--seconds', type=int, default=3600)
    args = parser.parse_args()
    run(args.report, args.seconds)
