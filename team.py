"""Register or run a local team of BotArch workers from a trusted TOML file."""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import tomllib
from http.client import HTTPException
from pathlib import Path
from types import SimpleNamespace

import botarch
from bridge import check_endpoint
from runner import HTTP_MODES, SPECIALIST_MODES, identity, valid_image


RUNNER = Path(__file__).resolve().with_name("runner.py")
MODES = {
    "planner": "Local rules for a coordinator. No model or executable needed.",
    "connector": "Externally polled specialist. Requires explicit selection on each goal.",
    "stdin": "Trusted local executable. Plain instruction in, text out.",
    "json": "Trusted local executable. Structured job in, JSON object out.",
    "container": "Local Docker image. JSON over stdin and stdout, no network.",
    "mcp": "One named tool on a configured local MCP stdio server.",
    "chat": "Chat Completions endpoint with an explicit model name.",
    "webhook": "Fixed HTTP endpoint receiving a structured job.",
    "a2a": "A2A JSON-RPC endpoint with task polling.",
    "hermes": "One-shot Hermes CLI. Only the simulated CLI is verified.",
}


def expand_adapters(config):
    """A named adapter is trusted configuration, never a module import."""
    if (set(config) - {"adapters", "bots"} or not isinstance(config.get("bots"), list)
            or not config["bots"]):
        raise ValueError("expected one or more [[bots]] entries")
    adapters = config.get("adapters", {})
    if not isinstance(adapters, dict) or any(
            not re.fullmatch(r"[\w-]{1,64}", name) or not isinstance(value, dict)
            or set(value) & {"name", "capabilities", "adapter", "cost_units"}
            for name, value in adapters.items()):
        raise ValueError("use [adapters.NAME] for connection settings only")
    used = set()
    for bot in config["bots"]:
        if not isinstance(bot, dict):
            raise ValueError("expected [[bots]] tables")
        if "adapter" in bot:
            name = bot["adapter"]
            if not isinstance(name, str) or name not in adapters:
                raise ValueError("unknown named adapter")
            if set(bot) - {"adapter", "name", "capabilities", "cost_units"}:
                raise ValueError("configure connection settings on the named adapter only")
            used.add(name)
            bot = {**adapters[name], **bot}
        yield bot
    if set(adapters) != used:
        raise ValueError("unused named adapter. Check the bot entries")


def load_team(path, allow_remote=False):
    with path.open("rb") as source:
        config = tomllib.load(source)
    team = {}
    names = set()
    for bot in expand_adapters(config):
        name, mode = bot.get("name"), bot.get("mode")
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,64}", name) or name.casefold() in names:
            raise ValueError("use unique bot names consisting of letters, digits, dashes or underscores")
        names.add(name.casefold())
        caps = bot.get("capabilities")
        if not isinstance(caps, list) or not caps or not all(
                isinstance(c, str) and c.isprintable() and c.strip() == c and 0 < len(c.encode()) <= 128 for c in caps):
            raise ValueError(f"{name} needs a list of non-empty capabilities")
        if len(set(caps)) != len(caps):
            raise ValueError(f"{name} has a duplicate capability")
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError(f"{name} has an invalid mode")
        cost = bot.get("cost_units")
        if cost is not None and (type(cost) is not int or not 0 <= cost <= 2147483647):
            raise ValueError(f"{name} needs nonnegative integer cost_units")
        allowed = {"name", "capabilities", "mode", "timeout", "backoff", "adapter", "cost_units"}
        options = ["--mode", mode]
        remote = False
        if mode in SPECIALIST_MODES:
            for flag in ("report_blockers", "collaborate", "read_artifacts"):
                allowed.add(flag)
                if type(bot.get(flag, False)) is not bool:
                    raise ValueError(f"{flag} must be true or false for {name}")
                if bot.get(flag):
                    options.append("--" + flag.replace("_", "-"))
        for setting in ("timeout", "backoff"):
            if setting in bot:
                if type(bot[setting]) not in (float, int) or not 0 < bot[setting] <= 3600:
                    raise ValueError(f"invalid {setting} for {name}")
                options += ["--" + setting, str(bot[setting])]
        if mode in HTTP_MODES:
            allowed.update(("endpoint", "key_env"))
            endpoint = bot.get("endpoint")
            if not isinstance(endpoint, str):
                raise ValueError(f"{name} requires a fixed HTTP endpoint")
            check_endpoint(endpoint, allow_remote)
            options += ["--endpoint", endpoint]
            try:
                check_endpoint(endpoint, False)
            except ValueError:
                remote = True
                options += ["--allow-remote"]
            if mode == "chat":
                allowed.add("model")
                if not isinstance(bot.get("model"), str) or not bot["model"].strip():
                    raise ValueError(f"{name} requires a model")
                options += ["--model", bot["model"]]
            if "key_env" in bot and (not isinstance(bot["key_env"], str)
                                     or not re.fullmatch("BOTARCH_ADAPTER_[A-Z0-9_]+", bot["key_env"])):
                raise ValueError(f"{name} requires a dedicated BOTARCH_ADAPTER_* key variable")
        elif mode == "connector":
            if "coordinate" in caps or set(bot) & {"timeout", "backoff"}:
                raise ValueError("connector supports specialists only and uses server-managed timeouts")
        elif mode == "container":
            allowed.add("image")
            if not valid_image(bot.get("image")):
                raise ValueError(f"{name} needs a local Docker image")
            options += ["--image", bot["image"]]
        elif mode == "planner":
            if caps != ["coordinate"]:
                raise ValueError("planner requires only the coordinate capability")
        else:
            allowed.add("executable")
            if mode == "mcp":
                allowed.add("tool")
                if not isinstance(bot.get("tool"), str) or not re.fullmatch(r"[\w.-]{1,128}", bot["tool"]):
                    raise ValueError(f"{name} needs a fixed tool name")
                options += ["--tool", bot["tool"]]
            if not isinstance(bot.get("executable"), str):
                raise ValueError(f"{name} requires an executable")
            exe = (path.parent / bot["executable"]).resolve()
            if not exe.is_file() or not os.access(exe, os.X_OK):
                raise ValueError(f"{name} needs an executable file")
            options += ["--executable", str(exe)]
        if set(bot) - allowed:
            raise ValueError(f"{name} has unexpected settings. Keep secrets out of TOML.")
        team[name] = SimpleNamespace(name=name, capabilities=caps, options=options, key_env=bot.get("key_env"),
                                     cost_units=cost, mode=mode, adapter=bot.get("adapter"), remote=remote)
    return team


