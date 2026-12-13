"""Helpers for the isolated authenticated API started by the Go test harness."""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Barrier
from urllib.parse import urlsplit

if not __debug__:
    raise SystemExit("Assertions required")

base = urlsplit(sys.argv[1])
admin = os.environ["BOTARCH_ADMIN_TOKEN"]


def api(path, body=None, status=200, *, key=admin, method=None):
    conn = HTTPConnection(base.netloc, timeout=10)
    try:
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        method = method or ("GET" if body is None else "POST")
        conn.request(method, "/v1/" + path, None if body is None else json.dumps(body).encode(), headers)
        with conn.getresponse() as response:
            data = response.read()
            if status is None:
                return response.status, json.loads(data) if data else None
            assert response.status == status, (method, path, response.status, status)
            return json.loads(data) if data else None
    finally:
        conn.close()


def bot(name, *caps, cost=0):
    return api("bots", dict(name=name, capabilities=caps, status="ready", cost_units=cost), 201)


def goal(title, **options):
    return api("goals", dict(title=title, kind="work", **options), 201)["id"]


def patch(path, expected=204, **body):
    return api(path, body, expected, method="PATCH")


def claim(worker, status=200):
    return api(f"bots/{worker['id']}/claims", {}, status, key=worker["bot_token"])


def lease(worker, job, **fields):
    return dict(bot_id=worker["id"], lease_token=job["lease_token"], **fields)


def worker_call(worker, job, path, status=204, **fields):
    return api(f"items/{job['id']}/{path}", lease(worker, job, **fields), status, key=worker["bot_token"])


def finish(worker, job, result, status=204, **fields):
    return worker_call(worker, job, "completion", status, result=result, **fields)


def race(*calls):
    barrier = Barrier(len(calls))

    def invoke(call):
        barrier.wait(timeout=5)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(invoke, calls))
