"""Real runner processes with local MCP and A2A peers, no model or network service."""
import json
import os
import queue
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from http_fixture import api, bot, goal, admin

origin=sys.argv[1]
secret=secrets.token_urlsafe(32)
calls=queue.Queue()
public={"PATH":os.defpath,"LANG":"C.UTF-8"}
peer=r'''
import json,os,sys
assert not any(k.startswith("BOTARCH") for k in os.environ)
for line in sys.stdin:
    req=json.loads(line)
    method=req["method"]
    if method=="notifications/initialized":
        continue
    if method=="initialize":
        result={"protocolVersion":"2025-06-18","capabilities":{"tools":{}},"serverInfo":{"name":"test","version":"1"}}
    elif method=="tools/list":
        result={"tools":[{"name":"inspect","inputSchema":{"type":"object"}}]}
    else:
        assert req["params"]["name"]=="inspect"
        job=req["params"]["arguments"]["job"]
        assert job["instruction"]=="Read the fixture" and "lease_token" not in job
        result={"structuredContent":{"finding":"Two samples"},"content":[]}
    print(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":result}),flush=True)
'''


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        raw=self.rfile.read(int(self.headers["Content-Length"]))
        req=json.loads(raw)
        calls.put((self.path,self.headers["Authorization"],req))
        if req["method"]=="message/send":
            result={"kind":"task","id":"synthetic","status":{"state":"working"}}
        else:
            result={"kind":"task","id":"synthetic","status":{"state":"completed"},
                    "artifacts":[{"artifactId":"one","parts":[{"kind":"data","data":{"accepted":True}}]}]}
        answer=json.dumps({"jsonrpc":"2.0","id":req["id"],"result":result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)


def worker(member, *args):
    env=dict(public,BOTARCH_BOT_TOKEN=member["bot_token"],BOTARCH_ADAPTER_TOKEN=secret)
    run=subprocess.run([sys.executable,"-B","runner.py","--bot",str(member["id"]),"--url",origin,
                        "--once",*args],env=env,capture_output=True,timeout=15)
    assert run.returncode==0, run.stderr
    assert all(value.encode() not in run.stdout+run.stderr for value in (secret,admin,member["bot_token"]))


a=bot("MCP","inspect")
b=bot("A2A","review")
gid=goal("Local protocol test")
other=goal("Unshared private goal")
for cap,task in (("inspect","Read the fixture"),("review","Verify a sample")):
    api(f"goals/{gid}/items",dict(capability=cap,instruction=task),201)
with tempfile.TemporaryDirectory() as folder:
    path=Path(folder)/"local-tool"
    path.write_text("#!"+sys.executable+"\n"+peer)
    path.chmod(0o700)
    worker(a,"--mode","mcp","--executable",str(path),"--tool","inspect")
with HTTPServer(("127.0.0.1",0),Endpoint) as server:
    thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.05},daemon=True)
    thread.start()
    try:
        worker(b,"--mode","a2a","--endpoint",f"http://127.0.0.1:{server.server_port}/a2a")
    finally:
        server.shutdown()
        thread.join()
received=[calls.get(timeout=1) for _ in range(2)]
for path,token,request in received:
    assert path=="/a2a" and token=="Bearer "+secret
    assert all(s not in json.dumps(request) for s in (admin,secret,b["bot_token"],"lease_token","expires_at"))
assert received[0][2]["method"]=="message/send"
assert received[0][2]["params"]["message"]["parts"][0]["data"]["instruction"]=="Verify a sample"
assert received[1][2]["method"]=="tasks/get" and received[1][2]["params"]=={"id":"synthetic"}
items=api(f"goals/{gid}")["items"]
assert [i["result"] for i in items]==[{"finding":"Two samples"},{"accepted":True}]

frames=[
    dict(id=1,method="initialize"),dict(method="notifications/initialized"),dict(id=2,method="tools/list"),
    dict(id=3,method="tools/call",params={"name":"botarch_goals","arguments":{}}),
    dict(id=4,method="tools/call",params={"name":"botarch_progress","arguments":{"goal_id":other}}),
    dict(id=5,method="tools/call",params={"name":"botarch_progress","arguments":{"goal_id":gid}}),
    dict(id=6,method="tools/call",params={"name":"botarch_event","arguments":{"goal_id":gid,"message":"x","event_key":"x"}})
]
raw="".join(json.dumps(dict(jsonrpc="2.0",**f))+"\n" for f in frames)
reply=subprocess.run([sys.executable,"-B","botarch_mcp.py","--url",origin,"--goal",str(gid)],
                     env=dict(public,BOTARCH_ADMIN_TOKEN=admin),input=raw,text=True,
                     capture_output=True,check=True,timeout=10)
assert "Unshared private" not in reply.stdout and admin not in reply.stdout+reply.stderr
out=[json.loads(line) for line in reply.stdout.splitlines()]
assert len(out)==6 and len(out[1]["result"]["tools"])==3
assert len(out[2]["result"]["structuredContent"]["goals"])==1
assert "error" in out[3] and "error" in out[5]
assert out[4]["result"]["structuredContent"]["summary"]["work_completed"]==2
print("PASS MCP stdio tool, A2A async poll, goal-scoped read-only MCP server and credential isolation")
