"""The local model registry and the faster-whisper family: rows, disk state, delete, memory text."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from huggingface_hub import constants

import local_models as lm
from subtitles import EngineError
from tests import speech_fakes as fakes

FW = lm.FAMILIES["faster-whisper"]
# The hub cache links snapshot files to blobs; making a link needs a privilege on Windows.
needs_symlinks = unittest.skipIf(sys.platform == "win32", "needs symbolic links")


def _link_to_folder(folder: Path, link: Path) -> None:
    """A link that a person can make: a junction on Windows, which needs no privilege."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(folder), str(link))
    else:
        os.symlink(folder, link)


def _cache_repo(cache: str, repo: str, files=None, commit="abc123", linked=True) -> Path:
    """A real Hugging Face cache layout (blobs, snapshot symlinks, refs) for one model repository. Without ``linked`` the
    snapshot holds the files themselves, as the hub makes it on Windows without the privilege for links."""
    folder = Path(cache) / ("models--" + repo.replace("/", "--"))
    (folder / "blobs").mkdir(parents=True)
    (folder / "snapshots" / commit).mkdir(parents=True)
    (folder / "refs").mkdir()
    (folder / "refs" / "main").write_text(commit)
    for name, data in (files or {"model.bin": b"x" * 1000, "config.json": b"{}", "tokenizer.json": b"{}",
                                 "vocabulary.txt": b"a"}).items():
        if linked:
            (folder / "blobs" / (name + "-blob")).write_bytes(data)
            os.symlink("../../blobs/" + name + "-blob", folder / "snapshots" / commit / name)
        else:
            (folder / "snapshots" / commit / name).write_bytes(data)
    return folder


