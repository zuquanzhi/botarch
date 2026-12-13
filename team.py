"""Register or run a local team of BotArch workers from a trusted TOML file."""
import argparse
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
from runner import HTTP_MODES, identity, valid_image


RUNNER = Path(__file__).resolve().with_name("runner.py")
PROCESS_MODES = ("stdin", "json", "hermes", "mcp", "container")


def load_team(path, allow_remote=False):
    with path.open("rb") as source:
        config = tomllib.load(source)
    if set(config) != {"bots"} or not isinstance(config["bots"], list) or not config["bots"]:
        raise ValueError("expected one or more [[bots]] entries")
    team = {}
    names = set()
    for bot in config["bots"]:
        if not isinstance(bot, dict):
            raise ValueError("expected [[bots]] tables")
        name, mode = bot.get("name"), bot.get("mode")
        if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,64}", name) or name.casefold() in names:
            raise ValueError("use unique bot names consisting of letters, digits, dashes or underscores")
        names.add(name.casefold())
        caps = bot.get("capabilities")
        if not isinstance(caps, list) or not caps or not all(
                isinstance(c, str) and c.strip() == c and 0 < len(c.encode()) <= 128 for c in caps):
            raise ValueError(f"{name} needs a list of non-empty capabilities")
        if len(set(caps)) != len(caps):
            raise ValueError(f"{name} has a duplicate capability")
        if mode not in HTTP_MODES + PROCESS_MODES + ("planner",):
            raise ValueError(f"{name} has an invalid mode")
        allowed = {"name", "capabilities", "mode", "timeout", "backoff"}
        options = ["--mode", mode]
        if mode in ("json", "webhook", "mcp", "container", "a2a"):
            allowed.add("report_blockers")
            if type(bot.get("report_blockers", False)) is not bool:
                raise ValueError(f"report_blockers must be true or false for {name}")
            if bot.get("report_blockers"):
                options.append("--report-blockers")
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
            if allow_remote:
                options += ["--allow-remote"]
            if mode == "chat":
                allowed.add("model")
                if not isinstance(bot.get("model"), str) or not bot["model"].strip():
                    raise ValueError(f"{name} requires a model")
                options += ["--model", bot["model"]]
            if "key_env" in bot and (not isinstance(bot["key_env"], str)
                                     or not re.fullmatch("BOTARCH_ADAPTER_[A-Z0-9_]+", bot["key_env"])):
                raise ValueError(f"{name} requires a dedicated BOTARCH_ADAPTER_* key variable")
        elif mode == "container":
            allowed.add("image")
            if not valid_image(bot.get("image")):
                raise ValueError(f"{name} needs a local Docker image")
            options += ["--image", bot["image"]]
        elif mode == "planner":
            if caps!=["coordinate"]:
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
        team[name] = SimpleNamespace(name=name, capabilities=caps, options=options, key_env=bot.get("key_env"))
    return team


def prepare(team, state, url, initialize):
    """Check all existing identities before creating any missing ones."""
    admin = os.environ.pop("BOTARCH_ADMIN_TOKEN", "")
    workspace_tokens = {admin, os.environ.get("BOTARCH_BOT_TOKEN", "")}
    workspace = botarch.Client(url, admin)
    if initialize and not admin:
        raise ValueError("init requires BOTARCH_ADMIN_TOKEN")
    for member in team.values():
        member.out = state / (member.name + ".bot.json")
        member.url = url
        if not member.out.exists():
            if not initialize:
                raise ValueError(f"missing identity for {member.name}. Run team.py init first")
            continue
        bot_id, origin, token = identity(member.out)
        workspace_tokens.add(token)
        if origin != url:
            raise ValueError(f"{member.name} belongs to a different API origin")
        me = botarch.Client(origin, token).get("me")
        if (bot_id != me["id"] or me["name"] != member.name or
                sorted(me["capabilities"]) != sorted(member.capabilities)):
            raise ValueError(f"{member.name} no longer matches its registration. Use a new name or restore its config.")
        member.id = bot_id
    for member in team.values():
        if not hasattr(member, "id"):
            member.id = botarch.register(workspace, member)["id"]
        member.env = {"PATH": os.defpath, "LANG": "C.UTF-8"}
        if member.key_env and not initialize:
            token = os.environ.get(member.key_env, "")
            if (not token or token in workspace_tokens or not token.isascii()
                    or not token.isprintable() or any(c.isspace() for c in token)):
                raise ValueError(f"set the dedicated {member.key_env} for {member.name}")
            member.env["BOTARCH_ADAPTER_TOKEN"] = token
        print(f"#{member.id} {member.name} · {', '.join(member.capabilities)}", flush=True)


def supervise(team):
    """Restart a crashed worker independently. A shutdown leaves live leases to expire."""
    children = {}
    restart = {}
    try:
        while True:
            now = time.monotonic()
            for name, member in team.items():
                child = children.get(name)
                if child is not None:
                    if child.poll() is None:
                        continue
                    del children[name]
                    print(f"{name} exited ({child.returncode}), retrying in 5s", file=sys.stderr)
                    restart[name] = now + 5
                if restart.get(name, 0) <= now:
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
    parser.add_argument("action", choices=("init", "run"))
    parser.add_argument("config", type=Path)
    parser.add_argument("--state", type=Path, default=Path(".botarch"))
    parser.add_argument("--url", default=os.environ.get("BOTARCH_URL", botarch.DEFAULT_URL))
    parser.add_argument("--allow-remote", action="store_true", help="Permit configured HTTPS destinations")
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("team workers require POSIX Python")
    try:
        team = load_team(args.config, args.allow_remote)
        prepare(team, botarch.identity_path(args.state), args.url, args.action == "init")
        if args.action == "run":
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            supervise(team)
    except KeyboardInterrupt:
        return 0
    except (ValueError, botarch.APIError, OSError, HTTPException) as exc:
        print(botarch.safe(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
