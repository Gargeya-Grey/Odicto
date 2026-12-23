"""Text only in the languages a person speaks: Hindi never comes back in Urdu letters. No network."""
import io
import json
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import spoken_languages
import transcriber
from config import Config
from tests.speech_fakes import real_faster_whisper
from tests.voice_sounds import RATE, room, voice


def listed(value):
    return patch.object(Config, "GEMINI_TRANSCRIBE_LANGUAGE", value)


class TestTheList(unittest.TestCase):
    def test_a_name_a_code_or_a_locale_gives_whispers_code(self):
        for value, code in (("Hindi", "hi"), ("english", "en"), ("HI", "hi"), ("en-US", "en"), ("Haitian Creole", "ht"),
                            ("yue", "yue"), ("cmn-Hans-CN", "zh"), ("Filipino", "tl"), ("", ""), (None, ""), ("klingon", ""),
                            ("spa", ""), ("ky-KG", "")):
            with self.subTest(value):
                self.assertEqual(spoken_languages.code_of(value), code)

    def test_the_table_holds_every_whisper_language(self):
        with real_faster_whisper():
            from faster_whisper.tokenizer import _LANGUAGE_CODES

        self.assertEqual(set(spoken_languages.NAMES), set(_LANGUAGE_CODES))
        self.assertEqual(len(set(spoken_languages.NAMES.values())), len(_LANGUAGE_CODES))

    def test_the_setting_takes_names_codes_and_locales(self):
        cases = (("English, Hindi", ["en", "hi"], ["en-US", "hi-IN"]), ("en-GB; hi", ["en", "hi"], ["en-GB", "hi-IN"]),
                 (" hindi ", ["hi"], ["hi-IN"]), ("en, English", ["en"], ["en-US"]), ("", [], []),
                 ("English, Hindhi", ["en"], ["en-US"]),  # a typing mistake is no language
                 ("en, ky-KG", ["en", ""], ["en-US", "ky-KG"]),  # Gemini knows Kyrgyz, Whisper does not
                 ("English, Tamil", ["en", "ta"], []))  # Gemini lists no Tamil, so it must detect
        for raw, whisper, gemini in cases:
            with self.subTest(raw), listed(raw):
                self.assertEqual(Config.listed_languages(), whisper)
                self.assertEqual(Config.gemini_transcribe_language_codes(), gemini)

    def test_only_a_single_language_is_a_fixed_hint(self):
        # Two languages used to force the first one on every word.
        for raw, hint in (("Hindi", "hi"), ("en-US", "en"), ("English, Hindi", ""), ("ky-KG", ""), ("", "")):
            with self.subTest(raw), listed(raw):
                self.assertEqual(Config.stt_language_hint(), hint)


class TestAskAgain(unittest.TestCase):
    def test_which_language_to_ask_for(self):
        cases = ((("en", "hi"), "Hindi", ""), (("en", "hi"), "English", ""), (("en", "hi"), "Urdu", "hi"),
                 (("en", "ur"), "Hindi", "ur"), (("en", "ta", "hi"), "Urdu", "hi"), (("en", "hi"), "Indonesian", "hi"),
                 # Tamil or Hindi? Nobody knows, so a guess must not overwrite the answer.
                 (("en", "ta", "hi"), "Malayalam", ""), (("ta", "hi"), "Malayalam", ""),
                 (("en",), "Urdu", ""), ((), "Urdu", ""), (("en", "hi"), "", ""),
                 (("en", "hi"), "Klingon", "hi"), (("en", ""), "Urdu", ""))
        for spoken, heard, expected in cases:
            with self.subTest(spoken=spoken, heard=heard):
                self.assertEqual(spoken_languages.better_fit(heard, spoken), expected)

    def test_hindi_and_urdu_are_one_spoken_language(self):
        self.assertTrue(spoken_languages.same_speech("Hindi", "urdu"))
        self.assertTrue(spoken_languages.same_speech("en", "English"))
        self.assertFalse(spoken_languages.same_speech("Hindi", "English"))


def _refusal(status):
    """The error of a service that answers ``status``."""
    error = RuntimeError(f"HTTP {status}")
    error.status_code = status
    return error


URDU = {"text": "سب کچھ ٹھیک ہے", "language": "Urdu"}
HINDI = {"text": "सब कुछ ठीक है", "language": "Hindi"}


