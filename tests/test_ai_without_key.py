"""An AI service without a key turns AI answers off. It never stops dictation."""

from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from config import NOTICES, Config  # noqa: E402
from tests.test_shortcuts import SetupServer  # noqa: E402


class TestOpenRouterWithoutAKey(unittest.TestCase):
    def test_odicto_starts_and_says_that_ai_answers_are_off(self):  # bug 58
        before = list(NOTICES)
        self.addCleanup(lambda: NOTICES.__setitem__(slice(None), before))
        NOTICES.clear()
        with patch.object(Config, "LLM_PROVIDER", "openrouter"), \
                patch.object(Config, "OPENROUTER_API_KEY", ""), redirect_stdout(io.StringIO()):
            Config.validate()
        self.assertEqual(NOTICES, [{
            "code": "ai_key", "view": "connections",
            "message": "AI answers are off until you add your OpenRouter key. Dictation works."}])

    def test_save_restarts_odicto_and_says_the_same(self):
        server = SetupServer(self)
        answer = server.post("/save", {"LLM_PROVIDER": "openrouter", "OPENROUTER_API_KEY": ""})[1]
        self.assertEqual(answer, {
            "saved": True, "kind": "neutral", "shortcuts": {},
            "message": "Settings saved. Odicto restarted. AI answers are off until you add your "
                       "OpenRouter key."})
        server.restart.assert_called_once()


if __name__ == "__main__":
    unittest.main()
