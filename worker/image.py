"""Build the offline QA image with only reviewed dependency metadata, never project source."""
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile

LOCKS = {
    'package.json':'5e5217e22aed58d2c85f63a591b312163a7b777577d0fc2afe63465c2592eab0',
    'pnpm-lock.yaml':'b3ef8e166f4f1f379b4558573d41edd3eb3106a229191a587ffa394ff1de3061',
    'pnpm-workspace.yaml':'64902df2b84dde3d80c20f8adb728f248ba24674a962d8e27dfb86250eaa9133',
}
DOCKERFILE = b"""FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f
RUN apk add --no-cache postgresql18 postgresql18-client chromium font-freefont font-noto font-noto-arabic bash python3 && \\
    mkdir -p /opt/google/chrome /deps && ln -s /usr/bin/chromium /opt/google/chrome/chrome && chown node:node /deps
RUN npm install -g --ignore-scripts --no-fund --no-audit pnpm@11.19.0 && test "$(pnpm --version)" = 11.19.0
USER node
WORKDIR /deps
COPY --chown=node:node package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN CI=1 pnpm install --frozen-lockfile --ignore-scripts --ignore-pnpmfile && rm -rf /home/node/.local/share/pnpm/store
ENV PATH=/usr/libexec/postgresql18:/work/node_modules/.bin:$PATH
"""
IMAGE = 'foundry-voiceos-checks:' + hashlib.sha256(DOCKERFILE+str(LOCKS).encode()).hexdigest()[:16]

def archive(files):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for name, body in sorted(files.items()):
            ti=tarfile.TarInfo(name)
            ti.size=len(body)
            ti.mode=0o644
            tar.addfile(ti, io.BytesIO(body))
    return buf.getvalue()

GIT = '/usr/bin/git'
DOCKER = '/usr/bin/docker'
TRUSTED = str(Path(__file__).resolve().parent)

def git(root,*args,data=None):
    return subprocess.run([GIT,'--no-replace-objects','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',
                           '-C',str(root),*args],input=data,cwd=TRUSTED,capture_output=True,check=True,timeout=45).stdout

def docker(*args, **kwargs):
    env = dict(os.environ)
    for key in list(env):
        if key.startswith(('DOCKER_', 'BUILDX_', 'BUILDKIT_')): del env[key]
    return subprocess.run([DOCKER,'--context','default',*args],cwd=TRUSTED,env=env,**kwargs)

def local():
    ep=docker('context','inspect','default','--format','{{.Endpoints.docker.Host}}',
              capture_output=True,check=True,timeout=20).stdout.strip()
    if ep != b'unix:///var/run/docker.sock':
        raise RuntimeError('Expected local Docker socket on this VPS')
    platform=docker('version','--format','{{.Server.Os}}/{{.Server.Arch}}',
                    capture_output=True,check=True,timeout=30).stdout.strip()
    if platform!=b'linux/arm64': raise RuntimeError('Expected Linux arm64 on the VPS')

def manifests(files):
    data={}
    for name,digest in LOCKS.items():
        body=files[name]
        if hashlib.sha256(body).hexdigest()!=digest:
            raise RuntimeError('Review new VoiceOS dependency inputs before testing')
        data[name]=body
    return data

def build(files):
    local()
    inputs=manifests(files)
    body=archive({**inputs,'Dockerfile':DOCKERFILE})
    # Only the public lock and audited manifest files are included in this build.
    result=docker('build','--progress=plain','-t',IMAGE,'-',input=body,
                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=1000)
    if result.returncode:
        # No application source or credentials are sent to the builder.
        errors=[s[:240] for s in result.stdout.decode(errors='replace').splitlines()
                if any(t in s.lower() for t in ('error','failed','not found','unsupported','forbidden'))]
        print('\n'.join(errors[-12:]),flush=True)
        raise RuntimeError('Docker failed to build the locked VoiceOS verification image')
    image=docker('image','inspect','--format','{{.Id}}',IMAGE,
                 capture_output=True,check=True,timeout=20).stdout.decode().strip()
    if not re.fullmatch(r'sha256:[0-9a-f]{64}',image): raise RuntimeError('Expected local image digest')
    return image