class _Cloud:
    """Answers with ``first``, or with ``second`` to a request that names a language."""

    def __init__(self, first, second=AssertionError("asked twice")):
        self.first, self.second, self.asked, self.lock = first, second, [], threading.Lock()

    @staticmethod
    def _language(body):
        if body.startswith(b"{"):
            return json.loads(body).get("language", "")
        return body.split(b'name="language"\r\n\r\n')[1].split(b"\r\n")[0].decode() if b'name="language"' in body else ""

    def post(self, _url, body, _headers, timeout=None):
        language = self._language(body)
        with self.lock:
            self.asked.append(language)
        reply = self.second if language else self.first
        if isinstance(reply, Exception):
            raise reply
        return reply


class TestCloudWritesOnlyListedLanguages(unittest.TestCase):
    def _run(self, cloud, languages, audio=None, kind="groq", model="whisper-large-v3-turbo"):
        transcriber._split_budget.reset()
        self.addCleanup(transcriber._split_budget.reset)
        backend = transcriber.CloudTranscriber(kind)
        backend._endpoint = lambda: ("https://example.invalid/transcribe", "synthetic-key", model)
        with patch.object(transcriber, "_post_bytes", side_effect=cloud.post), listed(languages), patch.object(
            Config, "GEMINI_TRANSCRIBE_VOCABULARY", ""
        ), redirect_stdout(io.StringIO()):
            return backend.transcribe(voice(3.0) if audio is None else audio, allow_local_fallback=False)

    def test_urdu_letters_are_asked_again_in_hindi(self):
        for kind, model in (("groq", "whisper-large-v3-turbo"), ("openrouter", "openai/whisper-large-v3")):
            with self.subTest(kind):
                cloud = _Cloud(URDU, HINDI)
                self.assertEqual(self._run(cloud, "English, Hindi", kind=kind, model=model), HINDI["text"])
                self.assertEqual(cloud.asked, ["", "hi"])

    def test_a_listed_language_is_asked_once(self):
        cloud = _Cloud(HINDI)
        self.assertEqual(self._run(cloud, "English, Hindi"), HINDI["text"])
        self.assertEqual(cloud.asked, [""])

    def test_with_no_list_the_answer_is_used_as_it_is(self):
        self.assertEqual(self._run(_Cloud(URDU), ""), URDU["text"])

    def test_a_failed_refused_or_empty_second_answer_keeps_the_first(self):
        for second in (RuntimeError("HTTP 500"), _refusal(400), {"text": " ", "language": "Hindi"}):
            with self.subTest(second):
                cloud = _Cloud(URDU, second)
                self.assertEqual(self._run(cloud, "English, Hindi"), URDU["text"])
                self.assertEqual(cloud.asked, ["", "hi"])

    def test_a_service_gets_the_official_code_of_javanese(self):
        # Whisper calls it "jw". Groq's list has "jv".
        cloud = _Cloud(AssertionError("asked without a language"), {"text": "sugeng enjing"})
        self.assertEqual(self._run(cloud, "Javanese"), "sugeng enjing")
        self.assertEqual(cloud.asked, ["jv"])

    def test_silence_is_asked_once(self):
        self.assertEqual(self._run(_Cloud({"text": "", "language": "Japanese"}), "English, Hindi"), "")

    def test_a_model_that_is_not_whisper_gets_the_plain_request(self):
        # It may refuse the longer answer format, and it names no language.
        bodies = []

        def post(_url, body, _headers, timeout=None):
            bodies.append(json.loads(body))
            return {"text": "ok"}

        self.assertEqual(self._run(SimpleNamespace(post=post), "English, Hindi", kind="openrouter", model="x-ai/grok-stt-1.0"), "ok")
        self.assertNotIn("response_format", bodies[0])

    def _split(self, whole, piece, languages):
        """One pause: the whole clip is the larger upload, both pieces get ``piece``."""
        audio = np.concatenate([voice(3.0), room(1.0), voice(4.0)])
        sizes = [len(transcriber.encode_upload_audio(audio[: int(part * audio.size)], RATE, prefer_flac=True)[0]) for part in (1.0, 0.65)]
        asked = []

        def post(_url, body, _headers, timeout=None):
            language, is_whole = _Cloud._language(body), len(body) > sum(sizes) / 2
            asked.append((is_whole, language))
            return HINDI if language == "hi" else whole if is_whole else piece

        return self._run(SimpleNamespace(post=post), languages, audio), asked

    def test_urdu_and_hindi_are_no_language_switch(self):
        # The pieces won, and half of the text came back in other letters.
        whole = {"text": "पूरा वाक्य", "language": "Hindi"}
        text, asked = self._split(whole, URDU, "")
        self.assertEqual((text, len(asked)), (whole["text"], 3))

    def test_a_real_switch_keeps_both_languages_in_their_own_letters(self):
        text, asked = self._split({"text": "All of it, translated.", "language": "English"}, URDU, "English, Hindi")
        self.assertEqual(text, HINDI["text"] + " " + HINDI["text"])
        self.assertEqual(sorted(asked), [(False, ""), (False, ""), (False, "hi"), (False, "hi"), (True, "")])


