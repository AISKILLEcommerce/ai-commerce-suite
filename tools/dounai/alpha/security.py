"""Counts only; never emit matched content or credential values."""
from paths import *
import subprocess,re,collections
patterns=[re.compile(p,re.I) for p in [
 rb'(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|cookie|authorization)["\' ]{0,4}[:=]\s*["\']?[A-Za-z0-9_.+/-]{16,}',
 rb'(?:sk-[A-Za-z0-9_-]{30,}|Bearer\s+[A-Za-z0-9._-]{25,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)',
 rb'eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}']]
def scan(data):
    return sum(len(x.findall(data)) for x in patterns)
def walk(base):
    res=collections.Counter()
    for path in base.rglob('*'):
        if not path.is_file() or '.git' in path.parts:continue
        if path.suffix.lower() in ('.jpg','.png','.webp','.mp4','.exe','.disabled'):
            res['media_or_disabled']+=1
            if path.suffix!='.disabled' or path.stat().st_size>2000000:continue
        res['scanned']+=1
        res['potential_matches']+=scan(path.read_bytes())
    return res
def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT)
history=collections.Counter()
proc=subprocess.Popen(['git','cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,cwd=ROOT)
for line in git('rev-list','--objects','--all').splitlines():
    proc.stdin.write(line.split()[0]+b'\n');proc.stdin.flush()
    _,typ,n=proc.stdout.readline().split()
    blob=proc.stdout.read(int(n));proc.stdout.read(1)
    if typ!=b'blob':continue
    if blob.startswith((b'MZ',b'\xff\xd8',b'\x89PNG',b'RIFF')):history['binary_skipped']+=1;continue
    if blob.startswith(b'SQLite format'):history['sensitive_sqlite']+=1
    history['scanned']+=1;history['potential_matches']+=scan(blob)
proc.stdin.close();proc.wait()
save(OUT/'security.json',dict(history=history,working_tree=walk(ROOT),fixtures=walk(FIX),remotes=len(git('remote').splitlines())))
