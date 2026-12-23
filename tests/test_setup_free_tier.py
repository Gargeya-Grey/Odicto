"""Free-tier setup UX: the catalog endpoint's free flag, the free-tier note and the free-only filter."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

import openrouter_catalog
import setup_web

_RAW_CATALOG = {
    "data": [
        {"id": "meta-llama/llama-3.3-70b-instruct:free", "name": "Llama 3.3 70B (free)", "created": 3,
         "pricing": {"prompt": "0.0000004", "completion": "0.0000004"}},
        {"id": "z-ai/glm-4.5-air", "name": "GLM 4.5 Air", "created": 2,
         "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "openai/gpt-5.6-luna", "name": "GPT-5.6 Luna", "created": 1,
         "pricing": {"prompt": "0.000001", "completion": "0.000004"}},
        {"id": "anthropic/claude-haiku", "name": "Haiku", "created": 0},
    ]
}


class CatalogEndpointFreeFlagTests(unittest.TestCase):
    def setUp(self) -> None:
        openrouter_catalog.reset_openrouter_catalog()
        self.addCleanup(openrouter_catalog.reset_openrouter_catalog)
        fetch = mock.patch.object(
            openrouter_catalog, "fetch_openrouter_catalog",
            lambda: openrouter_catalog.parse_openrouter_models(_RAW_CATALOG))
        fetch.start()
        self.addCleanup(fetch.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = "test-token-free"
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()

        def stop() -> None:
            self.server.shutdown()
            self.server.server_close()
            thread.join(timeout=5)
        self.addCleanup(stop)

    def _get_models(self) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("GET", "/openrouter-models", skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", "127.0.0.1:%d" % self.port)
            conn.endheaders()
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_every_model_carries_its_free_flag(self) -> None:
        payload = self._get_models()
        self.assertTrue(payload["ok"])
        free = {m["id"]: m["free"] for m in payload["models"]}
        self.assertEqual(free, {
            "meta-llama/llama-3.3-70b-instruct:free": True,  # the :free slug wins over a price
            "z-ai/glm-4.5-air": True,                         # zero prompt and completion price
            "openai/gpt-5.6-luna": False,
            "anthropic/claude-haiku": False,                  # no price data is not free
        })
        for value in free.values():
            self.assertIs(type(value), bool)


class FreeTierPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Rendered through the equivalence harness: a temporary .env with every input pinned.
        from tests import test_equivalence
        cls.page = test_equivalence._render_page(test_equivalence._PAGE_STATES["provider_openrouter"])
        match = re.search(r"<script>(.*?)</script>", cls.page, re.S)
        assert match is not None
        cls.js = match.group(1)

    def _key_head(self, name: str) -> str:
        match = re.search(r'<div class="key-head"><span class="key-name">%s</span>.*?</div>' % re.escape(name),
                          self.page)
        self.assertIsNotNone(match, name)
        return match.group(0)

    def test_free_tier_tags_mark_the_three_free_providers_only(self) -> None:
        for name in ("Groq", "Google Gemini", "OpenRouter"):
            self.assertIn('<span class="tier-tag">Free plan</span>', self._key_head(name))
        self.assertNotIn("tier-tag", self._key_head("Meta"))

    def test_connections_explain_failover_between_free_keys(self) -> None:
        connections = self.page[self.page.index('id="view-connections"'):self.page.index('id="view-ai"')]
        note = re.search(r'<p class="sect-foot" id="free_tier_note">(.*?)</p>', connections, re.S)
        self.assertIsNotNone(note)
        self.assertIn("have a free plan with a limit", note.group(1))
        self.assertIn("With more than one key, Odicto goes to the next service when one reaches its limit", note.group(1))

    def test_free_only_filter_sits_in_the_openrouter_picker_and_saves_nothing(self) -> None:
        card = self.page[self.page.index('id="field-openrouter"'):self.page.index('id="field-gemini"')]
        box = re.search(r'<input type="checkbox" id="openrouter_free_only"[^>]*>', card)
        self.assertIsNotNone(box)
        self.assertIn("Free models only", card)
        self.assertIn('data-nodirty="true"', box.group(0))
        self.assertNotIn("name=", box.group(0))  # a view filter, never a setting
        self.assertIn('onchange="toggleOpenrouterFreeOnly()"', box.group(0))

    def test_script_wires_the_free_flag_tag_and_filter(self) -> None:
        for needle in ("function openrouterIsFree", "function toggleOpenrouterFreeOnly",
                       "function initOpenrouterFreeOnly", "OPENROUTER_FREE[m.id] = m.free === true",
                       "tag.textContent = 'Free'", "initOpenrouterFreeOnly();\ninitModelSelects();"):
            self.assertIn(needle, self.js)
        # The filter keeps the saved model in the list, so filtering never changes the choice.
        self.assertIn("OPENROUTER_FREE_ONLY && !free && m !== keep", self.js)

    def _node(self) -> str:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available for the JS checks")
        return node

    def _run_js(self, source: str, *args: str) -> subprocess.CompletedProcess:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
            handle.write(source)
            path = handle.name
        self.addCleanup(os.remove, path)
        return subprocess.run([self._node(), *args, path], capture_output=True, text=True, timeout=30)

    def test_page_script_passes_node_check(self) -> None:
        result = self._run_js(self.js, "--check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_is_free_follows_the_catalog_flag_and_the_free_slug(self) -> None:
        func = re.search(r"function openrouterIsFree\(id\) \{.*?\n\}", self.js, re.S).group(0)
        probe = func + """
var OPENROUTER_FREE = {'z-ai/glm-4.5-air': true, 'openai/gpt-5.6-luna': false};
console.log(JSON.stringify([
  openrouterIsFree('z-ai/glm-4.5-air'), openrouterIsFree('openai/gpt-5.6-luna'),
  openrouterIsFree('qwen/qwen3-coder:FREE'), openrouterIsFree('unknown/model'),
  openrouterIsFree(''), openrouterIsFree(undefined)]));
"""
        result = self._run_js(probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [True, False, True, False, False, False])


if __name__ == "__main__":
    unittest.main()
