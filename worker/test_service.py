import tempfile, unittest, os, json, time, io
from unittest.mock import patch
from pathlib import Path
import service as s
class Tests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(s,'PAUSE',self.root/'pause.json'))
        self.enterContext(patch.object(s.session,'status',return_value='confirmed'))
        self.access=self.enterContext(patch.object(s.session,'access',return_value='oauth.only.grant'))
        self.clock=self.enterContext(patch.object(s.time,'time',return_value=1800000000))
    def test_resume(self):
        s.error_wait(429,{'Retry-After':'3600'})
        self.assertIn('Paused',s.status(True))
        self.access.assert_not_called()
        self.clock.return_value+=3606
        self.assertEqual(s.status(True),'ready')
        self.access.assert_called_once()
    def test_recheck(self):
        s.pause_for_limit({})
        self.assertEqual(s.pending()['delay'],900)
        for _ in range(5): s.pause_for_limit({})
        self.assertEqual(s.pending()['delay'],3600)
    def test_nonquota_exhaustion(self):
        for i in range(3): s.interrupted('Connection failure')
        self.clock.return_value+=50000
        self.assertIn('operator check',s.status(True))
        self.access.assert_not_called()
    def test_no_fallback(self):
        self.access.side_effect=s.session.Denied('Sign in again')
        with patch.dict(os.environ,{'OPENAI_API_KEY':'never','CODEX_API_KEY':'never'}):
            with patch.object(s.request,'build_opener') as network:
                with self.assertRaises(s.session.Denied): s.api('responses',b'{}')
                network.assert_not_called()
        self.assertIn('Paused',s.status(True))
    def test_no_unconfirmed(self):
        with patch.object(s.session,'status',return_value='cap needed'):
            self.assertIn('Paused',s.status(False))
            self.access.assert_not_called()
    def test_protected_endpoint(self):
        for value in ('responses/other','http://elsewhere','chat/completions'):
            with self.assertRaises(ValueError): s.api(value)
    def test_error_in_stream(self):
        from unittest.mock import MagicMock
        response=MagicMock()
        response.status=200
        response.headers.get_content_type.return_value='text/event-stream'
        response.read1.side_effect=[b'data: {"type":"response.failed","response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}\n',b'']
        with patch.object(s,'api') as api:
            api.return_value.__enter__.return_value=response
            with self.assertRaises(s.PlanLimit):
                s.bridge(MagicMock(),'model',{'model':'model','store':False,'stream':True,'input':[]})
    def test_unsafe_snapshot(self):
        for bad in ('/etc/passwd','../who','.git/config','foo/.codex/config.toml','./abc'):
            with self.assertRaises(ValueError): s.unpack({bad:'YQ=='})
    def test_unlabelled_sse(self):
        from email.message import Message
        from unittest.mock import MagicMock
        from base64 import b64decode
        chunks=[b'eve',b'nt: response.created\n',b'data: {"type":"response.completed"}\n\n',b'']
        proc=MagicMock()
        proc.stdin=io.BytesIO()
        with patch.object(s,'api') as api:
            source=api.return_value.__enter__.return_value
            source.status=200
            source.headers=Message()
            source.read1.side_effect=chunks
            body={'model':'model','store':False,'stream':True,'input':[]}
            s.bridge(proc,'model',body)
            result=[json.loads(x) for x in proc.stdin.getvalue().splitlines()]
            self.assertEqual(b''.join(b64decode(x) for x in result[1:-1]),b''.join(chunks))
            for invalid in (b'<html>oops</html>\n',b'event: response.created\n',b'{"error":"missing event"}\n'):
                source.read1.side_effect=[invalid,b'',b'']
                with self.assertRaises(RuntimeError): s.bridge(proc,'model',body)
