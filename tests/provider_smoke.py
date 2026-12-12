"""Real local HTTP/PG smoke using an offline executable and random synthetic key."""
import hashlib
import os
import secrets
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from smoke_client import exercise

key = secrets.token_hex(32)
with tempfile.TemporaryDirectory() as td:
    fake = Path(td) / "hermes"
    fake.write_text("""#!/usr/bin/python3
import hashlib, os, sys
from pathlib import Path
assert sys.argv[1:] == ['chat','--oneshot','--quiet','--query-file','-','--provider','deepseek',
                        '--model','deepseek-flash','--toolsets','clarify','--safe-mode']
assert sys.stdin.read() == 'Return exactly BOTARCH-SMOKE-2026'
allowed = {'HOME','HERMES_HOME','PATH','LANG','DEEPSEEK_API_KEY','LC_CTYPE'}
if sys.platform == 'cygwin':
    allowed.update({'SYSTEMROOT','WINDIR'})  # Added by the POSIX runtime.
assert set(os.environ) <= allowed
assert hashlib.sha256(os.environ['DEEPSEEK_API_KEY'].encode()).hexdigest() == %r
home = Path(os.environ['HOME'])
profile = Path(os.environ['HERMES_HOME'])
assert home == Path.cwd() and profile.parent == home and list(profile.iterdir()) == [profile / '.env'] and not (profile / '.env').read_bytes()
Path(%r).write_text(str(home))
print('BOTARCH-SMOKE-2026')
""" % (hashlib.sha256(key.encode()).hexdigest(), str(Path(td) / "cwd")))
    fake.chmod(0o700)
    port = sys.argv[1] if sys.argv[1].isdigit() else urlsplit(sys.argv[1]).port
    exercise(port, str(fake), os.environ["BOTARCH_ADMIN_TOKEN"], key)
    assert not Path((Path(td) / "cwd").read_text()).exists()
