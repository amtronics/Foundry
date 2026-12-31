"""Isolated VoiceOS checks. Only manifest files enter the networked dependency build.
No code from the repository is executed on the host or copied into a persistent image.
"""
from pathlib import Path
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
from image import archive, build, docker, git, manifests, LOCKS

# The project's E2E fixture calls the Docker CLI for each disposable database.
# Implement exactly that PostgreSQL subset with local initdb processes. No socket,
# published port, host credentials, shared state, or imitation of query results.
POSTGRES_FIXTURE = b"""#!/bin/sh
set -eu
case "$1" in
run)
  for last in "$@"; do :; done
  test "$last" = postgres:18-alpine
  d=$(mktemp -d /tmp/fixture-XXXXXXXX)
  p=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
  echo "$p" > "$d/port"
  printf '%s\\n' "$POSTGRES_PASSWORD" > "$d/pw"
  initdb -D "$d/data" -U postgres --encoding=UTF8 --locale=C --auth-host=scram-sha-256 --auth-local=trust --pwfile="$d/pw" --no-sync >/dev/null
  pg_ctl -D "$d/data" -l "$d/log" -o "-k $d -p $p -h 127.0.0.1 -F -c shared_buffers=16MB" -w start >/dev/null
  createdb -h "$d" -p "$p" -U postgres voiceos_dashboard_test
  echo "$d"
  ;;
inspect)
  pg_isready -q -h "$4" -p "$(cat "$4/port")" -U postgres -d voiceos_dashboard_test && echo healthy
  ;;
port)
  test "$3" = 5432/tcp
  echo "127.0.0.1:$(cat "$2/port")"
  ;;
rm)
  test "$2" = --force
  pg_ctl -D "$3/data" -m immediate -w stop >/dev/null
  ;;
*) exit 2 ;;
esac
"""
INIT = """set -eu
mkdir -p /tmp/home /tmp/fixture-bin
cd /work
tar -xf -
cp -a /deps/node_modules .
mv fixture-cli /tmp/fixture-bin/docker
chmod +x /tmp/fixture-bin/docker
node --version | grep '^v24[.]'
postgres --version | grep ' 18[.]'
test -x /opt/google/chrome/chrome
"""
START_PG = """set -eu
printf '%s\\n' "$DASHBOARD_TEST_PASSWORD" > /tmp/pw
initdb -D /tmp/pg -U postgres --encoding=UTF8 --locale=C --auth-host=scram-sha-256 --auth-local=trust --pwfile=/tmp/pw --no-sync >/dev/null
pg_ctl -D /tmp/pg -l /tmp/postgres.log -o '-k /tmp -p 5432 -h 127.0.0.1 -F -c shared_buffers=32MB' -w start
createdb -h /tmp -p 5432 -U postgres voiceos_dashboard_test
"""
SCRIPTS = {
    'TypeScript': ['node_modules/.bin/tsc','--noEmit'],
    'ESLint': ['node_modules/.bin/eslint','.'],
    'Prompt validation': ['node_modules/.bin/tsx','scripts/prompts.ts','check'],
    'Browser JavaScript': ['sh','-ec','for script in public/*.js public/workshop/*.js; do node --check "$script"; done'],
    'Build': ['node_modules/.bin/tsc','-p','tsconfig.build.json'],
    'Rollback rehearsal (local stubs)': ['bash','deploy/test-talk.sh'],
    'Configuration script syntax': ['python3','-m','py_compile','deploy/configure-talk.py'],
}
CI_E2E = ['tests/e2e/reception-staging.test.ts','tests/e2e/workshop.test.ts','tests/e2e/telegram-windows.test.ts']
FIELDS = ('total', 'passed', 'failed', 'skipped')

