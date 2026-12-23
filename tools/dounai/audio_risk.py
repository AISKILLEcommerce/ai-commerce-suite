"""Local audio signatures are additional risk evidence, never a permanent match."""
import json
import subprocess
import numpy as np

def signature(path, decode):
    try:
        raw=decode('ffmpeg.exe',['-v','error','-nostdin','-threads','1','-i',str(path),
                   '-vn','-ac','1','-ar','4000','-t','120','-f','s16le','-'],25)
    except subprocess.CalledProcessError:
        return []
    pcm=np.frombuffer(raw,dtype='<i2')
    bins=[]
    window=np.hanning(2000)
    for offset in range(0,len(pcm)-1999,2000):
        samples=pcm[offset:offset+2000].astype(float)
        if np.std(samples)<20:
            bins.append(-1)
            continue
        spectrum=np.abs(np.fft.rfft(samples*window))[1:961]
        energies=spectrum.reshape(32,30).sum(axis=1)
        code=0
        for greater in energies[1:]>energies[:-1]:
            code=(code<<1)|int(greater)
        bins.append(code)
    return bins

def similar(a,b):
    if len(a)>len(b):
        a,b=b,a
    if len(a)<10 or len(set(v for v in a if v>=0))<7:
        return False
    for skip in range(len(b)-len(a)+1):
        if sum(x>=0 and y>=0 and (x^y).bit_count()<=3 for x,y in zip(a,b[skip:]))>=0.9*len(a):
            return True
    return False

def history_candidate(db, sequence, media_hash):
    if not sequence or not db.execute("SELECT 1 FROM sqlite_master WHERE name='flow_audio'").fetchone():
        return False
    return any(similar(sequence,json.loads(row[0])) for row in db.execute(
        'SELECT signature FROM flow_audio WHERE hash!=?',(media_hash,)))
