"""Goal-scoped MCP stdio server for owner-authorized desktop clients."""
import argparse
import json
import os
import sys

from botarch import Client, DEFAULT_URL
from mcp_client import VERSION


def descriptor(name, description, properties):
    return dict(name=name, description=description, inputSchema=dict(
        type="object", properties=properties, required=list(properties), additionalProperties=False))


def catalog(allow_events):
    goal = {"goal_id": {"type": "integer", "minimum": 1}}
    tools = [
        descriptor("botarch_goals", "List the goal summaries shared with this client.", {}),
        descriptor("botarch_progress", "Read the latest report, plan and activity of one shared goal.", goal),
        descriptor("botarch_inbox", "Read pending questions and holds for one shared goal.", goal),
    ]
    if allow_events:
        tools.append(descriptor("botarch_event", "Queue a request after this goal's current round. May trigger authorized work.",
                                dict(goal, event_key={"type":"string","maxLength":128},
                                     message={"type":"string","maxLength":4096})))
    return tools


def invoke(client, allowed, tools, params):
    tool = next((t for t in tools if t["name"] == params.get("name")), None)
    args = params.get("arguments", {})
    if not tool or not isinstance(args,dict) or set(args)!=set(tool["inputSchema"]["properties"]):
        raise ValueError("invalid tool arguments")
    if tool["name"] == "botarch_goals":
        return {"goals":[row for row in client.get("goals") if row["id"] in allowed]}
    gid = args["goal_id"]
    if type(gid) is not int or gid not in allowed:
        raise ValueError("unshared goal")
    if tool["name"] == "botarch_inbox":
        return {kind:[i for i in entries if i["goal_id"] == gid] for kind,entries in client.get("inbox").items()}
    if tool["name"] == "botarch_event":
        return client.call(f"goals/{gid}/events",dict(event_key=args["event_key"],message=args["message"]),201)
    overview=next(row for row in client.get("overview") if row["id"]==gid)
    activity=client.get(f"goals/{gid}")["items"][-8:]
    return dict(summary=overview, activity=[{k:item[k] for k in (
        "id","kind","state","capability","bot_id","reason","source_item_id")} for item in activity])


def serve(client, allowed, allow_events, lines, output):
    tools = catalog(allow_events)
    initialized = False
    ready = False
    for line in lines:
        reply = {"jsonrpc":"2.0","id":None}
        try:
            req = json.loads(line)
            if not isinstance(req,dict) or req.get("jsonrpc")!="2.0" or len(line)>65536:
                raise ValueError()
            method = req.get("method")
            if "id" not in req:
                if method=="notifications/initialized" and initialized:
                    ready=True
                continue
            reply["id"]=req["id"]
            if method=="initialize":
                initialized=True
                result=dict(protocolVersion=VERSION,capabilities={"tools":{"listChanged":False}},
                            serverInfo={"name":"botarch","version":"1"})
            elif method=="ping":
                result={}
            elif ready and method=="tools/list":
                result={"tools":tools}
            elif ready and method=="tools/call":
                value=invoke(client,allowed,tools,req.get("params",{}))
                payload=json.dumps(value,ensure_ascii=False)
                if len(payload.encode())>30000:
                    raise ValueError()
                result=dict(structuredContent=value,content=[{"type":"text","text":payload}],isError=False)
            else:
                result=None
                reply["error"]=dict(code=-32601,message="Unavailable method")
            if result is not None:
                reply["result"]=result
        except (ValueError, TypeError, KeyError, AttributeError, StopIteration):
            reply["error"]=dict(code=-32602,message="Invalid request, unshared goal or output too large")
        except Exception:
            reply["error"]=dict(code=-32603,message="Workspace request failed")
        print(json.dumps(reply,ensure_ascii=False),file=output,flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal",type=int,action="append",required=True,help="Repeat for each goal to share")
    parser.add_argument("--url",default=os.getenv("BOTARCH_URL",DEFAULT_URL))
    parser.add_argument("--allow-events",action="store_true",help="Allow requests that can trigger authorized work")
    args=parser.parse_args()
    token=os.environ.pop("BOTARCH_ADMIN_TOKEN","")
    if not token or min(args.goal)<1:
        parser.error("provide a private admin credential and positive --goal IDs")
    serve(Client(args.url,token),set(args.goal),args.allow_events,sys.stdin.buffer,sys.stdout)
