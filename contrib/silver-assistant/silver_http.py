"""One local session. Explicit control flag, random per-session bearer credential, no web origins."""
import json,threading,secrets,hmac
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from atlas_store import DATA,write_json
from client import Stop
from session_start import Instance
from silver_api import Asst,snapshot,VERSION
INFO=DATA/'本地接口.json'

class Handler(BaseHTTPRequestHandler):
    server_version='SilverLocal'
    def log_message(self,*args):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(4)
    def reply(self,code,data):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def dispatch(self):
        s=self.server
        if self.headers.get_all('Host')!=[s.host] or self.headers.get('Origin') is not None or self.headers.get('Sec-Fetch-Site') is not None:
            return self.reply(403,{'error':'仅限本机非浏览器客户端'})
        if not hmac.compare_digest(self.headers.get('Authorization','').encode(),'Bearer '.encode()+s.token.encode()):
            return self.reply(401,{'error':'授权失败'})
        path=self.path
        if '?' in path or '#' in path:return self.reply(400,{'error':'不接受 URL 参数'})
        a=s.assistant
        if self.command=='GET':
            if path=='/v1/status':return self.reply(200,dict(**a.status(),control=a.control,**snapshot()))
            if path.startswith('/v1/tasks/') and path[10:].isdigit():return self.reply(200,a.result(int(path[10:])))
            return self.reply(404,{'error':'接口不存在'})
        if self.headers.get_content_type()!='application/json' or self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1:
            return self.reply(415,{'error':'需要 JSON 请求体'})
        size=int(self.headers['Content-Length'])
        if not 0<size<=16384:return self.reply(413,{'error':'请求体大小不合规'})
        data=json.loads(self.rfile.read(size).decode('utf8'))
        if type(data) is not dict:raise ValueError('请求应为 JSON 对象')
        if path=='/v1/tasks' and set(data)<={'task','params'} and 'task' in data:
            if data.get('params',{}).__class__ is not dict:raise ValueError('params 必须是对象')
            if data.get('params',{}).get('commit') is True and not a.control:raise PermissionError('控制未启用')
            return self.reply(201,{'id':a.append_task(data['task'],data.get('params',{}))})
        if path=='/v1/start' and not data:return self.reply(200,{'started':a.start()})
        if path=='/v1/stop' and not data:return self.reply(200,{'stopped':a.stop(),'running':a.running()})
        return self.reply(400,{'error':'请求路径或字段不合规'})
    def do_GET(self):
        try:self.dispatch()
        except PermissionError as e:self.reply(403,{'error':str(e)})
        except (ValueError,Stop,TypeError,RecursionError,OverflowError) as e:self.reply(400,{'error':str(e)[:140]})
        except RuntimeError as e:self.reply(409,{'error':str(e)[:140]})
        except (ConnectionError,TimeoutError):pass
        except Exception:self.reply(500,{'error':'本地执行失败，请检查助手文件'})
    do_POST=do_GET

class Service:
    def __init__(self,control=False,port=0):
        self.lock=Instance('SilverLocalAPI2')
        if not self.lock.claim(False):raise RuntimeError('本机接口已经在运行')
        self.http=None
        try:
            a=Asst(control=control)
            server=self.http=ThreadingHTTPServer(('127.0.0.1',port),Handler)
            server.assistant=a
            server.host='127.0.0.1:'+str(server.server_port)
            server.token=secrets.token_urlsafe(32)
            self.url='http://'+server.host
            self.thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.12},daemon=True)
            write_json(INFO,dict(url=self.url,token=server.token,control=a.control,version=VERSION))
            self.thread.start()
        except Exception:
            if self.http:self.http.server_close()
            self.lock.close()
            raise
    def close(self):
        if self.http is None:return
        http=self.http
        self.http=None
        try:
            http.shutdown()
            http.server_close()
            http.assistant.stop()
            http.assistant.wait(5)
            INFO.unlink(missing_ok=True)
        finally:self.lock.close()
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
