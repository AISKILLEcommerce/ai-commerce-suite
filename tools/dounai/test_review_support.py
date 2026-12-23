"""Synthetic fixture approvals only. Never imports or approves production jobs."""
import json,tempfile
from pathlib import Path
from prompt_approval import register_batch,detail,human_decision
def approve_fixture(q,folder):
    folder=Path(folder).resolve();tmp=Path(tempfile.gettempdir()).resolve()
    if tmp not in folder.parents or not folder.parent.parent.name.startswith('tmp'):
        raise AssertionError('fixture approval requires an isolated TemporaryDirectory')
    spec=json.loads((folder/'job.json').read_text(encoding='utf-8'))
    script={'fixture':'offline scheduler tests'}
    (folder/'script.json').write_text(json.dumps(script),encoding='utf-8')
    (folder/'最终视频提示词.txt').write_bytes(spec['prompt'].encode('utf-8'))
    record=register_batch(q.db,[(spec,script,folder)],folder/'synthetic.json',{'full_batch_passed':True,'fixture':True})
    rid=record['reviews'][0]['review_id'];r=detail(q.db,rid)
    human_decision(q.db,rid,'approved','isolated offline test','TEST FIXTURE',r['binding_sha256'])
    return rid
