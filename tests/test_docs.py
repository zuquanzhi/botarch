"""Keep the public entry points and executable contracts aligned."""
import json
import re
import tomllib
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDES = sorted(ROOT.glob("*.md")) + sorted((ROOT / "docs").glob("*.md"))


class DocumentationTests(unittest.TestCase):
    def test_local_links_and_examples(self):
        for doc in GUIDES:
            source = doc.read_text(encoding="utf-8")
            for md, html in re.findall(r'\]\(([^)\s]+)\)|(?:src|href|srcset)="([^"]+)"', source):
                url = urlsplit(md or html)
                if url.scheme or url.netloc:
                    continue
                with self.subTest(doc=doc.name, link=md or html):
                    target = (doc.parent / unquote(url.path)).resolve() if url.path else doc
                    self.assertTrue(target.is_relative_to(ROOT) and target.exists())
                    if url.fragment:
                        body = target.read_text(encoding="utf-8")
                        headings = re.findall(r"^#{1,6} (.+)$", body, re.MULTILINE)
                        anchors = {re.sub(r"[^\w -]", "", t.lower()).replace(" ", "-") for t in headings}
                        anchors.update(re.findall(r'<a (?:name|id)="([^"]+)"', body))
                        self.assertIn(unquote(url.fragment), anchors)
            for lang, code in re.findall(r"```(json|toml)\n(.*?)\n```", source, re.S):
                with self.subTest(doc=doc.name, language=lang):
                    (json.loads if lang == "json" else tomllib.loads)(code)

    def test_all_api_routes_have_reference_entries(self):
        reference = (ROOT / "docs/api.md").read_text(encoding="utf-8")
        methods = set()
        for file in ROOT.glob("*.go"):
            if not file.name.endswith("_test.go"):
                methods.update(re.findall(r'\.HandleFunc\("([A-Z]+) /v1(/[^"]+)"', file.read_text(encoding="utf-8")))
        self.assertTrue(methods)
        for method, path in sorted(methods):
            with self.subTest(route=path):
                self.assertIn(f"`{method} {path}`", reference, f"missing reference for {method} {path}")

    def test_three_entry_points(self):
        for name in ("README.md", "README.zh-CN.md", "README.ja.md"):
            source = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                for entry in ("assets/hero.svg", "bash scripts/demo.sh --workspace .", "docs/try.html",
                              "assets/workspace.png", "first-run.md", "CONTRIBUTING.md", "LICENSE",
                              "examples/mixed.toml", "--workspace --team my-team.toml --keep"):
                    self.assertIn(entry, source)
