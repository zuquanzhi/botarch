"""Check custom teams and prepare private state for the local workspace."""
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from botarch import check_private_file, local_origin, safe
from team import adapter_token, load_team


LABEL = "io.botarch.workspace"


def write(path, value):
    with path.open("x", encoding="ascii") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(value + "\n")


def read(path):
    if path.is_symlink():
        raise ValueError("Use regular private workspace files")
    with path.open(encoding="ascii") as f:
        check_private_file(f.fileno())
        return f.read().strip()


def volume_label(name):
    lookup = subprocess.run(["docker", "volume", "inspect", "--format",
                             '{{index .Labels "' + LABEL + '"}}', name],
                            capture_output=True, text=True, timeout=15)
    return lookup.stdout.strip() if lookup.returncode == 0 else None


def prepare(directory, project, config=None, allow_remote=False):
    if os.name != "posix":
        raise ValueError("Run local workspaces on Linux, macOS or WSL")
    members = {}
    if project == "--team":
        if not config or not config.is_file():
            raise ValueError("Provide a trusted team TOML file")
        # Reject malformed teams, missing keys and unapproved destinations
        # before creating any workspace files, registering bots or using Docker.
        members = load_team(config, allow_remote)
        if any(m.mode == "connector" for m in members.values()):
            dest = os.environ.get("BOTARCH_CONNECTOR_ADDR", "")
            if not dest or not local_origin("http://" + dest).port:
                raise ValueError("Set BOTARCH_CONNECTOR_ADDR to a separate loopback IP and fixed port")
        inherited = {os.environ.get(k) for k in ("BOTARCH_ADMIN_TOKEN", "BOTARCH_BOT_TOKEN")}
        for member in members.values():
            if member.key_env:
                adapter_token(member, inherited)
        if directory is None:
            return ""
        key = "team:" + hashlib.sha256(os.fsencode(config.resolve())).hexdigest()
    elif project == "--personal":
        key = "personal"
    else:
        key = hashlib.sha256(os.fsencode(Path(project).resolve())).hexdigest() if project else "demo"
    manifest = directory / "workspace.json"
    if directory.is_symlink():
        raise ValueError("Choose a private workspace directory")
    if not directory.exists():
        # Reserve the directory before creating either a secret or a volume.
        directory.mkdir(mode=0o700, parents=True)
        name = "botarch-local-" + secrets.token_hex(16)
        write(directory / ".gitignore", "*")
        write(directory / "admin", secrets.token_urlsafe(32))
        write(directory / "password", secrets.token_hex(24))
        write(manifest, json.dumps(dict(version=1, project=key, volume=name)))
    info = directory.stat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Use an owner-only workspace directory (chmod 700)")
    if not manifest.is_file():
        raise ValueError("This directory is already in use. Choose a new BOTARCH_WORKSPACE_DIR")
    data = json.loads(read(manifest))
    if data.get("version") != 1 or data.get("project") != key:
        raise ValueError("This workspace belongs to another project or mode. Use its original directory")
    name = data.get("volume")
    if not isinstance(name, str) or not re.fullmatch(r"botarch-local-[0-9a-f]{32}", name):
        raise ValueError("Invalid workspace volume ID")
    admin, password = read(directory / "admin"), read(directory / "password")
    if not re.fullmatch("[A-Za-z0-9_-]{43}", admin) or not re.fullmatch("[a-f0-9]{48}", password):
        raise ValueError("Invalid workspace credentials")
    for member in members.values():
        if member.key_env:
            adapter_token(member, {admin, password})
    port = directory / "port"
    if port.exists():
        if not re.fullmatch("[1-9][0-9]{0,4}", read(port)) or int(read(port)) > 65535:
            raise ValueError("Invalid retained API port")
    elif (directory / "team").exists() or (directory / "ready").exists():
        raise ValueError("Restore the original port and team identities from backup")
    if (directory / "ready").exists() and read(directory / "ready") != name:
        raise ValueError("Workspace state does not match the original database")
    actual = volume_label(name)
    if actual is None and not port.exists():
        subprocess.run(["docker", "volume", "create", "--label", LABEL + "=" + name, name],
                       stdout=subprocess.DEVNULL, check=True, timeout=30)
        actual = volume_label(name)
    if actual != name:
        raise ValueError("Database volume unavailable or mismatched. Check Docker and restore your backup")
    return name


if __name__ == "__main__":
    try:
        state, project, config, remote = sys.argv[1:]
        print(prepare(Path(state) if state else None, project, Path(config) if config else None, remote == "true"))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Cannot open workspace. {safe(exc)}") from None
