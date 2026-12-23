"""A child of Setup ends with Setup, and looking for that end never holds up the child's own work."""
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"

# What a library does when it is loaded (numpy's OpenBLAS seeks stdin). On Windows that waits for ever while another
# thread reads the same pipe. The second before it lets the watching thread begin to wait.
_USE_STDIN = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
def use_stdin(*_, **__):
    time.sleep(1.0)
    try:
        os.lseek(0, 0, 1)
    except OSError:
        pass
    print("done", flush=True)
    time.sleep(60)
"""

_DOWNLOAD = """
import local_models as worker
from types import SimpleNamespace as N
worker.get_model = lambda _: N(family="x")
worker.family_of = lambda _: N(delete_parts=lambda _: None, download=use_stdin)
worker._download_main(["download", "any"])
"""

_SUBTITLES = """
import file_transcription as worker
worker.run_job = use_stdin
worker.main([])
"""


class TestAWorkerAndItsParent(unittest.TestCase):
    def run_worker(self, code, first=b""):
        """(what the worker wrote after it used stdin, its exit code once its parent let go)"""
        child = subprocess.Popen([sys.executable, "-c", _USE_STDIN + code, str(APP)], cwd=str(APP),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait, 10)
        self.addCleanup(child.kill)
        child.stdin.write(first)
        child.stdin.flush()
        # A worker that hangs says nothing: its end, by the kill below, is the end of the reading too.
        timer = threading.Timer(45, child.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        said = child.stdout.readline().strip()
        child.stdin.close()
        return said, child.wait(20)

    def test_a_model_download_loads_its_libraries_and_ends_with_setup(self):
        self.assertEqual(self.run_worker(_DOWNLOAD), (b"done", 3))

    def test_a_subtitles_job_loads_its_libraries_and_ends_with_setup(self):
        job = json.dumps({"input": "x.wav", "engine": "local"}).encode() + b"\n"
        self.assertEqual(self.run_worker(_SUBTITLES, job), (b"done", 3))

    def test_nobody_else_reads_a_pipe_from_a_thread(self):
        """The one place that may is parent_pipe: a second one brought the hang back twice."""
        readers = [path.name for path in sorted(APP.rglob("*.py")) if "stdin.buffer.read(" in path.read_text("utf-8")]
        self.assertEqual(readers, [])


if __name__ == "__main__":
    unittest.main()