class TestRegistryRows(unittest.TestCase):
    def test_every_registered_spec_is_known_to_the_installed_library(self):
        import json
        import subprocess
        import sys

        specs = [m.spec for m in lm.LOCAL_MODELS if m.family == "faster-whisper"]
        code = ("import json, sys\nfrom faster_whisper import utils\nfrom faster_whisper.tokenizer import _LANGUAGE_CODES\n"
                "specs = json.loads(sys.argv[1])\n"
                "print(json.dumps({'unknown': [s for s in specs if s not in utils._MODELS], 'hi': 'hi' in _LANGUAGE_CODES}))")
        out = subprocess.run([sys.executable, "-c", code, json.dumps(specs)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {"unknown": [], "hi": True})

    def test_every_row_is_complete_and_ids_are_unique(self):
        ids = [m.id for m in lm.LOCAL_MODELS]
        self.assertEqual(len(ids), len(set(ids)))
        for model in lm.LOCAL_MODELS:
            self.assertTrue(model.id and model.label and model.spec, model)
            self.assertGreater(model.approx_bytes, 0, model)
            self.assertIn(model.family, lm.FAMILIES, "a row names a family that exists")

    def test_the_dictation_default_and_the_subtitles_default_are_both_listed(self):
        from config import ENV_DEFAULTS

        self.assertIsNotNone(lm.get_model(lm.DEFAULT_MODEL_ID))
        self.assertIn(ENV_DEFAULTS["WHISPER_MODEL_SIZE"], [m.spec for m in lm.LOCAL_MODELS],
                      "the model dictation loads by default can be managed here")

    def test_every_family_has_the_methods_the_pipeline_calls(self):
        for family in lm.FAMILIES.values():
            for name in ("available", "inspect", "download", "delete_parts", "delete_unfinished", "delete", "used_by_dictation", "delete_warning",
                         "memory_note", "languages", "transcribe"):
                self.assertTrue(callable(getattr(family, name, None)), (family, name))
            self.assertTrue(getattr(family, "label", ""))

    def test_a_model_of_an_unknown_family_is_listed_but_unavailable(self):
        row = lm.LocalModel("odd", "no-such-family", "Odd", "odd", 1000)
        with mock.patch.object(lm, "LOCAL_MODELS", (row,)):
            state = lm.inventory({})[0]
        self.assertFalse(state.family_available)
        self.assertFalse(state.downloaded)


class TestFasterWhisperFamily(unittest.TestCase):
    def setUp(self):
        fakes.use_real_faster_whisper(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = os.path.join(self.tmp.name, "hub")
        os.makedirs(self.cache)
        patcher = mock.patch.object(constants, "HF_HUB_CACHE", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tiny = lm.get_model("tiny")

    def test_a_model_that_is_not_in_the_cache_is_not_downloaded(self):
        self.assertEqual(FW.inspect(self.tiny), lm.DiskState(False, 0))

    @needs_symlinks
    def test_a_complete_model_is_downloaded_and_its_size_counts_each_blob_once(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        state = FW.inspect(self.tiny)
        self.assertTrue(state.downloaded)
        self.assertEqual(state.bytes_on_disk, 1000 + 2 + 2 + 1, "snapshot links are not counted twice")

    @needs_symlinks
    def test_a_file_the_hub_keeps_in_its_shared_store_counts_for_the_model_that_links_to_it(self):
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        shared = Path(self.cache) / "blobs" / "95"
        shared.mkdir(parents=True)
        (shared / "big").write_bytes(b"y" * 5000)
        link = folder / "blobs" / "model.bin-blob"
        link.unlink()
        os.symlink("../../blobs/95/big", link)
        self.assertEqual(FW.inspect(self.tiny).bytes_on_disk, 5000 + 2 + 2 + 1)

    @needs_symlinks
    def test_a_model_missing_a_required_file_is_not_downloaded_but_its_bytes_show(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny", {"model.bin": b"x" * 500})
        state = FW.inspect(self.tiny)
        self.assertFalse(state.downloaded)
        self.assertEqual(state.bytes_on_disk, 500, "a part-way download shows its progress")

    def _part(self) -> Path:
        blobs = Path(self.cache) / "models--Systran--faster-whisper-tiny" / "blobs"
        blobs.mkdir(parents=True)
        (blobs / "complete").write_bytes(b"y" * 20)
        part = blobs / "aaa.1234abcd.incomplete"
        part.write_bytes(b"x" * 500)
        return part

    def test_the_part_of_a_stopped_download_goes_and_a_complete_file_stays(self):
        part = self._part()
        FW.delete_parts(self.tiny)
        self.assertEqual([file.name for file in part.parent.iterdir()], ["complete"])

    def test_the_part_of_a_download_that_still_runs_stays(self):
        """Dictation may load the same model at this moment. The hub library holds one lock per file while it loads."""
        part = self._part()
        lock = Path(self.cache) / ".locks" / part.parent.parent.name / "aaa.lock"
        lock.parent.mkdir(parents=True)
        other = subprocess.Popen(
            [sys.executable, "-c", "import sys; from filelock import FileLock; lock = FileLock(sys.argv[1]); "
                                   "lock.acquire(); print('held', flush=True); sys.stdin.read()", str(lock)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        with other:
            self.assertEqual(other.stdout.readline().strip(), b"held")
            FW.delete_parts(self.tiny)
            with self.assertRaises(lm.ModelBusy):
                FW.delete_unfinished(self.tiny)
            self.assertTrue(part.exists() and (part.parent / "complete").exists())
            part.rename(part.with_name("aaa"))   # one file is in its place, and the next has not begun
            with self.assertRaises(lm.ModelBusy):
                FW.delete_unfinished(self.tiny)
            self.assertTrue((part.parent / "aaa").exists())
            part.with_name("aaa").rename(part)
            other.stdin.close()
        FW.delete_parts(self.tiny)
        self.assertFalse(part.exists())

    def test_nothing_stays_of_a_model_whose_download_did_not_finish(self):
        """Cohere's files come side by side: one can be complete, with 152 MB, when a person stops the download."""
        folder = self._part().parent.parent   # no revision yet, so the hub does not list it
        beside = folder.with_name("models--Systran--faster-whisper-base")
        beside.mkdir()
        FW.delete_unfinished(self.tiny)
        self.assertEqual((folder.exists(), beside.exists()), (False, True))

    def test_nor_of_a_model_with_some_files_of_a_revision(self):
        for linked in (False,) if sys.platform == "win32" else (False, True):
            with self.subTest(linked=linked):
                folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny", {"config.json": b"{}"}, linked=linked)
                (folder / "blobs" / "aaa.1234abcd.incomplete").write_bytes(b"x" * 500)
                FW.delete_unfinished(self.tiny)
                self.assertFalse(folder.exists())

    def test_nor_is_a_model_deleted_that_another_process_has_just_finished(self):
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny", linked=False)
        self.assertTrue(FW.inspect(self.tiny).downloaded)
        with self.assertRaises(lm.ModelBusy):
            FW.delete_unfinished(self.tiny)
        self.assertTrue(folder.exists())

    def test_a_folder_of_the_person_behind_a_link_is_not_emptied(self):
        own = Path(self.tmp.name) / "own"
        own.mkdir()
        (own / "keep.txt").write_text("keep")
        _link_to_folder(own, Path(self.cache) / "models--Systran--faster-whisper-tiny")
        with self.assertRaises(lm.ModelBusy):
            FW.delete_unfinished(self.tiny)
        self.assertTrue((own / "keep.txt").exists())

    def test_a_model_that_was_never_loaded_has_no_parts(self):
        FW.delete_parts(self.tiny)
        FW.delete_unfinished(self.tiny)
        lm.FAMILIES["cohere-onnx"].delete_parts(lm.get_model("cohere-nano"))

    @needs_symlinks
    def test_a_spec_that_is_a_repository_id_is_found_where_its_repository_lives(self):
        _cache_repo(self.cache, "someone/custom-ct2")
        row = lm.LocalModel("custom", "faster-whisper", "Custom", "someone/custom-ct2", 10)
        self.assertGreater(FW.inspect(row).bytes_on_disk, 0)

    @needs_symlinks
    def test_delete_removes_the_files_through_the_hub_and_leaves_other_models(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        other = _cache_repo(self.cache, "Systran/faster-whisper-base", commit="def456")
        FW.delete(self.tiny)
        self.assertFalse(FW.inspect(self.tiny).downloaded)
        self.assertEqual(FW.inspect(self.tiny).bytes_on_disk, 0)
        self.assertTrue(other.exists(), "another model is untouched")
        self.assertTrue(FW.inspect(lm.get_model("base")).downloaded)

    @needs_symlinks
    def test_delete_keeps_a_repository_that_shares_the_commit_hash_even_when_it_is_scanned_first(self):
        # Forks share a commit hash. A cache-wide "delete this revision" plan takes the first repository that
        # holds the hash, which here is the other one.
        _cache_repo(self.cache, "Systran/faster-whisper-tiny", commit="same123")
        other = _cache_repo(self.cache, "someone/fork-of-tiny", commit="same123")
        from huggingface_hub import scan_cache_dir as real_scan

        def other_first(*args, **kwargs):
            info = real_scan(*args, **kwargs)
            ordered = sorted(info.repos, key=lambda r: r.repo_id != "someone/fork-of-tiny")
            return dataclasses.replace(info, repos=tuple(ordered))

        with mock.patch("huggingface_hub.scan_cache_dir", side_effect=other_first):
            FW.delete(self.tiny)
        self.assertTrue((other / "snapshots" / "same123" / "model.bin").is_symlink(), "the other repository stays")
        self.assertFalse(FW.inspect(self.tiny).downloaded)
        self.assertEqual(FW.inspect(self.tiny).bytes_on_disk, 0)

    @needs_symlinks
    def test_a_plan_that_reaches_outside_the_selected_repository_deletes_nothing(self):
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        outside = Path(self.cache) / "models--other--repo"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep")
        from huggingface_hub.utils import DeleteCacheStrategy

        bad = DeleteCacheStrategy(expected_freed_size=0, blobs=frozenset(), refs=frozenset(),
                                  repos=frozenset({outside}), snapshots=frozenset())
        with mock.patch("huggingface_hub.utils._cache_manager.HFCacheInfo.delete_revisions", return_value=bad):
            with self.assertRaises(lm.ModelDeleteRefused):
                FW.delete(self.tiny)
        self.assertTrue((outside / "keep.txt").exists())
        self.assertTrue(FW.inspect(self.tiny).downloaded, "the model itself was not touched either")
        self.assertTrue(folder.exists())

    @needs_symlinks
    def test_a_file_the_hub_skips_without_raising_is_reported_as_busy_not_deleted(self):
        # The hub's own executor catches PermissionError, logs it and goes on.
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        with mock.patch("huggingface_hub.utils._cache_manager.shutil.rmtree", side_effect=PermissionError("locked")):
            with self.assertRaises(lm.ModelBusy):
                FW.delete(self.tiny)
        self.assertTrue(folder.exists())
        self.assertTrue(FW.inspect(self.tiny).downloaded)

    @needs_symlinks
    def test_a_delete_that_removes_only_some_files_is_reported_as_busy(self):
        folder = _cache_repo(self.cache, "Systran/faster-whisper-tiny")

        def partly(path, *args, **kwargs):
            (Path(path) / "blobs" / "model.bin-blob").unlink()  # one file went, then the next was locked
            raise PermissionError("locked")

        with mock.patch("huggingface_hub.utils._cache_manager.shutil.rmtree", side_effect=partly):
            with self.assertRaises(lm.ModelBusy):
                FW.delete(self.tiny)
        self.assertTrue(folder.exists())

    def test_deleting_a_model_that_is_not_there_is_quiet(self):
        FW.delete(self.tiny)

    @needs_symlinks
    def test_a_file_the_operating_system_will_not_release_is_a_busy_model(self):
        _cache_repo(self.cache, "Systran/faster-whisper-tiny")
        with mock.patch("huggingface_hub.scan_cache_dir", side_effect=PermissionError("in use")):
            with self.assertRaises(lm.ModelBusy):
                FW.delete(self.tiny)

    def test_download_asks_the_speech_library_for_the_registered_spec(self):
        with mock.patch("faster_whisper.utils.download_model") as fetch:
            import threading

            seen = []
            FW.download(lm.get_model("large-v3-turbo"), seen.append, threading.Event())
        self.assertEqual(fetch.call_args_list[0], mock.call("large-v3-turbo"))
        self.assertEqual(len(seen), 1)

    def test_a_download_cancelled_before_it_starts_fetches_nothing(self):
        import threading

        cancel = threading.Event()
        cancel.set()
        with mock.patch("faster_whisper.utils.download_model") as fetch:
            FW.download(self.tiny, lambda _b: None, cancel)
        fetch.assert_not_called()


class TestDictationAndMemoryText(unittest.TestCase):
    def test_the_model_dictation_loads_is_marked_and_others_are_not(self):
        env = {"WHISPER_MODEL_SIZE": "base"}
        self.assertTrue(FW.used_by_dictation(lm.get_model("base"), env))
        self.assertFalse(FW.used_by_dictation(lm.get_model("small"), env))

    def test_deleting_an_unused_model_needs_no_warning(self):
        self.assertEqual(FW.delete_warning(lm.get_model("small"), {"WHISPER_MODEL_SIZE": "base"}), "")

    def test_the_warning_is_stronger_when_dictation_itself_is_local(self):
        local = FW.delete_warning(lm.get_model("base"), {"WHISPER_MODEL_SIZE": "base", "STT_PROVIDER": "whisper"})
        cloud = FW.delete_warning(lm.get_model("base"), {"WHISPER_MODEL_SIZE": "base", "STT_PROVIDER": "groq",
                                                         "GROQ_API_KEY": "k"})
        self.assertIn("offline", local)
        self.assertIn("when your speech service on the internet does not answer", cloud)
        self.assertNotIn("offline", cloud)

    def test_a_cloud_choice_without_a_key_is_local_dictation_in_fact(self):
        warning = FW.delete_warning(lm.get_model("base"), {"WHISPER_MODEL_SIZE": "base", "STT_PROVIDER": "groq"})
        self.assertIn("offline", warning)

    def test_only_small_models_on_the_processor_are_freed_when_idle(self):
        small = FW.memory_note(lm.get_model("base"), {"WHISPER_MODEL_SIZE": "base", "WHISPER_DEVICE": "auto"})
        big = FW.memory_note(lm.get_model("small"), {"WHISPER_MODEL_SIZE": "small", "WHISPER_DEVICE": "auto"})
        gpu = FW.memory_note(lm.get_model("base"), {"WHISPER_MODEL_SIZE": "base", "WHISPER_DEVICE": "cuda"})
        self.assertIn("10 idle minutes", small)
        self.assertNotIn("idle", big)
        self.assertNotIn("idle", gpu)
        self.assertIn("while Odicto runs", big)

    def test_an_unused_model_adds_no_memory_note_and_the_list_says_the_subtitles_rule_once(self):
        note = FW.memory_note(lm.get_model("small"), {"WHISPER_MODEL_SIZE": "base"})
        self.assertEqual(note, "")
        page = (Path(__file__).resolve().parent.parent / "assets" / "setup_template.html").read_text(encoding="utf-8")
        self.assertEqual(page.count("keeps it in memory only while a file is transcribing"), 1)

    def test_english_only_models_take_only_english(self):
        fakes.use_real_faster_whisper(self)
        self.assertTrue(lm.supports_language(lm.get_model("base.en"), "en"))
        self.assertFalse(lm.supports_language(lm.get_model("base.en"), "hi"))
        self.assertTrue(lm.supports_language(lm.get_model("base"), "hi"))
        self.assertFalse(lm.supports_language(lm.get_model("base"), "zz"))


class TestInventory(unittest.TestCase):
    def test_every_row_is_reported_with_its_disk_state_and_text(self):
        with mock.patch.object(FW, "inspect", return_value=lm.DiskState(True, 5)), \
                mock.patch.object(lm.CohereOnnxFamily, "inspect", return_value=lm.DiskState(True, 5)):
            states = lm.inventory({"WHISPER_MODEL_SIZE": "tiny.en"})
        self.assertEqual([s.model.id for s in states], [m.id for m in lm.LOCAL_MODELS])
        self.assertTrue(all(s.downloaded and s.bytes_on_disk == 5 for s in states))
        used = [s.model.id for s in states if s.used_by_dictation]
        self.assertEqual(used, ["tiny.en"])
        self.assertEqual(states[1].languages, ("en",))

    def test_a_family_that_is_not_available_shows_its_reason_and_reads_no_disk(self):
        with mock.patch.object(FW, "available", return_value=(False, "Not installed.")), \
                mock.patch.object(FW, "inspect") as inspect:
            state = lm.inventory({})[0]
        self.assertEqual((state.family_available, state.family_reason), (False, "Not installed."))
        inspect.assert_not_called()


class TestTranscribeSeam(unittest.TestCase):
    def test_a_failed_load_says_download_or_load_by_whether_the_weights_were_there(self):
        factory = mock.Mock(side_effect=OSError("x"))
        with mock.patch.object(FW, "model_factory", factory):
            for cached, code in ((True, "model_load"), (False, "model_download")):
                with mock.patch("transcriber.whisper_weights_cached", return_value=cached):
                    with self.assertRaises(EngineError) as caught:
                        FW.transcribe(lm.get_model("base"), np.zeros(16000, dtype=np.float32), "", lambda *a: None)
                self.assertEqual(caught.exception.code, code)

    def test_progress_and_a_word_timed_result(self):
        words = [SimpleNamespace(start=0.1, end=0.4, word=" Hi")]
        seg = SimpleNamespace(start=0.1, end=0.4, text=" Hi", words=words, no_speech_prob=0.0, avg_logprob=-0.1)
        model = SimpleNamespace(transcribe=lambda *a, **k: (iter([seg]), SimpleNamespace(language="en")))
        events = []
        with mock.patch.object(FW, "model_factory", mock.Mock(return_value=model)), \
                mock.patch("transcriber.whisper_weights_cached", return_value=True):
            result = FW.transcribe(lm.get_model("base"), np.zeros(32000, dtype=np.float32), "",
                                   lambda *a: events.append(a))
        self.assertEqual((result.timing, result.language, result.plain_text), ("word", "en", "Hi"))
        self.assertEqual(result.segments[0].words[0].text, " Hi")
        self.assertEqual([e[0] for e in events][:2], ["loading", "transcribing"])


if __name__ == "__main__":
    unittest.main()
