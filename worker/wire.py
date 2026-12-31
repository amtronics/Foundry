"""Bounded data-only messages. No pickle or secret-bearing error strings."""
import json, base64, os
from pathlib import Path

MAX=64*1024*1024

def read(stream):
    line=stream.readline(96*1024*1024)
    if not line or not line.endswith(b'\n'): raise EOFError()
    return json.loads(line)

def send(stream, obj):
    stream.write(json.dumps(obj,separators=(',',':')).encode()+b'\n')
    stream.flush()

def check(name):
    if not isinstance(name,str) or not name or len(name)>600 or '\\' in name or ':' in name or any(ord(c)<32 for c in name) or any(p in ('','.','..','.git','.codex','node_modules') for p in name.split('/')):
        raise ValueError('Unsafe path')
    return name

def pack(files):
    if len(files)>5000 or sum(map(len,files.values()))>MAX: raise ValueError('Snapshot too large')
    return {check(k):base64.b64encode(v).decode() for k,v in files.items()}

def unpack(data):
    if type(data)!=dict or len(data)>5000: raise ValueError('Bad snapshot')
    files={check(k):base64.b64decode(v,validate=True) for k,v in data.items()}
    if sum(map(len,files.values()))>MAX: raise ValueError('Snapshot too large')
    return files

def scan(root):
    if root.is_symlink() or not root.is_dir(): raise ValueError('Unexpected workspace')
    result={}
    size=0
    for path in root.rglob('*'):
        if path.is_symlink(): raise ValueError('Link in workspace')
        if path.is_dir(): continue
        st=path.stat()
        size+=st.st_size
        if not path.is_file() or st.st_nlink!=1 or size>MAX or len(result)>=5000: raise ValueError('Invalid workspace')
        result[check(path.relative_to(root).as_posix())]=path.read_bytes()
    return result

def restore(root, files):
    root.mkdir(parents=True,exist_ok=True)
    before=scan(root)
    for name in before.keys()-files.keys(): (root/check(name)).unlink()
    for name,data in files.items():
        if before.get(name)==data: continue
        dst=root/check(name)
        dst.parent.mkdir(exist_ok=True,parents=True)
        dst.write_bytes(data)
