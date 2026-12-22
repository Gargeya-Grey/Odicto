"""A real run of the Mac app with a stand-in Odicto in a throw-away home. CI runs it; it asks for no permission.

It proves what the unit tests cannot: macOS opens the app that `mac_app.build` made, a command given in a terminal
runs inside it and answers, macOS names the app for that command, and the app closes by itself and stays signed.
"""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.distribution import mac_app  # noqa: E402

LAUNCHER = f'''import subprocess, sys
sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / "app")!r}]
from pathlib import Path
from platforms import macos
from tools.distribution import mac_app
home = Path(__file__).resolve().parent
if sys.argv[1:] == ["open"]:
    sys.exit(0 if mac_app.serve(home) else 3)
print("asked", *sys.argv[1:], flush=True)
print("inside", mac_app.inside(), flush=True)
print("macOS names", macos.responsible_program_name(), flush=True)
subprocess.Popen(["/bin/sh", "-c", "sleep 8", str(home / "data")], start_new_session=True)
sys.exit(7)
'''


def main() -> int:
    if sys.platform != "darwin":
        print("The Mac app exists only on a Mac.")
        return 0
    root = Path(tempfile.mkdtemp(prefix="odicto-mac-app-")).resolve()
    home, app = root / mac_app.SUPPORT, root / "Applications" / mac_app.NAME
    mac_app.IDENTIFIER = "com.odicto.check"
    mac_app.location = lambda _home: app
    mac_app.permitted = lambda: False
    mac_app._open = lambda path: subprocess.run(
        ["/usr/bin/open", "-g", "--env", f"HOME={root}", str(path)], capture_output=True, timeout=30).returncode == 0
    try:
        (home / "bin").mkdir(parents=True)
        (home / "launcher.py").write_text(LAUNCHER, encoding="utf-8")
        launcher = home / "bin/odicto"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$HOME/{mac_app.SUPPORT}/launcher.py" "$@"\n')
        launcher.chmod(0o755)
        if not mac_app.ensure(home, ROOT / "assets/odicto.icns"):
            raise SystemExit("The app was not built")
        out, began = io.StringIO(), time.monotonic()
        with contextlib.redirect_stdout(out):
            code = mac_app.forward(home, ["start"], ["--no-auto-updates"])
        print(f"The command came back with {code} after {time.monotonic() - began:.1f} s:\n{out.getvalue()}")
        expected = "asked run --no-auto-updates start\ninside True\nmacOS names Odicto\n"
        if (code, out.getvalue()) != (7, expected):
            raise SystemExit("The app did not run the command as expected")
        end = time.monotonic() + 120
        while mac_app._is_open():
            if time.monotonic() > end:
                raise SystemExit("The app did not close although nothing of Odicto runs")
            time.sleep(1)
        print(f"The app closed by itself {time.monotonic() - began:.0f} s after the command.")
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)
        print("The app is still signed as it was built.")
        return 0
    finally:
        subprocess.run(["/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
                        "/Support/lsregister", "-u", str(app)], capture_output=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
