"""Registry of speech models that run on this computer, and the families that know how to run them.

Two seams keep this open for growth:

* A new model of a family that already exists is one row in ``LOCAL_MODELS``.
* A new family (ONNX, MLX, ggml, anything not Hugging Face faster-whisper) is one class with the
  ``ModelFamily`` methods, added to ``FAMILIES``. The Setup page, the worker, the status payload and
  the model management routes read only these two tables, so nothing else changes.

No Qt and no HTTP here. A model's weights are fetched and deleted through its family, never by the
caller. Downloading runs in a child process (``python local_models.py download <id>``) so the Setup page
can cancel it by ending the process.
"""
from __future__ import annotations

import contextlib
import dataclasses
import importlib.util
import os
import shutil
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from subtitles import EngineError, Segment, TranscribeResult, Word

SAMPLE_RATE = 16000
MB = 1_000_000


class ModelBusy(Exception):
    """The operating system refused to delete a model's files, because a program has them open."""


class ModelDeleteRefused(Exception):
    """The deletion plan reached outside the model's own repository, so nothing was deleted."""


class ModelLeases:
    """Who is using which model right now: one holder per model, so use, download and delete exclude each other.

    A key is ``(engine id, model id)``. A Subtitles job holds its model from the moment its slot is reserved
    until its worker has exited, a download holds it until its process has exited, and a delete holds it
    while it runs. ``acquire`` is the one question every one of them asks, so no path can start work on a
    model another path is still using. A lease is not re-entrant: every holder (each job, download and
    delete request) passes a token of its own, and a second ``acquire`` of a held model fails whoever asks.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: Dict[Tuple[str, str], str] = {}

    def acquire(self, key: Tuple[str, str], owner: str) -> bool:
        with self._lock:
            if key in self._held:
                return False
            self._held[key] = owner
            return True

    def release(self, key: Tuple[str, str], owner: str) -> None:
        with self._lock:
            if self._held.get(key) == owner:
                del self._held[key]

    def holder(self, key: Tuple[str, str]) -> str:
        with self._lock:
            return self._held.get(key, "")


#: The Setup server's leases. A test that builds its own jobs passes its own ``ModelLeases``.
LEASES = ModelLeases()


@dataclass(frozen=True)
class LocalModel:
    """One downloadable model. ``spec`` is opaque to everything but its own family."""

    id: str
    family: str
    label: str
    spec: str
    approx_bytes: int
    note: str = ""


@dataclass(frozen=True)
class DiskState:
    downloaded: bool
    bytes_on_disk: int  # includes a part-way download, so progress can be read from it


@dataclass(frozen=True)
class ModelState:
    """Everything the page needs to draw one model, in one value."""

    model: LocalModel
    family_label: str
    family_available: bool
    family_reason: str
    downloaded: bool
    bytes_on_disk: int
    used_by_dictation: bool
    memory_note: str
    delete_warning: str
    languages: Optional[Tuple[str, ...]]  # None: any language
    engine: str = ""  # the dictation engine that cannot run without this model


def _env_text(env: dict, key: str) -> str:
    value = env.get(key)
    return str(value).strip() if value is not None else ""


def _tree_bytes(*folders: Path) -> int:
    """Bytes of the files under the folders. A symbolic link to a file counts as that file (the hub keeps big
    files in a store shared by all repositories and links to them), and a file reached by two names counts
    once. A link to a folder is not followed."""
    total, seen = 0, set()
    for folder in folders:
        try:
            for root, _dirs, files in os.walk(folder, followlinks=False):
                for name in files:
                    try:
                        info = os.stat(os.path.join(root, name))
                    except OSError:
                        continue  # a broken link
                    key = (info.st_dev, info.st_ino)
                    if info.st_ino and key in seen:
                        continue
                    seen.add(key)
                    total += info.st_size
        except OSError:
            pass
    return total


# --------------------------------------------------------------------------------------------------
# Family: faster-whisper (CTranslate2 weights from the Hugging Face hub)
# --------------------------------------------------------------------------------------------------
def _present(path) -> bool:
    """Whether ``path`` exists, as itself (a link counts, whatever it points at). Absent is ``False``; a path that
    cannot be examined (no permission, an I/O error) raises ``OSError``, because "cannot look" is not "not there":
    ``os.path.lexists`` answers ``False`` for both, which made an unreadable model folder look deleted."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


