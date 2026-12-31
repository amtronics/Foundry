"""Foundry VPS scheduler. Trusted code only, no API-key route."""
import base64,contextlib,email.utils,fcntl,json,os,re,secrets,subprocess,sys,threading,time
from pathlib import Path
from urllib import request,error
LIB=Path(__file__).resolve().parent
sys.path.insert(0,str(LIB))
sys.path.append(str(LIB/'checks'))  # root-owned copies of the fixed offline adapters
from wire import read,send,pack,unpack
import session,backend,image,verify

ROOT=Path('/var/lib/foundry-worker')
PAUSE=ROOT/'pause.json'
PY='python@sha256:13fd93ea124518ab0c504b2eabd13e11d22706a958c82c0091b0399f22c2f82f'
NODE='node@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f'
DOCKER=['/usr/bin/docker','--context','default']
BASE=['--rm','--init','--network=none','--user=10001:10001','--read-only','--cap-drop=ALL',
      '--security-opt=no-new-privileges','--pids-limit=160','--cpus=1.5','--memory=1200m',
      '--tmpfs=/tmp:rw,nosuid,nodev,size=128m','--pull=never','--log-driver=none']
LIMIT='Waiting for included usage'
class PlanLimit(RuntimeError): pass
def note(msg): print(msg,flush=True)
def checkpoint(reason,seconds,**details):
    now=int(time.time())
    data=dict(reason=reason,until=now+max(15,int(seconds)),**details)
    temp=PAUSE.with_suffix('.tmp')
    temp.write_text(json.dumps(data))
    os.replace(temp,PAUSE)
    note(reason+' until '+str(data['until']))
def pending():
    if not PAUSE.exists(): return {}
    return json.loads(PAUSE.read_bytes())
def clear(): PAUSE.unlink(missing_ok=True)
def interrupted(reason):
    attempts=pending().get('errors',0)+1
    if attempts>=3:
        checkpoint('Repeated agent failure · operator check required',300,manual=True,errors=attempts)
    else: checkpoint(reason,300*attempts,errors=attempts)
def pause_for_limit(headers):
    now=time.time()
    retry=headers.get('Retry-After','')
    try:
        wait=int(retry) if retry.isdigit() else email.utils.parsedate_to_datetime(retry).timestamp()-now
        if wait<1 or wait>31*86400: raise ValueError
        wait+=5
    except (TypeError,ValueError,OverflowError):
        previous=pending()
        wait=min(3600,2*previous.get('delay',450)) if previous.get('reason')==LIMIT else 900
    checkpoint(LIMIT,wait,delay=int(wait))
def status(work):
    account=session.status()
    if account!='confirmed': return 'Paused · '+account
    wait=pending()
    if wait.get('manual'): return 'Paused · '+wait['reason']
    if wait.get('until',0)>time.time():
        return 'Paused · '+wait['reason']+' · recheck '+time.strftime('%d %b %H:%M UTC',time.gmtime(wait['until']))
    # Refresh even on idle weeks. This never sends an inference request.
    try: session.access()
    except session.Denied as exc: return 'Paused · '+str(exc)
    return 'ready'
def error_wait(code,headers):
    if code==429: pause_for_limit(headers)
    elif code in (401,403): checkpoint('Check ChatGPT plan access',3600)
    elif 400<=code<500: checkpoint('Check ChatGPT provider settings',300,manual=True)
    else: checkpoint('Plan service temporarily unavailable',300)

def api(path,body=None):
    if path not in ('models','responses'): raise ValueError()
    token=session.access()
    if not session.valid_bearer(token): raise RuntimeError()
    req=request.Request('https://api.openai.com/v1/'+path,body,headers={
        'Authorization':'Bearer '+token,'Content-Type':'application/json','User-Agent':'Foundry/1.0.0',
        'Accept':'application/json' if body is None else 'text/event-stream'})
    return request.build_opener(request.ProxyHandler({}),session.NoRedirect()).open(req,timeout=180)

