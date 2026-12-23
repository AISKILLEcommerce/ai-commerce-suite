"""Prepare Alpha 5 local runtime from the validated Alpha 4 asset copy."""
import os
import shutil
from release5 import WORK, LAB, LEDGER, snapshot as snapshot_ledger
from release_flow import migrate, initialise_anchor
from a3_center import snapshot

def prepare():
    LAB.mkdir(parents=True,exist_ok=True)
    source = WORK/'alpha51'
    for name in ('ffmpeg.exe','ffprobe.exe'):
        output = LAB/name
        if not output.exists():
            shutil.copy2(source/name, output)
    output = LAB/'assets.sqlite3'
    if not output.exists():
        temp = output.with_suffix('.staging')
        snapshot(source/'assets.sqlite3',temp)
        os.replace(temp,output)
    if not LEDGER.exists():
        staged = LEDGER.with_suffix('.staging')
        snapshot_ledger(source/'publication.sqlite3',staged)
        os.replace(staged,LEDGER)
    migrate()
    anchor = LEDGER.with_suffix('.head')
    if not anchor.exists():
        with anchor.open('xb') as out:
            out.write((source/'publication.head').read_bytes())
    initialise_anchor()
    from trial52 import migrate as migrate_trial
    migrate_trial()

if __name__=='__main__':
    prepare()
