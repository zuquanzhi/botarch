"""Local POSIX BotArch worker. See docs/runner.md."""
import argparse
import ipaddress
import json
import os
import selectors
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


SMOKE_CODE = "BOTARCH-SMOKE-2026"
SMOKE_PROMPT = "Return exactly " + SMOKE_CODE


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Worker:
    def __init__(self, opts, token, smoke_key=None):
        self.opts = opts
        self.smoke_key = smoke_key
        if opts.mode == 'deepseek-smoke' and (not opts.once or not smoke_key or not smoke_key.isascii() or not smoke_key.isprintable() or any(c.isspace() for c in smoke_key)):
            raise ValueError('dedicated key and --once required for smoke mode')
        self.token = token
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def post(self, path, body=None):
        req = Request(self.opts.url + "/v1/" + path, method="POST",
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Authorization": "Bearer " + self.token,
                               "Content-Type": "application/json"})
        with self.http.open(req, timeout=3) as response:
            return json.load(response) if response.status != 204 else None

    def run_one(self):
        job = self.post(f"bots/{self.opts.bot}/claims")
        if job is None:
            return False
        path = f"items/{job['id']}/"
        lease = {"bot_id": self.opts.bot, "lease_token": job["lease_token"]}
        def renew():
            return self.post(path + "renewal", lease)["expires_at"]
        result = self.execute(job["instruction"], job["expires_at"], renew)
        self.post(path + "completion", dict(lease, result={"stdout": result}))
        return True

    def execute(self, prompt, expiry, renew):
        # Use a file for stdin so a worker that ignores input cannot block renewal.
        args = [self.opts.executable]
        if self.opts.mode in ("hermes", "deepseek-smoke"):
            args += ["chat", "--oneshot", "--quiet", "--query-file", "-"]
        end = time.monotonic() + self.opts.timeout
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as stdin:
            env = {"PATH": os.defpath, "HOME": cwd, "LANG": "C.UTF-8"}
            if self.opts.mode == "deepseek-smoke":
                if prompt != SMOKE_PROMPT:
                    raise ValueError("unexpected smoke instruction")
                profile = Path(cwd) / "hermes"
                profile.mkdir(mode=0o700)
                (profile / '.env').touch(mode=0o600)
                env.update(HERMES_HOME=str(profile), DEEPSEEK_API_KEY=self.smoke_key)
                args += ["--provider", "deepseek", "--model", "deepseek-flash",
                         "--toolsets", "clarify", "--safe-mode"]
            stdin.write(prompt.encode())
            stdin.seek(0)
            child = subprocess.Popen(args, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, start_new_session=True,
                                     env=env)
            try:
                output = bytearray()
                eof = False
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    renew_at = heartbeat(expiry)
                    while True:
                        now = time.monotonic()
                        if now >= end:
                            raise ValueError("executor timed out")
                        if time.time() >= datetime.fromisoformat(expiry).timestamp():
                            raise ValueError("lease expired")
                        if now >= renew_at:
                            expiry = renew()
                            renew_at = heartbeat(expiry)
                            continue
                        if eof and child.poll() is not None:
                            if child.returncode:
                                raise ValueError("executor failed")
                            if self.opts.mode == "deepseek-smoke":
                                if bytes(output).rstrip(b"\r\n") != SMOKE_CODE.encode():
                                    raise ValueError("unexpected smoke response")
                                return SMOKE_CODE
                            return output.decode("utf-8")
                        delay = min(end - now, renew_at - now, 0.1)
                        if selector.select(delay):
                            chunk = os.read(child.stdout.fileno(), 8192)
                            if not chunk:
                                selector.unregister(child.stdout)
                                eof = True
                            output.extend(chunk)
                            if len(output) > 8192:
                                raise ValueError("executor output limit exceeded")
            finally:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                child.stdout.close()


def heartbeat(expiry):
    remaining = datetime.fromisoformat(expiry).timestamp() - time.time()
    return time.monotonic() + remaining / 3


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--bot", type=int, required=True)
    parser.add_argument("--executable", required=True, type=Path)
    parser.add_argument("--mode", choices=["stdin", "hermes", "deepseek-smoke"], default="stdin")
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--backoff", type=float, default=2)
    parser.add_argument("--once", action="store_true")
    opts = parser.parse_args()
    url = urlsplit(opts.url)
    if (url.scheme != "http" or url.username or url.password or url.path or url.query or
            url.fragment or not ipaddress.ip_address(url.hostname).is_loopback):
        parser.error("--url must be an HTTP loopback IP origin")
    if not (opts.bot > 0 and 0 < opts.timeout <= 3600 and 0 < opts.backoff <= 3600):
        parser.error("invalid bot ID, timeout or backoff")
    if not opts.executable.is_absolute() or not os.access(opts.executable, os.X_OK):
        parser.error("--executable requires an executable absolute path")
    token = os.environ.pop("BOTARCH_BOT_TOKEN", "")
    if not token:
        parser.error("BOTARCH_BOT_TOKEN required")
    try:
        worker = Worker(opts, token, os.environ.pop("BOTARCH_SMOKE_DEEPSEEK_KEY", None))
    except ValueError as error:
        parser.error(str(error))
    while True:
        try:
            worked = worker.run_one()
        except (HTTPError, URLError, OSError, ValueError) as exc:
            # Never print request details, credentials, prompts or executor output.
            print("worker request or execution failed", file=sys.stderr)
            if opts.once or isinstance(exc, HTTPError) and exc.code in (401, 403):
                return 1
            worked = False
        if opts.once:
            return 0
        if not worked:
            time.sleep(opts.backoff)


if __name__ == "__main__":
    sys.exit(main())
