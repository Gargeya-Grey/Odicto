"""What Setup says when a service does not take a key.

A real server on this computer answers in the services' own words, and the real client libraries ask it. So these are the
errors that the libraries really raise, and the sentence is made from the status that the service gave, never from a
number or a word that stands somewhere in its text.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import config
import refiner
import setup_web

WRONG = "This key does not work. Copy the whole key and paste it again."
NAMES = {"groq": "Groq", "openrouter": "OpenRouter", "meta": "Meta", "gemini": "Google"}


def error(message, **more):
    return {"error": {"message": message, **more}}


class _Service(BaseHTTPRequestHandler):
    def _answer(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.asked.append((self.command, self.path))
        status, body = self.server.answers.get(self.path, self.server.answer)
        page = isinstance(body, str)
        data = body.encode() if page else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html" if page else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer

    def log_message(self, *_args):
        pass


class TestWhatAServiceAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Service)
        cls.addClassCleanup(cls.server.server_close)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        thread = threading.Thread(target=cls.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join, 5)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.asked, self.server.answers = [], {}
        catalog = patch("refiner.ensure_openrouter_catalog")   # the public list of models is no part of the key
        catalog.start()
        self.addCleanup(catalog.stop)

    def ask(self, service, status=200, body=None, *, model="a-model", base=None, key="made-up-key"):
        self.server.answer = (status, body or {})
        base = base or self.base
        with patch.dict(os.environ, {"GOOGLE_GEMINI_BASE_URL": base}):
            return refiner.test_provider(service, "" if service == "ollama" else key, model, base)

    def test_the_status_decides_and_never_a_number_in_the_text(self):
        limit = "{} says that this account has reached its limit. Try again later, or choose another service."
        down = "{} has a problem at the moment. Try again in a few minutes."
        for service, name in NAMES.items():
            for status, message, said in (
                (401, "Invalid API Key", WRONG),
                (402, "This request requires more credits, or fewer max_tokens. You can only afford 512.",
                 name + " says that this account has not enough credit. Add credit there, or choose another "
                 + ("model." if service == "openrouter" else "service.")),
                (403, "Your country is not supported.", name + " answered: Your country is not supported."),
                (404, "The model a-model does not exist.", name + " answered: The model a-model does not exist."),
                (429, "You exceeded your current quota. Please check your plan and billing details.", limit.format(name)),
                (429, "Rate limit reached for model.", limit.format(name)),
                (503, "No key of ours is free.", down.format(name)),
                (529, "Overloaded.", down.format(name)),
                (400, "The free plan is not available in your country. Please enable billing.",
                 name + " answered: The free plan is not available in your country. Please enable billing."),
            ):
                with self.subTest(service=service, status=status, message=message):
                    self.assertEqual(self.ask(service, status, error(message)), said)

    def test_google_calls_a_wrong_key_a_bad_request(self):
        self.assertEqual(self.ask("gemini", 400, error("API key not valid. Please pass a valid API key.", status="INVALID_ARGUMENT")), WRONG)

    def test_the_own_words_of_a_service_however_it_packs_them(self):
        for body, words in (({"error": "No such door."}, "No such door."), ({"detail": "No such door."}, "No such door."),
                            ({"message": "No such door."}, "No such door."), (error("x" * 500), "x" * 200)):
            with self.subTest(body=str(body)[:40]):
                self.assertEqual(self.ask("groq", 418, body), "Groq answered: " + words)

    def test_what_is_no_sentence_for_a_person_is_never_shown(self):
        """A page for a browser, the text of a library, an address and the key itself stay out of the message."""
        page = "<!DOCTYPE html><html><head><title>403 Forbidden</title></head><body>cloudflare</body></html>"
        for service, name in NAMES.items():
            for body in (page, error(page), error(""), {}, [], "made-up-key is blocked"):
                with self.subTest(service=service, body=str(body)[:40]):
                    self.assertEqual(self.ask(service, 403, body),
                                     name + " refused the test (403). Try again later, or choose another service.")
            with self.subTest(service=service, body="the key"):
                self.assertEqual(self.ask(service, 403, error("The key made-up-key is blocked.")), name + " answered: The key … is blocked.")

    def test_a_text_that_can_be_no_key_is_not_even_sent(self):
        for service in NAMES:
            for key in ("gsk_ключ", "“gsk_abc”", "gsk_abc…", "gsk_\u200babc", "gsk abc", "gsk\nabc", "• • • •"):
                for model in ("a-model", ""):
                    with self.subTest(service=service, key=key, model=model):
                        self.assertEqual(self.ask(service, 200, {}, key=key, model=model), WRONG)
        self.assertEqual(self.server.asked, [])

    def test_an_error_of_our_own_shows_its_name_and_not_its_text(self):
        with patch("refiner._openai_client", side_effect=ValueError("https://me:secret@example.test/v1 is no address")):
            self.assertEqual(self.ask("groq"), "The test did not work (ValueError). Try again, or choose another service.")

    def test_a_service_that_answers_too_late(self):
        import requests
        from provider_health import connection_problem

        wait = threading.Event()
        self.addCleanup(wait.set)
        with patch.object(_Service, "do_POST", lambda handler: wait.wait(10)):
            try:
                requests.post(self.base, timeout=0.05)
            except requests.RequestException as late:
                self.assertEqual(connection_problem(late, "meta"), "Odicto could not reach Meta. Check your internet connection, then try again.")
            else:
                self.fail("the server answered")

    def test_a_service_that_was_not_reached(self):
        reached = "Odicto could not reach {}. Check your internet connection, then try again."
        with patch.object(_Service, "do_POST", lambda handler: handler.connection.close()):
            for service in NAMES:
                with self.subTest(service=service):
                    self.assertEqual(self.ask(service), reached.format(NAMES[service]))
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            nobody = f"http://127.0.0.1:{free.getsockname()[1]}"
        self.assertEqual(self.ask("groq", base=nobody), reached.format("Groq"))
        self.assertEqual(self.ask("ollama", base=nobody), "Ollama does not answer. Open it on this computer, then try again.")

    def test_a_key_of_openrouter_is_good_without_credit(self):
        """No model is chosen yet while a person connects the account, and the standard one costs money."""
        self.server.answers["/key"] = (200, {"data": {"label": "sk-or-v1-abc", "is_free_tier": True}})
        self.assertEqual(self.ask("openrouter", 402, error("Insufficient credits"), model=""), "ok")
        self.assertEqual(self.server.asked, [("GET", "/key")])
        self.server.answers["/key"] = (401, error("User not found.", code=401))
        self.assertEqual(self.ask("openrouter", model=""), WRONG)

    def test_an_address_without_a_page_for_keys_is_asked_for_an_answer(self):
        self.server.answers["/key"] = (404, {"detail": "Not Found"})
        self.assertEqual(self.ask("openrouter", 402, error("Insufficient credits"), model=""),
                         "OpenRouter says that this account has not enough credit. Add credit there, or choose another model.")
        self.assertEqual([path for _, path in self.server.asked], ["/key", "/chat/completions"])


class TestWhatSetupAsks(unittest.TestCase):
    def test_openrouter_is_asked_about_the_key_alone_until_the_page_shows_a_model(self):
        for shown, model in (({}, ""), ({"OPENROUTER_MODEL": [""]}, config.OPENROUTER_FALLBACK_MODEL), ({"OPENROUTER_MODEL": ["acme/one"]}, "acme/one")):
            page = Mock()
            with self.subTest(shown=shown), patch.object(setup_web, "read_env_raw", return_value={"OPENROUTER_MODEL": "acme/saved"}), \
                    patch("refiner.test_provider", return_value="ok") as asked:
                setup_web._Handler._handle_test(page, {"LLM_PROVIDER": ["openrouter"], "OPENROUTER_API_KEY": ["sk-or-x"], **shown})
                self.assertEqual(asked.call_args.args[:3], ("openrouter", "sk-or-x", model))


if __name__ == "__main__":
    unittest.main()