class FasterWhisperFamily:
    id = "faster-whisper"
    label = "Whisper"
    supports_prompt = True
    #: Set when a dictation engine is this one model. Whisper picks among many, and fetches the picked one itself.
    dictation_engine = ""
    #: A test swaps in a fake ``WhisperModel`` here. Production leaves it None and imports the real one.
    model_factory: Optional[Callable] = None

    # -- availability and disk --------------------------------------------------------------------
    def available(self) -> Tuple[bool, str]:
        try:
            found = importlib.util.find_spec("faster_whisper") is not None
        except (ValueError, ImportError):  # a module placed in sys.modules by hand has no spec
            found = "faster_whisper" in sys.modules
        return (True, "") if found else (False, "The speech library is not installed.")

    @staticmethod
    def _repo_id(spec: str) -> str:
        if "/" in spec:
            return spec
        from faster_whisper import utils

        return str(getattr(utils, "_MODELS", {}).get(spec) or "")

    def _repo_folder(self, spec: str) -> Optional[Path]:
        try:
            from huggingface_hub import constants
            from huggingface_hub.file_download import repo_folder_name

            repo = self._repo_id(spec)
            if not repo:
                return None
            return Path(constants.HF_HUB_CACHE) / repo_folder_name(repo_id=repo, repo_type="model")
        except Exception:
            return None

    def inspect(self, model: LocalModel) -> DiskState:
        try:
            from transcriber import whisper_weights_cached

            downloaded = whisper_weights_cached(model.spec)
        except Exception:
            downloaded = False
        folder = self._repo_folder(model.spec)
        size = _tree_bytes(folder / "blobs", folder / "snapshots") if folder and folder.is_dir() else 0
        return DiskState(downloaded, size)

    def download(self, model: LocalModel, on_progress: Callable[[int], None], cancel: threading.Event) -> None:
        from faster_whisper.utils import download_model

        if cancel.is_set():
            return
        download_model(model.spec)
        on_progress(self.inspect(model).bytes_on_disk)

    def delete_parts(self, model: LocalModel) -> None:
        """Delete the files that a download did not finish; the complete ones stay for the next try. The hub library
        starts a part again from nothing, so it is only lost space, and it would count as progress of the next
        download. The part of a download that another process runs now stays: the library holds one lock per file
        while it loads."""
        from filelock import FileLock

        folder = self._repo_folder(model.spec)
        for part in (folder / "blobs").glob("*.incomplete") if folder else ():
            try:
                with FileLock(folder.parent / ".locks" / folder.name / (part.name.split(".")[0] + ".lock"), timeout=0):
                    part.unlink()
            except OSError:  # filelock.Timeout is one too
                pass

    def delete_unfinished(self, model: LocalModel) -> None:
        """Delete all that is there of a model whose download did not finish, or raise ``ModelBusy``. Another process can
        load it at this moment and has no part on the disk between two files, so every lock that the library made for
        this repository is held here, and the model is looked at again under them. The hub lists no repository without a
        revision, so the rest goes with the repository's own folder."""
        from filelock import FileLock

        folder = self._repo_folder(model.spec)
        with contextlib.ExitStack() as held:
            try:
                for lock in (folder.parent / ".locks" / folder.name).glob("*.lock") if folder else ():
                    held.enter_context(FileLock(lock, timeout=0))
            except OSError:  # filelock.Timeout is one too
                raise ModelBusy("a download of it runs") from None
            if self.inspect(model).downloaded:
                raise ModelBusy("another process finished it")
            try:
                self.delete(model)
            except ModelBusy:
                try:
                    shutil.rmtree(folder)
                except OSError as error:
                    raise ModelBusy(type(error).__name__) from None

    def delete(self, model: LocalModel) -> None:
        """Delete this model's repository from the hub cache, and nothing else.

        The plan is made from the selected repository alone (a cache-wide plan matches by commit hash, and
        two repositories can share one), checked to stay inside that repository's folder, and the outcome is
        read back from that folder's own path, computed from the repository id and independent of the scanner:
        the hub's executor logs and skips a file it may not remove, and its scanner can omit a repository it
        cannot parse, so neither a quiet return nor a missing scan entry means "gone". Any file left is
        ``ModelBusy``. A scan or a read-back that fails is a failure (``ModelDeleteRefused``), never a success.
        """
        from huggingface_hub import constants, scan_cache_dir

        repo = self._repo_id(model.spec)
        folder = self._repo_folder(model.spec)
        if not repo or folder is None:
            raise ModelDeleteRefused("the model's folder is unknown")
        try:
            try:
                info = scan_cache_dir(constants.HF_HUB_CACHE)
            except OSError:
                raise
            except Exception:
                try:
                    absent = not _present(folder)
                except OSError:
                    raise ModelDeleteRefused("the folder could not be checked") from None
                if absent:
                    return  # no cache to scan and nothing of this model on disk
                raise ModelDeleteRefused("the cache could not be scanned") from None
            entry = next((e for e in info.repos if e.repo_id == repo and e.repo_type == "model"), None)
            if entry is not None and entry.revisions:
                own = dataclasses.replace(info, repos=frozenset({entry}), incomplete_files=frozenset())
                strategy = own.delete_revisions(*[rev.commit_hash for rev in entry.revisions])
                self._require_inside(strategy, Path(entry.repo_path))
                strategy.execute()
        except OSError as error:
            raise ModelBusy(str(type(error).__name__)) from None
        try:
            remain = self._files_remain(folder)
        except OSError:
            raise ModelDeleteRefused("the folder could not be read back") from None
        if remain:
            raise ModelBusy("files remain")

    @staticmethod
    def _inside(path, folder: Path) -> bool:
        folder_text = os.path.abspath(str(folder))
        text = os.path.abspath(str(path))
        return text == folder_text or text.startswith(folder_text + os.sep)

    def _require_inside(self, strategy, folder: Path) -> None:
        paths = [*strategy.repos, *strategy.snapshots, *strategy.refs, *strategy.blobs,
                 *getattr(strategy, "files", ())]
        if any(not self._inside(path, folder) for path in paths):
            raise ModelDeleteRefused("outside the model's folder")

    @staticmethod
    def _files_remain(folder: Path) -> bool:
        """Any file or link left in the repository folder (an empty folder is harmless). A folder that cannot be
        read is an error, not an answer."""
        def unreadable(error: OSError) -> None:
            raise error

        if not _present(folder):
            return False
        for root, dirs, files in os.walk(folder, followlinks=False, onerror=unreadable):
            if files or any(os.path.islink(os.path.join(root, d)) for d in dirs):
                return True
        return False

    # -- how dictation uses it ----------------------------------------------------------------------
    @staticmethod
    def _dictation_size(env: dict) -> str:
        return _env_text(env, "WHISPER_MODEL_SIZE")

    def used_by_dictation(self, model: LocalModel, env: dict) -> bool:
        if not model.spec or model.spec != self._dictation_size(env):
            return False
        from cohere_onnx import cohere_weights_cached
        from config import normalize_stt_provider

        only_cohere = (normalize_stt_provider(_env_text(env, "STT_PROVIDER")) == "cohere"
                       and normalize_stt_provider(_env_text(env, "LIVE_STT_PROVIDER"), "auto") in ("cohere", "auto"))
        return not (only_cohere and cohere_weights_cached())

    @staticmethod
    def _dictation_is_local(env: dict) -> bool:
        """True when dictation itself runs on local Whisper, not only as the cloud engine's fallback."""
        from config import normalize_stt_provider

        provider = normalize_stt_provider(_env_text(env, "STT_PROVIDER") or "whisper")
        keys = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY"}
        if provider == "auto":
            provider = "gemini"
        return provider == "whisper" or not _env_text(env, keys.get(provider, ""))

    def delete_warning(self, model: LocalModel, env: dict) -> str:
        if not self.used_by_dictation(model, env):
            return ""
        if self._dictation_is_local(env):
            return ("Dictation uses this model. If you delete it, Odicto downloads it again the next time "
                    "you dictate, and dictation cannot work offline until then.")
        return ("Odicto uses this model when your speech service on the internet does not answer. If you delete it, "
                "Odicto downloads it again the first time that happens.")

    def memory_note(self, model: LocalModel, env: dict) -> str:
        """What dictation does with this model's memory. The Subtitles part (a model is in memory
        only while a file is transcribing) is said once, under the list."""
        if not self.used_by_dictation(model, env):
            return ""
        device = _env_text(env, "WHISPER_DEVICE").lower() or "auto"
        if model.spec.lower().startswith(("tiny", "base")) and device in ("auto", "cpu"):
            return "Dictation loads it on first use and frees the memory after 10 idle minutes."
        return "Dictation keeps it in memory while Odicto runs."

    def languages(self, model: LocalModel) -> Optional[frozenset]:
        if model.spec.lower().endswith(".en"):
            return frozenset({"en"})
        try:
            from faster_whisper.tokenizer import _LANGUAGE_CODES

            return frozenset(_LANGUAGE_CODES)
        except Exception:
            return None

    # -- running it ----------------------------------------------------------------------------------
    def transcribe(self, model: LocalModel, samples, language: str,
                   on_progress: Callable[..., None], *, initial_prompt: str = "") -> TranscribeResult:
        """CPU, int8, word times and voice detection. ``on_progress(stage, fraction, language="")``."""
        from transcriber import drop_hallucinated_segments, whisper_weights_cached

        factory = self.model_factory
        if factory is None:
            from faster_whisper import WhisperModel as factory
        cached = whisper_weights_cached(model.spec)
        on_progress("loading" if cached else "downloading", 0.0)
        try:
            engine = factory(model.spec, device="cpu", compute_type="int8",
                             cpu_threads=max(1, (os.cpu_count() or 2) // 2), num_workers=1)
        except Exception:
            raise EngineError("model_load" if cached else "model_download") from None
        transcribe_kwargs = dict(
            language=language or None,
            task="transcribe",
            beam_size=5,
            vad_filter=True,
            word_timestamps=True,
            # Each window starts fresh, so one misheard phrase cannot repeat down a long file.
            condition_on_previous_text=False,
        )
        if initial_prompt:
            transcribe_kwargs["initial_prompt"] = initial_prompt
        segments, info = engine.transcribe(samples, **transcribe_kwargs)
        detected = getattr(info, "language", None) or language or ""
        duration = len(samples) / SAMPLE_RATE
        on_progress("transcribing", 0.0, detected)
        collected, last = [], 0.0
        for segment in segments:
            if str(getattr(segment, "text", "") or "").strip():
                collected.append(segment)
            end = float(getattr(segment, "end", 0.0) or 0.0)
            if duration > 0 and end - last >= 1.0:
                last = end
                on_progress("transcribing", min(1.0, end / duration), detected)
        timed = [
            Segment(float(s.start), float(s.end), str(s.text),
                    tuple(Word(float(w.start), float(w.end), str(w.word)) for w in (getattr(s, "words", None) or ())))
            for s in drop_hallucinated_segments(collected)
        ]
        return TranscribeResult(timed, " ".join(t.text.strip() for t in timed), "word", detected)


class CohereOnnxFamily(FasterWhisperFamily):
    """Cohere Transcribe 2 Nano via ONNX Runtime (zero PyTorch / transformers)."""

    id = "cohere-onnx"
    label = "Cohere"
    supports_prompt = False
    dictation_engine = "cohere"

    def available(self) -> Tuple[bool, str]:
        try:
            found = importlib.util.find_spec("onnxruntime") is not None
        except (ValueError, ImportError):
            found = "onnxruntime" in sys.modules
        return (True, "") if found else (False, "ONNX Runtime is not installed.")

    @staticmethod
    def _repo_id(spec: str) -> str:
        return spec if "/" in spec else ""

    def inspect(self, model: LocalModel) -> DiskState:
        try:
            from cohere_onnx import cohere_weights_cached

            downloaded = cohere_weights_cached(model.spec)
        except Exception:
            downloaded = False
        folder = self._repo_folder(model.spec)
        size = _tree_bytes(folder / "blobs", folder / "snapshots") if folder and folder.is_dir() else 0
        return DiskState(downloaded, size)

    def download(self, model: LocalModel, on_progress: Callable[[int], None], cancel: threading.Event) -> None:
        from cohere_onnx import download_cohere_weights

        if cancel.is_set():
            return
        download_cohere_weights(model.spec)
        on_progress(self.inspect(model).bytes_on_disk)

    def languages(self, model: LocalModel) -> Optional[Tuple[str, ...]]:
        from cohere_onnx import COHERE_LANGUAGES

        return COHERE_LANGUAGES

    def used_by_dictation(self, model: LocalModel, env: dict) -> bool:
        stt = _env_text(env, "STT_PROVIDER").lower()
        live = _env_text(env, "LIVE_STT_PROVIDER").lower()
        return stt == "cohere" or live == "cohere"

    def memory_note(self, model: LocalModel, env: dict) -> str:
        if self.used_by_dictation(model, env):
            return "About 2 GB of memory while it runs; released after 10 idle minutes."
        return "Loaded only while transcribing a file."

    def delete_warning(self, model: LocalModel, env: dict) -> str:
        if _env_text(env, "STT_PROVIDER").lower() == "cohere":
            return "Dictation uses this model. Choose another speech engine first, or your next dictation fails."
        if self.used_by_dictation(model, env):
            return "Live dictation uses this model. Without it, Whisper on this computer takes over."
        return ""

    def transcribe(self, model: LocalModel, samples, language: str,
                   on_progress: Callable[..., None], *, initial_prompt: str = "") -> TranscribeResult:
        del initial_prompt  # Cohere Transcribe 2 does not support free-form prompts.
        from cohere_onnx import CohereOnnxModel, cohere_weights_cached, download_cohere_weights

        cached = cohere_weights_cached(model.spec)
        on_progress("loading" if cached else "downloading", 0.0)
        try:
            repo_dir = download_cohere_weights(model.spec)
            engine = CohereOnnxModel(repo_dir, cpu_threads=max(1, (os.cpu_count() or 2) // 2))
        except Exception:
            raise EngineError("model_load" if cached else "model_download") from None
        try:
            duration = len(samples) / SAMPLE_RATE
            on_progress("transcribing", 0.0, language or "")
            text = engine.transcribe(samples, language=language, clean=True)
            on_progress("transcribing", 1.0, language or "")
            segs = [Segment(0.0, max(0.0, duration), text)] if text else []
            return TranscribeResult(segs, text, "segment" if segs else "none", language or "")
        finally:
            engine.close()


# --------------------------------------------------------------------------------------------------
# The registry. Add a row for a model of an existing family; add a class to FAMILIES for a new family.
# --------------------------------------------------------------------------------------------------
LOCAL_MODELS: Tuple[LocalModel, ...] = (
    LocalModel("tiny", "faster-whisper", "Draft", "tiny", 75 * MB, "Fastest, least accurate."),
    LocalModel("tiny.en", "faster-whisper", "Draft (English)", "tiny.en", 75 * MB,
               "English only. The default dictation model."),
    LocalModel("base", "faster-whisper", "Standard", "base", 145 * MB, "Fast, good for clear speech."),
    LocalModel("base.en", "faster-whisper", "Standard (English)", "base.en", 145 * MB, "English only."),
    LocalModel("small", "faster-whisper", "Higher", "small", 484 * MB, "Slower, more accurate."),
    LocalModel("small.en", "faster-whisper", "Higher (English)", "small.en", 484 * MB, "English only."),
    LocalModel("large-v3-turbo", "faster-whisper", "Best", "large-v3-turbo", 1600 * MB,
               "Best local accuracy. Slow on the processor."),
    LocalModel("cohere-nano", "cohere-onnx", "Cohere Transcribe 2 Nano",
               "AugmentedHearing/cohere-transcribe-2.0-nano-onnx", 722 * MB,
               "Fast. 14 languages, not Hindi or Tamil."),
)
FAMILIES: Dict[str, object] = {
    "faster-whisper": FasterWhisperFamily(),
    "cohere-onnx": CohereOnnxFamily(),
}
DEFAULT_MODEL_ID = "base"


def models() -> List[LocalModel]:
    return list(LOCAL_MODELS)


def get_model(model_id: str) -> Optional[LocalModel]:
    return next((m for m in LOCAL_MODELS if m.id == model_id), None)


def family_of(model: LocalModel):
    return FAMILIES.get(model.family)


def supports_language(model: LocalModel, code: str) -> bool:
    """Whether ``code`` (two or three lower-case letters) is a language the model can transcribe."""
    family = family_of(model)
    codes = family.languages(model) if family is not None else None
    return codes is None or code in codes


def inventory(env: dict) -> List[ModelState]:
    """One ``ModelState`` per registered model. Reads the disk; never the network."""
    out: List[ModelState] = []
    for model in LOCAL_MODELS:
        family = family_of(model)
        if family is None:
            out.append(ModelState(model, model.family, False, "This kind of model is not available.",
                                  False, 0, False, "", "", None))
            continue
        ok, reason = family.available()
        disk = family.inspect(model) if ok else DiskState(False, 0)
        languages = family.languages(model) if ok else None
        out.append(ModelState(
            model, getattr(family, "label", model.family), ok, reason, disk.downloaded, disk.bytes_on_disk,
            family.used_by_dictation(model, env), family.memory_note(model, env),
            family.delete_warning(model, env), tuple(sorted(languages)) if languages is not None else None,
            getattr(family, "dictation_engine", "")))
    return out


def _download_main(argv: List[str]) -> int:
    """``python local_models.py download <id>``: fetch one model. Exits when its stdin closes."""
    # The hub library's faster way writes a large file only when it has all of it, so the page could not say how far it
    # is. This way takes as long (145 MB: 9 s both) and writes piece by piece. Read when the library is loaded.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    if len(argv) != 2 or argv[0] != "download":
        sys.stderr.write("usage: local_models.py download <model id>\n")
        return 2
    model = get_model(argv[1])
    family = family_of(model) if model else None
    if model is None or family is None:
        return 2

    def watch_parent() -> None:
        try:
            while sys.stdin.buffer.read(1024):
                pass
        except Exception:
            pass
        os._exit(3)

    threading.Thread(target=watch_parent, daemon=True, name="odicto-model-parent").start()
    try:
        family.delete_parts(model)
        family.download(model, lambda _bytes: None, threading.Event())
    except Exception as error:
        sys.stderr.write("model download failed: %s\n" % type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    code = _download_main(sys.argv[1:])
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)  # the stdin watcher still blocks in read()
