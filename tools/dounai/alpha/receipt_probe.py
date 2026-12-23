"""Synthetic evidence check. URL is a string only, never fetched."""
from paths import *
import tempfile,asyncio,types,unittest
from bench import setup,rows
from operations.cli import execute
from operations.db import OpsError
class Proof(unittest.TestCase):
    def test_wrong_creator(self):
        with tempfile.TemporaryDirectory(dir=LAB) as d:
            root=Path(d)
            db,index=setup(root,1)
            db.bind_account(dict(db.accounts()[0],creator_username='creator_a'))
            index.scan(selected_rows=rows(1))
            tid=db.tasks()[0]['publish_task_id']
            db.stage(tid,'publishing',side_effect_started=1)
            db.recover()
            proof=root/'fixture.json'
            save(proof,dict(account_id='0',evidence='synthetic',outcome='published',url='https://www.tiktok.com/@creator_b/video/123'))
            args=types.SimpleNamespace(project=root,data=root/'ops',command='review',file=proof,id=tid)
            try:asyncio.run(execute(args))
            except OpsError:pass
            print('expected creator_a, receipt creator_b, actual state',db.task(tid)['publish_status'],file=sys.stderr)
            self.assertEqual(db.task(tid)['publish_status'],'publish_unknown')
if __name__=='__main__':unittest.main(verbosity=2)