def describe(team, as_json=False):
    rows = [dict(name=m.name, mode=m.mode, adapter=m.adapter, capabilities=m.capabilities,
                 remote=m.remote, requires_key=bool(m.key_env), cost_units=m.cost_units,
                 collaborate="--collaborate" in m.options, read_artifacts="--read-artifacts" in m.options)
            for m in team.values()]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False))
        return
    for row in rows:
        flags = ["remote HTTPS" if row["remote"] else "local"]
        if row["mode"] == "connector":
            flags = ["external poll", "explicit goal membership required"]
        if row["requires_key"]:
            flags.append("adapter key required")
        if row["read_artifacts"]:
            flags.append("receives authorized file contents")
        if row["collaborate"]:
            flags.append("may attach files and send goal messages")
        if row["cost_units"] is not None:
            flags.append(f"{row['cost_units']} units per attempt")
        print(f"{row['name']} [{row['mode']}] {', '.join(row['capabilities'])} · {', '.join(flags)}")
    print("Configuration checked offline. No credentials, services or executors were used.")


def authorized(member, token, wait, connector=None):
    try:
        me = connector.call("status", {}) if connector else botarch.Client(member.url, token).get("me")
    except botarch.APIError as exc:
        if wait and exc.status == 401:
            return False
        raise
    if (member.id != me["id"] or me["name"] != member.name or
            sorted(me["capabilities"]) != sorted(member.capabilities) or
            (member.cost_units is not None and member.cost_units != me.get("cost_units", 0))):
        raise ValueError(f"{member.name} no longer matches its registration. Use a new name or restore its config.")
    return True


def adapter_token(member, workspace_tokens):
    """Check only the named adapter key. Never put its value in diagnostics."""
    token = os.environ.get(member.key_env, "")
    if (not token or token in workspace_tokens or not token.isascii()
            or not token.isprintable() or any(c.isspace() for c in token)):
        raise ValueError(f"set the dedicated {member.key_env} for {member.name}")
    return token