def select_model():
    with api('models') as response:
        models=json.loads(response.read(4<<20))['models']
    options=[m['slug'] for m in models if m.get('visibility')=='list' and re.fullmatch('gpt-[a-z0-9.-]+',m.get('slug',''))]
    for preferred in ('gpt-5.6-terra','gpt-5.6-sol','gpt-6.1-sol','gpt-5.4','gpt-5.3-codex','gpt-5.4-mini'):
        if preferred in options: return preferred
    if not options: raise RuntimeError('No eligible subscription model')
    return options[0]

@contextlib.contextmanager
def box(args,seconds):
    name='foundry-job-'+secrets.token_hex(10)
    proc=subprocess.Popen([*DOCKER,'run','--name',name,'-i',*BASE,*args],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE if os.environ.get('FOUNDRY_TEST') else subprocess.DEVNULL)
    def stop():
        subprocess.run([*DOCKER,'rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    timer=threading.Timer(seconds,stop)
    timer.daemon=True
    timer.start()
    try:
        yield proc
    finally:
        timer.cancel()
        proc.stdin.close()
        try: proc.wait(5)
        except subprocess.TimeoutExpired: stop();proc.wait(30)
        if proc.stderr: print(proc.stderr.read()[-1800:],file=sys.stderr)

def bridge(proc,model,payload):
    if payload.get('model')!=model or payload.get('store') is not False or payload.get('stream') is not True or type(payload.get('input'))!=list:
        raise ValueError('Unexpected plan request')
    if any(t.get('type') not in ('function','custom','namespace') for t in payload.get('tools',[])):
        raise ValueError('Unexpected hosted tool')
    # SIWC HTTP is stateless. Never send unsupported optional fields.
    for key in ('metadata','multi_agent','prompt_cache_retention','safety_identifier','service_tier','user','temperature','top_p','truncation'):
        payload.pop(key,None)
    if status(True)!='ready': raise RuntimeError('Paused')
    # Forward only Codex inference to the official plan endpoint. Container headers are ignored.
    with api('responses',json.dumps(payload).encode()) as upstream:
        if upstream.status!=200: raise RuntimeError('Plan transport error')
        # The subscription route sometimes returns chunked SSE without a Content-Type.
        # Validate its first complete field before forwarding any unlabelled bytes.
        first=b''
        if upstream.headers.get_content_type()!='text/event-stream':
            if upstream.headers.get('Content-Type') is not None:
                raise RuntimeError('Unexpected plan media type')
            while b'\n' not in first and len(first)<4096:
                part=upstream.read1(4096-len(first))
                if not part: break
                first+=part
            if not first.lstrip().startswith((b'event: response.',b'event: error',b'data: {',b':')):
                raise RuntimeError('Invalid plan stream')
        send(proc.stdin,200)
        received=bytearray(first)
        if first: send(proc.stdin,base64.b64encode(first).decode())
        while True:
            chunk=upstream.read1(65536)
            if not chunk: break
            received+=chunk
            if len(received)>24*1024*1024: raise RuntimeError('Response too large')
            send(proc.stdin,base64.b64encode(chunk).decode())
        send(proc.stdin,None)
        completed=False
        for line in received.splitlines():
            if not line.startswith(b'data:'): continue
            try: event=json.loads(line[5:])
            except ValueError: continue
            if event.get('type')=='response.completed': completed=True
            if event.get('type') in ('error','response.failed','response.incomplete'):
                detail=event.get('response',event).get('error') or event
                if detail.get('code') in ('subscription_sharing_usage_limit_exceeded','usage_limit_reached','rate_limit_exceeded'):
                    raise PlanLimit()
                raise RuntimeError('Plan stream interrupted')
        if not completed: raise RuntimeError('Incomplete plan event stream')

def agent(prompt,writable,files):
    if status(True)!='ready': raise RuntimeError()
    model=select_model()
    args=['--tmpfs=/task:rw,nosuid,nodev,size=160m,uid=10001,gid=10001',
          '--tmpfs=/home/worker:rw,nosuid,nodev,size=128m,uid=10001,gid=10001',
          '-e','HOME=/home/worker','-e','CODEX_HOME=/home/worker/.codex','-w','/task']
    for file,where in [('codex','/usr/local/bin/'),('codex-code-mode-host','/usr/local/bin/'),
                       ('bwrap','/usr/local/bin/'),('rg','/usr/local/bin/'),('agent.py','/runner/'),('wire.py','/runner/')]:
        args.extend(['-v',str(LIB/file)+':'+where+file+':ro'])
    if os.environ.get('FOUNDRY_TEST'): args+=['-e','FOUNDRY_TEST=1']
    args+=[PY,'python3','-B','/runner/agent.py']
    count=0
    with box(args,1800) as proc:
        send(proc.stdin,[model,prompt,writable,files])
        while True:
            msg=read(proc.stdout)
            if msg[0]=='turn':
                if count>=100: raise RuntimeError('Role request budget')
                bridge(proc,model,msg[1])
                count+=1
            elif msg[0]=='done' and count:
                if proc.wait(12)!=0: raise RuntimeError()
                clear()
                return msg[1:]
            else:
                raise RuntimeError('Incomplete agent')

def test(template,files):
    data=unpack(files)
    if template=='web':
        tests=sorted(n for n in data if n.endswith(('.test.js','.test.mjs','.test.cjs')))
        script="import {pathToFileURL} from 'node:url'; for (const file of process.argv.slice(1)) await import(pathToFileURL(file));"
        cmd=[NODE,'sh','-ec','tar -xf -; exec node --test-reporter=tap --input-type=module -e "$@" 2>&1','tests',script,'--',*tests]
    elif template=='python': cmd=[PY,'sh','-ec','tar -xf -; exec python3 -B -m unittest discover -v 2>&1']
    else: raise ValueError()
    with box(['--tmpfs=/task:rw,nosuid,nodev,size=64m,uid=10001,gid=10001','-w','/task','-e','NO_COLOR=1',*cmd],75) as proc:
        proc.stdin.write(image.archive(data))
        proc.stdin.close()
        output=b''
        while chunk:=proc.stdout.read(16384): output=(output+chunk)[-12000:]
        return proc.wait(10),output.decode(errors='replace')

def repository_test(config,packed):
    """Only approved, fixed checks. No repository commands, paths or mounts from RPC."""
    import factory as f,check_profiles as profiles,repo_checks,hokm_runner
    files=unpack(packed)
    try:
        install,scripts=repo_checks.validate({'repository':config},files)
        if config['profile']=='foundry':
            import foundry_checks
            return foundry_checks.verify(files,box,PY,NODE)
        if config['slug'].casefold()==profiles.HOKM_SLUG.casefold():
            return hokm_runner.verify(files,config['check_profile'])
        static=config['profile']=='static'
        if not static and (install or scripts['test']!='node --test' or config['profile']!='node'):
            return {'error':'This repository needs a reviewed offline dependency image before checks can run.'}
        runner=repo_checks.static_script() if static else repo_checks._NODE_TESTS
        # An eval with --input-type would pass that flag on to Node's test-file children.
        script='tar -xf -; node --version | grep -q "^v24[.]"; printf "%s" "$1" > /tmp/runner.mjs; exec node /tmp/runner.mjs'
        args=['--tmpfs=/task:rw,nosuid,nodev,size=96m,uid=10001,gid=10001','-w','/task',
              NODE,'sh','-ec',script,'check',runner]
        with box(args,120) as proc:
            output,_=proc.communicate(image.archive(files),timeout=135)
            if static:
                if proc.returncode:
                    return {'error':'Static website checks failed. Check HTML, local links, stylesheets and JavaScript syntax.'}
                return repo_checks.static_result(files,output)
            if proc.returncode or not re.fullmatch(rb'[1-9]\d{0,7}\n',output):
                return {'error':'Node tests failed, were skipped or returned no passing cases.'}
        steps=[dict(name=profiles.LABELS[k],status='passed') for k in ('node24','node-test')]
        return dict(passed=True,count=int(output),revision=f.digest(files),steps=steps,skipped=[],
                    log=f'{int(output)} tests passed in offline Node.js 24.')
    except f.Problem as exc:
        return {'error':str(exc)[:500]}

def checkout(key,base):
    tree=backend.checkout(key,base)
    sha,src,_=verify.snapshot(tree)
    if sha!=base: raise ValueError()
    return pack(src)

def suite(key,sha):
    _,tree,_=backend._paths(key,sha)
    if verify.snapshot(tree)[0]!=sha: raise ValueError()
    out=ROOT/'reports'/(key+'.json')
    out.unlink(missing_ok=True)
    result=subprocess.run(['/usr/bin/python3','-I','-B',str(LIB/'verify.py'),'--worktree',str(tree),'--report',str(out)],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=3100)
    data=json.loads(out.read_bytes())
    if data['revision']!=sha: raise ValueError()
    steps=[dict(name=row['name'],status=row['status'],summary=str(row['duration_seconds'])+' s') for row in data['steps']]
    fail=[step['name'] for step in data['steps'] if step['status']=='failed']
    if result.returncode or not data['passed']:
        if not fail: raise RuntimeError('Infrastructure failure')
        return False,'Failed checks: '+', '.join(fail),steps
    stats=data['tests']
    return True,f"{stats['passed']} tests passed, {stats['failed']} failed, {stats['skipped']} skipped. {len(data['steps'])} isolated checks.",steps

def operation(op,a):
    if op=='foundry_api':
        import foundry_remote
        return foundry_remote.request(*a)
    if op=='github_import':
        import github_import
        return github_import.fetch(*a)
    if op=='ready': return backend.ready()
    if op=='commit': return backend.commit(a[0],a[1],unpack(a[2]))
    return {'agent':agent,'test':test,'repository_test':repository_test,'head':backend.head,'checkout':checkout,'verify':suite,
            'diff':backend.diff,'publish':backend.publish,'status':status}[op](*a)

def tick():
    app='/workspace/factory'  # match absolute Git worktree pointers in the web container
    args=['-e','FOUNDRY_STATE=/state','-e','PYTHONPATH='+app,'-w',app,
          '-v','/opt/foundry/app:'+app+':ro','-v','/opt/foundry/projects:'+app+'/projects:rw',
          '-v','/opt/foundry/cloud:'+app+'/.cloud:rw','-v',str(ROOT/'state')+':/state:rw']
    for name in ('wire','voice_worker','templates_worker','coordinator'):
        args+=['-v',str(LIB/(name+'.py'))+':/runner/'+name+'.py:ro']
    with box([*args,PY,'python3','-B','/runner/coordinator.py'],3350) as proc:
        while True:
            op,*args=read(proc.stdout)
            if op=='end': return args[0]
            if op=='error': note('Queue controller: '+args[0]);return False
            try: result={'ok':True,'value':operation(op,args)}
            except Exception as exc:
                note('Operation '+op+': '+type(exc).__name__)
                if op=='agent':
                    if isinstance(exc,PlanLimit): pause_for_limit({})
                    elif isinstance(exc,error.HTTPError): error_wait(exc.code,exc.headers)
                    else: interrupted('Agent interrupted, retrying')
                result={'ok':False}
            send(proc.stdin,result)

def main():
    os.umask(0o077)
    lock=(ROOT/'scheduler.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    while True:
        try:
            if (ROOT/'hold').exists(): time.sleep(30);continue
            more=tick()
        except Exception as exc:
            note('Waiting after '+type(exc).__name__)
            more=False
        if '--once' in sys.argv: break
        time.sleep(3 if more else 60)
if __name__=='__main__': main()
