"""The setup server's file transcription routes: upload, status and cancel, over real loopback HTTP."""

from __future__ import annotations

import errno
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import setup_web
import transcription_jobs as tj
import windows_admin

TOKEN = "test-token-transcribe"
DONE = {"event": "done", "language": "en", "duration": 1.0,
        "cues": [{"start_ms": 0, "end_ms": 900, "text": "Hi <there> & you"}]}


def _launcher(*events, sleep_s=0.0):
    lines = "".join(json.dumps(e) + "\n" for e in events)
    code = "import sys, time\nsys.stdout.write(%r)\nsys.stdout.flush()\ntime.sleep(%r)\n" % (lines, sleep_s)
    seen = []
    destinations = []

    def launch(path, engine, model, language, destination=""):
        seen.append((Path(path).read_bytes(), model, language, engine))
        destinations.append(destination)
        import subprocess
        return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    launch.seen = seen
    launch.destinations = destinations
    return launch


def _wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class SetupTranscribeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Windows CI runs as administrator; the dedicated elevation test overrides this to True.
        elev = mock.patch.object(windows_admin, "caller_is_elevated", return_value=False)
        elev.start()
        self.addCleanup(elev.stop)
        self.spool = Path(self.tmp.name) / "spool"
        self.use_launcher(_launcher(DONE))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), setup_web._Handler)
        self.server.odicto_token = TOKEN
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def use_launcher(self, launcher):
        self.launcher = launcher
        jobs = tj.TranscriptionJobs(self.spool, launcher=launcher)
        patcher = mock.patch.object(setup_web, "_TRANSCRIPTIONS", jobs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(jobs.shutdown)
        self.jobs = jobs

    def _conn(self):
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def upload(self, body=b"fake audio", query="engine=local&model=base&language=auto", headers=None, length=None):
        conn = self._conn()
        sent = {"X-Odicto-Token": TOKEN, "Content-Type": "application/octet-stream",
                "Content-Length": str(len(body) if length is None else length)}
        sent.update(headers or {})
        sent = {k: v for k, v in sent.items() if v is not None}
        conn.putrequest("POST", "/transcribe/upload?" + query, skip_accept_encoding=True)
        for name, value in sent.items():
            conn.putheader(name, value)
        conn.endheaders()
        conn.send(body)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(data)
        except ValueError:
            return resp.status, {}

    def form(self, path, fields, token=TOKEN):
        conn = self._conn()
        body = urlencode(fields)
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        if token:
            headers["X-Odicto-Token"] = token
        conn.request("POST", path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(data), resp.getheader("Cache-Control")
        except ValueError:
            return resp.status, {}, resp.getheader("Cache-Control")

    def status(self, job):
        return self.form("/transcribe/status", {"job": job})[1]

    def wait_state(self, job, state, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = self.status(job)
            if current.get("state") == state:
                return current
            time.sleep(0.05)
        self.fail("job never reached %s: %r" % (state, current))

    def spooled(self):
        return sorted(self.spool.glob("*/upload")) if self.spool.exists() else []

    def test_a_file_is_transcribed_and_its_subtitles_come_back(self):
        status, reply = self.upload(b"RIFF fake wav bytes", "engine=local&model=small&language=hi")
        self.assertEqual(status, 202)
        self.assertTrue(reply["ok"])
        done = self.wait_state(reply["job"], "done")
        self.assertEqual(done["cues"], DONE["cues"])
        self.assertIn("Hi &lt;there&gt; &amp; you", done["files"]["vtt"])
        self.assertEqual(self.launcher.seen, [(b"RIFF fake wav bytes", "small", "hi", "local")])
        deadline = time.monotonic() + 5
        while self.spooled() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.spooled(), [], "the upload is deleted after the worker ends")

    def test_status_answers_are_never_cached(self):
        _status, reply = self.upload()
        _code, _body, cache = self.form("/transcribe/status", {"job": reply["job"]})
        self.assertEqual(cache, "no-store")

    def test_an_upload_without_the_token_is_refused_before_it_is_stored(self):
        status, _ = self.upload(headers={"X-Odicto-Token": None})
        self.assertEqual(status, 403)
        self.assertEqual(self.spooled(), [])
        self.assertEqual(self.launcher.seen, [])

    def test_the_token_in_the_query_or_body_is_not_enough(self):
        status, _ = self.upload(body=b"_odicto_token=" + TOKEN.encode(), headers={"X-Odicto-Token": None},
                                query="engine=local&model=base&_odicto_token=" + TOKEN)
        self.assertEqual(status, 403)

    def test_an_upload_from_another_site_is_refused(self):
        status, _ = self.upload(headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.spooled(), [])

    def test_status_and_cancel_need_the_token(self):
        _status, reply = self.upload()
        for path in ("/transcribe/status", "/transcribe/cancel"):
            code, _body, _cache = self.form(path, {"job": reply["job"]}, token="")
            self.assertEqual(code, 403, path)

    def test_a_file_over_the_cap_is_refused_without_reading_it(self):
        with mock.patch.object(setup_web, "_MAX_UPLOAD_BYTES", 10):
            status, reply = self.upload(b"x" * 11)
        self.assertEqual((status, reply.get("error")), (413, "too_large"))
        self.assertEqual(self.spooled(), [])

    def test_every_other_route_keeps_the_one_mebibyte_cap(self):
        conn = self._conn()
        conn.putrequest("POST", "/transcribe/status")
        conn.putheader("X-Odicto-Token", TOKEN)
        conn.putheader("Content-Length", str(setup_web._MAX_BODY_BYTES + 1))
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 413)
        conn.close()

    def test_unknown_options_and_empty_files_are_refused(self):
        self.assertEqual(self.upload(query="engine=local&model=huge&language=auto")[1].get("error"), "bad_option")
        self.assertEqual(self.upload(query="engine=local&model=base&language=../x")[1].get("error"), "bad_option")
        self.assertEqual(self.upload(b"")[1].get("error"), "empty")
        self.assertEqual(self.spooled(), [])

    def test_an_encoded_body_is_refused(self):
        status, _ = self.upload(headers={"Content-Encoding": "gzip"})
        self.assertEqual(status, 400)

    def test_an_elevated_setup_refuses_to_transcribe(self):
        with mock.patch.object(windows_admin, "caller_is_elevated", return_value=True):
            status, reply = self.upload()
        self.assertEqual((status, reply.get("error")), (403, "elevated"))
        self.assertEqual(self.spooled(), [])

    def test_a_second_upload_waits_for_the_first(self):
        self.use_launcher(_launcher({"event": "stage", "stage": "transcribing", "progress": 0.2}, sleep_s=30))
        status, first = self.upload()
        self.assertEqual(status, 202)
        status, reply = self.upload()
        self.assertEqual((status, reply.get("error")), (409, "busy"))
        code, cancelled, _ = self.form("/transcribe/cancel", {"job": first["job"]})
        self.assertEqual((code, cancelled), (200, {"ok": True, "job": first["job"], "cleanup_pending": False}))
        self.assertEqual(self.status(first["job"])["state"], "cancelled")
        self.assertEqual(self.upload()[0], 202, "the slot is free again")

    def test_a_broken_upload_frees_the_slot_and_leaves_no_file(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
            raw.sendall((
                "POST /transcribe/upload?engine=local&model=base&language=auto HTTP/1.1\r\n"
                "Host: 127.0.0.1:%d\r\nX-Odicto-Token: %s\r\nContent-Length: 100000\r\n\r\npartial"
                % (self.port, TOKEN)).encode())
            deadline = time.monotonic() + 5
            while not self.spooled() and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(self.spooled()), 1, "the server is mid-upload")
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status, _reply = self.upload(b"complete file")
            if status == 202:
                break
            self.assertEqual(status, 409)
            time.sleep(0.05)
        else:
            self.fail("the slot stayed taken after the client went away")
        self.assertEqual([seen[0] for seen in self.launcher.seen], [b"complete file"])

    def test_a_full_disk_while_writing_frees_the_slot_and_leaves_no_file(self):
        real_fdopen = os.fdopen

        def failing_fdopen(fd, *args, **kwargs):
            handle = real_fdopen(fd, *args, **kwargs)
            handle.write = mock.Mock(side_effect=OSError(errno.ENOSPC, "No space left on device"))
            return handle

        with mock.patch.object(setup_web.os, "fdopen", failing_fdopen):
            status, reply = self.upload(b"x" * 5000)
        self.assertEqual((status, reply.get("error")), (507, "disk_full"))
        self.assertEqual(self.spooled(), [])
        self.assertEqual(self.upload()[0], 202, "the slot was freed")

    def test_a_full_disk_when_closing_frees_the_slot_too(self):
        real_fdopen = os.fdopen

        class _Closing:
            def __init__(self, handle):
                self._handle = handle

            def write(self, data):
                return self._handle.write(data)

            def close(self):
                self._handle.close()
                raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(setup_web.os, "fdopen", lambda fd, *a, **k: _Closing(real_fdopen(fd, *a, **k))):
            status, reply = self.upload(b"x" * 5000)
        self.assertEqual((status, reply.get("error")), (507, "disk_full"))
        self.assertEqual(self.spooled(), [])
        self.assertEqual(self.upload()[0], 202)

    def test_a_trickling_upload_stops_at_the_deadline(self):
        with mock.patch.object(setup_web, "_UPLOAD_DEADLINE_S", 0.6):
            raw = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            self.addCleanup(raw.close)
            raw.sendall((
                "POST /transcribe/upload?engine=local&model=base&language=auto HTTP/1.1\r\n"
                "Host: 127.0.0.1:%d\r\nX-Odicto-Token: %s\r\nContent-Length: 1000\r\n\r\n"
                % (self.port, TOKEN)).encode())
            started = time.monotonic()
            freed = False
            while time.monotonic() - started < 4:
                try:
                    raw.sendall(b"x")
                except OSError:
                    pass
                time.sleep(0.15)
                if self.jobs._slot is not None and self.jobs._slot.state == "error":
                    freed = True
                    break
        self.assertTrue(freed, "the slot stayed taken by a client that never finishes")
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.spooled(), [])

    def test_cancel_by_upload_id_reaches_a_job_whose_id_the_page_never_got(self):
        self.use_launcher(_launcher({"event": "stage", "stage": "transcribing", "progress": 0.1}, sleep_s=30))
        upload_id = "0123456789abcdef0123456789abcdef"
        status, reply = self.upload(query="engine=local&model=base&language=auto&upload=" + upload_id)
        self.assertEqual(status, 202)
        code, cancelled, _ = self.form("/transcribe/cancel", {"job": "", "upload": upload_id})
        self.assertEqual(cancelled, {"ok": True, "job": reply["job"], "cleanup_pending": False})
        self.assertEqual(self.status(reply["job"])["state"], "cancelled")

    def test_an_accepted_job_nobody_heard_about_is_cancelled(self):
        self.use_launcher(_launcher({"event": "stage", "stage": "transcribing", "progress": 0.1}, sleep_s=30))
        real = setup_web._Handler._send_json_status

        def lose_202(handler, code, payload):
            return False if code == 202 else real(handler, code, payload)

        with mock.patch.object(setup_web._Handler, "_send_json_status", lose_202):
            conn = self._conn()
            conn.request("POST", "/transcribe/upload?engine=local&model=base&language=auto", body=b"abc",
                         headers={"X-Odicto-Token": TOKEN})
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not (self.jobs._slot and self.jobs._slot.state == "cancelled"):
                time.sleep(0.05)
            conn.close()
        self.assertEqual(self.jobs._slot.state, "cancelled")
        self.assertIsNotNone(self.jobs._slot.child.proc.poll(), "its worker was stopped")

    def test_a_cancel_that_arrives_before_the_upload_refuses_it(self):
        upload_id = "fedcba9876543210fedcba9876543210"
        self.assertEqual(self.form("/transcribe/cancel", {"upload": upload_id})[1].get("ok"), True)
        status, reply = self.upload(query="engine=local&model=base&language=auto&upload=" + upload_id)
        self.assertEqual((status, reply.get("error")), (409, "cancelled"))
        self.assertEqual(self.spooled(), [])
        self.assertEqual(self.launcher.seen, [])

    def test_an_upload_during_shutdown_is_refused(self):
        self.jobs.shutdown()
        status, reply = self.upload()
        self.assertEqual((status, reply.get("error")), (503, "closing"))
        self.assertEqual(self.spooled(), [])

    def test_a_start_that_fails_after_the_worker_exists_still_names_the_job(self):
        # Round 4, finding 1: the worker may still run, so the page must be able to follow and cancel the job.
        import subprocess

        procs = []

        def launch(path, engine, model, language, destination=""):
            proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE)
            procs.append(proc)
            raise tj.ChildStartError(proc)

        self.use_launcher(launch)
        self.addCleanup(lambda: [p.kill() for p in procs if p.poll() is None])
        status, reply = self.upload()
        self.assertEqual((status, reply.get("ok"), reply.get("error")), (400, False, "failed"))
        self.assertTrue(reply.get("job"), "the reply carries the job id: %r" % (reply,))
        known = self.status(reply["job"])
        self.assertTrue(known.get("ok"), "the server knows that job, so the page can poll and cancel it")
        code, cancelled, _ = self.form("/transcribe/cancel", {"job": reply["job"]})
        self.assertEqual((code, cancelled.get("ok")), (200, True))
        self.assertTrue(_wait_for(lambda: procs[0].poll() is not None), "its worker was ended")

    def test_a_refusal_before_any_worker_exists_names_no_job(self):
        status, reply = self.upload(query="engine=local&model=no-such-model&language=auto")
        self.assertEqual(status, 400)
        self.assertNotIn("job", reply)

    def test_the_page_acknowledges_a_result_it_has_shown(self):
        status, reply = self.upload()
        done = self.wait_state(reply["job"], "done")
        self.assertFalse(self.jobs._jobs[done["job"]].delivered, "reading is not enough")
        self.form("/transcribe/status", {"job": reply["job"], "ack": "1"})
        self.assertTrue(self.jobs._jobs[done["job"]].delivered)

    def test_a_page_that_lost_the_answer_to_its_upload_finds_the_job_by_the_upload_id(self):
        self.use_launcher(_launcher({"event": "stage", "stage": "transcribing", "progress": 0.1}, sleep_s=30))
        upload_id = "0123456789abcdef0123456789abcdef"
        _status, reply = self.upload(query="engine=local&model=base&language=auto&upload=" + upload_id)
        code, found, cache = self.form("/transcribe/status", {"upload": upload_id})
        self.assertEqual((code, found.get("ok"), found.get("job"), cache), (200, True, reply["job"], "no-store"))
        self.assertIn(found["state"], tj.ACTIVE)
        self.assertEqual(self.form("/transcribe/status", {"upload": "f" * 32})[1], {"ok": False, "state": "missing"})
        self.assertEqual(self.form("/transcribe/status", {"upload": "not an id"})[1], {"ok": False, "state": "missing"})
        self.assertEqual(self.form("/transcribe/status", {"upload": upload_id}, token="")[0], 403, "needs the token")

    def test_the_approved_origin_reaches_the_worker_and_a_host_alone_does_not_count(self):
        env = mock.patch.object(setup_web, "read_env_raw", return_value={"GROQ_API_KEY": "gsk-test"})
        env.start()
        self.addCleanup(env.stop)
        status, reply = self.upload(query="engine=groq&model=&language=auto&destination=api.groq.com")
        self.assertEqual((status, reply.get("error")), (409, "destination_changed"))
        status, reply = self.upload(query="engine=groq&model=&language=auto&destination=http%3A%2F%2Fapi.groq.com")
        self.assertEqual((status, reply.get("error")), (409, "destination_changed"))
        self.assertEqual(self.launcher.destinations, [])
        status, reply = self.upload(query="engine=groq&model=&language=auto&destination=https%3A%2F%2Fapi.groq.com")
        self.assertEqual(status, 202)
        self.wait_state(reply["job"], "done")
        self.assertEqual(self.launcher.destinations, ["https://api.groq.com"])

    def test_an_unencrypted_address_is_refused_before_a_job_exists(self):
        env = mock.patch.object(setup_web, "read_env_raw", return_value={
            "GROQ_API_KEY": "gsk-test", "GROQ_API_BASE": "http://proxy.example.com/v1"})
        env.start()
        self.addCleanup(env.stop)
        status, reply = self.upload(query="engine=groq&model=&language=auto&destination=http%3A%2F%2Fproxy.example.com")
        self.assertEqual((status, reply.get("error")), (400, "engine_unavailable"))
        self.assertEqual(self.launcher.destinations, [])
        self.assertEqual(self.spooled(), [])

    def test_an_unknown_job_is_missing(self):
        self.assertEqual(self.status("nope"), {"ok": False, "state": "missing"})


if __name__ == "__main__":
    unittest.main()