class TestAnExtraNeverCostsTheText(unittest.TestCase):
    """A language, vocabulary or a longer answer helps. A service that refuses one is asked for the plain text."""

    SERVICES = {"groq": "whisper-large-v3-turbo", "openrouter": "openai/whisper-large-v3", "gemini": ""}
    # What the user sets, and what the request then carries. Every service writes these words in its body.
    EXTRAS = (("Hindi", "", b'"language"'), ("English, Hindi", "", b"verbose_json"), ("", "Odicto", b'"prompt"'))
    GEMINI_EXTRAS = (("Hindi", "", b"hi-IN"), ("English, Hindi", "", b"hi-IN"), ("", "Odicto", b"custom_vocabulary"))

    def _run(self, service, languages, vocabulary, refuses, error):
        """``service`` raises ``error`` for each request that holds ``refuses``. Returns the text and the requests."""
        sent = []

        def answer(body):
            sent.append(body)
            if refuses in body:
                raise error
            return "the words"

        if service == "gemini":
            backend = transcriber.GeminiTranscriber.__new__(transcriber.GeminiTranscriber)
            backend._client = SimpleNamespace(interactions=SimpleNamespace(create=lambda **request: SimpleNamespace(
                output_text=answer(json.dumps(request["generation_config"]).encode()))))
        else:
            transcriber._split_budget.reset()
            self.addCleanup(transcriber._split_budget.reset)
            backend = transcriber.CloudTranscriber(service)
            backend._endpoint = lambda: ("https://example.invalid/transcribe", "synthetic-key", self.SERVICES[service])
        with patch.object(transcriber, "_post_bytes", lambda _url, body, _headers, timeout=None: {"text": answer(body)}), listed(
                languages), patch.object(Config, "GEMINI_TRANSCRIBE_VOCABULARY", vocabulary), redirect_stdout(io.StringIO()):
            try:
                return backend.transcribe(voice(2.0), allow_local_fallback=False), sent
            except transcriber.LocalFallbackDisabled:
                return None, sent

    def _each(self):
        for service in self.SERVICES:
            for languages, vocabulary, mark in self.GEMINI_EXTRAS if service == "gemini" else self.EXTRAS:
                yield service, languages, vocabulary, mark

    def test_a_refused_extra_is_left_out(self):
        for service, languages, vocabulary, mark in self._each():
            for status in (400, 404, 422):
                with self.subTest(service, mark=mark, status=status):
                    text, sent = self._run(service, languages, vocabulary, mark, _refusal(status))
                    self.assertEqual((text, len(sent)), ("the words", 2))
                    self.assertIn(mark, sent[0])
                    for _languages, _vocabulary, extra in self.EXTRAS + self.GEMINI_EXTRAS:
                        self.assertNotIn(extra, sent[1])

    def test_a_service_that_refuses_the_plain_request_too_is_asked_twice_at_most(self):
        for service in self.SERVICES:
            for languages, requests in (("Hindi", 2), ("", 1)):
                with self.subTest(service, languages=languages):
                    text, sent = self._run(service, languages, "", b"", _refusal(400))
                    self.assertEqual((text, len(sent)), (None, requests))

    def test_a_failure_that_is_no_refusal_is_asked_once(self):
        for service in self.SERVICES:
            for status in (401, 402, 429, 500, 503):
                with self.subTest(service, status=status):
                    text, sent = self._run(service, "Hindi", "Odicto", b"", _refusal(status))
                    self.assertEqual((text, len(sent)), (None, 1))


