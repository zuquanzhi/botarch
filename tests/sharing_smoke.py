"""Authenticated mailbox visibility, receipts, artifact sharing and memory versioning."""
from http_fixture import api, bot, goal, claim, finish, worker_call, patch, race

a, b, c = [bot(name, "study") for name in ("ann", "bob", "cat")]
aid, bid, cid = [x["id"] for x in (a,b,c)]
gid = goal("First goal", worker_ids=[aid,bid])
second = goal("Second goal", worker_ids=[bid,cid])
thread = f"goals/{gid}/thread"
notes = f"goals/{gid}/knowledge"

def work(target):
    return api(f"goals/{target}/items",dict(capability="study", instruction="read material"),201)["id"]

def mail(user):
    return api("me/messages",key=user["bot_token"])

def note(user,job,nid,version,status=200):
    return worker_call(user,job,"knowledge",status,knowledge_id=nid,version=version)

for _ in range(2):
    work(gid)
work(second)
mem = api(notes,dict(kind="memory",title="Preference",content="Short guides",source="Owner request",
                     visible_to=[bid]),201)["id"]
api(notes,key=b["bot_token"],status=403)
assert api(notes+"?q=short")[0]["version"] == 1 and not api(notes+"?q=absent")
alice = claim(a)
assert "memory" not in alice
direct=dict(kind="help",to=[bid],client_id="ask-1",body="What example should I use?")
sent = worker_call(a,alice,"mail",201,**direct)["id"]
worker_call(a,alice,"mail",409,**direct)
worker_call(a,alice,"mail",409,**dict(direct,client_id="wrong",to=[cid]))
api(thread,dict(kind="note",body="Stay local",client_id="notice",broadcast=True),201)
assert len(mail(b))==2 and len(mail(a))==1 and not mail(c)
api(f"me/messages/{sent}/ack",{},404,key=c["bot_token"])
artifact = worker_call(a,alice,"artifacts",201,kind="artifact",title="Notes.txt",content="Local notes")["id"]
bob=claim(b)
assert len(bob["messages"])==2 and bob["memory"][0]["content"]=="Short guides"
assert "artifacts" not in bob
note(b,bob,artifact,1,404)
api(f"knowledge/{artifact}",dict(version=1,visible_to=[bid]),method="PATCH")
assert note(b,bob,artifact,2)["content"]=="Local notes"
worker_call(b,bob,"mail",201,kind="reply",reply_to=sent,to=[aid],body="Use the sample",client_id="reply")
finish(b,bob,{"ok":True})
assert not mail(b)
assert api(thread)[0]["recipients"][0]["acknowledged_at"]
worker_call(b,bob,"mail",409,**dict(direct,to=[aid]))
note(b,bob,artifact,2,409)
other = claim(b)
assert other["goal_id"]==second and "memory" not in other and "artifacts" not in other
note(b,other,mem,1,404)
def share():
    return api(f"knowledge/{mem}",dict(version=1,shared_goals=[second],content="Include links"),
               status=None,method="PATCH")[0]
assert sorted(race(share,share)) == [200,409]
assert note(b,other,mem,2)["content"]=="Include links"
note(b,other,mem,1,404)
api(f"knowledge/{mem}",dict(version=2,revoke=True),method="PATCH")
note(b,other,mem,2,404)
assert not api(f"goals/{second}/knowledge")
versions=api(f"knowledge/{mem}/versions")
assert [v["version"] for v in versions]==[3,2,1] and versions[0]["revoked"]
patch(f"knowledge/{mem}",409,version=3,content="restore")
finish(a,alice,{"done":True})
assert len(mail(a))==2  # Both arrived after the original claim.
for msg in mail(a):
    for _ in range(2):
        api(f"me/messages/{msg['id']}/ack",{},204,key=a["bot_token"])
assert not mail(a)
print("PASS scoped direct, group and reply mail, dedupe, exact acknowledgments, origin, sharing, version race and revocation")
