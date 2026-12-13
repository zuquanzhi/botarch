"""One trusted local MCP stdio server and one configured tool per assignment."""
import json
import subprocess
import sys

VERSION = "2025-06-18"


def call_tool(server, tool, job):
    def send(data):
        server.stdin.write(json.dumps(dict(jsonrpc="2.0", **data), allow_nan=False).encode() + b"\n")
        server.stdin.flush()

    def request(number, method, params):
        send(dict(id=number, method=method, params=params))
        for _ in range(32):
            raw = server.stdout.readline(65537)
            if len(raw) > 65536 or not raw.endswith(b"\n"):
                raise ValueError("invalid MCP framing")
            response = json.loads(raw)
            if response.get("jsonrpc") != "2.0":
                raise ValueError("invalid RPC version")
            if "method" in response:
                if "id" in response:
                    if response["method"] == "ping":
                        send(dict(id=response["id"], result={}))
                    else:
                        send(dict(id=response["id"], error=dict(code=-32601, message="Method not available")))
                continue
            if response.get("id") != number or "error" in response:
                raise ValueError("MCP request failed")
            return response["result"]
        raise ValueError("too many unsolicited messages")

    handshake = request(1, "initialize", dict(protocolVersion=VERSION, capabilities={},
                                               clientInfo=dict(name="botarch", version="1")))
    if handshake["protocolVersion"] != VERSION or "tools" not in handshake["capabilities"]:
        raise ValueError("server does not provide the configured MCP tools protocol")
    send(dict(method="notifications/initialized"))
    cursor = None
    for index in range(8):
        page = request(2 + index, "tools/list", {"cursor": cursor} if cursor else {})
        if any(t["name"] == tool for t in page["tools"]):
            break
        cursor = page.get("nextCursor")
        if not cursor:
            raise ValueError("configured tool is missing")
    else:
        raise ValueError("tool catalog too large")
    reply = request(10, "tools/call", dict(name=tool, arguments=dict(job=job)))
    if reply.get("isError"):
        raise ValueError("MCP tool failed")
    if isinstance(reply.get("structuredContent"), dict):
        return reply["structuredContent"]
    parts = reply.get("content", [])
    if len(parts) != 1 or parts[0].get("type") != "text":
        raise ValueError("expected text or structured tool output")
    text = parts[0]["text"]
    if not isinstance(text, str) or not text.strip():
        raise ValueError("missing text")
    return json.loads(text) if job["kind"] == "coordination" else {"stdout": text}


if __name__ == "__main__":
    target, name = sys.argv[1:]
    request_job = json.load(sys.stdin.buffer)
    with subprocess.Popen([target], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            result = call_tool(process, name, request_job)
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
        if not isinstance(result, dict):
            raise ValueError("expected a JSON object")
        sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, allow_nan=False).encode())