class TestTheSecondQuestionHasATotalLimit(unittest.TestCase):
    """An HTTP timeout limits each step. A slow line took minutes, and the first answer was lost with the stage."""

    def setUp(self):
        self.requests, self.stop, self.slow = [], threading.Event(), True
        test = self

        class _Service(BaseHTTPRequestHandler):
            """Answers the first request at once, and the second one letter by letter when ``slow`` is set."""

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                test.requests.append(time.monotonic())
                first = len(test.requests) == 1
                body = json.dumps(URDU if first else HINDI).encode()
                step = 1 if test.slow and not first else len(body)
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    for at in range(0, len(body), step):
                        self.wfile.write(body[at:at + step])
                        self.wfile.flush()
                        if step == 1 and test.stop.wait(0.1):
                            return
                except OSError:
                    pass  # the caller hung up

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Service)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.stop.set)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def _transcribe(self, seconds_left, first_takes=0.0):
        backend = transcriber.CloudTranscriber("openrouter")
        backend._endpoint = lambda: (self.url, "synthetic-key", "openai/whisper-large-v3")
        request, started = backend._request, time.monotonic()

        def slowly(*args, **kwargs):
            answer = request(*args, **kwargs)
            if len(self.requests) == 1:
                time.sleep(first_takes)
            return answer

        backend._request = slowly
        with listed("English, Hindi"), patch.object(transcriber, "ASK_AGAIN_SECONDS", 0.6), redirect_stdout(io.StringIO()):
            text = backend.transcribe(voice(2.0), allow_local_fallback=False, ends_at=started + seconds_left)
        return text, time.monotonic() - started

    def test_a_dripping_answer_ends_on_time(self):
        for seconds_left, at_most in ((30.0, 1.5), (0.9, 0.9)):  # its own limit, and the end of the stage
            with self.subTest(seconds_left=seconds_left):
                self.requests.clear()
                text, took = self._transcribe(seconds_left)
                self.assertEqual((text, len(self.requests)), (URDU["text"], 2))
                self.assertLess(took, at_most)

    def test_after_a_slow_first_answer_it_is_asked_only_when_the_time_is_there(self):
        self.slow = False
        for seconds_left, expected in ((30.0, (HINDI["text"], 2)), (1.8, (URDU["text"], 1))):
            with self.subTest(seconds_left=seconds_left):
                self.requests.clear()
                text, _took = self._transcribe(seconds_left, first_takes=0.8)
                self.assertEqual((text, len(self.requests)), expected)


class TestLocalWhisperWritesOnlyListedLanguages(unittest.TestCase):
    def _run(self, chances, languages, size="small", lacks=""):
        """Local Whisper that names the likeliest of ``chances``. Returns the languages it was asked for."""
        whisper = transcriber.WhisperTranscriber.__new__(transcriber.WhisperTranscriber)
        whisper._idle_release, whisper.model = False, MagicMock()
        whisper.model.hf_tokenizer.token_to_id = lambda token: None if token == f"<|{lacks}|>" else 50000
        info = SimpleNamespace(language=max(chances, key=chances.get), all_language_probs=list(chances.items()))
        whisper.model.transcribe.side_effect = lambda audio, **kwargs: (iter([SimpleNamespace(text=" ok")]), info)
        with listed(languages), patch.object(Config, "WHISPER_MODEL_SIZE", size), patch.object(
            Config, "WHISPER_VAD", False
        ), patch.object(Config, "GEMINI_TRANSCRIBE_VOCABULARY", ""):
            self.assertEqual(whisper.transcribe(np.ones(RATE, dtype=np.float32)), "ok")
        return [call.kwargs["language"] for call in whisper.model.transcribe.call_args_list]

    def test_the_most_likely_listed_language_is_used(self):
        self.assertEqual(self._run({"ur": 0.6, "hi": 0.3, "en": 0.01}, "English, Hindi"), [None, "hi"])
        self.assertEqual(self._run({"cy": 0.5, "en": 0.4, "hi": 0.01}, "English, Hindi"), [None, "en"])

    def test_a_listed_answer_or_no_list_is_decoded_once(self):
        self.assertEqual(self._run({"hi": 0.6, "ur": 0.3}, "English, Hindi"), [None])
        self.assertEqual(self._run({"ur": 0.6, "hi": 0.3}, ""), [None])
        self.assertEqual(self._run({"ur": 0.6, "hi": 0.3}, "Hindi"), ["hi"])
        self.assertEqual(self._run({"en": 1.0}, "English, Hindi", size="tiny.en"), ["en"])

    def test_a_model_that_has_no_cantonese_is_told_chinese(self):
        """Only the large-v3 models have it. Another one wrote "Hello Hello Hello" for every sentence."""
        self.assertEqual(self._run({"zh": 0.9}, "Cantonese", lacks="yue"), ["zh"])
        self.assertEqual(self._run({"zh": 0.9, "en": 0.05}, "English, Cantonese", lacks="yue"), [None])
        self.assertEqual(self._run({"ja": 0.6, "zh": 0.3, "en": 0.1}, "English, Cantonese", lacks="yue"), [None, "zh"])
        self.assertEqual(self._run({"yue": 0.9}, "Cantonese", size="large-v3"), ["yue"])


if __name__ == "__main__":
    unittest.main()
