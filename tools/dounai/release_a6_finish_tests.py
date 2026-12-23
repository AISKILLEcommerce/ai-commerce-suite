import json
from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from browser_resources import shared_quota
from release_a6 import status
from release_a6_catalog import save_accounts
import release_a6_tests
from release5 import ledger
from release_flow import reschedule
from release_protocol import DirectPostProtocol, ShopProtocol, assess
from release_worker import service_command


class ProtocolTests(unittest.TestCase):
    def test_direct_contract(self):
        task = dict(duration=8, description='Beispiel', hashtags=['#Beispiel'],
                    settings=dict(method='immediate', visibility='SELF_ONLY', ai=True,
                                  commercial=True, promotion='own_brand', comments=True))
        creator = dict(privacy_level_options=['SELF_ONLY'], max_video_post_duration_sec=60)
        url, payload = DirectPostProtocol.initialize_request(task, creator, 12345, True, True)
        self.assertTrue(url.endswith('/video/init/'))
        self.assertTrue(payload['post_info']['brand_organic_toggle'])
        self.assertEqual(payload['source_info']['total_chunk_count'], 1)
        with self.assertRaisesRegex(ValueError, '授权'):
            DirectPostProtocol.initialize_request(task, creator, 12345, True, False)
        self.assertEqual(DirectPostProtocol.read_status({'error': {'code': 'auth'}})['state'], 'unknown')
        self.assertEqual(DirectPostProtocol.read_status({'error': {'code': 'ok'},
            'data': {'status': 'PUBLISH_COMPLETE', 'publicaly_available_post_id': [1234567890]}})['work_ids'],
            ['1234567890'])

    def test_shop_precheck_binds_anchor(self):
        task = dict(sku='SKU', product=dict(market='DE',permission='allowed', id='1234567890123456789',
                    variant='BLUE',sku='SKU'), settings=dict(method='immediate',ai=True))
        anchor = ShopProtocol.anchor(task)
        evidence = dict(file_id='upload-1', anchor=anchor, result='pass', evidence='receipt')
        self.assertEqual(ShopProtocol.prechecked_post(task, 'upload-1', evidence)['anchor'], anchor)
        with self.assertRaises(ValueError):
            ShopProtocol.prechecked_post(task, 'upload-2', evidence)
        self.assertEqual(len(assess('shop','schedule')), 2)

    def test_direct_staged_upload_uses_only_fixture_transport(self):
        from release_live_adapters import DirectVideoAdapter
        class Transport:
            subject = 'fixture'
            method = 'direct_post'
            upload_hosts = {'upload.invalid'}

            def post(self, url, body):
                if 'creator_info' in url:
                    return dict(error={'code':'ok'}, data=dict(privacy_level_options=['SELF_ONLY'],
                                                               max_video_post_duration_sec=60))
                if url.endswith('/video/init/'):
                    return dict(error={'code':'ok'}, data=dict(publish_id='fixture123',
                                                               upload_url='https://upload.invalid/file'))
                return dict(error={'code':'ok'}, data={'status':'PROCESSING_UPLOAD'})

            def put(self, url, stream, headers):
                assert stream.read() == b'fixture'
                assert headers['Content-Range'] == 'bytes 0-6/7'

        events = []
        with TemporaryDirectory() as directory:
            path = Path(directory)/'fixture.mp4'
            path.write_bytes(b'fixture')
            task = dict(subject='fixture', source=str(path), duration=8, description='Testmaterial', hashtags=[],
                        settings=dict(ai=True, commercial=False, comments=True, method='immediate',
                                      visibility='SELF_ONLY'))
            adapter = DirectVideoAdapter(Transport(),lambda stage,data: events.append((stage,data)))
            self.assertEqual(adapter.submit(task,'fixture',{'approved':True,'disclosures':True})['state'],
                             'processing')
            self.assertEqual(adapter.reconcile('fixture123')['state'],'processing')
            self.assertEqual([stage for stage,data in events],
                             ['initialize_intent','remote_reference','upload_intent','upload_complete'])

    def test_shared_window_and_observed_limit(self):
        with TemporaryDirectory() as folder:
            settings = dict(timezone='Asia/Shanghai', reset='00:00', window_capacity=10, daily_opens=50, plan='A+')
            producer = shared_quota(folder, settings)
            publisher = shared_quota(folder, settings)
            self.assertTrue(producer.lease(128, 'production'))
            self.assertFalse(publisher.lease(128, 'publish'))
            self.assertTrue(publisher.lease(120, 'publish'))
            publisher.observe(49, 1, 'platform fixture')
            self.assertIsNone(producer.begin(128, 'production', 8))
            self.assertEqual(publisher.begin(120, 'publish', 9),'waiting_browser_quota')
            producer.finish(128, 'production', True)
            self.assertEqual(publisher.begin(120, 'publish', 0),'waiting_browser_quota')
            self.assertTrue(producer.renew(128, 'production'))
            self.assertEqual(publisher.status()['remaining'], 1)
            self.assertEqual(publisher.status()['admission_remaining'], 0)
            self.assertEqual(len(publisher.status()['leases']), 2)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.worker = release_a6_tests.Worker()
        self.worker.setUp()
        self.addCleanup(self.worker.doCleanups)
        self.fixture = self.worker.fixture

    def test_single_instance_heartbeat_and_stop(self):
        registry = self.fixture.db
        args = [sys.executable, 'release_a6.py', '--db', str(registry), 'serve']
        service_command(registry,'enable')
        child = subprocess.Popen(args)
        try:
            limit = time.monotonic()+12
            while 'a6_heartbeat' not in status(registry)['controls'] and time.monotonic()<limit:
                time.sleep(.1)
            pulse = json.loads(status(registry)['controls']['a6_heartbeat'])
            self.assertEqual(pulse['pid'], child.pid)
            second = subprocess.run(args+['--once'], capture_output=True, timeout=10)
            self.assertNotEqual(second.returncode, 0)
            service_command(registry,'stop')
            self.assertEqual(child.wait(timeout=10),0)
            self.assertEqual(json.loads(status(registry)['controls']['a6_heartbeat'])['state'],'stopped')
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)

    def test_process_exit_after_intent_blocks_repeat(self):
        plan = self.worker.prepare()
        registry = self.fixture.db
        code = ("import time,sys; from release_worker import take; "
                "assert take(sys.argv[1]); time.sleep(30)")
        child = subprocess.Popen([sys.executable,'-c',code,str(registry)])
        try:
            deadline = time.monotonic()+10
            while status(registry)['state'].get('submitting') != 1 and time.monotonic()<deadline:
                time.sleep(.05)
            self.assertEqual(status(registry)['state'].get('submitting'),1)
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)
        second = subprocess.run([sys.executable,'release_a6.py','--db',str(registry),'serve','--once'],
                                capture_output=True, check=True, timeout=10)
        self.assertFalse(json.loads(second.stdout))
        with ledger(registry) as db:
            self.assertEqual(db.execute('SELECT state FROM flow_plan WHERE id=?',(plan,)).fetchone()[0],'unknown')
            self.assertEqual([row[0] for row in db.execute('SELECT kind FROM facts ORDER BY sequence')],
                             ['intent','unknown'])
            self.assertEqual(db.execute('SELECT count(*) FROM claims').fetchone()[0],1)

    def test_reschedule_preserves_plan_and_revokes_old_revision(self):
        plan = self.worker.prepare()
        f = self.fixture
        with ledger(f.db,True) as db:
            account = dict(f.account, username='fixture',zone='Europe/Berlin',identity_evidence='fixture',
                           post_permission=True)
            save_accounts(db,[account])
            revision = db.execute('SELECT revision FROM flow_plan WHERE id=?',(plan,)).fetchone()[0]
            when = (datetime.fromisoformat(f.when)+timedelta(hours=1)).isoformat()
            reschedule(db,{plan:when})
            changed = db.execute('SELECT * FROM flow_plan WHERE id=?',(plan,)).fetchone()
            self.assertNotEqual(revision,changed['revision'])
            self.assertEqual(json.loads(changed['body'])['when'],when)
        from release_worker import take
        self.assertIsNone(take(f.db))

    def test_desktop_tabs_and_functional_pause_button(self):
        import tkinter as tk
        from tkinter import ttk
        from release_a6_ui import Desktop
        root = tk.Tk()
        try:
            root.withdraw()
            app = Desktop(root, self.fixture.db)
            self.assertEqual(len(app.book.tabs()), 7)
            for index in range(7):
                app.book.select(index)
                root.update_idletasks()
            def children(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from children(child)
            buttons = {button.cget('text'):button for button in children(root) if isinstance(button,ttk.Button)}
            for text in ('刷新','暂停领取','停止服务'):
                buttons[text].invoke()
            self.assertEqual(status(self.fixture.db)['controls']['a6_command'], 'stop')
        finally:
            root.update_idletasks()
            root.destroy()

    def test_desktop_material_to_approval(self):
        from datetime import timezone
        import tkinter as tk
        from tkinter import ttk
        from release_a6_ui import Desktop
        from release5 import WORK
        root = tk.Tk()
        try:
            root.withdraw()
            f = self.fixture
            media = f.home/'desk-synthetic.mp4'
            subprocess.run([str(WORK/'dual'/'ffmpeg.exe'),'-v','error','-f','lavfi','-i',
                            'testsrc2=size=160x288:rate=12','-t','2','-c:v','libx264',str(media)],check=True)
            app = Desktop(root, f.db)
            notices = []
            app.show = lambda title,data: notices.append((title,data))
            responses = []
            def reply(title,initial):
                overrides = responses.pop(0)
                if callable(overrides):
                    return overrides(initial)
                return dict(initial, **overrides)
            app.form = app.fields = reply
            def children(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from children(child)
            def click(label):
                widget = next(child for child in children(root)
                              if isinstance(child,ttk.Button) and child.cget('text')==label)
                with patch('release_a6_ui.messagebox.showerror') as errors:
                    widget.invoke()
                    self.assertFalse(errors.called, errors.call_args)
            responses.append(dict(sku='STAGING',asset_version='v1',origin='合成测试'))
            with patch('release_a6_ui.filedialog.askopenfilenames', return_value=[str(media)]):
                click('选择视频')
            sha, = app.media.keys()
            app.tables['素材'].selection_set(sha)
            responses.append(dict(sku='TEST'))
            click('批量绑定 SKU')
            responses.append(dict(description='Testmaterial',hashtags=['#Test']))
            click('编辑文案')
            responses.append(dict(product_quality='pass',quality_evidence='合成专用',
                                  unpublished_evidence='合成专用',rights_evidence='合成专用'))
            click('登记质检和使用权')
            self.assertEqual(app.media[sha]['sku'],'TEST')
            responses.append(dict(subject='UI-test',binding='928', username='synthetic',
                                  type='白号',enabled=True,verified=True,post_permission=True,
                                  identity_evidence='合成专用'))
            click('编辑账号')
            responses.append(lambda value: dict(value,start=f.when[:10],days=1,minutes=[600]))
            click('从选中素材生成排期')
            key, = app.plans.keys()
            app.tables['发布计划'].selection_set(key)
            responses.append({})
            click('批量授权')
            self.assertEqual(notices[-1][0], '授权凭证')
            click('暂停选中')
            self.assertEqual(app.plans[key]['state'],'paused')
            click('恢复选中')
            self.assertEqual(app.plans[key]['state'],'planned')
            with patch('release_a6_ui.messagebox.askyesno', return_value=True):
                click('取消未提交')
            self.assertEqual(app.plans[key]['state'],'cancelled')
        finally:
            root.update_idletasks()
            root.destroy()


if __name__ == '__main__':
    unittest.main()

