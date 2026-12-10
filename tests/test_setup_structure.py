"""Setup page structure and naming (unit 4): one name per thing, a clear order inside each view.

The markup checks read the rendered page; the behaviour checks run the page's own functions in Node.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.test_equivalence import _render_page

TEMPLATE = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
SCRIPT = TEMPLATE[TEMPLATE.index("<script>"):]
PAGE = _render_page({})


def view(name: str, page: str = PAGE) -> str:
    """The markup of one view, up to the next view."""
    start = page.index('<section class="view' + ('' if name != 'overview' else ' active') + '" id="view-%s"' % name)
    end = page.find('<section class="view"', start + 10)
    return page[start:end if end > 0 else len(page)]


def visible_text(markup: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup))


def functions(*names: str) -> str:
    parts = []
    for name in names:
        match = re.search(r"(?:async )?function %s\(.*?\n}\n" % name, SCRIPT, re.S)
        assert match, name
        parts.append(match.group(0))
    return "\n".join(parts)


def run_node(source: str):
    out = subprocess.run(["node", "-e", source], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


class TestOneNamePerThing(unittest.TestCase):
    """The gesture is Ask AI, its page is AI, its instructions are the AI prompt; a key is Saved or No key."""

    def nav_labels(self):
        return re.findall(r'<span class="nav-label">([^<]+)</span>', PAGE)

    def test_the_rail_names_the_ai_pages(self):
        labels = self.nav_labels()
        self.assertIn("AI", labels)
        self.assertIn("AI prompt", labels)
        self.assertFalse("AI answers" in labels)
        self.assertFalse("Prompt" in labels)
        self.assertIn('data-view="ai" title="AI"', PAGE)
        self.assertIn('data-view="prompt" title="AI prompt"', PAGE)

    def test_the_headings_are_ai_and_ai_prompt(self):
        self.assertIn('<h1 id="h_ai">AI</h1>', PAGE)
        self.assertIn('<h1 id="h_prompt">AI prompt</h1>', PAGE)
        self.assertRegex(view("ai"), r"powers Ask AI and Polish")

    def test_the_home_summary_uses_the_same_names(self):
        home = view("overview")
        self.assertIn('<span class="meter-label">AI</span>', home)
        self.assertIn('<span class="meter-label">AI prompt</span>', home)

    def test_the_old_names_are_gone_from_the_page_and_its_script(self):
        for old in (r"AI answers", r"AI replies", r"(?<!Ask )AI shortcut", r"AI answer\b", r"No cloud keys yet", r"No AI replies"):
            self.assertIsNone(re.search(old, PAGE), old)

    def test_a_key_is_saved_or_no_key(self):
        chips = re.findall(r'id="key_chip_[A-Z_]+">([^<]+)<', PAGE)
        self.assertEqual(len(chips), 4)
        self.assertEqual(set(chips), {"No key"})
        self.assertIn("chip.textContent = 'No key'", SCRIPT)
        self.assertNotIn("chip.textContent = 'Not set'", SCRIPT)

    def test_the_key_uses_follow_one_order_in_sentence_case(self):
        uses = re.findall(r'<span class="key-uses">([^<]+)</span>', PAGE)
        self.assertEqual(uses, ["Speech, AI", "Speech, live captions, AI", "Speech, AI", "AI"])

    def test_connections_has_no_one_item_list(self):
        self.assertNotIn("lead-list", view("connections"))
        self.assertIn("A saved key is never shown again", view("connections"))
