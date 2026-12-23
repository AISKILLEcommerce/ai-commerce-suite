import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from batch import Queue
from control import lock,running,snapshot,start,execute

class ControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.data=Path(self.tmp.name)/'data'
        self.q=Queue(self.data,archive_root=Path(self.tmp.name)/'archive')
    def tearDown(self):self.tmp.cleanup()
    def args(self,action,**kw):
        values=dict(action=action,data=self.data,ids=None,file=None,remote=None,reason=None,original=False,run_id=None);values.update(kw)
        return argparse.Namespace(**values)
    def test_shared_runner_lock(self):
        self.assertFalse(running(self.data))
        with lock(self.data/'runner.lock'):self.assertTrue(running(self.data))
        self.assertFalse(running(self.data))
    def test_pause_does_not_change_queue(self):
        before=self.q.rows();r=execute(self.args('pause'))
        self.assertTrue(r['accepted_tasks_continue_tracking']);self.assertTrue((self.data/'stop.request').exists());self.assertEqual(before,self.q.rows())
    def test_resume_existing_no_second_process(self):
        (self.data/'stop.request').write_text('pause')
        with lock(self.data/'runner.lock'),patch('control.subprocess.Popen') as spawn:
            r=start(self.q);self.assertTrue(r['already_running']);spawn.assert_not_called()
        self.assertFalse((self.data/'stop.request').exists())
    def test_safety_cannot_be_reset_by_start(self):
        with patch.object(self.q,'safety_status',return_value={'open':True}),patch('control.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(ValueError,'熔断'):start(self.q)
            spawn.assert_not_called()
    def test_missing_id_is_not_guessed(self):
        with self.assertRaisesRegex(ValueError,'不存在'):snapshot(self.q,['wrong'])
    def test_retry_needs_explicit_review(self):
        with self.assertRaisesRegex(ValueError,'核对依据'):execute(self.args('retry',ids=['wrong']))
    def test_binding_needs_explicit_id(self):
        with self.assertRaisesRegex(ValueError,'任务ID'):execute(self.args('bind'))
    def test_archive_does_not_open_desktop(self):
        with patch('control.subprocess.Popen') as spawn:
            r=execute(self.args('archive'));self.assertIn('root',r);spawn.assert_not_called()
    def test_status_no_submissions(self):
        with patch('batch.Client') as api:
            r=execute(self.args('status'));self.assertEqual(r['counts'],{});api.assert_not_called()

if __name__=='__main__':unittest.main()
