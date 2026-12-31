"""One Codex role inside a disposable Docker sandbox without credentials or NICs.
Only a loopback Responses transport is forwarded to the subscription broker.
"""
import base64, json, os, subprocess, sys, threading
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from wire import read,send,restore,scan,unpack,pack

class PlanTransport(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        if self.path!='/v1/responses' or self.headers.get('Content-Encoding','identity')!='identity':
            return self.send_error(400)
        size=int(self.headers.get('Content-Length','0'))
        if not 0<size<=12*1024*1024: return self.send_error(413)
        payload=json.loads(self.rfile.read(size))
        send(sys.stdout.buffer,['turn',payload])
        status=read(sys.stdin.buffer)
        self.send_response(status)
        self.send_header('Content-Type','text/event-stream' if status==200 else 'application/json')
        self.send_header('Connection','close')
        self.end_headers()
        while True:
            data=read(sys.stdin.buffer)
            if data is None: break
            self.wfile.write(base64.b64decode(data,validate=True))
            self.wfile.flush()

def app(port,model,prompt):
    cfg={'model_provider':'foundry_plan','model_providers.foundry_plan.name':'Foundry ChatGPT plan',
         'model_providers.foundry_plan.base_url':f'http://127.0.0.1:{port}/v1',
         'model_providers.foundry_plan.wire_api':'responses',
         'model_providers.foundry_plan.requires_openai_auth':False,
         'model_providers.foundry_plan.supports_websockets':False,
         'model_providers.foundry_plan.request_max_retries':0,
         'model_providers.foundry_plan.stream_max_retries':0,
         'web_search':'disabled','features.tool_search':False,'features.multi_agent':False,
         'features.apps':False,'features.multi_agent_v2':False,
         'features.shell_snapshot':False,'check_for_update_on_startup':False}
    args=['/usr/local/bin/codex','app-server','--listen','stdio://']
    for k,v in cfg.items(): args+=['-c',k+'='+json.dumps(v)]
    proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=None if os.environ.get("FOUNDRY_TEST") else subprocess.DEVNULL,cwd='/task')
    def rpc(i,method,params):
        send(proc.stdin,{'id':i,'method':method,'params':params})
        while True:
            event=read(proc.stdout)
            if event.get('id')==i and 'method' not in event:
                if 'result' not in event:
                    if os.environ.get('FOUNDRY_TEST'): print(event.get('error'),file=sys.stderr)
                    raise RuntimeError('RPC rejected: '+method)
                return event['result']
            if 'method' in event and 'id' in event: raise RuntimeError('Unattended approval unavailable')
    try:
        rpc(1,'initialize',{'clientInfo':{'name':'Foundry','title':'Foundry','version':'1.0.0'}})
        send(proc.stdin,{'method':'initialized'})
        thread=rpc(2,'thread/start',{'model':model,'modelProvider':'foundry_plan','cwd':'/task',
                 'approvalPolicy':'never','ephemeral':True,'sandbox':'read-only',
                 'developerInstructions':'Follow the assigned Foundry role only. No external actions, additional agents or access to secrets. Work only inside /task. Return the requested JSON.'})
        tid=thread['thread']['id']
        rpc(3,'turn/start',{'threadId':tid,'input':[{'type':'text','text':prompt,'text_elements':[]}],
                            'approvalPolicy':'never','sandboxPolicy':{'type':'externalSandbox','networkAccess':'restricted'}})
        answer=''
        while True:
            event=read(proc.stdout)
            method=event.get('method')
            data=event.get('params',{})
            if method and 'id' in event: raise RuntimeError('Approval needed')
            if data.get('threadId')!=tid: continue
            if method=='item/completed' and data['item'].get('type')=='agentMessage':
                answer=data['item']['text']
            if method=='turn/completed':
                if data['turn']['status']!='completed' or not answer or len(answer)>24000:
                    if os.environ.get('FOUNDRY_TEST'): print(data['turn'].get('error'),file=sys.stderr)
                    raise RuntimeError('Incomplete turn')
                return answer
    finally:
        proc.terminate()
        try: proc.wait(5)
        except subprocess.TimeoutExpired: proc.kill();proc.wait()

def main():
    Path(os.environ['CODEX_HOME']).mkdir(mode=0o700,exist_ok=True)
    model,prompt,writable,files=read(sys.stdin.buffer)
    root=Path('/task')
    restore(root,unpack(files))
    server=HTTPServer(('127.0.0.1',0),PlanTransport)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    answer=app(server.server_port,model,prompt)
    server.shutdown()
    saved=pack(scan(root))
    if not writable and saved!=files: raise RuntimeError('Read-only role attempted an edit')
    send(sys.stdout.buffer,['done',answer,saved if writable else None])

if __name__=='__main__':
    try: main()
    except Exception as exc:
        if os.environ.get('FOUNDRY_TEST'):
            import traceback
            traceback.print_exc()
        send(sys.stdout.buffer,['failed',type(exc).__name__])
        sys.exit(1)
