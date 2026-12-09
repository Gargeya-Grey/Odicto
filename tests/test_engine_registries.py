"""The dynamic requirement: a new model, model family and cloud engine fit the whole pipeline unchanged.

A fake family and a fake cloud engine are registered only inside each test (``tests/speech_fakes.py``).
Nothing in production code names them, yet each flows through the inventory, the engine states, the worker
and the status payload that the Setup page draws from.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
import soundfile

import file_transcription as ft
import local_models
import speech_engines
import transcription_jobs as tj
from tests import speech_fakes as fakes


def _wav(folder: str, seconds: float) -> str:
    path = os.path.join(folder, "clip.wav")
    t = np.arange(int(seconds * 16000)) / 16000
    soundfile.write(path, (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), 16000, subtype="PCM_16")
    return path


class TestNewFamilyAndEngineNeedNoOtherCode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.wav = _wav(self.tmp.name, 25)

    def test_a_model_of_a_new_family_is_in_the_inventory_with_its_own_text(self):
        with fakes.registered() as family:
            family.complete.add("fake-1")
            family.on_disk["fake-1"] = 777
            states = {s.model.id: s for s in local_models.inventory({"WHISPER_MODEL_SIZE": "fake-1"})}
        one = states["fake-1"]
        self.assertEqual((one.family_label, one.downloaded, one.bytes_on_disk), ("Fakeware", True, 777))
        self.assertTrue(one.used_by_dictation)
        self.assertEqual(one.delete_warning, "Dictation uses this fake model.")
        self.assertEqual(one.memory_note, "The fake model uses no memory.")
        self.assertEqual(states["fake-2"].languages, ("en", "hi"))
        self.assertIn("tiny", states, "the real rows are still there")

    def test_the_engine_states_list_the_new_model_and_the_new_cloud_engine(self):
        with fakes.registered():
            without_key = {s["id"]: s for s in speech_engines.engine_states(speech_engines.merge_env({}))}
            with_key = {s["id"]: s for s in speech_engines.engine_states(fakes.env_with_key())}
        self.assertIn("fake-1", [m["id"] for m in with_key["local"]["models"]])
        self.assertEqual([m["family"] for m in with_key["local"]["models"] if m["id"] == "fake-1"], ["Fakeware"])
        self.assertFalse(without_key["fakecloud"]["ready"])
        self.assertEqual(without_key["fakecloud"]["reason"], "No key saved.")
        cloud = with_key["fakecloud"]
        self.assertTrue(cloud["ready"])
        self.assertEqual((cloud["label"], cloud["model"], cloud["part_minutes"]), ("Fake Cloud", "fake-asr-1", 0))
        self.assertIn("Fakeco", cloud["privacy"])
        self.assertNotIn(fakes.FAKE_KEY, json.dumps(list(with_key.values())))
        self.assertNotIn("fakecloud", {s["id"] for s in speech_engines.engine_states(fakes.env_with_key())},
                         "gone again outside the test")

    def test_the_worker_runs_a_model_of_the_new_family(self):
        events = []
        with fakes.registered() as family:
            done = ft.run_job({"input": self.wav, "engine": "local", "model": "fake-1", "language": "hi"},
                              events.append, env={})
        self.assertEqual(family.transcribed[0][:2], ("fake-1", "hi"))
        self.assertEqual((done["engine"], done["model"], done["timing"], done["parts"]), ("local", "fake-1", "word", 1))
        self.assertEqual(done["cues"], [{"start_ms": 200, "end_ms": 1400, "text": "fake words"}])
        self.assertEqual([e["stage"] for e in events if e["event"] == "stage"][:3],
                         ["decoding", "loading", "transcribing"])

    def test_the_new_family_decides_which_languages_its_model_takes(self):
        with fakes.registered():
            with self.assertRaises(ft.EngineError) as caught:
                ft.run_job({"input": self.wav, "engine": "local", "model": "fake-2", "language": "fr"},
                           lambda e: None, env={})
            ok = ft.run_job({"input": self.wav, "engine": "local", "model": "fake-2", "language": "hi"},
                            lambda e: None, env={})
        self.assertEqual(caught.exception.code, "bad_option")
        self.assertEqual(ok["model"], "fake-2")

    def test_the_worker_runs_the_new_cloud_engine_in_parts_with_no_other_change(self):
        events = []
        with fakes.registered():
            done = ft.run_job({"input": self.wav, "engine": "fakecloud", "model": "ignored", "language": "auto"},
                              events.append, env=fakes.env_with_key())
        self.assertEqual((done["engine"], done["model"], done["parts"], done["timing"]),
                         ("fakecloud", "fake-asr-1", 3, "word"))
        self.assertEqual(len(done["cues"]), 3, "one cue per 10 s part, shifted to where each part starts")
        self.assertEqual([c["start_ms"] for c in done["cues"]][0], 200)
        parts = [e["part"] for e in events if e["event"] == "stage" and e.get("parts")]
        self.assertEqual((parts[0], parts[-1]), (1, 3))

    def test_the_new_cloud_engine_without_a_key_stops_with_a_clear_code(self):
        with fakes.registered():
            with self.assertRaises(ft.EngineError) as caught:
                ft.run_job({"input": self.wav, "engine": "fakecloud", "model": "", "language": "auto"},
                           lambda e: None, env=speech_engines.merge_env({}))
        self.assertEqual(caught.exception.code, "key_missing")

    def test_the_status_payload_carries_the_new_engine_and_model_through_a_real_worker_process(self):
        events = []
        with fakes.registered():
            ft.run_job({"input": self.wav, "engine": "fakecloud", "model": "", "language": "auto"},
                       events.append, env=fakes.env_with_key())
        code = "import sys\nsys.stdout.write(%r)\nsys.stdout.flush()\n" % "".join(json.dumps(e) + "\n" for e in events)

        def launch(path, engine, model, language, destination=""):
            return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        jobs = tj.TranscriptionJobs(Path(self.tmp.name) / "spool", launcher=launch)
        self.addCleanup(jobs.shutdown)
        job = jobs.reserve("fakecloud", "", "auto")
        job.path.write_bytes(b"x")
        jobs.writer_done(job)
        jobs.start(job)
        deadline = time.monotonic() + 10
        while jobs.status(job.id)["state"] != "done" and time.monotonic() < deadline:
            time.sleep(0.02)
        status = jobs.status(job.id)
        self.assertEqual((status["state"], status["engine"], status["model"], status["parts"], status["timing"]),
                         ("done", "fakecloud", "fake-asr-1", 3, "word"))
        self.assertEqual(len(status["cues"]), 3)
        self.assertIn("fake words", status["files"]["txt"])


if __name__ == "__main__":
    unittest.main()