def snapshot(root):
    if not root.is_absolute() or root.resolve()!=root or not (root/'.git').is_file():
        raise ValueError('Expected an absolute path to a separate worktree')
    if (root.parent != Path('/var/lib/foundry-worker/voiceos-worktrees') or
            not re.fullmatch(r'foundry-voiceos-[0-9a-f]{12}',root.name)):
        raise ValueError('Not a Foundry VoiceOS worktree')
    def one(*args):
        return git(root,*args).decode().strip()
    if (Path(one('rev-parse','--show-toplevel')).resolve()!=root or
            one('remote','get-url','origin').lower().removesuffix('.git')!='https://github.com/amtronics/voiceos' or
            one('branch','--show-current')!='codex/'+root.name):
        raise ValueError('Incorrect VoiceOS checkout, remote or branch')
    revision=one('rev-parse','HEAD')
    if git(root,'status','--porcelain=v1','-z','--untracked-files=all'):
        raise ValueError('Commit requested changes on the dedicated branch before verification')
    if any(item and not item.startswith('H ') for item in git(root,'ls-files','-v','-z').decode().split('\0')):
        raise ValueError('Tracked file is hidden, skipped, or unresolved')
    tree=git(root,'ls-tree','-rlz','--full-tree',revision).decode().split('\0')
    src={}
    entries=[]
    total=0
    if len(tree)>5001: raise ValueError('Too many files')
    for record in tree:
        if not record: continue
        meta, name=record.split('\t',1)
        mode,kind,sha,size=meta.split()
        if kind!='blob' or mode not in {'100644','100755'}: raise ValueError('Submodule or linked source')
        if name in {'.env.example','.gitignore','.gitattributes','.dockerignore'}: continue
        parts=name.split('/')
        if (any(p in ('','.','..','.git','node_modules') or p.lower().startswith('.env') for p in parts)
                or '\\' in name or ':' in name or any(ord(c)<32 for c in name)
                or parts[-1].lower() in {'.npmrc','.netrc','id_rsa','id_ed25519','credentials.json','secrets.json','fixture-cli'}
                or name.lower().endswith(('.pem','.key','.p12','.pfx','.dump','.sqlite','.sqlite3'))):
            raise ValueError('Unexpected file in snapshot')
        total+=int(size)
        if total>64*1024*1024: raise ValueError('Source snapshot too large')
        entries.append((name,sha.encode(),int(size)))
    # Read the named commit directly, never working files, filters, or ignored paths.
    data=git(root,'cat-file','--batch',data=b''.join(sha+b'\n' for name,sha,size in entries))
    pos=0
    for name,sha,size in entries:
        end=data.index(b'\n',pos)
        if data[pos:end]!=sha+b' blob '+str(size).encode():
            raise ValueError('Unexpected Git blob response')
        src[name]=data[end+1:end+1+size]
        pos=end+1+size
        if data[pos:pos+1]!=b'\n': raise ValueError('Truncated Git response')
        pos+=1
    if pos!=len(data): raise ValueError('Unexpected data after Git snapshot')
    if not set(LOCKS).issubset(src): raise ValueError('Incomplete dependency input')
    if not all(t in src for t in CI_E2E): raise ValueError('CI test entry points changed')
    manifests(src)
    return revision,src,hashlib.sha256(archive(src)).hexdigest()

