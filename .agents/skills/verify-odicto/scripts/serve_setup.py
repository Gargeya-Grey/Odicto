"""Serve Odicto Setup from this checkout on an isolated port and data root. Foreground; Ctrl+C or kill stops it.

    .venv/bin/python .agents/skills/verify-odicto/scripts/serve_setup.py --port 18765 --data-root /abs/scratch/odicto-data

The data root gets its own empty .env, setup.lock and upload spool, so the owner's settings, their
installed Odicto and its Setup page (port 8765) are never touched. No browser opens. The port it
actually bound (the next free one when --port is taken) goes to DATA/setup_serve.port.
"""
import argparse
import os
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--data-root", required=True, help="absolute folder; created if missing")
    args = parser.parse_args()
    data_root = Path(args.data_root).expanduser()
    if not data_root.is_absolute():
        parser.error("--data-root must be absolute")
    data_root.mkdir(parents=True, exist_ok=True)
    os.environ["ODICTO_DATA_ROOT"] = str(data_root)
    os.environ["SETUP_PORT"] = str(args.port)
    os.environ.pop("ODICTO_MANAGED_HOME", None)
    os.environ.pop("ODICTO_LAUNCH_TOKEN", None)
    repo = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(repo / "app"))
    import setup_web
    from state_lock import StateLease

    lease = StateLease(data_root / "setup.lock")
    try:
        lease.__enter__()
    except OSError:
        # Another launch owns this data root; its pid and port files stay as they are.
        print("verify-odicto: %s is in use by another Setup; pick another --data-root" % data_root, flush=True)
        return 1
    (data_root / "setup_serve.pid").write_text(str(os.getpid()))
    (data_root / "setup_serve.port").unlink(missing_ok=True)

    def listening(port: int, reused: bool) -> None:
        if reused:
            # Another Setup already answers there; never drive an instance this run did not start.
            print("verify-odicto: port %d belongs to another Setup; not serving" % port, flush=True)
            return
        (data_root / "setup_serve.port").write_text(str(port))
        print("verify-odicto: serving %s on http://127.0.0.1:%d (data root %s)" % (repo, port, data_root), flush=True)

    try:
        setup_web._run_server(args.port, open_browser=False, on_listening=listening)
    finally:
        lease.__exit__(None, None, None)
    return 0 if (data_root / "setup_serve.port").exists() else 1


if __name__ == "__main__":
    sys.exit(main())
