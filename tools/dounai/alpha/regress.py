from paths import *
import tempfile,subprocess,re
def launch(label,command,min_count):
    with tempfile.TemporaryDirectory(dir=LAB,ignore_cleanup_errors=True) as tmp:
        top=Path(tmp)
        run=top/'app'
        run.mkdir()
        for p in ROOT.glob('*.py'):shutil.copyfile(p,run/p.name)
        for sub in ['diversity','legacy_runtime','PlantKit-V1','skill-distribution','skills','operations']:
            if (ROOT/sub).is_dir():shutil.copytree(ROOT/sub,run/sub)
        if label=='ops':shutil.copyfile(ROOT/'alpha/ops_fixture.txt',run/'operations/tests/conftest.py')
        if label=='production':
            for name,h in json.loads((WORK/'fixture-hashes.json').read_bytes()).items():
                src=FIX/name
                if digest(src)!=h:raise RuntimeError(name)
                dst=(top if name.startswith('work') else run)/name
                dst.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(src,dst)
            shutil.copyfile(ROOT/'alpha/guard.txt',run/'sitecustomize.py')
        log=OUT/(label+'.log')
        with log.open('w') as stream:
            proc=subprocess.run([sys.executable,'-m',*command],cwd=run,env=env(run),stdout=stream,stderr=subprocess.STDOUT)
        text=log.read_text(encoding='utf8',errors='replace')
        print(label,text[-180:],flush=True)
        return proc.returncode==0 and (len(re.findall(r'\.\.\. ok$',text,re.M))>=min_count if label=='production' else f'{min_count} passed' in text)
if __name__=='__main__':
    tests={'ops':(['pytest','operations/tests','-v','--tb=short'],32),'production':(['unittest','discover','-v'],335)}
    results=[launch(k,*tests[k]) for k in (sys.argv[1:] or tests)]
    sys.exit(not all(results))