def run(root,report):
    head,src,digest=snapshot(root)
    report.update(revision=head, digest=digest, branch='codex/'+root.name,
                  files=len(src), network='isolated internal bridge, no gateway or external DNS', database='PostgreSQL 18 (disposable)',
                  browser='Chromium', fixture='Isolated local PostgreSQL clusters via initdb')
    print('Verifying',report['branch'],head[:12],digest[:12],flush=True)
    image=build(src)
    report['image']=image
    name='foundry-voiceos-'+secrets.token_hex(12)
    def check(title,command,*,data=None,test=False,env=(),timeout=300):
        begin=time.monotonic()
        print('Running',title,flush=True)
        args=['exec','-i','-w','/work']
        for item in env: args+=['-e',item]
        result=docker(*args, name, *command,input=data, stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
        step={'name':title,'status':'passed' if not result.returncode else 'failed',
              'duration_seconds':round(time.monotonic()-begin,1)}
        report['steps'].append(step)
        if test:
            parsed=docker('exec',name,'cat','/tmp/vitest.json',capture_output=True,timeout=20)
            if parsed.returncode or len(parsed.stdout)>16*1024*1024:
                step['status']='failed'
            else:
                obj=json.loads(parsed.stdout)
                for module in obj.get('testResults',[]):
                    if module.get('status')=='failed':
                        # Only report the test module, assertion location and class of failure.
                        print('Failed module:',Path(module.get('name','')).name,flush=True)
                        for failed in module.get('assertionResults',[]):
                            if failed.get('status')=='failed':
                                for detail in failed.get('failureMessages',[]):
                                    excerpt=re.sub(r'[\x00-\x1f]+',' ',detail)
                                    excerpt=re.sub(r'(?i)[\w.-]{18,}|[0-9]{6,}', '[omitted]', excerpt)
                                    print('Failure:',excerpt[:350].encode('ascii','replace').decode(),flush=True)
                values={'total':obj['numTotalTests'],'passed':obj['numPassedTests'],
                        'failed':obj['numFailedTests'],'skipped':obj['numPendingTests']+obj.get('numTodoTests',0)}
                if any(type(v)!=int or not 0<=v<=100000 for v in values.values()): raise ValueError('Invalid test counts')
                step['tests']=values
                for key in FIELDS: report['tests'][key]+=values[key]
                if (not obj.get('success') or values['total']<1 or values['total']!=values['passed']
                        or values['skipped'] or values['failed']):
                    step['status']='failed'
        print(json.dumps(step),flush=True)
        if step['status']=='failed':
            # Keep local diagnostic hints small. Never include logs in the report.
            errors=(result.stderr+b'\n'+result.stdout).decode(errors='replace')
            safe=[line[:200] for line in errors.splitlines() if re.search(r'(error|FAIL |not found|denied|invalid |Timeout|EACCES|ENOENT|cannot |assertion)',line,re.I)]
            print('\n'.join(safe[:8]).encode('ascii','replace').decode(),flush=True)
            raise RuntimeError('Failed check: '+title)
    net=name+'-offline'
    # Chromium's online/offline event test requires a non-loopback adapter.
    # Docker's isolated gateway mode gives it no host endpoint and no default route.
    option='com.docker.network.bridge.gateway_mode_ipv4'
    docker('network','create','--internal','--driver','bridge','--opt',option+'=isolated',
           net,capture_output=True,check=True,timeout=60)
    try:
        cfg=json.loads(docker('network','inspect',net,capture_output=True,check=True,timeout=20).stdout)[0]
        if (not cfg['Internal'] or cfg.get('Containers') or cfg.get('EnableIPv6') or
                cfg['Options'].get(option)!='isolated'):
            raise RuntimeError('The private offline network is not isolated')
        proc=docker('run','--detach','--rm','--init','--name',name,'--network='+net,'--dns=127.0.0.1','--user=1000:1000',
           '--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','--pids-limit=512','--cpus=2',
           '--memory=4g','--shm-size=512m','--tmpfs=/work:rw,exec,nosuid,nodev,uid=1000,gid=1000,size=1g',
           '--tmpfs=/tmp:rw,exec,nosuid,nodev,uid=1000,gid=1000,size=1g','-e','HOME=/tmp/home',
           '-e','CI=true','-e','NO_COLOR=1','--pull=never',image,'sleep','1800',capture_output=True,timeout=60)
        if proc.returncode: raise RuntimeError('Could not start offline test sandbox')
        cfg=json.loads(docker('network','inspect',net,capture_output=True,check=True,timeout=20).stdout)[0]
        if set(cfg.get('Containers',{}))!={proc.stdout.decode().strip()}:
            raise RuntimeError('Unexpected member in sandbox network')
        check('Confirm no outbound routes', ['sh','-ec',
            "test -z \"$(ip -4 route show default)\" && test -z \"$(ip -6 route show default)\" && "
            "! ip route get 192.0.2.1 >/dev/null 2>&1 && "
            "! ip -6 route get 2001:db8::1 >/dev/null 2>&1 && "
            "grep -Fq 'ExtServers: [127.0.0.1]' /etc/resolv.conf"])
        check('Prepare offline sandbox',['sh','-c',INIT],data=archive({**src,'fixture-cli':POSTGRES_FIXTURE}))
        for title,command in SCRIPTS.items(): check(title,command)
        pg=['DASHBOARD_TEST_PASSWORD=test-only','DASHBOARD_TEST_PORT=5432']
        check('Start PostgreSQL 18',['sh','-c',START_PG],env=pg)
        vitest=['node_modules/.bin/vitest','run','--maxWorkers=2','--reporter=json','--outputFile=/tmp/vitest.json']
        check('Unit and integration',vitest+['--mode','integration'],env=pg,test=True,timeout=500)
        check('Reset test report',['rm','/tmp/vitest.json'])
        check('Reception and mobile workshop E2E',vitest+['--mode','e2e','--no-file-parallelism',*CI_E2E],
              env=['PATH=/tmp/fixture-bin:/usr/libexec/postgresql18:/work/node_modules/.bin:/usr/local/bin:/usr/bin:/bin'],
              test=True,timeout=600)
    finally:
        stop=docker('rm','--force',name,capture_output=True,timeout=50)
        docker('network','rm',net,capture_output=True,check=True,timeout=45)
        if stop.returncode and b'No such container' not in stop.stderr:
            raise RuntimeError('Unable to confirm disposable container cleanup')
    after,_,after_digest=snapshot(root)
    if (head,digest)!=(after,after_digest): raise ValueError('Source changed during verification')
    report['success']=report['passed']=True

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--worktree',type=Path,required=True)
    p.add_argument('--report',type=Path,required=True)
    args=p.parse_args()
    out=args.report
    if not out.is_absolute() or out.resolve()!=out or out.suffix.lower()!='.json' or out.is_relative_to(args.worktree):
        raise SystemExit('Use a separate absolute JSON output path')
    report={'success':False,'passed':False,'tests':dict.fromkeys(FIELDS,0),'steps':[],
            'started':datetime.now(timezone.utc).isoformat()}
    start=time.monotonic()
    try:
        run(args.worktree,report)
    except (RuntimeError,ValueError) as exc:
        report['error']=str(exc)[:160]
    except Exception as exc:
        report['error']=type(exc).__name__
        print(type(exc).__name__,str(exc)[:240],flush=True)
    report['duration_seconds']=round(time.monotonic()-start,1)
    report['finished']=datetime.now(timezone.utc).isoformat()
    tmp=out.with_name(out.name+'.'+secrets.token_hex(8)+'.tmp')
    with tmp.open('x',encoding='utf-8') as f: json.dump(report,f,indent=2)
    os.replace(tmp,out)
    print(report.get('error','All checks passed'),report['tests'],flush=True)
    return 0 if report['passed'] else 1

if __name__=='__main__': sys.exit(main())
