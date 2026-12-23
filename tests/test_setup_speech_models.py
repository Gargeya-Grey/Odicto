"""The setup server's engine and local-model routes, over real loopback HTTP, on a fake family and engine."""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import local_models
import model_jobs as mj
import setup_web
import supervised_child as sc
import transcription_jobs as tj
import windows_admin
from tests import speech_fakes as fakes

TOKEN = "test-token-speech-models"
ROUTES = ("/subtitles/engines", "/local-models", "/local-models/download", "/local-models/cancel",
          "/local-models/delete")


def _download_launcher(code="import time; time.sleep(60)"):
    started = []

    def launch(model_id):
        proc = subprocess.Popen([sys.executable, "-c", code, model_id], stdin=subprocess.PIPE)
        started.append((model_id, proc))
        return proc

    launch.started = started
    return launch


class SpeechModelRouteTests(unittest.TestCase):
    saved_env = {"WHISPER_MODEL_SIZE": "tiny.en"}

    def setUp(self):
        registry = fakes.registered()
        self.family = registry.__enter__()
        self.addCleanup(registry.__exit__, None, None, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.object(setup_web, "read_env_raw", side_effect=lambda: dict(self.saved_env))
        env.start()
        self.addCleanup(env.stop)
        # Windows CI runs as administrator; individual elevation tests override this to True.
        elev = mock.patch.object(windows_admin, "caller_is_elevated", return_value=False)
        elev.start()
        self.addCleanup(elev.stop)
        self.leases = local_models.ModelLeases()
        self.downloads = _download_launcher()
        self.model_jobs = mj.ModelJobs(self.downloads, leases=self.leases)
        self.addCleanup(self.model_jobs.shutdown)
        self.workers = []
        self.transcriptions = tj.TranscriptionJobs(Path(self.tmp.name) / "spool", launcher=self._worker,
                                                   leases=self.leases)
        self.addCleanup(self.transcriptions.shutdown)
        for name, value in (("_MODEL_JOBS", self.model_jobs), ("_TRANSCRIPTIONS", self.transcriptions)):
            patcher = mock.patch.object(setup_web, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _worker(self, path, engine, model, language, destination=""):
        self.workers.append((Path(path).read_bytes(), engine, model, language, destination))
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE)

    def post(self, path, fields=None, token=TOKEN, raw=False):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["X-Odicto-Token"] = token
        conn.request("POST", path, body=urlencode(fields or {}), headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        if raw:
            return resp.status, data, resp.getheader("Cache-Control")
        try:
            return resp.status, json.loads(data)
        except ValueError:
            return resp.status, {}

    def upload(self, query, body=b"audio"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/transcribe/upload?" + query, skip_accept_encoding=True)
        conn.putheader("X-Odicto-Token", TOKEN)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        conn.send(body)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, json.loads(data)


class TestEnginesRoute(SpeechModelRouteTests):
    def test_the_engines_come_from_the_registry_with_the_dictation_default(self):
        self.saved_env = {"STT_PROVIDER": "fakecloud", "FAKECLOUD_API_KEY": fakes.FAKE_KEY}
        status, reply = self.post("/subtitles/engines")
        self.assertEqual(status, 200)
        by_id = {e["id"]: e for e in reply["engines"]}
        self.assertEqual(list(by_id), ["local", "groq", "gemini", "openrouter", "fakecloud"])
        self.assertTrue(by_id["fakecloud"]["ready"])
        self.assertFalse(by_id["groq"]["ready"])
        self.assertIn("fake-1", [m["id"] for m in by_id["local"]["models"]])
        self.assertEqual(reply["default"], "local", "dictation uses the registered dictation names only")
        self.assertEqual(reply["vocabulary_count"], 0)

    def test_engines_route_reports_vocabulary_count_without_exposing_terms(self):
        self.saved_env = {"GEMINI_TRANSCRIBE_VOCABULARY": "SecretBrandOne, SecretBrandTwo, secretbrandone"}
        status, body, _cache = self.post("/subtitles/engines", raw=True)
        self.assertEqual(status, 200)
        text = body.decode()
        self.assertNotIn("SecretBrandOne", text)
        self.assertNotIn("SecretBrandTwo", text)
        self.assertEqual(json.loads(text)["vocabulary_count"], 2)

    def test_no_route_ever_returns_a_key(self):
        self.saved_env = {"FAKECLOUD_API_KEY": fakes.FAKE_KEY, "GROQ_API_KEY": "gsk-secret-1",
                          "GEMINI_API_KEY": "gem-secret-2", "OPENROUTER_API_KEY": "or-secret-3"}
        for path, fields in (("/subtitles/engines", {}), ("/local-models", {}), ("/local-models/cancel", {}),
                             ("/local-models/download", {"model": "fake-1"}),
                             ("/local-models/delete", {"model": "fake-1"})):
            _status, body, _cache = self.post(path, fields, raw=True)
            text = body.decode()
            for secret in (fakes.FAKE_KEY, "gsk-secret-1", "gem-secret-2", "or-secret-3"):
                self.assertNotIn(secret, text, path)

    def test_every_route_needs_the_token_and_is_never_cached(self):
        for path in ROUTES:
            self.assertEqual(self.post(path, {"model": "fake-1"}, token="")[0], 403, path)
            self.assertEqual(self.post(path, {"model": "fake-1"}, token="wrong")[0], 403, path)
        for path in ("/subtitles/engines", "/local-models", "/local-models/cancel"):
            self.assertEqual(self.post(path, raw=True)[2], "no-store", path)

    def test_a_page_on_another_site_is_refused(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/local-models", body="", headers={
            "X-Odicto-Token": TOKEN, "Origin": "https://evil.example",
            "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()


class TestStatusRoute(SpeechModelRouteTests):
    def test_the_status_names_the_saved_speech_engine(self):
        # The tray writes it while Setup is open.
        for saved, name in (({}, "whisper"), ({"STT_PROVIDER": "Groq"}, "groq"), ({"STT_PROVIDER": "cohere"}, "cohere")):
            self.saved_env = saved
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("GET", "/status")
            self.assertEqual(json.loads(conn.getresponse().read())["speech_engine"], name)
            conn.close()


class TestLocalModelsRoute(SpeechModelRouteTests):
    def test_the_list_has_every_model_with_its_text_and_totals(self):
        self.family.complete.add("fake-1")
        self.family.on_disk["fake-1"] = 5_000_000
        self.saved_env = {"WHISPER_MODEL_SIZE": "fake-1"}
        status, reply = self.post("/local-models")
        self.assertEqual(status, 200)
        rows = {m["id"]: m for m in reply["models"]}
        one = rows["fake-1"]
        self.assertEqual((one["family"], one["downloaded"], one["bytes_on_disk"], one["used_by_dictation"]),
                         ("Fakeware", True, 5_000_000, True))
        self.assertEqual((one["memory_note"], one["delete_warning"]),
                         ("The fake model uses no memory.", "Dictation uses this fake model."))
        self.assertFalse(rows["fake-2"]["downloaded"])
        self.assertIn("tiny", rows)
        self.assertEqual(reply["job"]["state"], "idle")
        self.assertGreaterEqual(reply["bytes_on_disk"], 5_000_000)
        self.assertGreaterEqual(reply["downloaded"], 1)

    def test_each_model_says_which_languages_it_knows(self):
        """The first minute asks for the languages and then says where Odicto listens best. ``null`` is any language."""
        with fakes.real_faster_whisper():
            rows = {row["id"]: row["languages"] for row in self.post("/local-models")[1]["models"]}
        self.assertIn("hi", rows["tiny"])
        self.assertEqual(rows["tiny.en"], ["en"])
        self.assertIsNone(rows["fake-1"])
        self.assertIn("de", rows["cohere-nano"])
        self.assertNotIn("hi", rows["cohere-nano"])

    def test_the_list_names_the_engine_that_waits_for_a_model(self):
        _, reply = self.post("/local-models")
        self.assertEqual({m["id"] for m in reply["models"] if m["engine"]}, {"cohere-nano"})

    def test_a_download_starts_one_child_and_a_second_waits(self):
        status, reply = self.post("/local-models/download", {"model": "fake-1"})
        self.assertEqual((status, reply["ok"], reply["started"], reply["job"]["state"], reply["job"]["model"]),
                         (200, True, True, "downloading", "fake-1"))
        self.assertEqual([m for m, _ in self.downloads.started], ["fake-1"])
        _s, again = self.post("/local-models/download", {"model": "fake-1"})
        self.assertEqual((again["ok"], again["started"], again["job"]["model"]), (True, False, "fake-1"), "it runs already")
        _s, busy = self.post("/local-models/download", {"model": "fake-2"})
        self.assertEqual((busy["ok"], busy["error"]), (False, "busy"))
        self.assertEqual(len(self.downloads.started), 1)

    def test_cancel_stops_the_download(self):
        self.post("/local-models/download", {"model": "fake-1"})
        proc = self.downloads.started[0][1]
        _s, reply = self.post("/local-models/cancel")
        self.assertTrue(reply["ok"])
        self.assertIsNotNone(proc.poll())
        self.assertEqual(self.post("/local-models")[1]["job"]["state"], "idle")

    def test_a_page_that_leaves_its_own_download_does_not_stop_another_one(self):
        self.post("/local-models/download", {"model": "fake-1"})
        reply = self.post("/local-models/cancel", {"model": "fake-2"})[1]
        self.assertEqual((reply["ok"], reply["job"]["model"]), (False, "fake-1"))
        self.assertIsNone(self.downloads.started[0][1].poll())

    def test_a_download_that_still_ends_is_told_so(self):
        with mock.patch.object(self.model_jobs, "start", return_value="stopping"):
            reply = self.post("/local-models/download", {"model": "fake-1"})[1]
        self.assertEqual((reply["ok"], reply["error"], reply["message"]),
                         (False, "stopping", "The last download is still ending. Try again in a moment."))

    def test_downloading_a_model_that_is_already_there_starts_nothing(self):
        self.family.complete.add("fake-1")
        _s, reply = self.post("/local-models/download", {"model": "fake-1"})
        self.assertEqual((reply["ok"], reply["started"]), (True, False))
        self.assertEqual(self.downloads.started, [])

    def test_unknown_and_unavailable_models_are_refused(self):
        self.assertEqual(self.post("/local-models/download", {"model": "nope"})[1]["error"], "unknown")
        self.assertEqual(self.post("/local-models/download", {})[1]["error"], "unknown")
        self.family.available_answer = (False, "Not on this computer.")
        reply = self.post("/local-models/download", {"model": "fake-1"})[1]
        self.assertEqual((reply["error"], reply["message"]), ("unavailable", "Not on this computer."))
        self.assertEqual(self.downloads.started, [])

    def test_an_elevated_setup_refuses_to_download_or_delete(self):
        self.family.complete.add("fake-1")
        with mock.patch.object(windows_admin, "caller_is_elevated", return_value=True):
            for path in ("/local-models/download", "/local-models/delete"):
                reply = self.post(path, {"model": "fake-1", "confirm": "1"})[1]
                self.assertEqual((reply["ok"], reply["error"]), (False, "elevated"), path)
        self.assertEqual((self.downloads.started, self.family.deleted), ([], []))

    def test_delete_removes_a_downloaded_model(self):
        self.family.complete.add("fake-2")
        reply = self.post("/local-models/delete", {"model": "fake-2"})[1]
        self.assertTrue(reply["ok"])
        self.assertEqual(self.family.deleted, ["fake-2"])

    def test_delete_of_a_model_that_is_not_downloaded_is_refused(self):
        reply = self.post("/local-models/delete", {"model": "fake-2"})[1]
        self.assertEqual(reply["error"], "not_downloaded")
        self.assertEqual(self.family.deleted, [])

    def test_what_an_unfinished_download_left_goes_without_a_question(self):
        self.saved_env = {"WHISPER_MODEL_SIZE": "fake-1"}   # nobody loses a model here, not even the one of dictation
        self.family.on_disk["fake-1"] = 152_000_000
        with mock.patch.object(self.family, "delete_unfinished") as gone:
            self.assertTrue(self.post("/local-models/delete", {"model": "fake-1"})[1]["ok"])
        gone.assert_called_once()
        self.assertEqual(self.family.deleted, [])

    def test_deleting_the_dictation_model_needs_a_confirmation_that_shows_the_warning(self):
        self.family.complete.add("fake-1")
        self.saved_env = {"WHISPER_MODEL_SIZE": "fake-1"}
        reply = self.post("/local-models/delete", {"model": "fake-1"})[1]
        self.assertEqual((reply["ok"], reply["error"], reply["message"]),
                         (False, "confirm", "Dictation uses this fake model."))
        self.assertEqual(self.family.deleted, [])
        self.assertTrue(self.post("/local-models/delete", {"model": "fake-1", "confirm": "1"})[1]["ok"])
        self.assertEqual(self.family.deleted, ["fake-1"])

    def test_a_model_the_system_will_not_release_says_so_in_plain_words(self):
        self.family.complete.add("fake-2")
        self.family.delete_busy = True
        reply = self.post("/local-models/delete", {"model": "fake-2"})[1]
        self.assertEqual(reply["error"], "busy")
        self.assertIn("Quit Odicto", reply["message"])
        self.assertNotIn("locked", reply["message"])

    def test_a_model_a_subtitles_job_is_using_cannot_be_deleted_until_it_ends(self):
        self.family.complete.add("fake-1")
        status, reply = self.upload("engine=local&model=fake-1&language=auto")
        self.assertEqual(status, 202)
        deadline = time.monotonic() + 5
        while self.transcriptions.active_target() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        refused = self.post("/local-models/delete", {"model": "fake-1", "confirm": "1"})[1]
        self.assertEqual(refused["error"], "in_use")
        self.assertEqual(self.family.deleted, [])
        self.family.complete.add("fake-2")
        self.assertTrue(self.post("/local-models/delete", {"model": "fake-2"})[1]["ok"], "other models are free")
        self.post("/transcribe/cancel", {"job": reply["job"]})
        self.assertTrue(self.post("/local-models/delete", {"model": "fake-1", "confirm": "1"})[1]["ok"])

    def test_a_model_that_is_downloading_cannot_be_deleted(self):
        self.family.complete.add("fake-1")  # a part-way fake: complete files, download still running
        self.post("/local-models/download", {"model": "fake-2"})
        self.family.complete.add("fake-2")
        refused = self.post("/local-models/delete", {"model": "fake-2"})[1]
        self.assertEqual(refused["error"], "in_use")


class TestModelLease(SpeechModelRouteTests):
    """One shared answer to "is anything using this model": jobs, downloads and deletes all ask the same lease."""

    def test_a_download_is_refused_while_a_subtitles_job_uses_the_model(self):
        status, reply = self.upload("engine=local&model=fake-2&language=auto")
        self.assertEqual(status, 202)
        refused = self.post("/local-models/download", {"model": "fake-2"})[1]
        self.assertEqual((refused["ok"], refused["error"]), (False, "in_use"))
        self.assertEqual(self.downloads.started, [])
        self.assertEqual(self.post("/local-models/download", {"model": "fake-1"})[1]["ok"], True, "other models are free")
        self.post("/transcribe/cancel", {"job": reply["job"]})

    def test_an_upload_is_refused_while_the_model_is_downloading(self):
        self.post("/local-models/download", {"model": "fake-2"})
        status, reply = self.upload("engine=local&model=fake-2&language=auto")
        self.assertEqual((status, reply["error"]), (409, "model_in_use"))
        self.assertEqual(self.workers, [])
        self.assertEqual(self.upload("engine=local&model=fake-1&language=auto")[0], 202, "another model is free")

    def test_a_cancelled_download_holds_its_model_until_the_process_has_exited(self):
        self.model_jobs.shutdown()  # the fixture's own cleanup also runs; a second shutdown is harmless
        self.model_jobs = mj.ModelJobs(self.downloads, leases=self.leases)
        patcher = mock.patch.object(setup_web, "_MODEL_JOBS", self.model_jobs)
        patcher.start()
        self.addCleanup(patcher.stop)
        release = threading.Event()
        real_stop = sc.stop_process

        def slow_stop(proc):
            release.wait(5)
            return real_stop(proc)

        self.post("/local-models/download", {"model": "fake-2"})
        self.family.complete.add("fake-2")  # files are there, the download process is still running
        with mock.patch.object(sc, "stop_process", slow_stop):
            canceller = threading.Thread(target=lambda: self.post("/local-models/cancel"), daemon=True)
            canceller.start()
            time.sleep(0.3)
            refused = self.post("/local-models/delete", {"model": "fake-2"})[1]
            self.assertEqual(refused["error"], "in_use", "the process is still alive")
            release.set()
            canceller.join(10)
        deadline = time.monotonic() + 5
        while self.leases.holder(("local", "fake-2")) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.post("/local-models/delete", {"model": "fake-2"})[1]["ok"], True)

    def test_a_delete_in_progress_keeps_new_work_off_the_model(self):
        self.family.complete.add("fake-2")
        seen = {}
        real_delete = self.family.delete

        def delete_while_asked(model):
            seen["upload"] = self.upload("engine=local&model=fake-2&language=auto")
            seen["download"] = self.model_jobs.start(local_models.get_model("fake-2"))
            real_delete(model)

        self.family.delete = delete_while_asked
        self.assertTrue(self.post("/local-models/delete", {"model": "fake-2"})[1]["ok"])
        self.assertEqual(seen["upload"][1]["error"], "model_in_use")
        self.assertEqual(seen["download"], "in_use")
        self.assertEqual(self.workers, [])

    def test_a_second_delete_of_a_model_another_delete_holds_is_refused(self):
        self.family.complete.add("fake-2")
        inside, release = threading.Event(), threading.Event()
        real_delete = self.family.delete
        entered = []

        def slow_delete(model):
            entered.append(model.id)
            inside.set()
            release.wait(10)
            real_delete(model)

        self.family.delete = slow_delete
        first = []
        deleter = threading.Thread(target=lambda: first.append(self.post("/local-models/delete", {"model": "fake-2"})),
                                   daemon=True)
        deleter.start()
        self.assertTrue(inside.wait(10), "the first delete is running")
        second = self.post("/local-models/delete", {"model": "fake-2"})[1]
        release.set()
        deleter.join(10)
        self.assertEqual((second["ok"], second["error"]), (False, "in_use"))
        self.assertEqual(entered, ["fake-2"], "the family was asked to delete once")
        self.assertTrue(first[0][1]["ok"])


class TestUploadChoosesAnEngine(SpeechModelRouteTests):
    def test_a_local_upload_names_the_registered_model(self):
        status, reply = self.upload("engine=local&model=fake-1&language=auto")
        self.assertEqual(status, 202)
        self.assertEqual([w[1:4] for w in self.workers], [("local", "fake-1", "auto")])

    def test_a_cloud_upload_needs_a_saved_key_and_uses_the_saved_model(self):
        status, reply = self.upload("engine=fakecloud&model=whatever&language=auto")
        self.assertEqual((status, reply["error"]), (400, "key_missing"))
        self.assertEqual(self.workers, [])
        self.saved_env = {"FAKECLOUD_API_KEY": fakes.FAKE_KEY}
        status, reply = self.upload("engine=fakecloud&model=whatever&language=auto")
        self.assertEqual(status, 202)
        self.assertEqual([w[1:4] for w in self.workers], [("fakecloud", "", "auto")], "the page's model is ignored")

    def test_unknown_choices_are_refused_before_anything_is_stored(self):
        for query in ("engine=nope&model=base&language=auto", "model=base&language=auto",
                      "engine=local&model=nope&language=auto", "engine=local&model=&language=auto",
                      "engine=local&model=fake-2&language=fr", "engine=local&model=base.en&language=hi",
                      "engine=groq&model=&language=haw", "engine=groq&model=&language=../x"):
            self.assertEqual(self.upload(query)[1].get("error"), "bad_option", query)
        self.assertEqual(self.workers, [])
        self.assertEqual(list((Path(self.tmp.name) / "spool").glob("*/upload")) if (Path(self.tmp.name) / "spool").exists() else [], [])

    def test_a_model_this_computer_cannot_run_is_refused_before_anything_is_stored(self):
        self.family.available_answer = (False, "Not on this computer.")
        status, reply = self.upload("engine=local&model=fake-1&language=auto")
        self.assertEqual((status, reply["error"]), (400, "engine_unavailable"))
        self.assertEqual(self.workers, [])
        self.assertEqual(self.leases.holder(("local", "fake-1")), "", "no lease was taken")
        self.assertEqual(self.upload("engine=local&model=base&language=auto")[0], 202, "an available model is fine")

    def test_a_language_the_model_accepts_goes_through(self):
        self.assertEqual(self.upload("engine=local&model=fake-2&language=hi")[0], 202)

    def test_the_upload_must_carry_the_origin_the_page_asked_the_user_about(self):
        self.saved_env = {"GROQ_API_KEY": "gsk-secret-1", "GROQ_API_BASE": "https://proxy.example.com/openai/v1"}
        for query in ("engine=groq&model=&language=auto", "engine=groq&model=&language=auto&destination=api.groq.com",
                      "engine=groq&model=&language=auto&destination=https%3A%2F%2Fapi.groq.com",
                      "engine=groq&model=&language=auto&destination=proxy.example.com",
                      "engine=groq&model=&language=auto&destination=http%3A%2F%2Fproxy.example.com"):
            status, reply = self.upload(query)
            self.assertEqual((status, reply["error"]), (409, "destination_changed"), query)
        self.assertEqual(self.workers, [])
        status, _reply = self.upload("engine=groq&model=&language=auto&destination=https%3A%2F%2Fproxy.example.com")
        self.assertEqual(status, 202)
        self.assertEqual([(w[1], w[4]) for w in self.workers], [("groq", "https://proxy.example.com")])

    def test_the_engine_list_names_the_origin_without_the_key_or_the_path(self):
        self.saved_env = {"GROQ_API_KEY": "gsk-secret-1", "GROQ_API_BASE": "https://u:pw@proxy.example.com/secret/v1"}
        _status, body, _cache = self.post("/subtitles/engines", raw=True)
        text = body.decode()
        groq = {e["id"]: e for e in json.loads(text)["engines"]}["groq"]
        self.assertEqual((groq["destination"], groq["destination_custom"]), ("https://proxy.example.com", True))
        for leak in ("gsk-secret-1", "pw@", "/secret/v1"):
            self.assertNotIn(leak, text)

    def test_the_job_line_carries_no_key(self):
        self.saved_env = {"FAKECLOUD_API_KEY": fakes.FAKE_KEY}
        self.upload("engine=fakecloud&model=&language=auto")
        self.assertNotIn(fakes.FAKE_KEY, json.dumps(self.workers, default=str))


if __name__ == "__main__":
    unittest.main()
