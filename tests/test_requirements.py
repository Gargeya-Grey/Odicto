"""requirements.txt names every package that the app imports.

A package that only another package brings along can vanish: google-genai 3 replaced httpx by httpx2, and a new
environment had no httpx. Releases were safe, because they install from requirements.lock.
"""
import ast
from pathlib import Path
import sys
import unittest

from tests.test_qt_essentials import requirement_names

APP = Path(__file__).resolve().parents[1] / "app"
# Where the package has another name than the module, or another package brings it along on purpose.
PACKAGES = {"dotenv": "python-dotenv", "google": "google-genai", "PySide6": "pyside6-essentials", "Xlib": "python-xlib",
            "huggingface_hub": "faster-whisper", "filelock": "faster-whisper", "onnxruntime": "faster-whisper"} | dict.fromkeys(
    ("AppKit", "ApplicationServices", "CoreFoundation", "Foundation", "Quartz", "objc"), "pynput")
OF_THE_SYSTEM = {"gi"}  # a package of the Linux desktop, used only when it is there


def imported(tree) -> set[str]:
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names.add(node.module.split(".")[0])
    return names


class TestRequirements(unittest.TestCase):
    def test_they_name_every_package_the_app_imports(self):
        named = set(requirement_names((APP.parent / "requirements.txt").read_text(encoding="utf-8")))
        own = {path.stem for path in APP.glob("*.py")} | {path.name for path in APP.parent.iterdir() if path.is_dir()}
        own |= {path.name for path in APP.iterdir() if path.is_dir()}
        for path in sorted(APP.rglob("*.py")):
            others = imported(ast.parse(path.read_text(encoding="utf-8"))) - own - OF_THE_SYSTEM - sys.stdlib_module_names
            for module in sorted(others):
                with self.subTest(file=path.name, module=module):
                    self.assertIn(PACKAGES.get(module, module.replace("_", "-")), named)


if __name__ == "__main__":
    unittest.main()
