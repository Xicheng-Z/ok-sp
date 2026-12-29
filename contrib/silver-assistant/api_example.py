r"""Run using python -X utf8 -B api_example.py. Does not send game inputs."""
from silver_api import Asst
import json
if __name__=='__main__':
    a=Asst()
    plan=a.append_task('Team',{'mode':'日常清怪'})
    point=a.append_task('Map',{'query':'FC0409','limit':1})
    preview=a.append_task('ChestRun',{'count':3})
    a.start()
    a.wait()
    for i in [plan,point,preview]:
        print(json.dumps(a.result(i),ensure_ascii=False))
