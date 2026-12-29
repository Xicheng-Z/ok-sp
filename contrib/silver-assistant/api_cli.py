import sys,json,time,argparse
from silver_api import Asst,snapshot
def out(d):print(json.dumps(d,ensure_ascii=False,separators=(',',':')),flush=True)
def main():
    p=argparse.ArgumentParser(description='白银之城本机任务接口')
    p.add_argument('operation',choices=['status','run','serve'],nargs='?',default='status')
    p.add_argument('task',nargs='?')
    p.add_argument('--params',default='{}',help='JSON 对象，- 表示读取 UTF-8 标准输入')
    p.add_argument('--control',action='store_true')
    p.add_argument('--port',type=int,default=0)
    args=p.parse_args()
    if args.operation=='status':
        out(snapshot())
        return 0
    if args.operation=='serve':
        from silver_http import Service,INFO
        with Service(args.control,args.port) as s:
            out(dict(url=s.url,credentials=str(INFO),control=args.control))
            try:
                while True:time.sleep(.3)
            except KeyboardInterrupt:return 0
    a=Asst(control=args.control)
    data=json.loads(sys.stdin.buffer.read(16385).decode('utf-8-sig') if args.params=='-' else args.params)
    i=a.append_task(args.task,data)
    try:
        a.start()
        a.wait()
    except KeyboardInterrupt:
        a.stop()
        a.wait()
    result=a.result(i)
    out(result)
    return 0 if result['state']=='done' else 1
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8')
    try:sys.exit(main())
    except Exception as e:
        out(dict(error=str(e)[:180]))
        sys.exit(2)
