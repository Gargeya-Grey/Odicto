"""A fake local model family and a fake cloud engine, registered only inside a test.

The owner's requirement is that a new model family, a new model and a new cloud engine each fit the whole
pipeline (inventory, engine states, the worker, the status payload, the Setup routes) by adding a registry
row or one class. Tests that use this module add nothing to production code: if one of them passes, the
requirement holds for that path.
"""

from __future__ import annotations

import contextlib
from unittest import mock

import local_models
import speech_engines
from subtitles import EngineError, Segment, TranscribeResult, Word

FAKE_KEY = "fakecloud-key-must-never-leave"
FAKE_WORDS = TranscribeResult(
    [Segment(0.2, 1.4, " fake words", (Word(0.2, 0.7, " fake"), Word(0.8, 1.4, " words")))], "fake words", "word", "en")


class FakeFamily:
    """A model family that is not faster-whisper: nothing here touches the Hugging Face cache."""

    id = "fake-family"
    label = "Fakeware"

    def __init__(self):
        self.on_disk = {}  # model id -> bytes
        self.complete = set()
        self.available_answer = (True, "")
        self.delete_busy = False
        self.deleted, self.parts_deleted, self.fetched, self.transcribed = [], [], [], []

    def available(self):
        return self.available_answer

    def inspect(self, model):
        return local_models.DiskState(model.id in self.complete, self.on_disk.get(model.id, 0))

    def download(self, model, on_progress, cancel):
        self.fetched.append(model.id)
        self.complete.add(model.id)
        self.on_disk[model.id] = model.approx_bytes
        on_progress(model.approx_bytes)

    def delete_parts(self, model):
        self.parts_deleted.append(model.id)

    def delete_unfinished(self, model):
        self.delete(model)

    def delete(self, model):
        if self.delete_busy:
            raise local_models.ModelBusy("locked")
        self.deleted.append(model.id)
        self.complete.discard(model.id)
        self.on_disk.pop(model.id, None)

    def used_by_dictation(self, model, env):
        return env.get("WHISPER_MODEL_SIZE") == model.spec

    def delete_warning(self, model, env):
        return "Dictation uses this fake model." if self.used_by_dictation(model, env) else ""

    def memory_note(self, model, env):
        return "The fake model uses no memory."

    def languages(self, model):
        return frozenset({"en", "hi"}) if model.spec == "two-languages" else None

    def transcribe(self, model, samples, language, on_progress):
        self.transcribed.append((model.id, language, len(samples)))
        on_progress("loading", 0.0)
        on_progress("transcribing", 0.5, "en")
        return FAKE_WORDS


FAKE_MODELS = (
    local_models.LocalModel("fake-1", "fake-family", "Fake one", "fake-1", 123_000_000, "A fake model."),
    local_models.LocalModel("fake-2", "fake-family", "Fake two", "two-languages", 45_000_000, "Two languages."),
)


def _fake_adapter(call):
    if call.key != FAKE_KEY:
        raise EngineError("key_rejected")
    return FAKE_WORDS


FAKE_CLOUD = speech_engines.Engine(
    id="fakecloud", label="Fake Cloud", kind="cloud", dictation_provider="fakecloud", provider="Fakeco",
    bills="Billed by your Fakeco account.", pricing_url="https://fakeco.test/pricing",
    key_setting="FAKECLOUD_API_KEY", model_setting="", default_model="fake-asr-1", timing="word",
    max_payload_bytes=10 ** 9, part_seconds=10, upload_format="wav", adapter=_fake_adapter)


@contextlib.contextmanager
def registered():
    """Add the fake family, its two models and the fake cloud engine to the registries for one test."""
    family = FakeFamily()
    with mock.patch.object(local_models, "LOCAL_MODELS", local_models.LOCAL_MODELS + FAKE_MODELS), \
            mock.patch.object(local_models, "FAMILIES", dict(local_models.FAMILIES, **{family.id: family})), \
            mock.patch.object(speech_engines, "ENGINES", speech_engines.ENGINES + (FAKE_CLOUD,)):
        yield family


@contextlib.contextmanager
def real_faster_whisper():
    """The installed faster-whisper, even when another test module has put a stand-in in ``sys.modules``
    (``tests/test_units.py`` does for the whole run). Restores whatever was there."""
    import sys

    def ours(name):
        return name == "faster_whisper" or name.startswith("faster_whisper.")

    saved = {name: module for name, module in sys.modules.items() if ours(name)}
    for name in saved:
        del sys.modules[name]
    try:
        import faster_whisper  # noqa: F401

        yield
    finally:
        for name in [n for n in sys.modules if ours(n)]:
            del sys.modules[name]
        sys.modules.update(saved)


def use_real_faster_whisper(testcase):
    manager = real_faster_whisper()
    manager.__enter__()
    testcase.addCleanup(manager.__exit__, None, None, None)


def env_with_key(**extra):
    return speech_engines.merge_env(dict({"FAKECLOUD_API_KEY": FAKE_KEY}, **extra))


__all__ = ["FakeFamily", "FAKE_CLOUD", "FAKE_KEY", "FAKE_MODELS", "FAKE_WORDS", "registered", "env_with_key", "real_faster_whisper",
           "use_real_faster_whisper"]
