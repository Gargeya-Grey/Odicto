"""Make application modules importable for the test suite without starting Odicto."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

# Every test entry point (run_tests.py or plain unittest) imports this package first.
# An inherited managed launch token would make importing main attach the real data-root log.
import os

os.environ.pop("ODICTO_LAUNCH_TOKEN", None)

# On Windows an administrator's Setup hands itself to the desktop's normal user. A test must never open one there, so
# this process and its children count as handed over (windows_admin._HANDED_OVER). The tests of the hand-over clear it.
os.environ["ODICTO_NORMAL_USER"] = "1"
