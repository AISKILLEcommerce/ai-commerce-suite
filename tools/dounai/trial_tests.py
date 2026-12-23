import json
import tempfile
import unittest
from pathlib import Path

from release5 import create, file_hash, ledger, register
from release_flow import migrate as migrate_flow
from trial52 import migrate, import_observations, resolve, check_listing, entry, preview

class Trials(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'trial.sqlite3'
        create(self.path)
        migrate_flow(self.path)
        migrate(self.path)
        migrate(self.path)
        self.h='f'*64

    def test_inherited_history_still_denied(self):
        with ledger(self.path,True) as db:
            register(db,self.h,'historical_published',None,path='archived.mp4',asset='old',task='old',
                     evidence={'confirmed':True})
            with self.assertRaisesRegex(ValueError,'新生产'):
                resolve(db,'T01',self.h)

    def test_observation_cannot_clear_draft_or_create_identity(self):
        with ledger(self.path,True) as db:
            import_observations(db,[dict(profile=128,observed='now',unsaved_edit=True)])
            import_observations(db,[dict(profile=128,observed='later',unsaved_edit=False,
                                         identity_verified=True,stable_subject='fake')])
            evidence=entry(db,'trial_account',128)
            self.assertTrue(evidence['unsaved_edit'])
            self.assertNotIn('stable_subject',evidence)

    def test_profile_link_does_not_grant_identity(self):
        clip=self.path.parent/'new.mp4'
        clip.write_bytes(b'test placeholder')
        h=file_hash(clip)
        with ledger(self.path,True) as db:
            register(db,h,'new',dict(rule=1,duration=15,frames=[4]*45),path=clip,asset='test',
                     task='test',attempt='test',sku='OL180-BASKET',evidence={'technical':True,'version':'v1'})
            db.execute("INSERT INTO flow_ready VALUES(?,?)",(h,json.dumps({'asset_version':'v1'})))
            import_observations(db,[dict(profile=120,observed='today',handle_key='profile-link')])
            with self.assertRaisesRegex(ValueError,'身份凭证'):
                resolve(db,'T02',h)
            with self.assertRaises(ValueError):
                resolve(db,'T01',h)

    def test_level_and_plan_boundaries(self):
        with ledger(self.path) as db:
            for level in (1,2,3,4):
                with self.assertRaises(ValueError):
                    preview(db,'absent',level)

    def test_listing_requires_variants(self):
        spec={'sku':'OL180-BASKET'}
        product=dict(sku=spec['sku'],asset_version='v',subject='stub',market='DE',shop='shop',
                     spu='spu',data_source='fixture',evidence='proof',id='9000000000000000010',variant='00001')
        with self.assertRaisesRegex(ValueError,'指定变体'):
            check_listing(product,spec,'stub','v')
        with self.assertRaisesRegex(ValueError,'字符串'):
            check_listing(dict(product,variant=1),spec,'stub','v')

if __name__=='__main__':
    unittest.main(verbosity=2)