def prepare(team, state, url, initialize, wait_for_ready=False):
    """Check all existing identities before creating any missing ones."""
    admin = os.environ.pop("BOTARCH_ADMIN_TOKEN", "")
    workspace_tokens = {admin, os.environ.get("BOTARCH_BOT_TOKEN", "")}
    workspace = botarch.Client(url, admin)
    if initialize and not admin:
        raise ValueError("init requires BOTARCH_ADMIN_TOKEN")
    for member in team.values():
        member.waiting = False
        incoming = member.mode == "connector"
        member.out = state / (member.name + (".connector.json" if incoming else ".bot.json"))
        if (state / (member.name + (".bot.json" if incoming else ".connector.json"))).exists():
            raise ValueError(f"{member.name} belongs to a different worker mode. Use a new name.")
        member.url = url
        if not member.out.exists():
            if not initialize:
                raise ValueError(f"missing identity for {member.name}. Run team.py init first")
            continue
        connector = botarch.ConnectorClient(member.out) if incoming else None
        if connector:
            bot_id, origin, token = connector.id, connector.origin, connector.client.token
            expected = os.environ.get("BOTARCH_CONNECTOR_URL")
            if expected and expected != connector.url:
                raise ValueError(f"{member.name} belongs to a different connector listener")
        else:
            bot_id, origin, token = identity(member.out)
        workspace_tokens.add(token)
        if origin != url:
            raise ValueError(f"{member.name} belongs to a different API origin")
        member.id = bot_id
        member.waiting = not authorized(member, token, wait_for_ready and not initialize, connector)
        if member.waiting:
            print(f"{member.name} is unavailable. Waiting for an authorized identity.", file=sys.stderr)
    for member in team.values():
        if not hasattr(member, "id"):
            member.id = botarch.register(workspace, member)["id"]
        member.env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
        if member.key_env and not initialize:
            member.env["BOTARCH_ADAPTER_TOKEN"] = adapter_token(member, workspace_tokens)
        print(f"#{member.id} {member.name} · {', '.join(member.capabilities)}", flush=True)


def supervise(team, wait_for_ready=False):
    """Restart a crashed worker independently. A shutdown leaves live leases to expire."""
    children = {}
    restart = {}
    try:
        while True:
            now = time.monotonic()
            for name, member in team.items():
                if member.mode == "connector":
                    # The assistant decides when to poll. Never acquire a
                    # lease or start a substitute process on its behalf.
                    continue
                child = children.get(name)
                if child is not None:
                    if child.poll() is None:
                        continue
                    del children[name]
                    print(f"{name} exited ({child.returncode}), retrying in 5s", file=sys.stderr)
                    restart[name] = now + 5
                    member.waiting = wait_for_ready
                if restart.get(name, 0) <= now:
                    if member.waiting:
                        # An unavailable member gets only a /me probe. No work
                        # or adapter secrets are delivered before verification.
                        try:
                            bot_id, origin, token = identity(member.out)
                            if bot_id != member.id or origin != member.url:
                                raise ValueError("identity changed during supervision")
                            member.waiting = not authorized(member, token, True)
                        except (botarch.APIError, HTTPException, OSError, ValueError):
                            member.waiting = True
                        if member.waiting:
                            restart[name] = now + 5
                            continue
                        print(f"{name} is authorized again, resuming.", flush=True)
                    children[name] = subprocess.Popen(
                        [sys.executable, "-B", str(RUNNER), "--identity", str(member.out), *member.options],
                        env=member.env, start_new_session=True)
            time.sleep(.25)
    finally:
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("catalog", "validate", "init", "run"))
    parser.add_argument("config", type=Path, nargs="?")
    parser.add_argument("--json", action="store_true", help="Machine-readable catalog or validation output")
    parser.add_argument("--state", type=Path, default=Path(".botarch"))
    parser.add_argument("--url", default=os.environ.get("BOTARCH_URL", botarch.DEFAULT_URL))
    parser.add_argument("--allow-remote", action="store_true", help="Permit configured HTTPS destinations")
    parser.add_argument("--wait-for-ready", action="store_true",
                        help="Run healthy teammates while unavailable identities wait for authorization")
    args = parser.parse_args()
    if args.wait_for_ready and args.action != "run":
        parser.error("--wait-for-ready applies to run only")
    if args.action == "catalog":
        if args.config:
            parser.error("catalog does not read a team file")
        print(json.dumps(MODES) if args.json else "\n".join(f"{k:12} {v}" for k, v in MODES.items()))
        return 0
    if not args.config:
        parser.error("provide a team TOML file")
    if args.json and args.action != "validate":
        parser.error("--json applies to catalog and validate")
    if args.action != "validate" and os.name != "posix":
        parser.error("team workers require POSIX Python")
    try:
        team = load_team(args.config, args.allow_remote)
        if args.action == "validate":
            describe(team, args.json)
            return 0
        prepare(team, botarch.identity_path(args.state), args.url, args.action == "init", args.wait_for_ready)
        if args.action == "run":
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            print("Team prepared.", flush=True)
            supervise(team, args.wait_for_ready)
    except KeyboardInterrupt:
        return 0
    except (ValueError, botarch.APIError, OSError, HTTPException) as exc:
        print(botarch.safe(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
