import json
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import flow_tests
from release5 import ledger, WORK
from release_a6 import initialize, windows
from release_external import import_one
from release_flow import approve
from release_worker import recover, set_running, take


class Worker(unittest.TestCase):
    def setUp(self):
        fixture = flow_tests.Flow()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture

    def prepare(self):
        f = self.fixture
        plan = f.create_plans()[0]
        with ledger(f.db, True) as db:
            approve(db, [plan], dict(f.scope, execution='offline', visibility=['private']))
        set_running(f.db, True)
        return plan

    def test_standalone_process_reserves_once(self):
        expected = self.prepare()
        command = [sys.executable, 'release_a6.py', '--db', str(self.fixture.db), 'serve', '--once']
        first = subprocess.run(command, capture_output=True, check=True)
        second = subprocess.run(command, capture_output=True, check=True)
        self.assertTrue(json.loads(first.stdout))
        self.assertFalse(json.loads(second.stdout))
        with ledger(self.fixture.db) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan WHERE id=?', (expected,)).fetchone()[0], 'scheduled')
            self.assertEqual([x[0] for x in db.execute('SELECT kind FROM facts ORDER BY sequence')], ['intent','scheduled'])

    def test_interruption_does_not_resubmit(self):
        self.prepare()
        self.assertIsNotNone(take(self.fixture.db))
        recover(self.fixture.db)
        self.assertIsNone(take(self.fixture.db))
        with ledger(self.fixture.db) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan').fetchone()[0], 'unknown')
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0], 1)

    def test_assisted_export_requires_separate_scope_and_cannot_repeat(self):
        from unittest.mock import patch
        from release_a6_catalog import save_accounts
        from release_flow import export_batch
        f = self.fixture
        plan = f.create_plans()[0]
        with ledger(f.db, True) as db:
            db.execute("UPDATE control SET value='assisted' WHERE name='flow_mode'")
            save_accounts(db, [dict(f.account, username='fixture', zone='Europe/Berlin',
                                   identity_evidence='synthetic only', post_permission=True)])
            scope = approve(db, [plan], dict(f.scope, execution='assisted', visibility=['private']))
        with patch('release_flow.ALPHA6_LEDGER', f.db), patch('release_flow.require_assisted_baseline'):
            path = export_batch(scope, [plan], f.db, f.home/'packets', assisted=True)
            packet = json.loads(path.read_text(encoding='utf8'))
            self.assertEqual(packet['mode'], 'assisted')
            self.assertEqual(packet['tasks'][0]['plan'], plan)
            self.assertTrue(packet['tasks'][0]['request'])
            with self.assertRaises(ValueError):
                export_batch(scope, [plan], f.db, f.home/'packets', assisted=True)
        with ledger(f.db) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan WHERE id=?', (plan,)).fetchone()[0],
                             'handed_off')

    def test_paused(self):
        self.prepare()
        set_running(self.fixture.db, False)
        self.assertIsNone(take(self.fixture.db))

    def test_revocation(self):
        self.prepare()
        from release_flow import revoke
        with ledger(self.fixture.db, True) as db:
            revoke(db, db.execute('SELECT id FROM flow_approval').fetchone()[0])
        self.assertIsNone(take(self.fixture.db))


class ImportAndWindows(unittest.TestCase):
    def test_real_mp4_and_renamed_duplicate(self):
        with TemporaryDirectory() as folder:
            home = Path(folder)
            registry = home/'ledger.sqlite3'
            initialize(registry, True)
            video = home/'synthetic.mp4'
            subprocess.run([str(WORK/'dual'/'ffmpeg.exe'), '-v', 'error',
                            '-f', 'lavfi', '-i', 'testsrc2=size=160x288:rate=12',
                            '-t', '2', '-c:v', 'libx264', str(video)], check=True)
            data = dict(path=str(video), market='DE', account_type='橱窗',
                        sku='FIXTURE-SKU', asset_version='v1', origin='合成画面')
            result = import_one(registry, data)
            self.assertEqual(result['state'], '待质检')
            renamed = video.rename(home/'renamed.mp4')
            with self.assertRaisesRegex(ValueError, '文件已登记'):
                import_one(registry, dict(data, path=str(renamed)))

    def test_seven_days_and_dst(self):
        tomorrow = (datetime.now()+timedelta(days=2)).date().isoformat()
        self.assertEqual(len(list(windows(tomorrow, 7, [600,660,720,780,840]))),35)
        with self.assertRaisesRegex(ValueError, '夏令时'):
            list(windows('2030-03-31', 1, [150]))


if __name__ == '__main__':
    unittest.main()

