"""Unprivileged worker. Only this fixed controller mounts project and queue data."""
import json,os,sys,re,time
from pathlib import Path
import factory as f,voiceos,voice_worker,templates_worker
import repo_checks,check_profiles
from wire import pack,unpack,read,send,scan,restore

STATE=Path(os.environ["FOUNDRY_STATE"])

def rpc(method,*args):
    send(sys.stdout.buffer,[method,*args])
    result=read(sys.stdin.buffer)
    if not result.get('ok'): raise RuntimeError('Service unavailable')
    return result['value']

def post(msg):
    path=f.ROOT/'.cloud'/'vps-status.json'
    tmp=path.with_suffix('.tmp')
    if tmp.is_symlink(): raise RuntimeError()
    tmp.write_text(json.dumps({'status':msg[:160],'checked':int(time.time())}))
    os.replace(tmp,path)

def ask(root,prompt,writable):
    raw=scan(root)
    reply,modified=rpc('agent',prompt,writable,pack(raw))
    if writable:
        if raw!=scan(root): raise RuntimeError('Workspace changed')
        restore(root,unpack(modified))
    return reply

def offline(p,files):
    try:
        code,output=rpc('test',p['template'],pack(files))
    except RuntimeError:
        raise f.Problem('Offline verification unavailable.') from None
    pattern=r'^# pass (\d+)' if p['template']=='web' else r'^Ran (\d+) tests?'
    match=re.search(pattern,output,re.M)
    count=int(match[1]) if match else 0
    if code!=0 or not count or re.search(r'^# (?:skipped|todo|cancelled) [1-9]|^OK \(.+\)',output,re.M):
        raise f.Problem('Tests failed, skipped or no tests ran.\n'+output)
    return count,output

def repository_offline(p,files):
    config=p['repository']
    repo_checks.validate(p,files)
    try:
        result=rpc('repository_test',config,pack(files))
    except RuntimeError:
        raise f.Problem('The isolated repository runner is unavailable.') from None
    if result.get('error'):
        raise f.Problem(result['error'])
    if (result.get('passed') is not True or result.get('revision')!=f.digest(files)
        or type(result.get('count')) is not int or result['count']<=0 or result.get('skipped')
        or config.get('check_profile') and check_profiles.missing_steps(config['check_profile'],result['steps'])):
        raise f.Problem('Incomplete repository check evidence.')
    return result

class Private:
    def ready(self): return True
    def head(self): return rpc('head')
    def checkout(self,key,base):
        if not re.fullmatch('voiceos-[a-f0-9]{12}',key): raise ValueError()
        dst=STATE/key
        if not dst.exists():
            tmp=STATE/(key+'-initial')
            restore(tmp,unpack(rpc('checkout',key,base)))
            os.rename(tmp,dst)
        return dst
    def commit(self,key,base): return rpc('commit',key,base,pack(scan(self.checkout(key,base))))
    def verify(self,key,sha): return rpc('verify',key,sha)
    def diff(self,*args): return rpc('diff',*args)
    def publish(self,*args): return rpc('publish',*args)

def foundry_api(slug, path, payload=None, method=None, *, timeout=None):
    if slug != check_profiles.FOUNDRY_SLUG:
        raise f.Problem("This adapter only handles Foundry.")
    try:
        return rpc("foundry_api", path, payload, method)
    except RuntimeError:
        raise f.Problem("Could not confirm the Foundry GitHub operation.") from None


def main():
    f.run_tests=offline
    repo_checks.check=repository_offline
    voice_worker.keep_alive()
    import project_imports
    if project_imports.tick(lambda slug: rpc('github_import',slug), post):
        return True
    import foundry_source
    if foundry_source.reconcile(foundry_api):
        post('Ready · Foundry draft verified')
        return True
    voice=voice_worker.has_work()
    templ=templates_worker.has_work()
    status=rpc('status',voice or templ)
    if status!='ready':
        post(status)
        return False
    if not voice and not templ:
        post('Ready · waiting for work')
        return False
    flag=STATE/'last'
    pick=voice and (not templ or not flag.exists() or flag.read_text()!='voice')
    flag.write_text('voice' if pick else 'template')
    if pick and not rpc('ready'):
        post('Paused · private VoiceOS access unavailable')
        return False
    post('Running · '+('VoiceOS' if pick else 'project tasks'))
    try:
        if pick: return voice_worker.tick(ask,lambda:True,Private())
        return templates_worker.tick(ask,lambda:True, refresh_foundry=lambda request_id:
            foundry_source.refresh(request_id, foundry_api, lambda slug: rpc('github_import', slug)))
    except RuntimeError:
        message=rpc('status',False)
        post(message if message!='ready' else 'Paused · retrying a worker operation')
        return False

if __name__=='__main__':
    try:
        worked=main()
        send(sys.stdout.buffer,['end',worked])
    except Exception as exc:
        post('Paused · worker needs attention')
        send(sys.stdout.buffer,['error',type(exc).__name__])
        sys.exit(1)
