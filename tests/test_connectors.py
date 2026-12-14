"""Keep the personal assistant setup, HTTP description and MCP tools aligned."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import botarch
import botarch_mcp
import team
from scripts import local_state


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "dot.connector.json"
        self.profile = dict(id=2, url="http://127.0.0.1:8911", origin="http://127.0.0.1:8080",
                            connector_token="x"*43)

    def write_profile(self, **overrides):
        self.path.write_text(json.dumps({**self.profile, **overrides}), encoding="utf-8")
        self.path.chmod(0o600)

    def test_only_a_local_connector_profile_is_accepted(self):
        self.write_profile()
        self.assertEqual(botarch.ConnectorClient(self.path).id, 2)
        for bad in (dict(url="https://example.invalid"), dict(origin="http://example.invalid"),
                    dict(url=self.profile["origin"]), dict(id=True), dict(bot_token="x"*43),
                    dict(connector_token="owner"), dict(connector_token=None)):
            self.write_profile(**bad)
            with self.assertRaises(ValueError):
                botarch.ConnectorClient(self.path)
        if os.name == "posix":
            self.write_profile()
            self.path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "private"):
                botarch.ConnectorClient(self.path)

    def test_mcp_connector_does_not_grant_owner_actions(self):
        self.write_profile()
        client = botarch.ConnectorClient(self.path)
        requests = [dict(id=1, method="initialize"), dict(method="notifications/initialized"),
                    dict(id=2, method="tools/list")]
        for name, args in [("event", dict(goal_id=1, event_key="a", message="x")),
                           ("goals", {}), ("status", dict(id=2)), ("claim", dict(request_id=1)),
                           ("complete", dict(receipt="a", text="b", bot_id=3))]:
            requests.append(dict(id=len(requests), method="tools/call",
                                 params=dict(name="botarch_"+name, arguments=args)))
        lines = [json.dumps(dict(jsonrpc="2.0", **request)) for request in requests]
        out = io.StringIO()
        with patch.object(client, "call") as invoke:
            botarch_mcp.serve(client, {1}, True, lines, out)
        invoke.assert_not_called()
        self.assertNotIn(self.profile["connector_token"], out.getvalue())
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(replies[1]["result"]["tools"]), 4)
        self.assertTrue(all("error" in r for r in replies[2:]))

    def test_openapi_matches_the_dedicated_listener_and_mcp(self):
        spec = json.loads((ROOT / "examples/connector.openapi.json").read_text(encoding="utf-8"))
        routes = re.findall(r'mux.HandleFunc\("([A-Z]+) (/v1/connector/[a-z]+)"',
                            (ROOT / "connector.go").read_text(encoding="utf-8"))
        self.assertEqual(len(routes), 4)
        self.assertEqual(spec["security"], [{"connector": []}])
        tools = {tool["name"]: tool for tool in botarch_mcp.connector_catalog()}
        self.assertEqual(set(spec["paths"]), {path for _, path in routes})
        gateway = (ROOT / "examples/connector.nginx.conf").read_text(encoding="utf-8")
        paths = re.findall(r"location ~ (\S+) \{", gateway)
        self.assertEqual(len(paths), 1)
        self.assertTrue(all(re.fullmatch(paths[0], path) for _, path in routes))
        for private in ("/", "/v1/me", "/v1/goals", "/v1/connector/status/other"):
            self.assertIsNone(re.fullmatch(paths[0], private))
        self.assertEqual(re.findall(r"proxy_pass (\S+);", gateway), ["http://127.0.0.1:8911"])
        for method, path in routes:
            operation = spec["paths"][path][method.lower()]
            name = "botarch_" + path.rsplit("/", 1)[-1]
            self.assertEqual(operation["operationId"], name)
            self.assertEqual(tools[name]["annotations"]["readOnlyHint"], method == "GET")
            self.assertNotIn("security", operation)
        for ref in re.findall(r'"\$ref":\s*"([^"]+)"', json.dumps(spec)):
            self.assertTrue(ref.startswith("#/components/"))
            node = spec
            for part in ref[2:].split("/"):
                node = node[part]

    def test_team_can_only_register_specialists(self):
        config = self.folder / "team.toml"
        base = '[[bots]]\nname="dot"\nmode="connector"\ncapabilities=["writing"]\n'
        for bad in [base.replace("writing", "coordinate"), base+'key_env="BOTARCH_ADAPTER_A"',
                    base+'endpoint="http://127.0.0.1:9001/"', base+'executable="runner.py"',
                    base+"backoff=1", base+"timeout=300", base+"collaborate=true", base+"read_artifacts=true"]:
            config.write_text(bad)
            with self.assertRaises(ValueError):
                team.load_team(config)

    @unittest.skipUnless(os.name == "posix", "local workspaces require POSIX")
    def test_launcher_requires_explicit_loopback_listener_before_docker(self):
        config = ROOT / "examples/muse-dot.toml"
        with patch.dict(os.environ, clear=True), patch.object(local_state, "volume_label") as lookup:
            for dest in ("", "0.0.0.0:8911", "127.0.0.1:0", "host.example:8000", "127.0.0.1"):
                os.environ["BOTARCH_CONNECTOR_ADDR"] = dest
                with self.assertRaises(ValueError):
                    local_state.prepare(self.folder / "private", "--team", config)
            self.assertFalse((self.folder / "private").exists())
            os.environ["BOTARCH_CONNECTOR_ADDR"] = "127.0.0.1:8911"
            self.assertEqual(local_state.prepare(None, "--team", config), "")
            lookup.assert_not_called()
