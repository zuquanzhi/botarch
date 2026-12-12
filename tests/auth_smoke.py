"""Run against an isolated auth-mode service. All fixture data is synthetic."""
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

url = sys.argv[1]
admin = os.environ["BOTARCH_ADMIN_TOKEN"]
def call(path, key, status=200, body=None, method="POST"):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    # Keep the connection open until the response is read, including when
    # authorization rejects a request before the server consumes its body.
    conn = HTTPConnection(urlsplit(url).netloc, timeout=3)
    try:
        conn.request(method, "/v1/" + path, None if body is None else json.dumps(body).encode(), headers)
        with conn.getresponse() as response:
            assert response.status == status, (path, response.status, status)
            data = response.read()
            return json.loads(data) if data else None
    finally:
        conn.close()

bot = dict(name="one", capabilities=["summary"], status="ready")
call("bots", None, 401, bot)
a = call("bots", admin, 201, bot)
b = call("bots", admin, 201, dict(bot, name="two"))
ak, bk = a["bot_token"], b["bot_token"]
assert ak != bk
ap, bp = (f"bots/{obj['id']}/claims" for obj in (a, b))
call(ap, bk, 403)
call(ap, admin, 403)
call(ap, "invalid", 401)
call("bots", ak, 403, bot)
goal = call("goals", admin, 201, dict(kind="work", title="Fixture", priority=1))["id"]
gp = f"goals/{goal}"
call(gp, ak, 403, method="GET")
prompt = "Summarize $(literal) --oneshot"
def item():
    return call(gp + "/items", admin, 201, dict(capability="summary", instruction=prompt))["id"]
wid = item()
claimed = call(ap, ak)
lease = dict(bot_id=a["id"], lease_token=claimed["lease_token"])
renew, finish = (f"items/{wid}/{op}" for op in ("renewal","completion"))
call(renew, bk, 403, lease)
call(finish, bk, 403, dict(lease,result={}))
call(renew, bk, 409, dict(lease,bot_id=b["id"]))
call(renew, ak, 409, dict(lease,lease_token="wrong"))
def timestamp(value):
    return datetime.fromisoformat(value).timestamp()
original = timestamp(claimed["expires_at"])
duration = original - time.time()
time.sleep(duration * 0.55)
renewed = timestamp(call(renew, ak, body=lease)["expires_at"])
assert renewed > original
time.sleep(max(0,original-time.time())+0.03)
call(bp, bk, 204)
time.sleep(max(0,renewed-time.time())+0.03)
call(renew, ak, 409, lease)
replacement = call(bp, bk)
call(renew, ak, 409, lease)
call(finish, ak, 409, dict(lease,result={}))
call(finish, bk, 204, dict(bot_id=b["id"],lease_token=replacement["lease_token"],result={"fixture":1}))
wid = item()
with tempfile.TemporaryDirectory() as td:
    fake = Path(td) / "hermes"
    fake.write_text("""#!/usr/bin/python3
import os,sys,time
assert sys.argv[1:] == ['chat','--oneshot','--quiet','--query-file','-']
assert not any(k.startswith('BOTARCH_') or k=='DATABASE_URL' for k in os.environ)
assert sys.stdin.read() == 'Summarize $(literal) --oneshot'
time.sleep(""" + str(duration*1.4) + """)
print('synthetic summary')
""")
    fake.chmod(0o700)
    proc = subprocess.Popen([sys.executable,"runner.py","--url",url,"--mode","hermes",
        "--bot",str(a["id"]),"--executable",str(fake),"--once","--timeout","90"],
        env={"PATH":os.defpath,"BOTARCH_BOT_TOKEN":ak})
    assert proc.wait(timeout=100)==0
progress = call(gp, admin, method="GET")
assert progress["status"]=="active" and progress["completed"]==2
first, last = progress["items"]
assert len(first["attempts"])==2 and len(last["attempts"])==1
assert last["result"]=={"stdout":"synthetic summary\n"} and last["attempts"][0]["completed_at"]
print("PASS: credential isolation, lease renewal, expiry/reclaim, fenced completion, Hermes-shaped subprocess")
